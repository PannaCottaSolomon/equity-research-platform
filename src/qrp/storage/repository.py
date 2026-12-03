"""Data access: idempotent upserts, point-in-time reads and the run queue."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from sqlalchemy import Connection, Engine, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from qrp.storage.db import (
    artefacts,
    data_snapshots,
    gate_results,
    prices_daily,
    runs,
    securities,
    stage_runs,
    utcnow,
)


def _upsert(conn: Connection, table, rows: list[dict], keys: list[str], update_cols: list[str]):
    """INSERT ... ON CONFLICT DO UPDATE on PostgreSQL and SQLite: safe to re-run.

    Executed as executemany; SQLAlchemy batches the rows ("insertmanyvalues") within
    each database's bind-parameter limit.
    """
    if not rows:
        return
    dialect_insert = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert
    stmt = dialect_insert(table)
    if update_cols:
        stmt = stmt.on_conflict_do_update(
            index_elements=keys, set_={c: stmt.excluded[c] for c in update_cols}
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=keys)
    conn.execute(stmt, rows)


# --- market data ----------------------------------------------------------------
def ensure_securities(conn: Connection, tickers: list[str], source: str) -> dict[str, int]:
    rows = [{"ticker": t, "first_source": source, "created_at": utcnow()} for t in tickers]
    _upsert(conn, securities, rows, ["ticker"], [])
    res = conn.execute(select(securities.c.ticker, securities.c.security_id))
    return {t: i for t, i in res if t in set(tickers)}


def upsert_prices(conn: Connection, df: pd.DataFrame, source: str, snapshot_id: str) -> int:
    ids = ensure_securities(conn, sorted(df["ticker"].unique()), source)
    now = utcnow()
    frame = df.assign(
        security_id=df["ticker"].map(ids),
        trade_date=df["date"].dt.date,
        source=source,
        snapshot_id=snapshot_id,
        ingested_at=now,
    ).drop(columns=["ticker", "date"])
    frame = frame.astype(object).where(frame.notna(), None)
    value_cols = ["open", "high", "low", "close", "adj_close", "volume"]
    _upsert(
        conn,
        prices_daily,
        frame.to_dict("records"),
        ["security_id", "trade_date", "source"],
        [*value_cols, "snapshot_id", "ingested_at"],
    )
    return len(frame)


def load_prices(
    conn: Connection, tickers: list[str], start: date, end: date, source: str
) -> pd.DataFrame:
    stmt = (
        select(
            securities.c.ticker,
            prices_daily.c.trade_date.label("date"),
            prices_daily.c.open,
            prices_daily.c.high,
            prices_daily.c.low,
            prices_daily.c.close,
            prices_daily.c.adj_close,
            prices_daily.c.volume,
        )
        .join(securities, securities.c.security_id == prices_daily.c.security_id)
        .where(
            securities.c.ticker.in_(tickers),
            prices_daily.c.source == source,
            prices_daily.c.trade_date.between(start, end),
        )
        .order_by(securities.c.ticker, prices_daily.c.trade_date)
    )
    df = pd.DataFrame(conn.execute(stmt).mappings().all())
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"]).astype("datetime64[ns]")  # canonical resolution
    num = ["open", "high", "low", "close", "adj_close", "volume"]
    df[num] = df[num].astype("float64")
    return df


def record_snapshot(conn: Connection, **values: Any) -> None:
    _upsert(conn, data_snapshots, [values], ["snapshot_id"], [])


# --- runs: queue + audit ------------------------------------------------------------
def create_run(
    engine: Engine, run_id: str, project: str, config: dict, config_hash: str, status: str
) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(runs).values(
                run_id=run_id,
                project=project,
                status=status,
                config=config,
                config_hash=config_hash,
                created_at=utcnow(),
                started_at=utcnow() if status == "running" else None,
            )
        )


def claim_next_run(engine: Engine, worker_id: str) -> str | None:
    """Hand the oldest queued run to exactly one worker.

    On PostgreSQL, FOR UPDATE SKIP LOCKED lets any number of workers poll the same
    table without double-processing; SQLite (single local worker) ignores the clause.
    """
    with engine.begin() as conn:
        stmt = (
            select(runs.c.run_id)
            .where(runs.c.status == "queued")
            .order_by(runs.c.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        run_id = conn.execute(stmt).scalar_one_or_none()
        if run_id is None:
            return None
        conn.execute(
            update(runs)
            .where(runs.c.run_id == run_id, runs.c.status == "queued")
            .values(status="running", started_at=utcnow(), worker=worker_id)
        )
        return run_id


def update_run(engine: Engine, run_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(runs).where(runs.c.run_id == run_id).values(**values))


def record_stage(engine: Engine, run_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        _upsert(
            conn,
            stage_runs,
            [{"run_id": run_id, **values}],
            ["run_id", "stage"],
            ["seq", "status", "seconds", "metrics"],
        )


def record_gates(engine: Engine, run_id: str, results: list[dict]) -> None:
    with engine.begin() as conn:
        _upsert(
            conn,
            gate_results,
            [{"run_id": run_id, **r} for r in results],
            ["run_id", "gate_id"],
            ["metric", "value", "op", "threshold", "severity", "outcome", "description"],
        )


def record_artefact(engine: Engine, run_id: str, name: str, uri: str, kind: str) -> None:
    with engine.begin() as conn:
        _upsert(
            conn,
            artefacts,
            [{"run_id": run_id, "name": name, "uri": uri, "kind": kind, "created_at": utcnow()}],
            ["run_id", "name"],
            ["uri", "kind"],
        )


def get_run(engine: Engine, run_id: str) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(select(runs).where(runs.c.run_id == run_id)).mappings().first()
        if row is None:
            return None
        out = dict(row)
        out["stages"] = [
            dict(r)
            for r in conn.execute(
                select(stage_runs).where(stage_runs.c.run_id == run_id).order_by(stage_runs.c.seq)
            ).mappings()
        ]
        out["gates"] = [
            dict(r)
            for r in conn.execute(
                select(gate_results).where(gate_results.c.run_id == run_id)
            ).mappings()
        ]
        out["artefacts"] = [
            dict(r)
            for r in conn.execute(select(artefacts).where(artefacts.c.run_id == run_id)).mappings()
        ]
        return out


def list_runs(engine: Engine, limit: int = 50) -> list[dict]:
    cols = [
        runs.c.run_id,
        runs.c.project,
        runs.c.status,
        runs.c.snapshot_id,
        runs.c.worker,
        runs.c.created_at,
        runs.c.started_at,
        runs.c.finished_at,
    ]
    with engine.connect() as conn:
        stmt = select(*cols).order_by(runs.c.created_at.desc()).limit(limit)
        return [dict(r) for r in conn.execute(stmt).mappings()]


def get_artefact_uri(engine: Engine, run_id: str, name: str) -> str | None:
    with engine.connect() as conn:
        return conn.execute(
            select(artefacts.c.uri).where(artefacts.c.run_id == run_id, artefacts.c.name == name)
        ).scalar_one_or_none()
