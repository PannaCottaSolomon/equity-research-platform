from __future__ import annotations

from fastapi.testclient import TestClient

from qrp.api.main import create_app
from qrp.worker import process_one


def test_submit_run_and_fetch_results(engine, store, demo_config):
    with TestClient(create_app(engine, store)) as client:
        assert client.get("/health").json()["database"] == "ok"
        plugins = client.get("/plugins").json()
        assert "legacy_momentum" in plugins["models"] and "synthetic" in plugins["sources"]

        r = client.post("/runs", json=demo_config.model_dump(mode="json"))
        assert r.status_code == 202
        run_id = r.json()["run_id"]

        process_one(engine, store, "api-test-worker")

        run = client.get(f"/runs/{run_id}").json()
        assert run["status"] == "succeeded"
        assert len(run["gates"]) == len(demo_config.gates)
        report = client.get(f"/runs/{run_id}/reports/project_report.html")
        assert report.status_code == 200 and "Project report" in report.text
        assert client.get(f"/runs/{run_id}/reports/..%2F..%2Fsecrets").status_code == 404


def test_rejects_unknown_plugins(engine, store, demo_config):
    bad = demo_config.model_dump(mode="json")
    bad["model"]["name"] = "does_not_exist"
    with TestClient(create_app(engine, store)) as client:
        assert client.post("/runs", json=bad).status_code == 422
