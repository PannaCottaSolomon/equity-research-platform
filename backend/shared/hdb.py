"""The historical database (HDB): append-only Parquet in object storage, read point-in-time.

Layout under hdb/<source>/:
    prices/load_date=YYYY-MM-DD/part-HHMMSS.parquet   rows are only ever added, never edited
    securities.parquet                                  security master: ticker -> SEC000001
    universe.parquet                                    membership with valid_from / valid_to
    _snapshots/<snapshot id>.json                       manifest: files, known_at cutoff, fingerprint

Every price row carries `known_at`, the moment the platform could first have known it. For a
normal daily bar that is the trading date at 21:00 UTC (after the US close). If a vendor later
restates a price, the new row is appended with known_at = the time it was received; the old
row stays. Reading "as of" a time keeps, per security and date, the latest row known by then,
so a backtest only ever sees what was knowable on each day.

A snapshot pins the exact files and cutoff a run used, so the run can be repeated byte for byte.
"""

import hashlib
from datetime import datetime, timezone

import pandas as pd

from . import storage

PRICE_COLUMNS = ["security_id", "ticker", "date", "open", "high", "low", "close", "volume",
                 "dividend", "known_at"]


def _now() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)


# --- security master and universe --------------------------------------------------------
def securities(source: str) -> pd.DataFrame:
    key = f"hdb/{source}/securities.parquet"
    if storage.exists(key):
        return storage.get_parquet(key)
    return pd.DataFrame({"security_id": pd.Series(dtype=str), "ticker": pd.Series(dtype=str),
                         "first_seen": pd.Series(dtype="datetime64[ns]")})


def map_ids(source: str, frame: pd.DataFrame) -> pd.DataFrame:
    """Give every ticker a permanent internal id; new tickers get the next free one."""
    master = securities(source)
    known = dict(zip(master["ticker"], master["security_id"]))
    new = sorted(set(frame["ticker"]) - set(known))
    if new:
        start = len(master) + 1
        first = frame.groupby("ticker")["date"].min()
        added = pd.DataFrame({"security_id": [f"SEC{start + i:06d}" for i in range(len(new))],
                              "ticker": new, "first_seen": [first[t] for t in new]})
        master = pd.concat([master, added], ignore_index=True)
        storage.put_parquet(f"hdb/{source}/securities.parquet", master)
        known.update(zip(added["ticker"], added["security_id"]))
    return frame.assign(security_id=frame["ticker"].map(known))


def update_universe(source: str, universe: str, frame: pd.DataFrame) -> None:
    """Membership: a security joins a universe on the first date it has data (valid_from).
    Leavers keep their history (valid_to is set), so backtests are free of survivorship bias."""
    key = f"hdb/{source}/universe.parquet"
    current = storage.get_parquet(key) if storage.exists(key) else pd.DataFrame(
        columns=["universe", "security_id", "valid_from", "valid_to"])
    first = frame.groupby("security_id")["date"].min()
    members = set(current.loc[current["universe"] == universe, "security_id"])
    rows = [{"universe": universe, "security_id": s, "valid_from": d, "valid_to": pd.NaT}
            for s, d in first.items() if s not in members]
    if rows:
        current = pd.concat([current, pd.DataFrame(rows)], ignore_index=True)
        storage.put_parquet(key, current)


def membership(source: str, universe: str) -> pd.DataFrame:
    key = f"hdb/{source}/universe.parquet"
    if not storage.exists(key):
        return pd.DataFrame(columns=["universe", "security_id", "valid_from", "valid_to"])
    table = storage.get_parquet(key)
    return table[table["universe"] == universe]


# --- prices ------------------------------------------------------------------------------------
def append_prices(source: str, rows: pd.DataFrame, received: pd.Timestamp | None = None) -> str | None:
    """Append rows (never overwrite). Returns the new file's key, or None if nothing to add."""
    if rows.empty:
        return None
    received = received or _now()
    key = (f"hdb/{source}/prices/load_date={received:%Y-%m-%d}/"
           f"part-{received:%H%M%S}-{hashlib.sha1(str(received.value).encode()).hexdigest()[:6]}.parquet")
    storage.put_parquet(key, rows[PRICE_COLUMNS].reset_index(drop=True))
    return key


def price_files(source: str) -> list[str]:
    return [k for k in storage.list_keys(f"hdb/{source}/prices/") if k.endswith(".parquet")]


def read_prices(files: list[str], as_of: pd.Timestamp | None = None,
                tickers: list[str] | None = None) -> pd.DataFrame:
    """Point-in-time read: per (security, date) the latest row with known_at <= as_of."""
    if not files:
        return pd.DataFrame(columns=PRICE_COLUMNS)
    table = storage.read_table(files)
    where = []
    if as_of is not None:
        where.append(f"known_at <= TIMESTAMP '{pd.Timestamp(as_of):%Y-%m-%d %H:%M:%S}'")
    if tickers:
        where.append("ticker IN (" + ",".join(f"'{t.replace(chr(39), '')}'" for t in tickers) + ")")
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    out = storage.sql(f"""
        SELECT * FROM prices {clause}
        QUALIFY row_number() OVER (PARTITION BY security_id, date ORDER BY known_at DESC) = 1
        ORDER BY date, security_id""", prices=table)
    out["date"] = pd.to_datetime(out["date"])
    return out


# --- snapshots ---------------------------------------------------------------------------------
def write_snapshot(source: str, universe: str, files: list[str], stats: dict) -> dict:
    created = _now()
    infos = [(k, len(storage.get_bytes(k))) for k in files]
    fingerprint = hashlib.sha256("|".join(f"{k}:{n}" for k, n in infos).encode()).hexdigest()[:16]
    manifest = {"id": f"{source}-{created:%Y%m%d-%H%M%S}", "source": source, "universe": universe,
                "files": files, "known_at_cutoff": created.isoformat(), "fingerprint": fingerprint,
                "created_at": created.isoformat(), **stats}
    storage.put_json(f"hdb/{source}/_snapshots/{manifest['id']}.json", manifest)
    return manifest


def snapshot(snapshot_id: str) -> dict:
    source = snapshot_id.rsplit("-", 2)[0]
    return storage.get_json(f"hdb/{source}/_snapshots/{snapshot_id}.json")


def snapshots(source: str) -> list[dict]:
    keys = storage.list_keys(f"hdb/{source}/_snapshots/")
    return sorted((storage.get_json(k) for k in keys), key=lambda m: m["created_at"], reverse=True)


def latest_snapshot(source: str) -> dict | None:
    found = snapshots(source)
    return found[0] if found else None


def snapshot_prices(manifest: dict, tickers: list[str] | None = None) -> pd.DataFrame:
    return read_prices(manifest["files"], pd.Timestamp(manifest["known_at_cutoff"]), tickers)
