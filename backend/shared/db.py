"""Database access. SQLite locally; the same tables live in PostgreSQL in production."""

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime

import numpy as np

from .settings import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, settings TEXT NOT NULL, updated_at REAL NOT NULL);

-- Market data, one row per instrument, date and source (step b).
CREATE TABLE IF NOT EXISTS prices (
    ticker TEXT NOT NULL, date TEXT NOT NULL, source TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, adj_close REAL, volume REAL,
    ingested_at REAL NOT NULL,
    PRIMARY KEY (ticker, date, source));

-- Immutable, content-addressed copies of the data a run used.
CREATE TABLE IF NOT EXISTS snapshots (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, source TEXT NOT NULL, tickers TEXT NOT NULL,
    start_date TEXT, end_date TEXT, rows INTEGER, key TEXT NOT NULL,
    metrics TEXT, profile TEXT, created_at REAL NOT NULL);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL, step TEXT,
    settings TEXT NOT NULL, snapshot_id TEXT,
    metrics TEXT NOT NULL DEFAULT '{}', results TEXT NOT NULL DEFAULT '{}',
    manifest TEXT, error TEXT, created_at REAL NOT NULL, finished_at REAL);

CREATE TABLE IF NOT EXISTS gate_results (
    run_id TEXT NOT NULL, gate_id TEXT NOT NULL, metric TEXT, value REAL, op TEXT,
    threshold REAL, severity TEXT, outcome TEXT, description TEXT,
    PRIMARY KEY (run_id, gate_id));

-- Broker tables (stand-ins for RabbitMQ queues and the Kafka event log).
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, queue TEXT NOT NULL, payload TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
    available_at REAL NOT NULL DEFAULT 0, lease_until REAL, worker TEXT,
    result TEXT, error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_jobs_queue ON jobs (queue, status, id);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL, run_id TEXT,
    payload TEXT NOT NULL, created_at REAL NOT NULL);

CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction():
    """Write transaction that takes the lock up front, so concurrent workers never clash."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def clean(obj):
    """Make values JSON-safe: NaN/inf become null, numpy and dates become plain types."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [clean(v) for v in obj]
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        value = float(obj)
        return value if math.isfinite(value) else None
    if isinstance(obj, datetime | date):
        return obj.isoformat()
    return obj


def dumps(obj) -> str:
    return json.dumps(clean(obj), allow_nan=False)


def loads(text: str | None, default=None):
    return json.loads(text) if text else default


def kv_get(key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def kv_set(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))
