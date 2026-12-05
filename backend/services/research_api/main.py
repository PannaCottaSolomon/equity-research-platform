"""Research API: the web app's only door into the platform.

    Commands   anything that does work (refresh, run, preview, register or approve a model) is
               sent to the Orchestrator as a command and answered at once with HTTP 202 and an
               id. The browser follows progress on the event stream.
    Reads      straight from storage (DuckDB over Parquet) and the database (read access).
    Writes     only the `settings` schema: projects and versioned gate settings.
    Events     GET /api/events streams every platform event to the browser (server-sent events).

Identity: production uses Cognito sign-in. Locally the web app sends an X-User header, so you
can act as two people: "quant" (researcher) and "approver" (researcher who may approve).
Interactive docs: http://localhost:8000/docs
"""

import asyncio
import base64
import io
import json
import uuid
from contextlib import asynccontextmanager
from typing import Literal

import nbformat
import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from runner.contract import Contract
from shared import broker, catalogue, db, hdb, storage
from shared.defaults import DEFAULT_GATES, DEFAULT_PROJECT, PROJECT_ID, UNIVERSES
from shared.settings import GOLDEN_DIR, MODELS_DIR, backends

USERS = {"quant": {"roles": ["researcher"]}, "approver": {"roles": ["researcher", "approver"]}}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with db.connect() as conn:  # first start: the demo project and its gate settings, version 1
        if conn.one("SELECT id FROM settings.projects WHERE id = ?", (PROJECT_ID,)) is None:
            conn.execute("INSERT INTO settings.projects (id, settings, updated_by, updated_at) VALUES (?, ?, ?, ?)",
                         (PROJECT_ID, db.dumps(DEFAULT_PROJECT), "system", db.now()))
        if conn.one("SELECT 1 AS x FROM settings.gate_settings WHERE project_id = ?", (PROJECT_ID,)) is None:
            conn.execute("INSERT INTO settings.gate_settings (project_id, version, gates, author, reason, created_at)"
                         " VALUES (?, 1, ?, 'system', 'Initial defaults', ?)", (PROJECT_ID, db.dumps(DEFAULT_GATES), db.now()))
    yield


app = FastAPI(title="Equity Research Platform - Research API", lifespan=lifespan)


def current_user(x_user: str = Header(default="quant")) -> dict:
    if x_user not in USERS:
        raise HTTPException(401, f"Unknown user '{x_user}'")
    return {"id": x_user, **USERS[x_user]}


def require(role: str):
    def check(user: dict = Depends(current_user)) -> dict:
        if role not in user["roles"]:
            raise HTTPException(403, f"{user['id']} does not have the {role} role")
        return user
    return check


def command(name: str, payload: dict) -> None:
    broker.publish("orchestrator.commands", broker.message(name, payload, reply_to=None))


def project_settings(project_id: str) -> dict:
    with db.connect() as conn:
        row = conn.one("SELECT * FROM settings.projects WHERE id = ?", (project_id,))
    if row is None:
        raise HTTPException(404, "Unknown project")
    return {"id": row["id"], "settings": db.loads(row["settings"]), "updated_by": row["updated_by"],
            "updated_at": row["updated_at"]}


# --- platform ----------------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"status": "ok", "backends": backends(), "queues": broker.get().depths()}


@app.get("/api/me")
def me(user: dict = Depends(current_user)):
    return {**user, "users": list(USERS)}


@app.get("/api/catalogue")
def feature_catalogue():
    return {"features": [{"name": k, **v} for k, v in catalogue.CATALOGUE.items()],
            "universes": UNIVERSES, "sources": ["synthetic", "yahoo", "factset"]}


# --- projects ----------------------------------------------------------------------------------
class Cleansing(BaseModel):
    max_missing_ratio: float = Field(0.10, ge=0, le=1)
    winsor_method: Literal["time_series", "cross_section", "off"] = "time_series"
    winsor_lower: float = Field(0.001, ge=0, le=0.5)
    winsor_upper: float = Field(0.999, ge=0.5, le=1)
    jump_threshold: float = Field(0.25, gt=0)


class ModelChoice(BaseModel):
    name: str
    params: dict[str, float] = {}


class Portfolio(BaseModel):
    quantiles: int = Field(5, ge=2, le=10)
    combine: Literal["equal", "ic_weighted"] = "equal"
    construction: Literal["long_short", "long_only"] = "long_short"
    position_cap: float = Field(0.25, gt=0, le=1)
    lag_days: int = Field(1, ge=0, le=10)
    cost_bps: float = Field(10, ge=0, le=200)
    venue: Literal["backtest"] = "backtest"


class ProjectSettings(BaseModel):
    name: str
    source: Literal["synthetic", "yahoo", "factset"]
    universe: str
    tickers: list[str] = Field(min_length=2)
    start: str
    cleansing: Cleansing
    models: list[ModelChoice]
    portfolio: Portfolio


@app.get("/api/projects/{project_id}")
def get_project(project_id: str):
    return project_settings(project_id)


@app.put("/api/projects/{project_id}")
def save_project(project_id: str, body: ProjectSettings, user: dict = Depends(require("researcher"))):
    project_settings(project_id)
    settings = body.model_dump()
    settings["tickers"] = sorted({t.strip().upper() for t in settings["tickers"] if t.strip()})
    with db.connect() as conn:
        conn.execute("UPDATE settings.projects SET settings = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                     (db.dumps(settings), user["id"], db.now(), project_id))
    broker.publish_event("project.updated", {"project_id": project_id, "by": user["id"]})
    return project_settings(project_id)


@app.post("/api/projects/{project_id}/refresh", status_code=202)
def refresh(project_id: str, user: dict = Depends(require("researcher"))):
    project_settings(project_id)
    run_id = f"refresh-{pd.Timestamp.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    command("refresh.requested", {"run_id": run_id, "project_id": project_id, "by": user["id"]})
    return {"run_id": run_id}


# --- historical data ---------------------------------------------------------------------------
@app.get("/api/projects/{project_id}/snapshots")
def list_snapshots(project_id: str):
    source = project_settings(project_id)["settings"]["source"]
    return [{k: v for k, v in s.items() if k != "files"} | {"files": len(s["files"])} for s in hdb.snapshots(source)]


@app.get("/api/projects/{project_id}/history")
def history(project_id: str, tickers: str = "", points: int = 500):
    """Closing prices from the latest snapshot, read point-in-time, for a chart."""
    settings = project_settings(project_id)["settings"]
    latest = hdb.latest_snapshot(settings["source"])
    if latest is None:
        return {"snapshot": None, "rows": [], "tickers": []}
    wanted = [t.strip().upper() for t in tickers.split(",") if t.strip()] or settings["tickers"][:5]
    prices = hdb.snapshot_prices(latest, wanted)
    wide = prices.pivot(index="date", columns="ticker", values="close").sort_index()
    wide = wide.iloc[:: max(1, len(wide) // points)]
    rows = [{"date": str(d.date()), **{t: (None if pd.isna(v) else float(v)) for t, v in r.items()}}
            for d, r in wide.iterrows()]
    return {"snapshot": {k: v for k, v in latest.items() if k != "files"}, "rows": rows, "tickers": list(wide.columns)}


# --- features ----------------------------------------------------------------------------------
@app.get("/api/projects/{project_id}/features")
def features(project_id: str):
    """The profile of the feature set built with the project's current cleansing settings."""
    settings = project_settings(project_id)["settings"]
    latest = hdb.latest_snapshot(settings["source"])
    if latest is None:
        return {"profile": None, "feature_set": None}
    key = f"features/{latest['id']}-{catalogue.cleansing_hash(settings['cleansing'])}"
    if not storage.exists(f"{key}/_profile.json"):
        return {"profile": None, "feature_set": None, "snapshot_id": latest["id"]}
    return {"profile": storage.get_json(f"{key}/_profile.json"), "feature_set": key, "snapshot_id": latest["id"]}


@app.post("/api/projects/{project_id}/preview", status_code=202)
def preview(project_id: str, body: Cleansing, user: dict = Depends(require("researcher"))):
    project_settings(project_id)
    preview_id = uuid.uuid4().hex[:12]
    command("preview.requested", {"preview_id": preview_id, "project_id": project_id,
                                  "cleansing": body.model_dump(), "by": user["id"]})
    return {"preview_id": preview_id}


@app.get("/api/previews/{preview_id}")
def get_preview(preview_id: str):
    key = f"features/_previews/{preview_id}.json"
    if not preview_id.isalnum() or not storage.exists(key):
        raise HTTPException(404, "Not ready")
    return storage.get_json(key)


# --- validation gates --------------------------------------------------------------------------
class Gate(BaseModel):
    id: str
    stage: Literal["data", "models", "portfolio"]
    metric: str
    op: Literal[">=", ">", "<=", "<", "=="]
    threshold: float
    severity: Literal["block", "warn"]
    description: str = ""


class GateUpdate(BaseModel):
    gates: list[Gate]
    reason: str = Field(min_length=3)


@app.get("/api/projects/{project_id}/gates")
def get_gates(project_id: str):
    with db.connect() as conn:
        rows = conn.all("SELECT * FROM settings.gate_settings WHERE project_id = ? ORDER BY version DESC", (project_id,))
    if not rows:
        raise HTTPException(404, "No gate settings")
    return {"current": {**rows[0], "gates": db.loads(rows[0]["gates"])},
            "history": [{k: r[k] for k in ("version", "author", "reason", "created_at")} for r in rows]}


@app.put("/api/projects/{project_id}/gates")
def save_gates(project_id: str, body: GateUpdate, user: dict = Depends(require("researcher"))):
    """Gate settings are never edited in place: each save is a new version with its reason."""
    with db.connect() as conn:
        last = conn.one("SELECT MAX(version) AS v FROM settings.gate_settings WHERE project_id = ?", (project_id,))
        version = (last["v"] or 0) + 1
        conn.execute("INSERT INTO settings.gate_settings (project_id, version, gates, author, reason, created_at)"
                     " VALUES (?, ?, ?, ?, ?, ?)", (project_id, version, db.dumps([g.model_dump() for g in body.gates]),
                                                    user["id"], body.reason, db.now()))
    broker.publish_event("gates.updated", {"project_id": project_id, "version": version, "by": user["id"]})
    return get_gates(project_id)


# --- models ------------------------------------------------------------------------------------
def _version_row(r: dict) -> dict:
    return {**r, "contract": db.loads(r["contract"]), "checks": db.loads(r["checks"])}


@app.get("/api/models")
def list_models():
    with db.connect() as conn:
        rows = conn.all("SELECT * FROM registry.model_versions ORDER BY name, updated_at DESC")
    return [_version_row(r) for r in rows]


class Upload(BaseModel):
    name: str
    content_b64: str


class ModelSubmission(BaseModel):
    contract: dict
    files: list[Upload] = []
    golden_output_b64: str | None = None


def _problems(sub: ModelSubmission) -> tuple[Contract | None, list[str]]:
    try:
        contract = Contract.from_dict(sub.contract)
    except (TypeError, ValueError) as exc:
        return None, [str(exc)]
    problems = contract.problems(list(UNIVERSES))
    with db.connect() as conn:
        versions = [r["version"] for r in conn.all("SELECT version FROM registry.model_versions WHERE name = ?",
                                                   (contract.model,))]
    as_tuple = lambda v: tuple(int(x) for x in v.split("."))  # noqa: E731
    if versions and not problems and as_tuple(contract.version) <= max(as_tuple(v) for v in versions):
        problems.append(f"version: must be higher than {max(versions, key=as_tuple)}")
    expected_entry = contract.entrypoint.split(":")[0].split("/")[-1]
    names = [f.name for f in sub.files]
    if sub.files and expected_entry not in names:
        problems.append(f"entrypoint: upload {expected_entry}")
    for f in sub.files:
        if f.name.endswith(".ipynb"):
            try:
                nb = nbformat.reads(base64.b64decode(f.content_b64).decode("utf-8"), as_version=4)
            except Exception:
                problems.append(f"{f.name}: not a valid notebook")
                continue
            if not any("parameters" in c.metadata.get("tags", []) for c in nb.cells):
                problems.append(f"{f.name}: needs a cell tagged 'parameters'")
    if sub.golden_output_b64:
        try:
            golden = pd.read_parquet(io.BytesIO(base64.b64decode(sub.golden_output_b64)))
            inputs = pd.read_parquet(GOLDEN_DIR / "inputs.parquet", columns=["security_id"])
            unknown = set(map(str, golden.columns)) - set(inputs["security_id"])
            if unknown:
                problems.append(f"golden output: unknown security IDs {sorted(unknown)[:3]}")
        except Exception as exc:
            problems.append(f"golden output: cannot read it as Parquet ({exc})")
    return contract, problems


@app.post("/api/models/validate")
def validate_model(sub: ModelSubmission):
    contract, problems = _problems(sub)
    return {"problems": problems, "yaml": contract.to_yaml() if contract else None}


@app.post("/api/models", status_code=202)
def register_model(sub: ModelSubmission, user: dict = Depends(require("researcher"))):
    """Locally, the files are written to models/<name>/ and tests/golden/ (the stand-in for the
    pull request the production API opens), then the Orchestrator is told to record the version."""
    contract, problems = _problems(sub)
    if not sub.files or not sub.golden_output_b64:
        problems.append("upload the model's code and its golden output")
    if problems:
        raise HTTPException(422, problems)
    contract.author = user["id"]
    contract.golden_output = f"tests/golden/{contract.model}/expected.parquet"
    folder = MODELS_DIR / contract.model
    folder.mkdir(parents=True, exist_ok=True)
    for f in sub.files:
        if "/" in f.name or "\\" in f.name or f.name.startswith("."):
            raise HTTPException(422, [f"{f.name}: plain file names only"])
        (folder / f.name).write_bytes(base64.b64decode(f.content_b64))
    (folder / "contract.yaml").write_text(contract.to_yaml(), encoding="utf-8")
    golden = GOLDEN_DIR / contract.model
    golden.mkdir(parents=True, exist_ok=True)
    (golden / "expected.parquet").write_bytes(base64.b64decode(sub.golden_output_b64))
    command("model.submitted", {"contract": contract.to_dict(), "by": user["id"],
                                "source": f"wizard: models/{contract.model}"})
    return {"model": contract.model, "version": contract.version, "folder": f"models/{contract.model}"}


class Decision(BaseModel):
    reason: str = ""


@app.post("/api/models/{name}/{version}/approve", status_code=202)
def approve(name: str, version: str, body: Decision, user: dict = Depends(require("approver"))):
    command("model.approved", {"name": name, "version": version, "by": user["id"], "reason": body.reason})
    return {"accepted": True}


@app.post("/api/models/{name}/{version}/retire", status_code=202)
def retire(name: str, version: str, user: dict = Depends(require("approver"))):
    command("model.retired", {"name": name, "version": version, "by": user["id"]})
    return {"accepted": True}


@app.post("/api/models/sync", status_code=202)
def sync(user: dict = Depends(require("researcher"))):
    command("models.sync", {"by": user["id"]})
    return {"accepted": True}


@app.get("/api/golden-inputs")
def golden_inputs():
    return Response((GOLDEN_DIR / "inputs.parquet").read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename=golden_inputs.parquet"})


# --- runs --------------------------------------------------------------------------------------
def _run_row(r: dict) -> dict:
    out = {**r, **{k: db.loads(r[k], {}) for k in ("pinned", "results", "metrics")}, "waiting": db.loads(r["waiting"], [])}
    return out


@app.get("/api/projects/{project_id}/runs")
def list_runs(project_id: str, kind: str | None = None):
    with db.connect() as conn:
        rows = conn.all("SELECT id, kind, status, state, requested_by, error, created_at, finished_at, pinned"
                        " FROM registry.runs WHERE project_id = ? ORDER BY created_at DESC LIMIT 100", (project_id,))
    out = []
    for r in rows:
        if kind and r["kind"] != kind:
            continue
        pinned = db.loads(r.pop("pinned"), {})
        out.append({**r, "snapshot_id": pinned.get("snapshot_id"),
                    "models": [f"{m['name']}@{m['version']}" for m in pinned.get("models", [])]})
    return out


@app.post("/api/projects/{project_id}/runs", status_code=202)
def start_run(project_id: str, user: dict = Depends(require("researcher"))):
    project_settings(project_id)
    run_id = f"run-{pd.Timestamp.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    command("run.requested", {"run_id": run_id, "project_id": project_id, "by": user["id"]})
    return {"run_id": run_id, "events": "/api/events"}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    with db.connect() as conn:
        row = conn.one("SELECT * FROM registry.runs WHERE id = ?", (run_id,))
        gates = conn.all("SELECT * FROM validation.gate_results WHERE run_id = ? ORDER BY stage, gate_id, subject", (run_id,))
    if row is None:
        raise HTTPException(404, "Run not found (it may still be queued)")
    run = _run_row(row)
    key = f"runs/{run_id}/analytics.json"
    run["analytics"] = storage.get_json(key) if storage.exists(key) else None
    run["gates"] = gates
    run["report_ready"] = storage.exists(f"reports/{run_id}/report.html")
    return run


@app.get("/api/runs/{run_id}/report", response_class=HTMLResponse)
def report(run_id: str):
    key = f"reports/{run_id}/report.html"
    if not storage.exists(key):
        raise HTTPException(404, "No report yet")
    return HTMLResponse(storage.get_bytes(key).decode("utf-8"))


@app.get("/api/projects/{project_id}/performance")
def performance(project_id: str):
    """Per model: results across finished runs, and the latest run's detail."""
    with db.connect() as conn:
        rows = conn.all("SELECT id, created_at, status, results FROM registry.runs WHERE project_id = ? AND kind = 'research'"
                        " AND status IN ('completed', 'blocked') ORDER BY created_at", (project_id,))
    history, latest = [], None
    for r in rows:
        results = db.loads(r["results"], {})
        for model, m in (results.get("portfolio") or {}).get("model_metrics", {}).items():
            history.append({"run_id": r["id"], "created_at": r["created_at"], "model": model, **m})
        if storage.exists(f"runs/{r['id']}/analytics.json"):
            latest = r["id"]
    detail = storage.get_json(f"runs/{latest}/analytics.json") if latest else None
    return {"history": history, "latest_run": latest,
            "models": detail["models"] if detail else {}, "ensemble": detail["ensemble"] if detail else None}


# --- live events -------------------------------------------------------------------------------
@app.get("/api/events")
async def events(request: Request):
    async def stream():
        marker = await run_in_threadpool(broker.get().events, None)
        after, quiet = marker[0]["id"], 0.0
        yield "retry: 3000\n\n"
        while not await request.is_disconnected():
            batch = await run_in_threadpool(broker.get().events, after)
            for e in batch:
                after = e["id"]
                yield f"id: {e['id']}\ndata: {json.dumps(e, default=str)}\n\n"
            if batch:
                quiet = 0.0
            else:
                quiet += 0.5
                if quiet >= 15:  # keeps load balancers from closing a quiet connection
                    yield ": keep-alive\n\n"
                    quiet = 0.0
                await asyncio.sleep(0.5)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
