"""Ingestion service: fetch vendor data, check it, and append it to the HDB.

Queue: ingestion.jobs. Step `ingest`, payload {source, universe, tickers, start}.

Core pipeline, the same for every vendor (adapters.py hides the differences):
    1. fetch       new days only (plus a 7-day overlap to catch restatements); whole history
                   for tickers the HDB has not seen before. The raw response is kept in raw/.
    2. normalise   types, sorting, completed trading days only (never today's partial bar)
    3. check       reject impossible rows (non-positive prices, high below low, duplicates)
    4. map IDs     ticker -> permanent security_id (SEC000001 ...)
    5. known_at    new bars: trading date 21:00 UTC; restated bars: the time they arrived
    6. append      a new Parquet file under hdb/<source>/prices/; nothing is overwritten
    7. snapshot    a manifest listing every file and the known_at cutoff; runs pin its id
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from shared import hdb, storage, worker

from . import adapters

OVERLAP_DAYS = 7


def _today_new_york() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def normalise(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    for col in ("open", "high", "low", "close", "volume", "dividend"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["dividend"] = df["dividend"].fillna(0.0)
    df = df[df["date"] < pd.Timestamp(_today_new_york())]  # completed days only
    return df.dropna(subset=["close"]).sort_values(["ticker", "date"]).reset_index(drop=True)


def check(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    duplicated = df.duplicated(["ticker", "date"], keep="last")
    bad_price = (df["close"] <= 0) | (df["high"] < df["low"]) | (df["volume"] < 0)
    keep = ~duplicated & ~bad_price
    return df[keep].reset_index(drop=True), {"duplicate_rows": int(duplicated.sum()),
                                             "rejected_rows": int(bad_price.sum())}


def stamp_known_at(df: pd.DataFrame, existing: pd.DataFrame, received: pd.Timestamp) -> tuple[pd.DataFrame, int]:
    """New bars get their natural known_at; bars that differ from what the HDB already holds
    are restatements and get the time they arrived. Unchanged bars are dropped."""
    df = df.assign(known_at=df["date"] + pd.Timedelta(hours=21))
    if existing.empty:
        return df, 0
    old = existing.set_index(["security_id", "date"])[["close", "dividend"]]
    merged = df.join(old, on=["security_id", "date"], rsuffix="_old")
    seen = merged["close_old"].notna()
    changed = seen & (~np.isclose(merged["close"], merged["close_old"], rtol=1e-9, atol=0)
                      | ~np.isclose(merged["dividend"], merged["dividend_old"].fillna(0), atol=1e-12))
    merged.loc[changed, "known_at"] = received
    out = merged[~seen | changed].drop(columns=["close_old", "dividend_old"])
    return out, int(changed.sum())


def ingest(payload: dict) -> dict:
    source, universe = payload["source"], payload["universe"]
    tickers = sorted({t.upper().strip() for t in payload["tickers"]})
    start = date.fromisoformat(payload["start"])
    end = _today_new_york() - timedelta(days=1)
    received = pd.Timestamp.now("UTC").tz_localize(None)

    files = hdb.price_files(source)
    current = hdb.read_prices(files, tickers=tickers) if files else pd.DataFrame(columns=hdb.PRICE_COLUMNS)
    known = set(current["ticker"]) if len(current) else set()
    last = current["date"].max().date() if len(current) else None

    batches = []
    new_tickers = [t for t in tickers if t not in known]
    if new_tickers:
        batches.append(adapters.fetch(source, new_tickers, start, end))
    old_tickers = [t for t in tickers if t in known]
    if old_tickers and last:
        batches.append(adapters.fetch(source, old_tickers, last - timedelta(days=OVERLAP_DAYS), end))
    raw = pd.concat(batches, ignore_index=True) if batches else pd.DataFrame(columns=adapters.COLUMNS)
    if len(raw):
        storage.put_parquet(f"raw/{source}/{received:%Y-%m-%d}/{received:%H%M%S}.parquet", raw)

    clean, quality = check(normalise(raw))
    clean = hdb.map_ids(source, clean) if len(clean) else clean.assign(security_id=pd.Series(dtype=str))
    rows, restated = stamp_known_at(clean, current, received) if len(clean) else (clean, 0)
    key = hdb.append_prices(source, rows, received)
    if len(clean):
        hdb.update_universe(source, universe, clean)

    latest = hdb.latest_snapshot(source)
    if key is None and latest and set(tickers) <= set(latest.get("tickers", [])):
        return {"snapshot_id": latest["id"], "reused": True, **{k: latest.get(k) for k in
                ("rows", "start_date", "end_date")}, "new_rows": 0, "restated_rows": 0, **quality}

    all_files = hdb.price_files(source)
    prices = hdb.read_prices(all_files)
    stats = {"rows": int(len(prices)), "securities": int(prices["security_id"].nunique()),
             "tickers": sorted(prices["ticker"].unique()),
             "start_date": str(prices["date"].min().date()), "end_date": str(prices["date"].max().date()),
             "new_rows": int(len(rows)) - restated, "restated_rows": restated, **quality}
    manifest = hdb.write_snapshot(source, universe, all_files, stats)
    return {"snapshot_id": manifest["id"], "reused": False,
            **{k: v for k, v in stats.items() if k != "tickers"}}


if __name__ == "__main__":
    worker.run("ingestion", "ingestion.jobs", {"ingest": ingest})
