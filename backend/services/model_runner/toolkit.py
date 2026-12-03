"""Factor evaluation owned by the platform, applied identically to every model.

Forward returns are computed here, never inside a model, so look-ahead handling in the
evaluation lives in one place.
"""

import numpy as np
import pandas as pd


def forward_returns(rets: pd.DataFrame, dates: pd.Index) -> pd.DataFrame:
    """Return earned from each rebalance date to the next one."""
    growth = (1.0 + rets.fillna(0.0)).cumprod().loc[dates]
    return growth.shift(-1) / growth - 1.0


def rank_ic(signals: pd.DataFrame, fwd: pd.DataFrame) -> pd.Series:
    """Per date: rank correlation between the scores and the returns that followed."""
    return signals.corrwith(fwd, axis=1, method="spearman").dropna()


def ic_summary(ic: pd.Series) -> dict:
    n = len(ic)
    mean, std = float(ic.mean()), float(ic.std())
    return {"ic_mean": mean, "ic_std": std,
            "ic_tstat": mean / std * np.sqrt(n) if n > 1 and std > 0 else float("nan"),
            "ic_hit_rate": float((ic > 0).mean()), "periods": n}


def quantile_returns(signals: pd.DataFrame, fwd: pd.DataFrame, q: int) -> pd.DataFrame:
    """Mean next-period return of each signal bucket (1 = lowest scores, q = highest)."""
    buckets = np.ceil(signals.rank(axis=1, pct=True) * q).clip(1, q)
    long = pd.concat({"bucket": buckets.stack(future_stack=True),
                      "fwd": fwd.stack(future_stack=True)}, axis=1).dropna()
    table = long.groupby([long.index.get_level_values(0), "bucket"])["fwd"].mean().unstack()
    table.columns = [f"Q{int(c)}" for c in table.columns]
    return table


def rank_autocorr(signals: pd.DataFrame) -> float:
    """Signal stability: how similar each date's ranking is to the previous one."""
    return float(signals.corrwith(signals.shift(1), axis=1, method="spearman").dropna().mean())


def coverage(signals: pd.DataFrame, n_instruments: int) -> float:
    """Worst-case share of instruments with a score on any rebalance date."""
    return float((signals.notna().sum(axis=1) / n_instruments).min())


def lookahead_ok(model, rets: pd.DataFrame, params: dict) -> bool:
    """Scramble all data after a cut-off and recompute. If any earlier score changes, the
    model used future data."""
    cutoff = rets.index[len(rets) * 2 // 3]
    scrambled = rets.copy()
    after = scrambled.index > cutoff
    scrambled.loc[after] = np.random.default_rng(0).normal(0, 0.05, scrambled.loc[after].shape)
    a = model.compute_signals(rets, **params)
    b = model.compute_signals(scrambled, **params)
    a, b = a.loc[a.index <= cutoff], b.loc[b.index <= cutoff]
    return a.shape == b.shape and np.allclose(a.to_numpy(), b.to_numpy(), equal_nan=True)
