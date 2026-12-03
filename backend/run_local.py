"""Start every backend service as its own process, the way they run as separate containers
in production. Ctrl+C stops them all.

    python run_local.py
"""

import subprocess
import sys
import time
from pathlib import Path

from shared import db
from shared.settings import API_PORT

HERE = Path(__file__).parent
SERVICES = {
    "research_api": [sys.executable, "-m", "uvicorn", "services.research_api.main:app",
                     "--port", str(API_PORT), "--log-level", "warning"],
    "orchestrator": [sys.executable, "-m", "services.orchestrator.main"],
    "ingestion": [sys.executable, "-m", "services.ingestion.main"],
    "data_quality": [sys.executable, "-m", "services.data_quality.main"],
    "model_runner": [sys.executable, "-m", "services.model_runner.main"],
    "validation": [sys.executable, "-m", "services.validation.main"],
    "reporting": [sys.executable, "-m", "services.reporting.main"],
}


def main() -> None:
    db.init()  # create tables once, before the services start
    procs = {name: subprocess.Popen(cmd, cwd=HERE) for name, cmd in SERVICES.items()}
    print(f"Started {len(procs)} services. API on http://localhost:{API_PORT}/docs  (Ctrl+C to stop)")
    try:
        while True:
            for name, proc in procs.items():
                if proc.poll() is not None:
                    print(f"[run_local] {name} exited with code {proc.returncode}; restarting")
                    procs[name] = subprocess.Popen(SERVICES[name], cwd=HERE)
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        for proc in procs.values():
            proc.terminate()
        for proc in procs.values():
            proc.wait(timeout=10)


if __name__ == "__main__":
    main()
