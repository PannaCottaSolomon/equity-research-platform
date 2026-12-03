"""REST API. The dashboard, scripts and client systems all go through here.

The API never runs research itself: POST /runs validates the config and queues it,
and the workers execute it. That keeps the API fast and horizontally scalable.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import Engine, text

import qrp
from qrp import registry
from qrp.artefacts import ArtifactStore
from qrp.config import ProjectConfig
from qrp.pipeline import submit_run
from qrp.settings import get_settings
from qrp.storage import repository as repo
from qrp.storage.db import get_engine, init_db


def create_app(engine: Engine | None = None, store: ArtifactStore | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.engine = engine or get_engine()
        app.state.store = store or ArtifactStore(get_settings().artifact_root)
        init_db(app.state.engine)
        yield

    api = FastAPI(
        title="QRP API",
        version=qrp.__version__,
        description="Submit research runs and fetch their results, gates and reports.",
        lifespan=lifespan,
    )

    @api.get("/health")
    def health(request: Request) -> dict:
        try:
            with request.app.state.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            db = "ok"
        except Exception as exc:  # report, don't crash: this is what probes read
            db = f"error: {type(exc).__name__}"
        return {
            "status": "ok" if db == "ok" else "degraded",
            "database": db,
            "version": qrp.__version__,
        }

    @api.get("/plugins")
    def plugins() -> dict:
        return {"sources": registry.available("sources"), "models": registry.available("models")}

    @api.post("/runs", status_code=202)
    def create_run(cfg: ProjectConfig, request: Request) -> dict:
        if cfg.data.source not in registry.available("sources"):
            raise HTTPException(422, f"Unknown data source '{cfg.data.source}'")
        if cfg.model.name not in registry.available("models"):
            raise HTTPException(422, f"Unknown model '{cfg.model.name}'")
        run_id = submit_run(request.app.state.engine, cfg)
        return {"run_id": run_id, "status": "queued", "config_hash": cfg.config_hash()}

    @api.get("/runs")
    def list_runs(request: Request, limit: int = 50) -> list[dict]:
        return repo.list_runs(request.app.state.engine, min(limit, 500))

    @api.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict:
        run = repo.get_run(request.app.state.engine, run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        return run

    @api.get("/runs/{run_id}/reports/{name}")
    def get_report(run_id: str, name: str, request: Request) -> FileResponse:
        # Only artefacts registered for this run are served: no path traversal.
        uri = repo.get_artefact_uri(request.app.state.engine, run_id, name)
        if uri is None:
            raise HTTPException(404, "Artefact not found for this run")
        return FileResponse(
            request.app.state.store.path(uri), filename=name, content_disposition_type="inline"
        )

    return api


app = create_app()
