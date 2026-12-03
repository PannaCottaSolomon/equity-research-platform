"""End to end: workflow steps a to l on the demo config, plus the worker queue."""

from __future__ import annotations

import json

from sqlalchemy import func, select

from qrp.pipeline import submit_run
from qrp.storage import repository as repo
from qrp.storage.db import prices_daily
from qrp.worker import process_one


def test_full_workflow_via_queue(engine, store, demo_config):
    run_id = submit_run(engine, demo_config)  # queued, as the API does
    assert repo.get_run(engine, run_id)["status"] == "queued"

    assert process_one(engine, store, "test-worker") == run_id
    assert process_one(engine, store, "test-worker") is None  # queue drained

    run = repo.get_run(engine, run_id)
    assert run["status"] == "succeeded", run["error"]
    assert run["worker"] == "test-worker"
    assert [s["stage"] for s in run["stages"]] == [
        "ingest",
        "profile_raw",
        "cleanse",
        "profile_clean",
        "analytics",
    ]
    assert {g["outcome"] for g in run["gates"]} <= {"pass", "warn"}
    assert len(run["gates"]) == len(demo_config.gates)

    # b, l: data stored, every artefact registered and on disk
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(prices_daily)).scalar() > 20_000
    names = {a["name"] for a in run["artefacts"]}
    assert {
        "data_quality.html",
        "analytics.html",
        "validation.html",
        "project_report.html",
        "manifest.json",
        "signals.parquet",
        "returns_clean.parquet",
    } <= names
    for a in run["artefacts"]:
        assert store.exists(a["uri"]), a

    manifest = json.loads(store.path(run["manifest"]["artefacts"]["manifest.json"]).read_text())
    assert manifest["config_hash"] == demo_config.config_hash()
    assert manifest["data_snapshot"]["snapshot_id"] == run["snapshot_id"]
    assert manifest["plugins"] == {"source": "synthetic", "model": "legacy_momentum@0.3.0"}


def test_rerun_is_idempotent_and_snapshot_is_stable(engine, store, demo_config):
    ids = []
    for _ in range(2):
        run_id = submit_run(engine, demo_config)
        process_one(engine, store, "w")
        ids.append(repo.get_run(engine, run_id)["snapshot_id"])
    assert ids[0] == ids[1]  # same data -> same snapshot ID, upserts did not duplicate rows
