from __future__ import annotations

import math

from qrp.config import GateConfig
from qrp.pipeline import execute_run, submit_run
from qrp.storage import repository as repo
from qrp.validation.gates import evaluate


def _gate(**kw) -> GateConfig:
    base = {"id": "g", "metric": "s.m", "op": ">=", "threshold": 1.0, "severity": "block"}
    return GateConfig(**{**base, **kw})


def test_outcomes():
    assert evaluate(_gate(), {"s.m": 2.0}).outcome == "pass"
    assert evaluate(_gate(), {"s.m": 0.5}).outcome == "fail"
    assert evaluate(_gate(severity="warn"), {"s.m": 0.5}).outcome == "warn"
    assert evaluate(_gate(op="<="), {"s.m": 0.5}).outcome == "pass"


def test_metric_not_yet_available_returns_none():
    assert evaluate(_gate(), {"other.metric": 1.0}) is None


def test_nan_never_passes():
    result = evaluate(_gate(severity="warn"), {"s.m": math.nan})
    assert result.outcome == "warn" and result.value is None


def test_blocking_gate_stops_the_run_but_still_reports(engine, store, demo_config):
    demo_config.gates = [
        _gate(id="impossible_coverage", metric="ingest.coverage_ratio", threshold=1.01),
        _gate(id="ic", metric="analytics.ic_tstat", threshold=2.0, severity="warn"),
    ]
    run_id = submit_run(engine, demo_config, status="running")
    manifest = execute_run(engine, store, run_id, demo_config)

    assert manifest["status"] == "blocked"
    assert [s["stage"] for s in manifest["stages"]] == ["ingest"]  # stopped after a, b
    outcomes = {g["gate_id"]: g["outcome"] for g in repo.get_run(engine, run_id)["gates"]}
    assert outcomes == {"impossible_coverage": "fail", "ic": "not_evaluated"}
    # A blocked run still explains itself: validation report, project report, manifest.
    for name in ("validation.html", "project_report.html", "manifest.json"):
        assert store.exists(manifest["artefacts"][name])
