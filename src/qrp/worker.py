"""Worker: claims queued runs from PostgreSQL and executes them.

Scale out with `docker compose up --scale worker=N`: SKIP LOCKED hands each run to
exactly one worker, so no broker (Redis, RabbitMQ) is needed in v1.
"""

from __future__ import annotations

import os
import socket
import time

from sqlalchemy import Engine

from qrp.artefacts import ArtifactStore
from qrp.config import ProjectConfig
from qrp.logs import get_logger
from qrp.pipeline import execute_run
from qrp.storage import repository as repo

log = get_logger("qrp.worker")


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def process_one(engine: Engine, store: ArtifactStore, wid: str | None = None) -> str | None:
    """Run the oldest queued run, if any. Returns its run ID."""
    run_id = repo.claim_next_run(engine, wid or worker_id())
    if run_id is None:
        return None
    row = repo.get_run(engine, run_id)
    try:
        cfg = ProjectConfig.model_validate(row["config"])
    except Exception as exc:  # config was valid at submission; guard against schema drift
        repo.update_run(engine, run_id, status="failed", error=f"Invalid config: {exc}")
        return run_id
    execute_run(engine, store, run_id, cfg)
    return run_id


def run_forever(engine: Engine, store: ArtifactStore, poll_seconds: float = 2.0) -> None:
    wid = worker_id()
    log.info("worker started", extra={"extra_fields": {"worker": wid}})
    while True:
        if process_one(engine, store, wid) is None:
            time.sleep(poll_seconds)
