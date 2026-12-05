"""Start every backend service as its own process, the way each runs as its own container
(Docker Compose) or Kubernetes deployment (production). Ctrl+C stops them all.

    python run_local.py

Each service logs in to the database as its own role (DB_ROLE), so with PostgreSQL it can
only write its own schema. Without DATABASE_URL / AMQP_URL / S3_ENDPOINT everything runs on
local stand-ins under data/.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

from shared import db
from shared.settings import API_PORT, backends

HERE = Path(__file__).parent
PY = sys.executable
SERVICES = {  # name: (command, database role)
    "research_api": ([PY, "-m", "uvicorn", "services.research_api.main:app", "--port", str(API_PORT),
                      "--log-level", "warning"], "research_api"),
    "orchestrator": ([PY, "-m", "services.orchestrator.main"], "orchestrator"),
    "ingestion": ([PY, "-m", "services.ingestion.main"], "reader"),
    "features": ([PY, "-m", "services.features.main"], "reader"),
    "model_runner": ([PY, "-m", "services.model_runner.main"], "reader"),
    "portfolio": ([PY, "-m", "services.portfolio.main"], "reader"),
    "validation": ([PY, "-m", "services.validation.main"], "validation"),
    "reporting": ([PY, "-m", "services.reporting.main"], "reporting"),
}


def start(name: str) -> subprocess.Popen:
    command, role = SERVICES[name]
    env = {**os.environ, "DB_ROLE": role, "PYTHONUNBUFFERED": "1"}
    return subprocess.Popen(command, cwd=HERE, env=env)


def main() -> None:
    db.migrate()  # create schemas, tables and roles once, before the services start
    for name, value in backends().items():
        print(f"  {name:9} {value}")
    procs = {name: start(name) for name in SERVICES}
    print(f"Started {len(procs)} services. API: http://localhost:{API_PORT}/docs  (Ctrl+C to stop)")
    try:
        while True:
            for name, proc in procs.items():
                if proc.poll() is not None:
                    print(f"[run_local] {name} exited with code {proc.returncode}; restarting")
                    procs[name] = start(name)
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        for proc in procs.values():
            proc.terminate()
        for proc in procs.values():
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
