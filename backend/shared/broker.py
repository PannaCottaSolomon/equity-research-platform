"""Message broker: job queues and an event log.

Jobs (RabbitMQ's role): each job goes to exactly one worker of its queue. A worker that
crashes loses its lease and the job is handed out again; a job that keeps failing is
retried with growing waits and then moved to the dead-letter state.

Events (Kafka's role): an append-only, ordered log. Any number of readers can read it
from any position, which is how the API streams live progress to the browser.

Production swaps this module for RabbitMQ (pika/aio-pika) and Kafka clients behind the
same functions; no service code changes.
"""

import json
import time

from . import db

LEASE_SECONDS = 600


def publish_job(queue: str, payload: dict, max_attempts: int = 3) -> int:
    now = time.time()
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO jobs (queue, payload, status, max_attempts, created_at, updated_at)"
            " VALUES (?, ?, 'queued', ?, ?, ?)",
            (queue, db.dumps(payload), max_attempts, now, now),
        )
        return int(cur.lastrowid)


def claim_job(queue: str, worker: str) -> dict | None:
    """Take the oldest available job of a queue, or one whose worker died mid-job."""
    now = time.time()
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE queue = ? AND ("
            " (status = 'queued' AND available_at <= ?) OR (status = 'running' AND lease_until < ?))"
            " ORDER BY id LIMIT 1",
            (queue, now, now),
        ).fetchone()
        if row is None:
            return None
        job = dict(row)
        job["payload"] = json.loads(job["payload"])
        if job["attempts"] >= job["max_attempts"]:  # crashed too often: dead-letter it
            conn.execute(
                "UPDATE jobs SET status = 'dead', error = COALESCE(error, 'worker lost'),"
                " updated_at = ? WHERE id = ?",
                (now, job["id"]),
            )
            job["status"] = "dead"
            return job
        conn.execute(
            "UPDATE jobs SET status = 'running', worker = ?, attempts = attempts + 1,"
            " lease_until = ?, updated_at = ? WHERE id = ?",
            (worker, now + LEASE_SECONDS, now, job["id"]),
        )
        job["attempts"] += 1
        job["status"] = "running"
        return job


def complete_job(job_id: int, result: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'done', result = ?, lease_until = NULL, updated_at = ?"
            " WHERE id = ?",
            (db.dumps(result), time.time(), job_id),
        )


def fail_job(job_id: int, error: str) -> bool:
    """Record a failure. Returns True if the job will be retried (after a back-off)."""
    now = time.time()
    with db.transaction() as conn:
        row = conn.execute("SELECT attempts, max_attempts FROM jobs WHERE id = ?", (job_id,)).fetchone()
        retry = row["attempts"] < row["max_attempts"]
        conn.execute(
            "UPDATE jobs SET status = ?, error = ?, available_at = ?, lease_until = NULL,"
            " updated_at = ? WHERE id = ?",
            ("queued" if retry else "dead", error, now + 2 ** row["attempts"], now, job_id),
        )
    return retry


def get_job(job_id: int) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    job = dict(row)
    job["payload"] = json.loads(job["payload"])
    job["result"] = db.loads(job["result"])
    return job


def queue_depths() -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT queue, status, COUNT(*) AS n FROM jobs"
            " WHERE status IN ('queued', 'running', 'dead') GROUP BY queue, status"
        ).fetchall()
    depths: dict = {}
    for r in rows:
        depths.setdefault(r["queue"], {})[r["status"]] = r["n"]
    return depths


def publish_event(topic: str, payload: dict, run_id: str | None = None) -> int:
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO events (topic, run_id, payload, created_at) VALUES (?, ?, ?, ?)",
            (topic, run_id, db.dumps(payload), time.time()),
        )
        return int(cur.lastrowid)


def read_events(after_id: int, limit: int = 200) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)
        ).fetchall()
    return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]


def last_event_id() -> int:
    with db.connect() as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
