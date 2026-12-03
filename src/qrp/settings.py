"""Runtime settings, read from the environment (12-factor).

The same container image runs in development, QA, internal production and a client's
environment; only these variables (and secrets) differ between them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    home: Path
    database_url: str
    artifact_root: Path
    api_url: str
    log_level: str


def get_settings() -> Settings:
    home = Path(os.getenv("QRP_HOME", ".qrp")).resolve()
    return Settings(
        home=home,
        # PostgreSQL in Compose/production; SQLite for a zero-setup local run and unit tests.
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{(home / 'qrp.db').as_posix()}"),
        artifact_root=Path(os.getenv("ARTIFACT_ROOT", str(home / "artefacts"))).resolve(),
        api_url=os.getenv("API_URL", "http://localhost:8000"),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )
