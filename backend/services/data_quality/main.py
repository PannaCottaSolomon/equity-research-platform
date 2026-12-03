"""Data Quality service (workflow steps c, d, e).

Job types:
  profile  {snapshot_id}                       statistics of a snapshot, stored for the UI
  cleanse  {run_id, snapshot_id, settings}     clean data for a run, saved as a new dataset
  preview  {snapshot_id, settings}             dry run for the UI's Preview button; saves nothing
"""

from services.data_quality import logic
from shared import broker, db, storage, worker


def _load(snapshot_id: str):
    with db.connect() as conn:
        snap = conn.execute("SELECT key FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
    if snap is None:
        raise ValueError(f"Unknown snapshot {snapshot_id}")
    return storage.get_parquet(snap["key"])


def handle(p: dict) -> dict:
    prices = _load(p["snapshot_id"])
    _, raw = logic.wide_returns(prices)

    if p["type"] == "profile":
        prof = logic.profile(raw)
        with db.connect() as conn:
            conn.execute("UPDATE snapshots SET profile = ? WHERE id = ?",
                         (db.dumps(prof), p["snapshot_id"]))
        broker.publish_event("data.profiled", {"snapshot_id": p["snapshot_id"]})
        return {"snapshot_id": p["snapshot_id"]}

    clean, report = logic.cleanse(prices, p["settings"])
    result = {"before": logic.profile(raw)["summary"], "after": logic.profile(clean)["summary"],
              "report": report, "metrics": logic.metrics(clean, report)}
    if p["type"] == "cleanse":
        result["clean_key"] = storage.put_parquet(f"runs/{p['run_id']}/returns_clean.parquet", clean)
    return result


if __name__ == "__main__":
    worker.run("data_quality", "data_quality", handle)
