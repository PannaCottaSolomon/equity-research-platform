"""Model contract and registry.

The contract every model honours:
  input   cleaned daily returns: rows = trading dates, columns = instruments
  params  declared in the model's manifest (type, default, min, max)
  output  signals: rows = rebalance dates, columns = instruments, higher = more attractive
  rule    a signal dated t may only use data dated t or earlier

Adding a model = writing an adapter class like the two below and listing it in REGISTRY.
(The full design also allows notebooks run through papermill, and models in their own
containers; this skeleton shows the Python plugin mode.)
"""

import pandas as pd

from .quant_research import signals as research  # the quants' code, unchanged


class Momentum12_1:
    manifest = {
        "name": "momentum_12_1",
        "version": "1.0.0",
        "owner": "quant-team",
        "mode": "python",
        "description": "12-1 momentum: past 12-month return, skipping the latest month.",
        "parameters": {
            "lookback": {"type": "integer", "default": 252, "min": 63, "max": 756,
                         "description": "Look-back window in trading days"},
            "skip": {"type": "integer", "default": 21, "min": 0, "max": 63,
                     "description": "Most recent days to skip"},
        },
    }

    def compute_signals(self, returns: pd.DataFrame, lookback: int, skip: int) -> pd.DataFrame:
        return research.momentum_signal(returns, lookback=lookback, skip=skip)


class ShortTermReversal:
    manifest = {
        "name": "short_term_reversal",
        "version": "1.0.0",
        "owner": "quant-team",
        "mode": "python",
        "description": "Short-term reversal: last month's losers rank highest.",
        "parameters": {
            "window": {"type": "integer", "default": 21, "min": 5, "max": 63,
                       "description": "Window in trading days"},
        },
    }

    def compute_signals(self, returns: pd.DataFrame, window: int) -> pd.DataFrame:
        return research.reversal_signal(returns, window=window)


REGISTRY = {m.manifest["name"]: m for m in (Momentum12_1(), ShortTermReversal())}


def check_params(manifest: dict, params: dict) -> dict:
    """Fill defaults, cast types and enforce ranges declared in the manifest."""
    checked = {}
    for name, spec in manifest["parameters"].items():
        value = params.get(name, spec["default"])
        value = int(value) if spec["type"] == "integer" else float(value)
        if not spec["min"] <= value <= spec["max"]:
            raise ValueError(f"{name}={value} outside [{spec['min']}, {spec['max']}]")
        checked[name] = value
    unknown = set(params) - set(manifest["parameters"])
    if unknown:
        raise ValueError(f"Unknown parameters for {manifest['name']}: {sorted(unknown)}")
    return checked
