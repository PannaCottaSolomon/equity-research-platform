from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from qrp.artefacts import ArtifactStore
from qrp.config import ProjectConfig, load_config
from qrp.storage.db import make_engine, metadata

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).parent / "golden"


@pytest.fixture
def engine(tmp_path):
    """SQLite by default; set TEST_DATABASE_URL to run the same tests on PostgreSQL (CI)."""
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'qrp.db').as_posix()}"
    eng = make_engine(url)
    metadata.drop_all(eng)
    metadata.create_all(eng)
    yield eng
    metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def store(tmp_path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "artefacts")


@pytest.fixture
def demo_config() -> ProjectConfig:
    """The shipped demo config, shortened so the suite stays fast."""
    cfg = load_config(ROOT / "configs" / "demo_synthetic.yaml")
    cfg.data.start, cfg.data.end = date(2020, 1, 1), date(2023, 12, 29)
    cfg.data.params["n_securities"] = 30
    return cfg


@pytest.fixture
def golden_config(demo_config: ProjectConfig) -> ProjectConfig:
    """Pipeline settings that mirror the research code's own preprocessing exactly."""
    cfg = demo_config.model_copy(deep=True)
    cfg.project = "golden"
    cfg.data.source = "file"
    cfg.data.universe = []
    cfg.data.start, cfg.data.end = date(2019, 1, 1), date(2023, 12, 29)
    cfg.data.params = {"path": str(GOLDEN / "prices.parquet")}
    cfg.cleansing.max_missing_ratio = 1.0  # the notebook drops nothing
    cfg.gates = []
    return cfg
