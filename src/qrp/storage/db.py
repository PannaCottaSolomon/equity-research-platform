"""Database schema (SQLAlchemy Core). PostgreSQL in production, SQLite for local runs/tests.

Production adds Alembic migrations, yearly partitions on prices_daily and a
point-in-time fundamentals table (fundamentals_pit, keyed by available_at).
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import cache

from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    Double,
    Engine,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
)
from sqlalchemy.dialects.postgresql import JSONB

from qrp.settings import get_settings

metadata = MetaData()
JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


# --- reference and market data ----------------------------------------------
securities = Table(
    "securities",
    metadata,
    Column("security_id", Integer, primary_key=True, autoincrement=True),
    Column("ticker", String(32), nullable=False, unique=True),
    Column("first_source", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, default=utcnow),
)

prices_daily = Table(
    "prices_daily",
    metadata,
    Column("security_id", Integer, ForeignKey("securities.security_id"), primary_key=True),
    Column("trade_date", Date, primary_key=True),
    Column("source", String(32), primary_key=True),
    Column("open", Double),
    Column("high", Double),
    Column("low", Double),
    Column("close", Double),
    Column("adj_close", Double),
    Column("volume", Double),
    Column("snapshot_id", String(16), nullable=False),
    Column("ingested_at", DateTime(timezone=True), nullable=False),
    Index("ix_prices_daily_trade_date", "trade_date"),
)

data_snapshots = Table(
    "data_snapshots",
    metadata,
    Column("snapshot_id", String(16), primary_key=True),
    Column("source", String(32), nullable=False),
    Column("universe", JsonType, nullable=False),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("row_count", Integer, nullable=False),
    Column("uri", String(512), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, default=utcnow),
)

# --- runs: job queue + audit trail ---------------------------------------------
runs = Table(
    "runs",
    metadata,
    Column("run_id", String(40), primary_key=True),
    Column("project", String(64), nullable=False),
    Column("status", String(16), nullable=False),  # queued|running|succeeded|blocked|failed
    Column("config", JsonType, nullable=False),
    Column("config_hash", String(80), nullable=False),
    Column("snapshot_id", String(16)),
    Column("code", JsonType),
    Column("manifest", JsonType),
    Column("worker", String(64)),
    Column("error", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, default=utcnow),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Index("ix_runs_status_created", "status", "created_at"),
)

stage_runs = Table(
    "stage_runs",
    metadata,
    Column("run_id", String(40), ForeignKey("runs.run_id"), primary_key=True),
    Column("stage", String(32), primary_key=True),
    Column("seq", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("seconds", Double),
    Column("metrics", JsonType),
)

gate_results = Table(
    "gate_results",
    metadata,
    Column("run_id", String(40), ForeignKey("runs.run_id"), primary_key=True),
    Column("gate_id", String(64), primary_key=True),
    Column("metric", String(96), nullable=False),
    Column("value", Double),
    Column("op", String(4), nullable=False),
    Column("threshold", Double, nullable=False),
    Column("severity", String(8), nullable=False),
    Column("outcome", String(16), nullable=False),  # pass|warn|fail|not_evaluated
    Column("description", Text),
)

artefacts = Table(
    "artefacts",
    metadata,
    Column("run_id", String(40), ForeignKey("runs.run_id"), primary_key=True),
    Column("name", String(128), primary_key=True),
    Column("uri", String(512), nullable=False),
    Column("kind", String(16), nullable=False),  # report|dataset|manifest
    Column("created_at", DateTime(timezone=True), nullable=False, default=utcnow),
)


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
    return create_engine(url, pool_pre_ping=True)


@cache
def get_engine() -> Engine:
    settings = get_settings()
    if settings.database_url.startswith("sqlite"):
        settings.home.mkdir(parents=True, exist_ok=True)
    return make_engine(settings.database_url)


def init_db(engine: Engine) -> None:
    """Create tables if missing. Production uses Alembic migrations instead."""
    metadata.create_all(engine)
