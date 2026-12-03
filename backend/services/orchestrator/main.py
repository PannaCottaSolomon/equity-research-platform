"""Orchestrator: drives every research run step by step, and schedules data refreshes.

It owns the run's state machine and nothing else. It never touches market data: it posts
a job to the right service's queue, waits for the service's reply on its own queue
("orchestrator"), records the result and posts the next job. (Production uses Prefect for
this role; the flows below map one-to-one onto Prefect flows.)

Messages it handles:
  start_run     {run_id}             from the API
  start_refresh {project_id}         from the API or the daily schedule
  step_done     {context, result}    from any service
  step_failed   {context, error}     from any service, after its retries ran out
"""

import hashlib
import json
import os
import subprocess
import time
from datetime import datetime

from shared import broker, db
from shared.settings import POLL_SECONDS, REFRESH_AT
from shared.worker import setup_logging

log = setup_logging("orchestrator")

# Research run flow. Validation runs after the data stages and again after the model.
RUN_STEPS = ["ingest", "cleanse", "validate_data", "model", "validate_model", "report"]
QUEUES = {"ingest": "ingestion", "cleanse": "data_quality", "validate_data": "validation",
          "model": "model_runner", "validate_model": "validation", "report": "reporting",
          "profile": "data_quality"}


# --- helpers -----------------------------------------------------------------------------
def _project(project_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT settings FROM projects WHERE id = ?", (project_id,)).fetchone()
    return json.loads(row["settings"])


def _run(run_id: str) -> dict:
    with db.connect() as conn:
        row = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
    for key in ("settings", "metrics", "results"):
        row[key] = json.loads(row[key])
    return row


def _save(run: dict, **changes) -> None:
    run.update(changes)
    with db.connect() as conn:
        conn.execute(
            "UPDATE runs SET status = ?, step = ?, snapshot_id = ?, metrics = ?, results = ?,"
            " manifest = ?, error = ?, finished_at = ? WHERE id = ?",
            (run["status"], run["step"], run["snapshot_id"], db.dumps(run["metrics"]),
             db.dumps(run["results"]), run.get("manifest"), run.get("error"),
             run.get("finished_at"), run["id"]))


def _latest_snapshot(project_id: str, settings: dict) -> dict | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM snapshots WHERE project_id = ? AND source = ? AND tickers = ?"
            " ORDER BY created_at DESC LIMIT 1",
            (project_id, settings["source"], db.dumps(sorted(settings["tickers"])))).fetchone()
    return dict(row) if row else None


def _ingest_payload(project_id: str, settings: dict) -> dict:
    return {"project_id": project_id, "source": settings["source"],
            "tickers": settings["tickers"], "start": settings["start"]}


def _git_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=3)
        return out.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


# --- research run flow -------------------------------------------------------------------
def _dispatch(run: dict, step: str) -> None:
    s, results = run["settings"], run["results"]
    payload = {
        "ingest": lambda: _ingest_payload(run["project_id"], s),
        "cleanse": lambda: {"type": "cleanse", "run_id": run["id"],
                            "snapshot_id": run["snapshot_id"], "settings": s["cleansing"]},
        "validate_data": lambda: {"run_id": run["id"], "metrics": run["metrics"], "gates": s["gates"]},
        "model": lambda: {"run_id": run["id"], "clean_key": results["cleanse"]["clean_key"],
                          "model": s["model"]["name"], "params": s["model"]["params"],
                          "quantiles": s["quantiles"]},
        "validate_model": lambda: {"run_id": run["id"], "metrics": run["metrics"], "gates": s["gates"]},
        "report": lambda: {"run_id": run["id"],
                           "status": "blocked" if results.get("blocked") else "succeeded"},
    }[step]()
    payload.update(reply_to="orchestrator", context={"flow": "run", "run_id": run["id"], "step": step})
    _save(run, step=step)
    broker.publish_job(QUEUES[step], payload)
    broker.publish_event("run.step_started", {"step": step}, run["id"])
    log.info("run %s -> %s", run["id"], step)


def start_run(run_id: str) -> None:
    run = _run(run_id)
    _save(run, status="running")
    broker.publish_event("run.started", {"project_id": run["project_id"]}, run_id)
    snapshot = _latest_snapshot(run["project_id"], run["settings"])
    if snapshot is None:  # no data yet for this universe: ingest first
        _dispatch(run, "ingest")
        return
    metrics = json.loads(snapshot["metrics"])
    run["results"]["ingest"] = {"snapshot_id": snapshot["id"], "metrics": metrics, "reused": True}
    run["metrics"].update({f"ingest.{k}": v for k, v in metrics.items()})
    _save(run, snapshot_id=snapshot["id"])
    _dispatch(run, "cleanse")


def _finish(run: dict) -> None:
    status = "blocked" if run["results"].get("blocked") else "succeeded"
    with db.connect() as conn:
        outcomes = [r["outcome"] for r in conn.execute(
            "SELECT outcome FROM gate_results WHERE run_id = ?", (run["id"],))]
    settings_json = json.dumps(run["settings"], sort_keys=True)
    manifest = {
        "run_id": run["id"], "project": run["project_id"], "status": status,
        "data_snapshot": run["snapshot_id"], "source": run["settings"]["source"],
        "model": run["results"].get("model", {}).get("model"),
        "settings_hash": "sha256:" + hashlib.sha256(settings_json.encode()).hexdigest()[:16],
        "code_version": _git_sha(),
        "gates": {k: outcomes.count(k) for k in ("pass", "warn", "fail")},
        "report": run["results"]["report"]["report_key"],
        "started_at": datetime.fromtimestamp(run["created_at"]).isoformat(timespec="seconds"),
        "finished_at": datetime.now().isoformat(timespec="seconds"),
    }
    _save(run, status=status, step=None, manifest=db.dumps(manifest), finished_at=time.time())
    broker.publish_event(f"run.{status}", {"manifest": manifest}, run["id"])
    log.info("run %s %s", run["id"], status)


def on_run_step_done(run_id: str, step: str, result: dict) -> None:
    run = _run(run_id)
    run["results"][step] = result
    if step in ("ingest", "cleanse", "model"):  # metrics the gates can check, e.g. model.ic_tstat
        run["metrics"].update({f"{step}.{k}": v for k, v in result.get("metrics", {}).items()})
    if step == "ingest":
        run["snapshot_id"] = result["snapshot_id"]
        broker.publish_job("data_quality", {"type": "profile", "snapshot_id": result["snapshot_id"]})
    if step.startswith("validate") and result["blocked"]:
        run["results"]["blocked"] = True
    broker.publish_event("run.step_done", {"step": step}, run_id)

    if step == "report":
        _save(run)
        _finish(run)
        return
    if run["results"].get("blocked"):  # a blocking gate failed: skip to the report
        _save(run)
        _dispatch(run, "report")
        return
    _save(run)
    _dispatch(run, RUN_STEPS[RUN_STEPS.index(step) + 1])


def on_run_step_failed(run_id: str, step: str, error: str) -> None:
    run = _run(run_id)
    _save(run, status="failed", error=f"{step}: {error}", finished_at=time.time())
    broker.publish_event("run.failed", {"step": step, "error": error}, run_id)
    log.error("run %s failed at %s: %s", run_id, step, error)


# --- data refresh flow: ingest -> profile -----------------------------------------------
def start_refresh(project_id: str) -> None:
    payload = _ingest_payload(project_id, _project(project_id))
    payload.update(reply_to="orchestrator",
                   context={"flow": "refresh", "project_id": project_id, "step": "ingest"})
    broker.publish_job("ingestion", payload)
    broker.publish_event("refresh.started", {"project_id": project_id})
    log.info("refresh started for %s", project_id)


def on_refresh_step(ctx: dict, result: dict | None, error: str | None) -> None:
    if error:
        broker.publish_event("refresh.failed", {"project_id": ctx["project_id"], "error": error})
        return
    if ctx["step"] == "ingest":
        broker.publish_job("data_quality", {
            "type": "profile", "snapshot_id": result["snapshot_id"], "reply_to": "orchestrator",
            "context": {"flow": "refresh", "project_id": ctx["project_id"], "step": "profile"}})
    else:
        broker.publish_event("refresh.completed", {"project_id": ctx["project_id"]})


# --- schedule ----------------------------------------------------------------------------
def schedule_tick() -> None:
    """A new project gets its first refresh at once; then every project is refreshed on
    weekdays at REFRESH_AT (local time)."""
    with db.connect() as conn:
        new = [r["id"] for r in conn.execute(
            "SELECT id FROM projects WHERE id NOT IN (SELECT project_id FROM snapshots)")]
    for project_id in new:
        if db.kv_get(f"first_refresh:{project_id}") is None:
            db.kv_set(f"first_refresh:{project_id}", "requested")
            start_refresh(project_id)

    now = datetime.now()
    hour, minute = (int(x) for x in REFRESH_AT.split(":"))
    today = now.date().isoformat()
    if now.weekday() < 5 and (now.hour, now.minute) >= (hour, minute) \
            and db.kv_get("last_scheduled_refresh") != today:
        db.kv_set("last_scheduled_refresh", today)
        with db.connect() as conn:
            for row in conn.execute("SELECT id FROM projects"):
                start_refresh(row["id"])


def handle(msg: dict) -> None:
    kind, ctx = msg["type"], msg.get("context", {})
    if kind == "start_run":
        start_run(msg["run_id"])
    elif kind == "start_refresh":
        start_refresh(msg["project_id"])
    elif ctx.get("flow") == "refresh":
        on_refresh_step(ctx, msg.get("result"), msg.get("error"))
    elif kind == "step_done":
        on_run_step_done(ctx["run_id"], ctx["step"], msg["result"])
    elif kind == "step_failed":
        on_run_step_failed(ctx["run_id"], ctx["step"], msg["error"])


def main() -> None:
    db.init()
    worker_id = f"orchestrator:{os.getpid()}"
    log.info("orchestrator started; daily refresh at %s on weekdays", REFRESH_AT)
    while True:
        schedule_tick()
        job = broker.claim_job("orchestrator", worker_id)
        if job is None:
            time.sleep(POLL_SECONDS)
            continue
        try:
            handle(job["payload"])
            broker.complete_job(job["id"], {})
        except Exception as exc:
            log.exception("could not handle message %s", job["id"])
            broker.fail_job(job["id"], f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
