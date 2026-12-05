"""Message broker: job queues (one consumer gets each message) and an event stream (everyone
who listens gets every message).

RabbitMQ when AMQP_URL is set, with the topology from the architecture document:

    jobs           direct exchange; one durable queue per service, routing key = queue name
                   ingestion.jobs, features.jobs, models.jobs, portfolio.jobs,
                   validation.jobs, reporting.jobs, orchestrator.commands, orchestrator.replies
    <queue>.retry  holds a failed job for 2, 4 ... seconds, then dead-letters it back to `jobs`
    <queue>.dead   jobs that failed MAX_ATTEMPTS times, kept for a person to inspect
    events         topic exchange; the Research API binds a private queue to it and streams
                   every event to browsers over SSE

Otherwise a SQLite file (data/broker.sqlite) plays the same part with the same functions,
so service code never knows which one it is talking to.
"""

import json
import logging
import sqlite3
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable

from .settings import AMQP_URL, DATA_DIR, MAX_ATTEMPTS, POLL_SECONDS

QUEUES = ["ingestion.jobs", "features.jobs", "models.jobs", "portfolio.jobs", "validation.jobs",
          "reporting.jobs", "orchestrator.commands", "orchestrator.replies"]
LEASE_SECONDS = 900  # a local job whose worker died is handed out again after this

log = logging.getLogger("broker")
Handler = Callable[[str, dict], None]  # (queue, message); must not raise


def message(step: str, payload: dict, *, context: dict | None = None,
            reply_to: str | None = "orchestrator.replies", correlation_id: str | None = None) -> dict:
    """A job message in the platform's one format."""
    return {"message_id": uuid.uuid4().hex, "correlation_id": correlation_id or uuid.uuid4().hex,
            "step": step, "reply_to": reply_to, "attempt": 1, "payload": payload,
            "context": context or {}}


def _dumps(obj) -> str:
    from .db import dumps

    return dumps(obj)


# --- local stand-in -------------------------------------------------------------------------
class LocalBroker:
    def __init__(self):
        self.path = DATA_DIR / "broker.sqlite"
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, queue TEXT NOT NULL, body TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'ready', available_at REAL NOT NULL,
                    lease_until REAL, error TEXT);
                CREATE INDEX IF NOT EXISTS jobs_ready ON jobs (queue, status, available_at);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL, run_id TEXT,
                    payload TEXT NOT NULL, created_at REAL NOT NULL);""")

    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.row_factory = sqlite3.Row
        return conn

    def publish(self, queue: str, msg: dict, delay: float = 0) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO jobs (queue, body, available_at) VALUES (?, ?, ?)",
                      (queue, _dumps(msg), time.time() + delay))

    def _claim(self, queues: list[str]) -> tuple[int, str, dict] | None:
        now = time.time()
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            marks = ",".join("?" * len(queues))
            row = conn.execute(
                f"SELECT id, queue, body FROM jobs WHERE queue IN ({marks}) AND ("
                " (status = 'ready' AND available_at <= ?) OR (status = 'leased' AND lease_until < ?))"
                " ORDER BY available_at, id LIMIT 1", (*queues, now, now)).fetchone()
            if row:
                conn.execute("UPDATE jobs SET status = 'leased', lease_until = ? WHERE id = ?",
                             (now + LEASE_SECONDS, row["id"]))
            conn.execute("COMMIT")
            return (row["id"], row["queue"], json.loads(row["body"])) if row else None
        finally:
            conn.close()

    def consume(self, queues: list[str], handler: Handler, on_idle: Callable[[], None] | None = None):
        while True:
            claimed = self._claim(queues)
            if claimed is None:
                if on_idle:
                    on_idle()
                time.sleep(POLL_SECONDS)
                continue
            job_id, queue, msg = claimed
            handler(queue, msg)
            with self._conn() as c:  # acknowledged: the job is finished with
                c.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def dead_letter(self, queue: str, msg: dict, error: str) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO jobs (queue, body, status, available_at, error) VALUES (?, ?, 'dead', ?, ?)",
                      (f"{queue}.dead", _dumps(msg), time.time(), error))

    def depths(self) -> dict:
        with self._conn() as c:
            rows = c.execute("SELECT queue, COUNT(*) AS n FROM jobs GROUP BY queue").fetchall()
        return {r["queue"]: r["n"] for r in rows}

    def publish_event(self, topic: str, payload: dict, run_id: str | None = None) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO events (topic, run_id, payload, created_at) VALUES (?, ?, ?, ?)",
                      (topic, run_id, _dumps(payload), time.time()))

    def events(self, after: int | None) -> list[dict]:
        """Events newer than `after`; None means 'start from now'."""
        with self._conn() as c:
            if after is None:
                return [{"id": c.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0],
                         "marker": True}]
            rows = c.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT 200", (after,)).fetchall()
        return [{"id": r["id"], "topic": r["topic"], "run_id": r["run_id"],
                 "payload": json.loads(r["payload"])} for r in rows]


# --- RabbitMQ -------------------------------------------------------------------------------
class RabbitBroker:
    def __init__(self):
        self._local = threading.local()  # pika connections are not thread-safe: one per thread
        self._events: deque = deque(maxlen=2000)
        self._event_id = 0
        self._event_lock = threading.Lock()
        self._listener: threading.Thread | None = None
        self._declare(self._channel())

    def _channel(self):
        import pika

        ch = getattr(self._local, "channel", None)
        if ch is None or ch.is_closed:
            params = pika.URLParameters(AMQP_URL)
            params.heartbeat = 600
            conn = pika.BlockingConnection(params)
            self._local.conn, self._local.channel = conn, conn.channel()
            ch = self._local.channel
        return ch

    @staticmethod
    def _declare(ch) -> None:
        ch.exchange_declare("jobs", "direct", durable=True)
        ch.exchange_declare("events", "topic", durable=True)
        for q in QUEUES:
            ch.queue_declare(q, durable=True)
            ch.queue_bind(q, "jobs", routing_key=q)
            ch.queue_declare(f"{q}.retry", durable=True, arguments={
                "x-dead-letter-exchange": "jobs", "x-dead-letter-routing-key": q})
            ch.queue_declare(f"{q}.dead", durable=True)

    def _send(self, exchange: str, routing_key: str, body: str, expiration: str | None = None):
        import pika

        props = pika.BasicProperties(delivery_mode=2, content_type="application/json",
                                     expiration=expiration)
        for attempt in (1, 2):  # reconnect once if an idle connection was dropped
            try:
                self._channel().basic_publish(exchange, routing_key, body, props)
                return
            except Exception:
                self._local.channel = None
                if attempt == 2:
                    raise

    def publish(self, queue: str, msg: dict, delay: float = 0) -> None:
        if delay:  # park in <queue>.retry; RabbitMQ moves it back to `queue` when it expires
            self._send("", f"{queue}.retry", _dumps(msg), expiration=str(int(delay * 1000)))
        else:
            self._send("jobs", queue, _dumps(msg))

    def consume(self, queues: list[str], handler: Handler, on_idle: Callable[[], None] | None = None):
        ch = self._channel()
        ch.basic_qos(prefetch_count=1)  # one job at a time per worker

        def callback(queue):
            def on_message(channel, method, _props, body):
                handler(queue, json.loads(body))
                channel.basic_ack(method.delivery_tag)  # acked after the work, so a crash re-delivers
            return on_message

        for q in queues:
            ch.basic_consume(q, callback(q))
        while True:
            self._local.conn.process_data_events(time_limit=1)
            if on_idle:
                on_idle()

    def dead_letter(self, queue: str, msg: dict, error: str) -> None:
        self._send("", f"{queue}.dead", _dumps({**msg, "error": error}))

    def depths(self) -> dict:
        ch, out = self._channel(), {}
        for q in QUEUES:
            for name in (q, f"{q}.retry", f"{q}.dead"):
                n = ch.queue_declare(name, passive=True).method.message_count
                if n:
                    out[name] = n
        return out

    def publish_event(self, topic: str, payload: dict, run_id: str | None = None) -> None:
        self._send("events", topic, _dumps({"topic": topic, "run_id": run_id, "payload": payload}))

    def _listen(self) -> None:
        import pika

        while True:
            try:
                conn = pika.BlockingConnection(pika.URLParameters(AMQP_URL))
                ch = conn.channel()
                q = ch.queue_declare("", exclusive=True, auto_delete=True).method.queue
                ch.queue_bind(q, "events", routing_key="#")
                for _method, _props, body in ch.consume(q, auto_ack=True):
                    with self._event_lock:
                        self._event_id += 1
                        self._events.append({"id": self._event_id, **json.loads(body)})
            except Exception as exc:  # broker restarted: reconnect
                log.warning("event listener reconnecting: %s", exc)
                time.sleep(2)

    def events(self, after: int | None) -> list[dict]:
        if self._listener is None:
            self._listener = threading.Thread(target=self._listen, daemon=True)
            self._listener.start()
        with self._event_lock:
            if after is None:
                return [{"id": self._event_id, "marker": True}]
            return [e for e in self._events if e["id"] > after]


_broker = None


def get():
    global _broker
    if _broker is None:
        _broker = RabbitBroker() if AMQP_URL else LocalBroker()
    return _broker


def publish(queue: str, msg: dict, delay: float = 0) -> None:
    get().publish(queue, msg, delay)


def publish_event(topic: str, payload: dict, run_id: str | None = None) -> None:
    get().publish_event(topic, payload, run_id)


def retry_or_dead(queue: str, msg: dict, error: str) -> bool:
    """After a failure: retry with a growing wait, or park in <queue>.dead. True if retried."""
    if msg.get("attempt", 1) < MAX_ATTEMPTS:
        delay = 2 ** msg.get("attempt", 1)
        get().publish(queue, {**msg, "attempt": msg.get("attempt", 1) + 1, "last_error": error}, delay)
        return True
    get().dead_letter(queue, msg, error)
    return False
