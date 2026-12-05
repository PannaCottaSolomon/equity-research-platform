"""EDA and Feature service: profile, cleanse and compute catalogue features for a snapshot.

Queue: features.jobs.
    build    payload {snapshot_id, tickers, cleansing}: writes the feature set used by models
             features/<snapshot>-<cleansing hash>/<feature>@v1/part-0.parquet  (long: date,
             security_id, ticker, value, known_at) and _profile.json (before/after statistics,
             cleansing report, data-quality metrics). Reused if it already exists.
    preview  payload {preview_id, snapshot_id, tickers, cleansing}: the same profile for
             settings someone is trying out, without writing features
             (features/_previews/<preview id>.json)
"""

import pandas as pd

from shared import catalogue, hdb, storage, worker


def _inputs(payload: dict) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    manifest = hdb.snapshot(payload["snapshot_id"])
    prices = hdb.snapshot_prices(manifest, payload.get("tickers"))
    if prices.empty:
        raise ValueError(f"Snapshot {manifest['id']} has no rows for these tickers")
    members = hdb.membership(manifest["source"], manifest["universe"])
    members = members[members["security_id"].isin(prices["security_id"].unique())]
    return manifest, prices, members


def quality(manifest: dict, prices: pd.DataFrame, members: pd.DataFrame, tickers: list[str], report: dict) -> dict:
    """The numbers the data gates judge."""
    cutoff = pd.Timestamp(manifest["known_at_cutoff"])
    return {
        **report["metrics"],
        "coverage": len(set(prices["ticker"]) & set(tickers)) / max(len(tickers), 1),
        "future_rows": int(((prices["date"] > cutoff) | (pd.to_datetime(prices["known_at"]) > cutoff)).sum()),
        "duplicate_rows": int(prices.duplicated(["security_id", "date"]).sum()),
        "leavers_recorded": int(members["valid_to"].notna().sum()) if len(members) else 0,
    }


def build(payload: dict) -> dict:
    cleansing = {**catalogue.DEFAULT_CLEANSING, **(payload.get("cleansing") or {})}
    feature_set = f"features/{payload['snapshot_id']}-{catalogue.cleansing_hash(cleansing)}"
    if storage.exists(f"{feature_set}/_profile.json"):
        profile = storage.get_json(f"{feature_set}/_profile.json")
        return {"feature_set": feature_set, "reused": True, "metrics": profile["metrics"]}

    manifest, prices, members = _inputs(payload)
    features, report = catalogue.build(prices, members, cleansing)
    names = dict(zip(prices["security_id"], prices["ticker"]))
    known = catalogue.wide(prices, "known_at")
    for name, frame in features.items():
        long = frame.stack(future_stack=True).rename("value").reset_index()
        long.columns = ["date", "security_id", "value"]
        long = long.dropna(subset=["value"])
        long["ticker"] = long["security_id"].map(names)
        stamp = known.stack(future_stack=True).rename("known_at").reset_index()
        stamp.columns = ["date", "security_id", "known_at"]
        long = long.merge(stamp, on=["date", "security_id"], how="left")
        storage.put_parquet(f"{feature_set}/{name}/part-0.parquet",
                            long[["date", "security_id", "ticker", "value", "known_at"]])
    report["metrics"] = quality(manifest, prices, members, payload.get("tickers") or [], report)
    report.update(snapshot_id=manifest["id"], cleansing=cleansing, features=list(features))
    storage.put_json(f"{feature_set}/_profile.json", report)
    return {"feature_set": feature_set, "reused": False, "metrics": report["metrics"]}


def preview(payload: dict) -> dict:
    cleansing = {**catalogue.DEFAULT_CLEANSING, **(payload.get("cleansing") or {})}
    manifest, prices, members = _inputs(payload)
    _, report = catalogue.build(prices, members, cleansing)
    report["metrics"] = quality(manifest, prices, members, payload.get("tickers") or [], report)
    report.update(snapshot_id=manifest["id"], cleansing=cleansing)
    key = f"features/_previews/{payload['preview_id']}.json"
    storage.put_json(key, report)
    return {"preview_key": key, "metrics": report["metrics"]}


if __name__ == "__main__":
    worker.run("features", "features.jobs", {"build": build, "preview": preview})
