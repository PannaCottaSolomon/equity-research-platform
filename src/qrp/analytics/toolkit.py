"""Factor toolkit owned by the platform, applied identically to every model's signals.

Forward returns are computed here, not inside models, so look-ahead handling lives in
one tested place and every model gets the same analytics report.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def forward_returns(returns: pd.DataFrame, dates: pd.Index) -> pd.DataFrame:
    """Compounded return from each rebalance date to the next one."""
    growth = (1.0 + returns.fillna(0.0)).cumprod()
    g = growth.loc[dates]
    return g.shift(-1) / g - 1.0


def rank_ic(signal: pd.DataFrame, fwd: pd.DataFrame) -> pd.Series:
    """Spearman rank correlation between the signal and forward returns, per date."""
    return signal.corrwith(fwd, axis=1, method="spearman").dropna().rename("rank_ic")


def ic_summary(ic: pd.Series) -> dict[str, float]:
    n = int(ic.size)
    std = float(ic.std()) if n > 1 else float("nan")
    mean = float(ic.mean()) if n else float("nan")
    return {
        "ic_mean": mean,
        "ic_std": std,
        "ic_tstat": mean / std * np.sqrt(n) if n > 1 and std > 0 else float("nan"),
        "ic_hit_rate": float((ic > 0).mean()) if n else float("nan"),
        "n_periods": float(n),
    }


def quantile_buckets(signal: pd.DataFrame, q: int) -> pd.DataFrame:
    """1 = lowest signal ... q = highest, per date."""
    pct = signal.rank(axis=1, pct=True)
    return np.ceil(pct * q).clip(1, q)


def quantile_returns(signal: pd.DataFrame, fwd: pd.DataFrame, q: int) -> pd.DataFrame:
    """Mean forward return per quantile per date (equal-weighted)."""
    buckets = quantile_buckets(signal, q).stack(future_stack=True).dropna().rename("quantile")
    fwd_long = fwd.stack(future_stack=True).dropna().rename("fwd")
    stacked = pd.concat([buckets, fwd_long], axis=1, join="inner")
    table = stacked.groupby([stacked.index.get_level_values(0), "quantile"])["fwd"].mean()
    out = table.unstack("quantile").sort_index()
    out.columns = [f"Q{int(c)}" for c in out.columns]
    out.index.name = "date"
    return out


def rank_autocorrelation(signal: pd.DataFrame) -> float:
    """Signal stability: rank correlation of each date's signal with the previous date's."""
    ac = signal.corrwith(signal.shift(1), axis=1, method="spearman").dropna()
    return float(ac.mean()) if ac.size else float("nan")


def top_quantile_turnover(signal: pd.DataFrame, q: int) -> float:
    """Average share of top-quantile names replaced at each rebalance."""
    top = quantile_buckets(signal, q) == q
    prev = top.shift(1, fill_value=False).astype(bool)
    replaced = (top & ~prev).sum(axis=1).iloc[1:]
    size = top.sum(axis=1).iloc[1:].replace(0, np.nan)
    return float((replaced / size).mean())


def signal_coverage(signal: pd.DataFrame, universe_size: int) -> float:
    """Worst-case share of the universe with a valid signal on any rebalance date."""
    if signal.empty or universe_size == 0:
        return 0.0
    return float((signal.notna().sum(axis=1) / universe_size).min())
