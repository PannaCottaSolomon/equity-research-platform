"""Run manifest: what makes any result traceable to its data, code and config."""

from __future__ import annotations

import os
import platform
import secrets
import subprocess
from datetime import UTC, datetime
from functools import cache
from typing import Any

import qrp


def new_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


@cache
def _git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=3
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def code_version() -> dict[str, str]:
    # In the image, CI bakes GIT_SHA and IMAGE_TAG in at build time.
    return {
        "version": qrp.__version__,
        "git_sha": os.getenv("GIT_SHA") or _git_sha(),
        "image": os.getenv("IMAGE_TAG", "local"),
        "python": platform.python_version(),
        "kernels": _kernels(),
    }


def _kernels() -> str:
    """Which implementation computed the numbers: C++ (qrp_native) or pure Python."""
    from qrp.quality.cleansing import native_available, qrp_native

    return f"cpp {qrp_native.__version__}" if native_available() else "python"


def build_manifest(
    *,
    run_id: str,
    project: str,
    status: str,
    config: dict[str, Any],
    config_hash: str,
    snapshot: dict[str, Any] | None,
    plugins: dict[str, str],
    stages: list[dict[str, Any]],
    gates: list[dict[str, Any]],
    artefacts: dict[str, str],
    started_at: datetime,
    finished_at: datetime,
    error: str | None = None,
) -> dict[str, Any]:
    outcomes = [g["outcome"] for g in gates]
    return {
        "run_id": run_id,
        "project": project,
        "status": status,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "config_hash": config_hash,
        "data_snapshot": snapshot,
        "code": code_version(),
        "plugins": plugins,
        "gates": {k: outcomes.count(k) for k in ("pass", "warn", "fail", "not_evaluated")},
        "stages": stages,
        "artefacts": artefacts,
        "config": config,
        "error": error,
    }
