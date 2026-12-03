"""Project configuration: one YAML file per client project, validated by Pydantic.

Changing a universe, a winsorisation limit or a gate threshold is a config change,
never a code change. The config hash goes into every run manifest.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class DataConfig(BaseModel):
    source: str = "synthetic"
    universe: list[str] = Field(default_factory=list)
    start: date
    end: date
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_dates(self) -> DataConfig:
        if self.end <= self.start:
            raise ValueError("data.end must be after data.start")
        return self


class WinsorConfig(BaseModel):
    lower: float = Field(0.01, ge=0.0, lt=0.5)
    upper: float = Field(0.99, gt=0.5, le=1.0)


class CleansingConfig(BaseModel):
    max_missing_ratio: float = Field(0.2, ge=0.0, le=1.0)
    winsorise: WinsorConfig | None = Field(default_factory=WinsorConfig)


class ModelConfig(BaseModel):
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class AnalyticsConfig(BaseModel):
    quantiles: int = Field(5, ge=2, le=20)


class GateConfig(BaseModel):
    id: str
    metric: str = Field(description="'<stage>.<metric>', e.g. 'ingest.coverage_ratio'")
    op: Literal[">=", "<=", ">", "<", "=="]
    threshold: float
    severity: Literal["block", "warn"] = "warn"
    description: str = ""


class ProjectConfig(BaseModel):
    project: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,62}$")
    description: str = ""
    data: DataConfig
    cleansing: CleansingConfig = Field(default_factory=CleansingConfig)
    model: ModelConfig
    analytics: AnalyticsConfig = Field(default_factory=AnalyticsConfig)
    gates: list[GateConfig] = Field(default_factory=list)

    def config_hash(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def load_config(path: str | Path) -> ProjectConfig:
    return ProjectConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
