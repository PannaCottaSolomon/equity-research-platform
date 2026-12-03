"""Artefact store: every dataset and report a run produces, under one immutable key layout.

    snapshots/<source>/<snapshot_id>.parquet
    projects/<project>/runs/<run_id>/{data,reports}/...

This sample writes to a local directory (a Docker volume in Compose). In production
the same keys go to MinIO, S3 or Azure Blob through fsspec; only `ARTIFACT_ROOT`
changes (e.g. `s3://alphanorm-research`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd


class ArtifactStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError(f"Key escapes the artefact root: {key}")
        return p

    def _target(self, key: str) -> Path:
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def write_text(self, key: str, text: str) -> str:
        self._target(key).write_text(text, encoding="utf-8")
        return key

    def write_json(self, key: str, obj: Any) -> str:
        return self.write_text(key, json.dumps(obj, indent=2, default=str))

    def write_parquet(self, key: str, df: pd.DataFrame) -> str:
        df.to_parquet(self._target(key))
        return key

    def exists(self, key: str) -> bool:
        return self.path(key).exists()

    @staticmethod
    def run_prefix(project: str, run_id: str) -> str:
        return f"projects/{project}/runs/{run_id}"
