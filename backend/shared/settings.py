"""Settings read from the environment (and an optional .env file at the repo root)."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_env_file() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_env_file()

DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT / "data"))).resolve()
DB_PATH = DATA_DIR / "platform.db"  # local stand-in for PostgreSQL
STORE_DIR = DATA_DIR / "store"  # local stand-in for the S3 data lake
API_PORT = int(os.getenv("API_PORT", "8000"))
REFRESH_AT = os.getenv("REFRESH_AT", "07:00")  # daily ingestion time, local clock, weekdays
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "0.5"))

STORE_DIR.mkdir(parents=True, exist_ok=True)
