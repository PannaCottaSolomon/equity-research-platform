"""Cleansing steps (step d), applied in a configured order.

Winsorisation is cross-sectional: each date is clipped at that date's own percentiles.
Clipping against percentiles of the full history would let future observations decide
how past values are treated - a quiet form of look-ahead bias.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

from qrp.config import CleansingConfig

try:  # optional C++ kernel, built from native/ (pip install ./native); same results
    import qrp_native
except ImportError:  # no compiler, or not installed: the pandas path below is used
    qrp_native = None

Engine = Literal["auto", "native", "python"]


def native_available() -> bool:
    """True when the C++ kernel is installed and not disabled with QRP_NATIVE=0."""
    return qrp_native is not None and os.getenv("QRP_NATIVE", "1") != "0"


@dataclass
class CleansingResult:
    returns_raw: pd.DataFrame
    returns_clean: pd.DataFrame
    dropped_securities: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)


def prices_wide(prices_long: pd.DataFrame, field_name: str = "adj_close") -> pd.DataFrame:
    return prices_long.pivot(index="date", columns="ticker", values=field_name).sort_index()


def returns_from_prices(px: pd.DataFrame) -> pd.DataFrame:
    # fill_method=None: a missing price stays a missing return, never a silent zero
    return px.pct_change(fill_method=None)


def drop_sparse_securities(px: pd.DataFrame, max_missing_ratio: float):
    missing = px.isna().mean()
    dropped = sorted(missing[missing > max_missing_ratio].index)
    return px.drop(columns=dropped), dropped


def winsorise_cross_section(
    rets: pd.DataFrame, lower: float, upper: float, engine: Engine = "auto"
):
    if engine == "native" or (engine == "auto" and native_available()):
        if qrp_native is None:
            raise RuntimeError("engine='native' requested but qrp_native is not installed")
        values, n_clipped = qrp_native.winsorise_rows(rets.to_numpy(dtype="float64"), lower, upper)
        return pd.DataFrame(values, index=rets.index, columns=rets.columns), int(n_clipped)

    lo = rets.quantile(lower, axis=1)
    hi = rets.quantile(upper, axis=1)
    clipped = rets.clip(lower=lo, upper=hi, axis=0)
    n_clipped = int(((clipped != rets) & rets.notna()).to_numpy().sum())
    return clipped, n_clipped


def cleanse(prices_long: pd.DataFrame, cfg: CleansingConfig) -> CleansingResult:
    px = prices_wide(prices_long)
    raw = returns_from_prices(px)
    kept, dropped = drop_sparse_securities(px, cfg.max_missing_ratio)
    rets = returns_from_prices(kept)

    n_clipped = 0
    if cfg.winsorise is not None:
        rets, n_clipped = winsorise_cross_section(rets, cfg.winsorise.lower, cfg.winsorise.upper)

    body = rets.iloc[1:]
    n_obs = int(body.notna().to_numpy().sum())
    metrics = {
        "securities_in": float(px.shape[1]),
        "securities_dropped": float(len(dropped)),
        "missing_share": float(body.isna().to_numpy().mean()) if body.size else 0.0,
        "clipped_share": n_clipped / n_obs if n_obs else 0.0,
        "suspect_jumps": float((raw.abs() > 0.5).to_numpy().sum()),
    }
    return CleansingResult(raw, rets, dropped, metrics)
