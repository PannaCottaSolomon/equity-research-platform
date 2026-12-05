"""Orchestrator: the run state machine, the daily schedule, and the only writer of the registry.

It consumes two queues:
    orchestrator.commands   requests from the Research API (and the scheduler):
                            run.requested, refresh.requested, preview.requested,
                            model.submitted, model.approved, model.retired, models.sync
    orchestrator.replies    {status: done | failed} from the services it sent jobs to

A research run moves through these states; each one sends jobs and waits for their replies:

    ingest (only if no snapshot covers the project) -> features -> data_gates
      -> models (one job per model, fanned out; joined when every reply is in) -> model_gates
      -> portfolio -> portfolio_gates -> report -> completed | blocked | failed

When the run starts it pins the snapshot, each model's approved version and digest, the
gate-settings version and a hash of the settings, so it can be repeated exactly.
A failed blocking gate, or a step that failed three times, sends the run straight to the
report, which explains what stopped it. A daily refresh (ingest -> features -> data_gates)
runs on weekdays at REFRESH_AT in REFRESH_TZ.

One process handles one message at a time. With several replicas, each would lock the run
row (SELECT ... FOR UPDATE) while advancing it.
"""

import hashlib
import json
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from runner.contract import Contract, digest
from shared import broker, db, hdb, storage, worker
from shared.settings import MODELS_DIR, REFRESH_AT, REFRESH_TZ

log = worker.setup_logging("orchestrator")
RESEARCH = ["ingest", "features", "data_gates", "models", "model_gates", "portfolio", "portfolio_gates", "report"]
REFRESH = ["ingest", "features", "data_gates"]
FINAL = ("completed", "blocked", "failed")


# --- registry helpers --------------------------------------------------------------------------
def load_run(run_id: str) -> dict | None:
    with db.connect() as conn:
        row = conn.one("SELECT * FROM registry.runs WHERE id = ?", (run_id,))
    if row:
        for k in ("pinned", "waiting", "results", "metrics"):
            row[k] = db.loads(row[k], {} if k != "waiting" else [])
    return row


def save_run(run: dict, **changes) -> dict:
    run.update(changes)
    with db.connect() as conn:
        conn.execute("UPDATE registry.runs SET status = ?, state = ?, pinned = ?, waiting = ?, results = ?,"
                     " metrics = ?, manifest = ?, error = ?, finished_at = ? WHERE id = ?",
                     (run["status"], run["state"], db.dumps(run["pinned"]), db.dumps(run["waiting"]),
                      db.dumps(run["results"]), db.dumps(run["metrics"]), run.get("manifest"),
                      run.get("error"), run.get("finished_at"), run["id"]))
    return run


def project(project_id: str) -> dict:
    with db.connect() as conn:
        row = conn.one("SELECT settings FROM settings.projects WHERE id = ?", (project_id,))
        gates = conn.one("SELECT version, gates FROM settings.gate_settings WHERE project_id = ?"
                         " ORDER BY version DESC LIMIT 1", (project_id,))
    if row is None:
        raise ValueError(f"Unknown project {project_id}")
    return {"settings": db.loads(row["settings"]), "gates": db.loads(gates["gates"]) if gates else [],
            "gate_settings_version": gates["version"] if gates else None}


def approved_version(name: str) -> dict | None:
    with db.connect() as conn:
        rows = conn.all("SELECT * FROM registry.model_versions WHERE name = ? AND status = 'approved'", (name,))
    rows.sort(key=lambda r: tuple(int(x) for x in r["version"].split(".")), reverse=True)
    return rows[0] if rows else None


def event(topic: str, payload: dict, run_id: str | None = None) -> None:
    broker.publish_event(topic, payload, run_id)


def send(queue: str, step: str, payload: dict, run: dict | None, **context) -> None:
    ctx = {"run_id": run["id"], "step": run["state"]} if run else {}
    broker.publish(queue, broker.message(step, payload, context={**ctx, **context},
                                         correlation_id=run["id"] if run else None))


# --- starting runs -----------------------------------------------------------------------------
def new_run_id(kind: str) -> str:
    return f"{kind}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"


def start_run(cmd: dict, kind: str) -> None:
    run_id = cmd.get("run_id") or new_run_id("run" if kind == "research" else "refresh")
    p = project(cmd["project_id"])
    settings = p["settings"]
    pinned = {"settings": settings, "gates": p["gates"], "gate_settings_version": p["gate_settings_version"],
              "settings_hash": hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()[:12],
              "models": [], "snapshot_id": None}
    error = None
    if kind == "research":
        for m in settings.get("models", []):
            version = approved_version(m["name"])
            if version is None:
                error = f"{m['name']} has no approved version: approve one on the Models page first"
                break
            contract = Contract.from_dict(db.loads(version["contract"]))
            try:
                params = contract.validate_params(m.get("params"))
            except ValueError as exc:
                error = f"{m['name']}: {exc}"
                break
            pinned["models"].append({"name": m["name"], "version": version["version"], "digest": version["digest"],
                                     "params": params, "horizon_days": contract.horizon_days})
        if not pinned["models"] and not error:
            error = "The project has no models: add one under Experiments"
        latest = hdb.latest_snapshot(settings["source"])
        if latest and set(settings["tickers"]) <= set(latest.get("tickers", [])):
            pinned.update(snapshot_id=latest["id"], fingerprint=latest["fingerprint"])
    run = {"id": run_id, "project_id": cmd["project_id"], "kind": kind, "status": "running", "state": "created",
           "requested_by": cmd.get("by"), "pinned": pinned, "waiting": [], "results": {}, "metrics": {},
           "manifest": None, "error": error, "created_at": db.now(), "finished_at": None}
    with db.connect() as conn:
        conn.execute("INSERT INTO registry.runs (id, project_id, kind, status, state, requested_by, pinned, waiting,"
                     " results, metrics, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (run_id, run["project_id"], kind, "running", "created", run["requested_by"],
                      db.dumps(pinned), "[]", "{}", "{}", run["created_at"]))
    event("run.started", {"kind": kind, "project_id": cmd["project_id"]}, run_id)
    if error:
        finish(run, "failed", error)
        return
    first = "features" if pinned["snapshot_id"] else "ingest"
    go(run, first)


# --- moving runs on ----------------------------------------------------------------------------
def steps(run: dict) -> list[str]:
    return RESEARCH if run["kind"] == "research" else REFRESH


def go(run: dict, state: str) -> None:
    """Enter a state: send its jobs and record which replies we are waiting for."""
    pinned, settings, results = run["pinned"], run["pinned"]["settings"], run["results"]
    save_run(run, state=state, waiting=[state])
    event("run.step", {"step": state}, run["id"])
    if state == "ingest":
        send("ingestion.jobs", "ingest", {k: settings[k] for k in ("source", "universe", "tickers", "start")}, run)
    elif state == "features":
        send("features.jobs", "build", {"snapshot_id": pinned["snapshot_id"], "tickers": settings["tickers"],
                                        "cleansing": settings.get("cleansing")}, run)
    elif state == "data_gates":
        gates(run, "data", {"run": results["features"]["metrics"]})
    elif state == "models":
        names = [m["name"] for m in pinned["models"]]
        save_run(run, waiting=names)
        for m in pinned["models"]:
            send("models.jobs", "run", {"model": m["name"], "version": m["version"], "digest": m["digest"],
                                        "params": m["params"], "inputs": results["features"]["feature_set"],
                                        "output": f"runs/{run['id']}/alpha/{m['name']}"}, run, model=m["name"])
    elif state == "model_gates":
        gates(run, "models", model_metrics(run))
    elif state == "portfolio":
        send("portfolio.jobs", "simulate", {
            "run_id": run["id"], "feature_set": results["features"]["feature_set"],
            "settings": settings.get("portfolio", {}),
            "models": [{"model": m["name"], "alpha": results["models"][m["name"]]["alpha"],
                        "horizon_days": m["horizon_days"]} for m in pinned["models"]]}, run)
    elif state == "portfolio_gates":
        gates(run, "portfolio", {"run": results["portfolio"]["metrics"]})
    elif state == "report":
        send("reporting.jobs", "build", {"run_id": run["id"], "status": results.get("outcome", "completed")}, run)


def gates(run: dict, stage: str, metrics: dict) -> None:
    send("validation.jobs", "evaluate", {"run_id": run["id"], "stage": stage, "metrics": metrics,
                                         "gates": [g for g in run["pinned"]["gates"] if g["stage"] == stage]}, run)


def model_metrics(run: dict) -> dict:
    out = {}
    with db.connect() as conn:
        for m in run["pinned"]["models"]:
            version = conn.one("SELECT digest, checks FROM registry.model_versions WHERE name = ? AND version = ?",
                               (m["name"], m["version"]))
            checks = db.loads(version["checks"], {}) if version else {}
            parity = (checks.get("parity") or {}).get("max_abs_diff")
            same = version and version["digest"] == m["digest"] and (checks.get("parity") or {}).get("passed")
            meta = run["results"]["models"][m["name"]]
            leakage = meta.get("leakage", {})
            out[m["name"]] = {"leakage_failures": int(leakage.get("leaked_rows", 1) > 0)
                              + int(not leakage.get("perturbation", {}).get("passed", False)),
                              "parity_max_diff": parity if same else None,
                              "signal_coverage": meta.get("signal_coverage")}
    return out


def next_state(run: dict) -> str | None:
    order = steps(run)
    i = order.index(run["state"])
    return order[i + 1] if i + 1 < len(order) else None


def finish(run: dict, status: str, error: str | None = None) -> None:
    save_run(run, status=status, state=status, waiting=[], error=error or run.get("error"),
             finished_at=db.now(), manifest=run["results"].get("report", {}).get("manifest"))
    event(f"run.{status}", {"kind": run["kind"], "error": error}, run["id"])
    log.info("run %s %s%s", run["id"], status, f": {error}" if error else "")


def on_reply(reply: dict) -> None:
    ctx = reply.get("context", {})
    if ctx.get("kind") == "preview":
        topic = "preview.done" if reply["status"] == "done" else "preview.failed"
        event(topic, {"preview_id": ctx["preview_id"], "error": reply.get("error")})
        return
    if ctx.get("kind") == "model_check":
        on_model_checked(ctx, reply)
        return
    run = load_run(ctx.get("run_id", ""))
    if run is None or run["status"] in FINAL or run["state"] != ctx.get("step"):
        return  # a late or duplicate reply: nothing to do
    state, results = run["state"], run["results"]

    if reply["status"] == "failed":
        error = f"{state}{' (' + ctx['model'] + ')' if ctx.get('model') else ''}: {reply.get('error')}"
        if state == "report" or run["kind"] == "refresh":
            finish(run, "failed", error)
        else:
            results["outcome"] = "failed"
            save_run(run, error=error, results=results)
            go(run, "report")
        return

    result = reply.get("result", {})
    if state == "models":
        results.setdefault("models", {})[ctx["model"]] = result
        waiting = [w for w in run["waiting"] if w != ctx["model"]]
        save_run(run, waiting=waiting, results=results)
        event("run.step_done", {"step": state, "model": ctx["model"]}, run["id"])
        if waiting:
            return  # the join: wait for every model
    else:
        results[state] = result
        save_run(run, results=results)
        event("run.step_done", {"step": state}, run["id"])

    if state == "ingest":
        snap = hdb.snapshot(result["snapshot_id"])
        run["pinned"].update(snapshot_id=snap["id"], fingerprint=snap["fingerprint"])
        save_run(run)
        event("data.ingested", {"snapshot_id": snap["id"], "new_rows": result.get("new_rows"),
                                "project_id": run["project_id"]}, run["id"])
    if state.endswith("_gates") and result.get("blocked"):
        if run["kind"] == "refresh":
            finish(run, "blocked", "blocked by: " + ", ".join(result["failed"]))
            return
        results["outcome"] = "blocked"
        save_run(run, results=results, error="blocked by: " + ", ".join(result["failed"]))
        go(run, "report")
        return
    if state == "report":
        finish(run, results.get("outcome", "completed"))
        return
    nxt = next_state(run)
    if nxt is None:
        finish(run, "completed")
    else:
        go(run, nxt)


# --- models ------------------------------------------------------------------------------------
def submit_model(contract: dict, author: str, source: str) -> None:
    c = Contract.from_dict(contract)
    with db.connect() as conn:
        exists = conn.one("SELECT status FROM registry.model_versions WHERE name = ? AND version = ?", (c.model, c.version))
        if exists and exists["status"] != "in_review":
            event("model.rejected", {"model": c.model, "version": c.version,
                                     "reason": f"version {c.version} is already {exists['status']}; bump the version"})
            return
        conn.execute("DELETE FROM registry.model_versions WHERE name = ? AND version = ?", (c.model, c.version))
        conn.execute("INSERT INTO registry.model_versions (name, version, mode, status, contract, digest, author,"
                     " source, updated_at) VALUES (?, ?, ?, 'in_review', ?, '', ?, ?, ?)",
                     (c.model, c.version, c.mode, db.dumps(c.to_dict()), author, source, db.now()))
    event("model.submitted", {"model": c.model, "version": c.version, "author": author})
    broker.publish("models.jobs", broker.message("check", {"name": c.model, "version": c.version},
                                                 context={"kind": "model_check", "name": c.model, "version": c.version}))


def on_model_checked(ctx: dict, reply: dict) -> None:
    result = reply.get("result") or {}
    checks = result.get("checks") or {"passed": False, "run": {"error": reply.get("error")}}
    status = "candidate" if checks.get("passed") else "in_review"
    with db.connect() as conn:
        conn.execute("UPDATE registry.model_versions SET status = ?, checks = ?, digest = ?, updated_at = ?"
                     " WHERE name = ? AND version = ? AND status = 'in_review'",
                     (status, db.dumps(checks), result.get("digest", ""), db.now(), ctx["name"], ctx["version"]))
    event("model.status", {"model": ctx["name"], "version": ctx["version"], "status": status})


def set_status(cmd: dict, status: str) -> None:
    with db.connect() as conn:
        row = conn.one("SELECT * FROM registry.model_versions WHERE name = ? AND version = ?", (cmd["name"], cmd["version"]))
        problem = None
        if row is None:
            problem = "unknown model version"
        elif status == "approved" and row["status"] != "candidate":
            problem = f"only a candidate can be approved (this one is {row['status']})"
        elif status == "approved" and cmd.get("by") == row["author"]:
            problem = "the author cannot approve their own model"
        elif status == "approved" and not (cmd.get("reason") or "").strip():
            problem = "an approval needs a reason"
        if problem:
            event("model.rejected", {"model": cmd["name"], "version": cmd["version"], "reason": problem})
            return
        if status == "approved":
            conn.execute("UPDATE registry.model_versions SET status = 'approved', approved_by = ?, approval_reason = ?,"
                         " approved_at = ?, updated_at = ? WHERE name = ? AND version = ?",
                         (cmd["by"], cmd["reason"], db.now(), db.now(), cmd["name"], cmd["version"]))
        else:
            conn.execute("UPDATE registry.model_versions SET status = ?, updated_at = ? WHERE name = ? AND version = ?",
                         (status, db.now(), cmd["name"], cmd["version"]))
    event("model.status", {"model": cmd["name"], "version": cmd["version"], "status": status, "by": cmd.get("by")})


def sync_models() -> None:
    """Register every models/<name>/contract.yaml the registry does not know yet (the local
    stand-in for CI reporting merged pull requests)."""
    with db.connect() as conn:
        known = {(r["name"], r["version"]): r for r in conn.all("SELECT name, version, status, digest FROM registry.model_versions")}
    for path in sorted(MODELS_DIR.glob("*/contract.yaml")):
        try:
            c = Contract.load(path.parent)
        except Exception as exc:
            event("model.rejected", {"model": path.parent.name, "reason": f"contract.yaml: {exc}"})
            continue
        row, now_digest = known.get((c.model, c.version)), digest(path.parent)
        if row is None or (row["status"] == "in_review" and row["digest"] != now_digest):
            submit_model(c.to_dict(), c.author, f"models/{path.parent.name}")
        elif row["digest"] and row["digest"] != now_digest:
            event("model.changed", {"model": c.model, "version": c.version,
                                    "reason": f"models/{c.model} changed but {c.version} is already {row['status']}: bump the version"})


# --- commands and the schedule -----------------------------------------------------------------
def on_command(cmd_msg: dict) -> None:
    name, cmd = cmd_msg["step"], cmd_msg["payload"]
    if name == "run.requested":
        start_run(cmd, "research")
    elif name == "refresh.requested":
        start_run(cmd, "refresh")
    elif name == "preview.requested":
        settings = project(cmd["project_id"])["settings"]
        latest = hdb.latest_snapshot(settings["source"])
        if latest is None:
            event("preview.failed", {"preview_id": cmd["preview_id"], "error": "No data yet: refresh first"})
            return
        broker.publish("features.jobs", broker.message("preview", {
            "preview_id": cmd["preview_id"], "snapshot_id": latest["id"], "tickers": settings["tickers"],
            "cleansing": cmd["cleansing"]}, context={"kind": "preview", "preview_id": cmd["preview_id"]}))
    elif name == "model.submitted":
        submit_model(cmd["contract"], cmd["by"], cmd.get("source", "wizard"))
    elif name == "model.approved":
        set_status(cmd, "approved")
    elif name == "model.retired":
        set_status(cmd, "retired")
    elif name == "models.sync":
        sync_models()
    else:
        log.warning("unknown command %s", name)


_last_check = 0.0


def scheduler() -> None:
    """Weekdays at REFRESH_AT (REFRESH_TZ): one refresh per project per day."""
    global _last_check
    if time.time() - _last_check < 30:
        return
    _last_check = time.time()
    now = datetime.now(ZoneInfo(REFRESH_TZ))
    if now.weekday() >= 5 or now.strftime("%H:%M") < REFRESH_AT:
        return
    with db.connect() as conn:
        projects = [r["id"] for r in conn.all("SELECT id FROM settings.projects")]
        today = conn.all("SELECT project_id, created_at FROM registry.runs WHERE kind = 'refresh'")
    for p in projects:
        done = any(r["project_id"] == p and datetime.fromisoformat(r["created_at"]).astimezone(ZoneInfo(REFRESH_TZ)).date()
                   == now.date() for r in today)
        if not done:
            log.info("scheduled refresh for %s", p)
            start_run({"project_id": p, "by": "scheduler"}, "refresh")


def handle(queue: str, msg: dict) -> None:
    try:
        if queue == "orchestrator.commands":
            on_command(msg)
        else:
            on_reply(msg)
    except Exception as exc:  # never lose the orchestrator to one bad message
        log.exception("could not handle %s: %s", msg.get("step"), exc)
        run_id = (msg.get("context") or {}).get("run_id")
        run = load_run(run_id) if run_id else None
        if run and run["status"] not in FINAL:
            finish(run, "failed", f"orchestrator: {type(exc).__name__}: {exc}")


def main() -> None:
    storage.list_keys("hdb/")  # fail fast if storage is unreachable
    sync_models()
    log.info("listening on orchestrator.commands and orchestrator.replies")
    broker.get().consume(["orchestrator.commands", "orchestrator.replies"], handle, on_idle=scheduler)


if __name__ == "__main__":
    main()
