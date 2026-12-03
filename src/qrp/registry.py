"""Plugin discovery through Python entry points.

A quant team ships a model in its own package and declares, in that package's
pyproject.toml:

    [project.entry-points."qrp.models"]
    my_value_factor = "alphanorm_models.value:ValueFactor"

After `pip install`, the platform lists and runs it. No platform release is needed.
"""

from __future__ import annotations

from functools import cache
from importlib.metadata import EntryPoint, entry_points
from typing import Literal

from qrp.contracts import DataSource, ResearchModel

Kind = Literal["sources", "models"]
GROUPS: dict[str, str] = {"sources": "qrp.sources", "models": "qrp.models"}


@cache
def _entry_points(group: str) -> dict[str, EntryPoint]:
    return {ep.name: ep for ep in entry_points(group=group)}


def available(kind: Kind) -> list[str]:
    return sorted(_entry_points(GROUPS[kind]))


def _load(kind: Kind, name: str):
    eps = _entry_points(GROUPS[kind])
    if name not in eps:
        raise KeyError(f"Unknown {kind[:-1]} '{name}'. Installed: {sorted(eps)}")
    return eps[name].load()()


def get_source(name: str) -> DataSource:
    source = _load("sources", name)
    if not isinstance(source, DataSource):
        raise TypeError(f"Source '{name}' does not implement the DataSource contract")
    return source


def get_model(name: str) -> ResearchModel:
    model = _load("models", name)
    if not isinstance(model, ResearchModel):
        raise TypeError(f"Model '{name}' does not implement the ResearchModel contract")
    return model
