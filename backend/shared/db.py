"""Relational store for small, transactional data: settings, the registry and gate results.

Three schemas, each with exactly one writer (enforced by database roles in PostgreSQL):
    settings    projects, versioned gate settings        written by the Research API
    registry    runs, run state, model versions          written by the Orchestrator
    validation  gate results                              written by the Validation service

PostgreSQL when DATABASE_URL is set (Docker Compose, production). Otherwise SQLite, with one
file per schema attached under the same names, so every query is written once.
Large data (prices, features, signals) never goes here: it is Parquet in object storage.
"""

import json
import math
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import numpy as np

from .settings import DATA_DIR, DATABASE_URL, DB_ROLE, DB_ROLE_PASSWORD

SCHEMAS = ("settings", "registry", "validation")
ROLES = {  # role -> schema it may write; every role can read every schema
    "research_api": "settings",
    "orchestrator": "registry",
    "validation": "validation",
    "reporting": None,
    "reader": None,  # ingestion, features, model runner, portfolio: read-only if they ever look
}

TABLES = [
    """CREATE TABLE IF NOT EXISTS settings.projects (
        id TEXT PRIMARY KEY, settings TEXT NOT NULL, updated_by TEXT, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS settings.gate_settings (
        project_id TEXT NOT NULL, version INTEGER NOT NULL, gates TEXT NOT NULL,
        author TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY (project_id, version))""",
    """CREATE TABLE IF NOT EXISTS registry.runs (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
        state TEXT NOT NULL, requested_by TEXT, pinned TEXT NOT NULL, waiting TEXT NOT NULL,
        results TEXT NOT NULL, metrics TEXT NOT NULL, manifest TEXT, error TEXT,
        created_at TEXT NOT NULL, finished_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS registry.model_versions (
        name TEXT NOT NULL, version TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
        contract TEXT NOT NULL, digest TEXT NOT NULL, author TEXT NOT NULL, checks TEXT,
        source TEXT NOT NULL, approved_by TEXT, approval_reason TEXT, approved_at TEXT,
        updated_at TEXT NOT NULL, PRIMARY KEY (name, version))""",
    """CREATE TABLE IF NOT EXISTS validation.gate_results (
        run_id TEXT NOT NULL, stage TEXT NOT NULL, gate_id TEXT NOT NULL, subject TEXT NOT NULL,
        metric TEXT NOT NULL, value DOUBLE PRECISION, op TEXT NOT NULL,
        threshold DOUBLE PRECISION NOT NULL, severity TEXT NOT NULL, outcome TEXT NOT NULL,
        description TEXT, PRIMARY KEY (run_id, gate_id, subject))""",
]


# --- connections ---------------------------------------------------------------------------
def _pg_url() -> str:
    """Log in as this service's own role, so it can only write its own schema."""
    if not DB_ROLE:
        return DATABASE_URL
    parts = urlsplit(DATABASE_URL)
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, f"{DB_ROLE}:{DB_ROLE_PASSWORD}@{host}", parts.path, "", ""))


class _Connection:
    """The few methods services use, identical for PostgreSQL and SQLite. Queries use `?`."""

    def __init__(self, raw, postgres: bool):
        self.raw, self.postgres = raw, postgres

    def execute(self, sql: str, params: tuple | list = ()):
        return self.raw.execute(sql.replace("?", "%s") if self.postgres else sql, params)

    def executemany(self, sql: str, rows: list):
        if self.postgres:
            with self.raw.cursor() as cur:
                cur.executemany(sql.replace("?", "%s"), rows)
        else:
            self.raw.executemany(sql, rows)

    def all(self, sql: str, params: tuple | list = ()) -> list[dict]:
        return [dict(r) for r in self.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        row = self.execute(sql, params).fetchone()
        return dict(row) if row else None


@contextmanager
def connect():
    """One transaction: committed when the block ends, rolled back on an error."""
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(_pg_url(), row_factory=dict_row) as raw:  # commits on exit
            yield _Connection(raw, postgres=True)
        return
    folder = DATA_DIR / "db"
    folder.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(folder / "main.sqlite", timeout=30)
    raw.row_factory = sqlite3.Row
    for schema in SCHEMAS:
        raw.execute(f"ATTACH DATABASE ? AS {schema}", (str(folder / f"{schema}.sqlite"),))
        raw.execute(f"PRAGMA {schema}.journal_mode=WAL")
    raw.execute("PRAGMA busy_timeout=30000")
    try:
        yield _Connection(raw, postgres=False)
        raw.commit()
    except BaseException:
        raw.rollback()
        raise
    finally:
        raw.close()


def migrate() -> None:
    """Create schemas, tables and (PostgreSQL) the per-service roles. Safe to run again."""
    if not DATABASE_URL:
        with connect() as conn:
            for ddl in TABLES:
                conn.execute(ddl)
        return
    import psycopg

    with psycopg.connect(DATABASE_URL, autocommit=True) as raw:  # administrator connection
        for schema in SCHEMAS:
            raw.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        for ddl in TABLES:
            raw.execute(ddl)
        for role, writes in ROLES.items():
            exists = raw.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
            if not exists:
                raw.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{DB_ROLE_PASSWORD}'")
            for schema in SCHEMAS:
                raw.execute(f"GRANT USAGE ON SCHEMA {schema} TO {role}")
                raw.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}")
            if writes:
                raw.execute(f"GRANT INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {writes} TO {role}")


# --- values --------------------------------------------------------------------------------
def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(obj):
    """Make values JSON-safe: NaN and infinity become null; numpy and dates become plain types."""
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


if __name__ == "__main__" and sys.argv[1:] == ["migrate"]:
    migrate()
    print("database ready:", "postgresql" if DATABASE_URL else "sqlite")
