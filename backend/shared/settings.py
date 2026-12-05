"""Settings, read from the environment and an optional .env file at the repository root.

Each infrastructure piece has a production-like backend and a local stand-in. Setting the
URL switches to the real one; leaving it empty uses the stand-in, so the platform also runs
with only Python and Node:

    AMQP_URL       RabbitMQ                  else  a SQLite job table (data/broker.sqlite)
    DATABASE_URL   PostgreSQL                else  SQLite files, one per schema (data/db/)
    S3_ENDPOINT    S3 or MinIO               else  a local folder (data/lake/)
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # repository root
BACKEND = ROOT / "backend"


def _load_env_file() -> None:
    env_file = ROOT / ".env"
    if os.getenv("NO_DOTENV") or not env_file.exists():  # model sandboxes never read .env
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_env_file()

DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT / "data"))).resolve()
MODELS_DIR = Path(os.getenv("MODELS_DIR", str(ROOT / "models"))).resolve()
GOLDEN_DIR = Path(os.getenv("GOLDEN_DIR", str(ROOT / "tests" / "golden"))).resolve()

AMQP_URL = os.getenv("AMQP_URL", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
DB_ROLE = os.getenv("DB_ROLE", "")  # which database role this service logs in as
DB_ROLE_PASSWORD = os.getenv("DB_ROLE_PASSWORD", "local-only")

S3_ENDPOINT = os.getenv("S3_ENDPOINT", "")
S3_BUCKET = os.getenv("S3_BUCKET", "alphanorm")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "")
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "")
S3_REGION = os.getenv("S3_REGION", "us-east-1")

API_PORT = int(os.getenv("API_PORT", "8000"))
REFRESH_AT = os.getenv("REFRESH_AT", "07:00")  # daily refresh, weekdays
REFRESH_TZ = os.getenv("REFRESH_TZ", "Asia/Singapore")
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "0.5"))
MAX_ATTEMPTS = 3  # a job is tried three times, then parked in <queue>.dead

DATA_DIR.mkdir(parents=True, exist_ok=True)


def backends() -> dict:
    return {"broker": "rabbitmq" if AMQP_URL else "local (SQLite job table)",
            "database": "postgresql" if DATABASE_URL else "local (SQLite)",
            "storage": f"s3 ({S3_ENDPOINT})" if S3_ENDPOINT else f"local ({DATA_DIR / 'lake'})"}
