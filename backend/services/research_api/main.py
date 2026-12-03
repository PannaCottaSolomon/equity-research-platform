"""Research API: the one backend the web app (and any client system) talks to.

It answers questions from the database and accepts commands by posting messages; it never
runs research itself. "Start a run" returns a run ID at once and the orchestrator does the
work. Live progress is streamed to the browser from the event log (server-sent events).
"""

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from models.registry import REGISTRY, check_params
from shared import broker, db, storage


# --- contract: project settings -----------------------------------------------------------
class Gate(BaseModel):
    id: str
    metric: str
    op: Literal[">=", "<=", ">", "<", "=="]
    threshold: float
    severity: Literal["block", "warn"]
    description: str = ""


class Cleansing(BaseModel):
    max_missing_ratio: float = Field(0.10, ge=0, le=1)
    winsor_method: Literal["time_series", "cross_section", "off"] = "time_series"
    winsor_lower: float = Field(0.01, ge=0, lt=0.5)
    winsor_upper: float = Field(0.99, gt=0.5, le=1)
    jump_threshold: float = Field(0.25, gt=0)


class ModelChoice(BaseModel):
    name: str
    params: dict[str, float] = {}


class ProjectSettings(BaseModel):
    name: str
    source: Literal["yahoo", "synthetic", "factset"]
    tickers: list[str] = Field(min_length=3)
    start: date
    cleansing: Cleansing
    model: ModelChoice
    quantiles: int = Field(3, ge=2, le=10)
    gates: list[Gate]


DEFAULT_PROJECT = ProjectSettings(
    name="US sector momentum",
    source="yahoo",
    # One asset class: the 11 SPDR US sector ETFs. A factor ranks instruments against each
    # other, so it needs several of them; a single instrument such as SPY cannot be ranked.
    tickers=["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"],
    start=date(2016, 1, 1),
    cleansing=Cleansing(),
    model=ModelChoice(name="momentum_12_1", params={"lookback": 252, "skip": 21}),
    quantiles=3,
    gates=[
        Gate(id="coverage", metric="ingest.coverage_ratio", op=">=", threshold=0.95, severity="block",
             description="Share of the universe with prices"),
        Gate(id="future_dates", metric="ingest.future_rows", op="<=", threshold=0, severity="block",
             description="Rows dated after today"),
        Gate(id="duplicates", metric="ingest.duplicate_rows", op="<=", threshold=0, severity="warn",
             description="Repeated (instrument, date) rows from the vendor"),
        Gate(id="missing_data", metric="cleanse.missing_share", op="<=", threshold=0.05,
             severity="warn", description="Missing returns after cleansing"),
        Gate(id="winsor_impact", metric="cleanse.clipped_share", op="<=", threshold=0.05,
             severity="warn", description="Share of values capped by winsorisation"),
        Gate(id="lookahead", metric="model.lookahead_ok", op=">=", threshold=1, severity="block",
             description="Model uses no future data"),
        Gate(id="signal_coverage", metric="model.signal_coverage", op=">=", threshold=0.8,
             severity="block", description="Instruments with a signal on every rebalance date"),
        Gate(id="ic_significance", metric="model.ic_tstat", op=">=", threshold=2.0, severity="warn",
             description="t-statistic of the mean rank IC"),
        Gate(id="stability", metric="model.rank_autocorr", op=">=", threshold=0.5, severity="warn",
             description="Rank correlation between consecutive rebalances"),
    ],
)

@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    with db.connect() as conn:  # seed the demo project on first start
        if conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
            conn.execute("INSERT INTO projects (id, settings, updated_at) VALUES (?, ?, ?)",
                         ("sector-momentum", DEFAULT_PROJECT.model_dump_json(), time.time()))
    yield


app = FastAPI(title="Research API", version="0.1.0", lifespan=lifespan)


# --- helpers ---------------------------------------------------------------------------
def _project(project_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Project not found")
    return {"id": row["id"], "settings": json.loads(row["settings"]), "updated_at": row["updated_at"]}


def _snapshot(project_id: str) -> dict | None:
    settings = _project(project_id)["settings"]
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM snapshots WHERE project_id = ? AND source = ? AND tickers = ?"
            " ORDER BY created_at DESC LIMIT 1",
            (project_id, settings["source"], db.dumps(sorted(settings["tickers"])))).fetchone()
    if row is None:
        return None
    snap = dict(row)
    for key in ("tickers", "metrics", "profile"):
        snap[key] = db.loads(snap[key])
    return snap


def _run_row(row) -> dict:
    run = dict(row)
    for key in ("settings", "metrics", "results", "manifest"):
        run[key] = db.loads(run[key])
    return run


# --- endpoints ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "queues": broker.queue_depths()}


@app.get("/api/projects")
def list_projects() -> list[dict]:
    with db.connect() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM projects ORDER BY id")]
    return [_project(i) for i in ids]


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    return _project(project_id)


@app.put("/api/projects/{project_id}")
def save_project(project_id: str, settings: ProjectSettings) -> dict:
    model = REGISTRY.get(settings.model.name)
    if model is None:
        raise HTTPException(422, f"Unknown model {settings.model.name}")
    try:
        check_params(model.manifest, settings.model.params)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    _project(project_id)
    with db.connect() as conn:
        conn.execute("UPDATE projects SET settings = ?, updated_at = ? WHERE id = ?",
                     (settings.model_dump_json(), time.time(), project_id))
    return _project(project_id)


@app.get("/api/projects/{project_id}/data")
def data_status(project_id: str) -> dict:
    """Latest snapshot for the project: refresh time, checks and summary statistics."""
    return {"snapshot": _snapshot(project_id)}


@app.get("/api/projects/{project_id}/prices")
def prices(project_id: str) -> list[dict]:
    """Weekly prices rebased to 100, for the Data page chart."""
    snap = _snapshot(project_id)
    if snap is None:
        return []
    px = storage.get_parquet(snap["key"]).pivot(index="date", columns="ticker", values="adj_close")
    weekly = px.resample("W-FRI").last()
    rebased = weekly / weekly.bfill().iloc[0] * 100
    return [{"date": str(d.date()), **{t: (None if pd.isna(v) else round(float(v), 2))
                                       for t, v in row.items()}} for d, row in rebased.iterrows()]


@app.post("/api/projects/{project_id}/refresh", status_code=202)
def refresh(project_id: str) -> dict:
    _project(project_id)
    broker.publish_job("orchestrator", {"type": "start_refresh", "project_id": project_id})
    return {"status": "queued"}


@app.post("/api/projects/{project_id}/cleansing/preview", status_code=202)
def preview(project_id: str, settings: Cleansing) -> dict:
    snap = _snapshot(project_id)
    if snap is None:
        raise HTTPException(409, "No data yet: refresh first")
    job_id = broker.publish_job("data_quality", {"type": "preview", "snapshot_id": snap["id"],
                                                 "settings": settings.model_dump()}, max_attempts=1)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job(job_id: int) -> dict:
    found = broker.get_job(job_id)
    if found is None:
        raise HTTPException(404, "Job not found")
    return {"id": found["id"], "status": found["status"], "result": found["result"],
            "error": found["error"]}


@app.get("/api/models")
def models() -> list[dict]:
    return [m.manifest for m in REGISTRY.values()]


@app.post("/api/projects/{project_id}/runs", status_code=202)
def start_run(project_id: str) -> dict:
    settings = _project(project_id)["settings"]
    run_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    with db.connect() as conn:
        conn.execute("INSERT INTO runs (id, project_id, status, settings, created_at)"
                     " VALUES (?, ?, 'queued', ?, ?)",
                     (run_id, project_id, db.dumps(settings), time.time()))
    broker.publish_job("orchestrator", {"type": "start_run", "run_id": run_id})
    return {"run_id": run_id, "status": "queued"}


@app.get("/api/projects/{project_id}/runs")
def list_runs(project_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, status, step, snapshot_id, error, created_at, finished_at,"
            " json_extract(settings, '$.model.name') AS model FROM runs"
            " WHERE project_id = ? ORDER BY created_at DESC LIMIT 50", (project_id,)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Run not found")
        gates = [dict(r) for r in conn.execute(
            "SELECT * FROM gate_results WHERE run_id = ? ORDER BY rowid", (run_id,))]
    return {**_run_row(row), "gates": gates}


@app.get("/api/runs/{run_id}/report")
def report(run_id: str) -> FileResponse:
    run = get_run(run_id)
    key = (run["results"].get("report") or {}).get("report_key")
    if not key:
        raise HTTPException(404, "Report not ready")
    return FileResponse(storage.path(key), media_type="text/html")


@app.get("/api/events")
async def events(request: Request, after: int | None = None) -> StreamingResponse:
    """Server-sent events: every new event in the log, pushed to the browser as it happens."""
    header = request.headers.get("last-event-id")
    last = int(header) if header else (after if after is not None else broker.last_event_id())

    async def stream():
        nonlocal last
        yield "retry: 2000\n\n"
        while not await request.is_disconnected():
            for event in broker.read_events(last):
                last = event["id"]
                body = db.dumps({"topic": event["topic"], "run_id": event["run_id"],
                                 "payload": event["payload"]})
                yield f"id: {event['id']}\ndata: {body}\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})
