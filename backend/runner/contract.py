"""The data contract: one YAML file per model version that says what the model needs and
what it promises to return. The platform reads it to feed, run and judge the model.

    model: reversal_1m                 # name, lowercase with underscores
    version: 1.0.0                     # never reused; a change is a new version
    mode: notebook                     # function | notebook
    entrypoint: models/reversal_1m/reversal_1m.ipynb   # or models/<name>/model.py:ClassName
    author: quant
    universe: us_large_cap
    filters: {min_price: 5, min_adv_usd: 1000000}
    frequency: monthly                 # daily | weekly | monthly rebalance
    lookback_days: 63                  # trading days of history needed for one date
    features: [ret_1d@v1]              # from the feature catalogue, with versions
    horizon_days: 21                   # how far ahead the score is meant to predict
    parameters:
      window: {type: int, default: 21, min: 5, max: 63}
    golden_output: tests/golden/reversal_1m/expected.parquet
    output: alpha_vector@v1
"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from shared.catalogue import CATALOGUE
from shared.settings import MODELS_DIR

REPO = MODELS_DIR.parent  # paths in contracts are relative to the repository root
FREQUENCIES = ("daily", "weekly", "monthly")
NAME = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass
class Contract:
    model: str
    version: str
    mode: str
    entrypoint: str
    author: str = "unknown"
    description: str = ""
    universe: str = ""
    filters: dict = field(default_factory=dict)
    frequency: str = "monthly"
    lookback_days: int = 21
    features: list = field(default_factory=list)
    horizon_days: int = 21
    parameters: dict = field(default_factory=dict)
    golden_output: str = ""
    output: str = "alpha_vector@v1"

    @property
    def ref(self) -> str:
        return f"{self.model}@{self.version}"

    @classmethod
    def from_dict(cls, data: dict) -> "Contract":
        known = set(cls.__dataclass_fields__)
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown contract fields: {sorted(unknown)}")
        data = dict(data)
        data["version"] = str(data.get("version", ""))
        return cls(**data)

    @classmethod
    def load(cls, folder: Path) -> "Contract":
        return cls.from_dict(yaml.safe_load((Path(folder) / "contract.yaml").read_text(encoding="utf-8")))

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.to_dict(), sort_keys=False)

    def defaults(self) -> dict:
        return {k: spec["default"] for k, spec in self.parameters.items()}

    def validate_params(self, params: dict | None) -> dict:
        """The contract's defaults, overridden by `params`, each within its declared range."""
        out = self.defaults()
        for name, value in (params or {}).items():
            spec = self.parameters.get(name)
            if spec is None:
                raise ValueError(f"{self.model} has no parameter '{name}'")
            value = int(value) if spec.get("type") == "int" else float(value)
            if not spec["min"] <= value <= spec["max"]:
                raise ValueError(f"{name}={value} is outside {spec['min']}..{spec['max']}")
            out[name] = value
        return out

    def problems(self, universes: list[str] | None = None) -> list[str]:
        """Everything wrong with the contract, checked against the feature catalogue."""
        found = []
        if not NAME.match(self.model or ""):
            found.append("model: use 3-41 lowercase letters, digits or underscores")
        if not VERSION.match(self.version):
            found.append("version: use MAJOR.MINOR.PATCH, e.g. 1.0.0")
        if self.mode not in ("function", "notebook"):
            found.append("mode: must be 'function' or 'notebook'")
        elif self.mode == "function" and not re.match(r"^.+\.py:\w+$", self.entrypoint or ""):
            found.append("entrypoint: function mode needs 'path/to/file.py:ClassName'")
        elif self.mode == "notebook" and not (self.entrypoint or "").endswith(".ipynb"):
            found.append("entrypoint: notebook mode needs a .ipynb file")
        if self.frequency not in FREQUENCIES:
            found.append(f"frequency: one of {', '.join(FREQUENCIES)}")
        if not self.features:
            found.append("features: list at least one feature, e.g. ret_1d@v1")
        for f in self.features:
            if f not in CATALOGUE:
                found.append(f"features: '{f}' is not in the catalogue ({', '.join(CATALOGUE)})")
        if universes is not None and self.universe not in universes:
            found.append(f"universe: '{self.universe}' does not exist ({', '.join(universes)})")
        if int(self.lookback_days) < 1:
            found.append("lookback_days: must be at least 1")
        for name, spec in self.parameters.items():
            missing = {"type", "default", "min", "max"} - set(spec)
            if missing:
                found.append(f"parameters.{name}: needs {sorted(missing)}")
            elif not spec["min"] <= spec["default"] <= spec["max"]:
                found.append(f"parameters.{name}: default {spec['default']} is outside {spec['min']}..{spec['max']}")
        if self.output != "alpha_vector@v1":
            found.append("output: must be alpha_vector@v1")
        return found


def model_files(folder: Path) -> list[Path]:
    return sorted(p for p in Path(folder).rglob("*") if p.is_file()
                  and "__pycache__" not in p.parts and ".ipynb_checkpoints" not in p.parts)


def digest(folder: Path) -> str:
    """sha256 over the model folder's files: the local stand-in for an image digest."""
    h = hashlib.sha256()
    for path in model_files(folder):
        h.update(path.relative_to(folder).as_posix().encode())
        h.update(path.read_bytes())
    return "sha256:" + h.hexdigest()
