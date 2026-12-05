"""Model Runner service (QR modelling): starts one sandbox per model per run. It never runs
research code itself.

Queue: models.jobs.
    run    payload {model, version, digest, params, inputs, output}: start the sandbox
           (runner.run_model) and reply with its meta.json once it finishes
    check  payload {name, version}: the local stand-in for CI and the image registry. Run the
           contract, leakage and parity checks on models/<name>/, and if they pass, freeze the
           folder as the version's package under images/<name>@<version>/ with its digest

In production `run` starts a Kubernetes Job from the model's image (by digest), with no
network except S3 and no database credentials. Locally it starts a separate Python process
with a scrubbed environment: storage settings only, nothing for the database or the broker.
"""

import json
import os
import subprocess
import sys

from runner.contract import Contract, digest, model_files
from shared import broker, storage, worker
from shared.settings import BACKEND, MODELS_DIR

TIMEOUT_SECONDS = 1800
PASS_THROUGH = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA",
                "LOCALAPPDATA", "PROGRAMDATA", "LANG", "PYTHONIOENCODING",
                "DATA_DIR", "S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY", "S3_REGION")


def _sandbox_env(extra: dict) -> dict:
    env = {k: os.environ[k] for k in PASS_THROUGH if k in os.environ}
    env["PYTHONPATH"] = str(BACKEND)
    env["NO_DOTENV"] = "1"  # do not read .env (it may hold database or broker credentials)
    return {**env, **extra}


def _sandbox(module: str, args: list[str], env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", module, *args], cwd=BACKEND, env=_sandbox_env(env),
                          capture_output=True, text=True, timeout=TIMEOUT_SECONDS)


def run(payload: dict) -> dict:
    ref = f"{payload['model']}@{payload['version']}"
    done = _sandbox("runner.run_model", [], {
        "MODEL_REF": ref, "EXPECTED_DIGEST": payload["digest"], "INPUT_URI": payload["inputs"],
        "OUTPUT_URI": payload["output"], "PARAMS_JSON": json.dumps(payload.get("params") or {})})
    if done.returncode != 0:
        last = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no output"]
        raise RuntimeError(f"sandbox for {ref} exited with {done.returncode}: {last[0]}")
    meta = storage.get_json(f"{payload['output'].rstrip('/')}/meta.json")
    return {"model": payload["model"], "alpha": f"{payload['output'].rstrip('/')}/alpha.parquet", **meta}


def check(payload: dict) -> dict:
    folder = MODELS_DIR / payload["name"]
    contract = Contract.load(folder)
    if contract.version != payload["version"]:
        raise ValueError(f"models/{payload['name']} now holds version {contract.version}, not {payload['version']}")
    found = digest(folder)
    done = _sandbox("runner.check_model", [str(folder)],
                    {k: os.environ[k] for k in ("GOLDEN_DIR", "MODELS_DIR") if k in os.environ})
    try:
        report = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"check_model crashed: {(done.stderr or '').strip().splitlines()[-1:]}")
    if report["passed"]:
        for path in model_files(folder):  # freeze the checked files: the 'image'
            storage.put_bytes(f"images/{contract.ref}/{path.relative_to(folder).as_posix()}", path.read_bytes())
    broker.publish_event("model.checked", {"model": contract.model, "version": contract.version,
                                           "passed": report["passed"]})
    return {"name": contract.model, "version": contract.version, "digest": found, "checks": report}


if __name__ == "__main__":
    worker.run("model_runner", "models.jobs", {"run": run, "check": check})
