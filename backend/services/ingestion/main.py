"""Ingestion service (workflow steps a, b): get market data in, checked and versioned.

Job payload: {project_id, source, tickers, start}
Steps: work out what is missing -> fetch -> keep the raw file -> check -> store ->
fingerprint a snapshot -> announce `data.ingested`.
"""

import hashlib
import time
from datetime import date, datetime, timedelta

import pandas as pd

from services.ingestion.sources import COLUMNS, SOURCES
from shared import broker, db, storage, worker

PRICE_FIELDS = ["open", "high", "low", "close", "adj_close", "volume"]


def _fetch_from(conn, source: str, tickers: list[str], start: date) -> date:
    """Incremental load: resume after the oldest 'last stored date' across the universe."""
    marks = ",".join("?" * len(tickers))
    rows = conn.execute(
        f"SELECT ticker, MAX(date) AS last FROM prices WHERE source = ? AND ticker IN ({marks})"
        " GROUP BY ticker", (source, *tickers)).fetchall()
    last = {r["ticker"]: r["last"] for r in rows}
    if len(last) < len(tickers):
        return start
    return date.fromisoformat(min(last.values())) + timedelta(days=1)


def handle(p: dict) -> dict:
    source, tickers = p["source"], sorted(p["tickers"])
    start, today = date.fromisoformat(p["start"]), date.today()
    with db.connect() as conn:
        fetch_from = _fetch_from(conn, source, tickers, start)

    raw = pd.DataFrame(columns=COLUMNS)
    if fetch_from <= today:
        raw = SOURCES[source](tickers, fetch_from, today)
        # Keep exactly what the vendor sent, for audit and replay.
        storage.put_text(f"raw/{source}/{today}/{p['project_id']}-{datetime.now():%H%M%S}.csv",
                         raw.to_csv(index=False))

    # Checks at the door: duplicates, future dates, impossible prices.
    duplicate_rows = int(raw.duplicated(["ticker", "date"]).sum())
    raw = raw.drop_duplicates(["ticker", "date"], keep="last")
    future_rows = int((pd.to_datetime(raw["date"]) > pd.Timestamp(today)).sum())
    bad = (raw[["open", "high", "low", "close", "adj_close"]] <= 0).any(axis=1)
    rejected_rows = int(bad.sum())
    raw = raw[~bad & (pd.to_datetime(raw["date"]) <= pd.Timestamp(today))]

    now = time.time()
    rows = [(r.ticker, pd.Timestamp(r.date).date().isoformat(), source,
             *[None if pd.isna(getattr(r, f)) else float(getattr(r, f)) for f in PRICE_FIELDS], now)
            for r in raw.itertuples(index=False)]
    with db.transaction() as conn:  # idempotent: re-running a pull changes nothing
        conn.executemany(
            "INSERT OR REPLACE INTO prices (ticker, date, source, open, high, low, close,"
            " adj_close, volume, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    marks = ",".join("?" * len(tickers))
    with db.connect() as conn:
        stored = pd.read_sql_query(
            f"SELECT ticker, date, {', '.join(PRICE_FIELDS)} FROM prices"
            f" WHERE source = ? AND ticker IN ({marks}) AND date >= ? ORDER BY ticker, date",
            conn, params=(source, *tickers, start.isoformat()))
    if stored.empty:
        raise RuntimeError(f"No data stored for {tickers} from {source}")

    # Snapshot ID = fingerprint of the contents: same data, same ID.
    snapshot_id = hashlib.sha256(stored.to_csv(index=False).encode()).hexdigest()[:12]
    key = f"snapshots/{source}/{snapshot_id}.parquet"
    if not storage.exists(key):
        storage.put_parquet(key, stored.assign(date=pd.to_datetime(stored["date"])))
    loaded = stored["ticker"].nunique()
    metrics = {"rows": len(stored), "new_rows": len(rows), "tickers_requested": len(tickers),
               "tickers_loaded": loaded, "coverage_ratio": loaded / len(tickers),
               "duplicate_rows": duplicate_rows, "future_rows": future_rows,
               "rejected_rows": rejected_rows}
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO snapshots (id, project_id, source, tickers, start_date, end_date, rows,"
            " key, metrics, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET metrics = excluded.metrics,"
            " created_at = excluded.created_at",
            (snapshot_id, p["project_id"], source, db.dumps(tickers), stored["date"].min(),
             stored["date"].max(), len(stored), key, db.dumps(metrics), now))
    broker.publish_event("data.ingested", {"project_id": p["project_id"], "snapshot_id": snapshot_id,
                                           "metrics": metrics})
    return {"snapshot_id": snapshot_id, "key": key, "metrics": metrics}


if __name__ == "__main__":
    worker.run("ingestion", "ingestion", handle)
