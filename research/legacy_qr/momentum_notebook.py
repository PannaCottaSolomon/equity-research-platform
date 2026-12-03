"""12-1 momentum factor research, as written by the research team (notebook style).

Deliberately left as research code: module-level constants, no logging, no I/O
abstraction. The platform wraps it rather than rewriting it.

    python -m legacy_qr.momentum_notebook tests/golden/prices.parquet
"""

from __future__ import annotations

import pandas as pd

LOOKBACK = 252  # ~12 months of trading days
SKIP = 21  # skip the most recent month (short-term reversal)
WINSOR = (0.01, 0.99)


def to_returns(prices_long: pd.DataFrame) -> pd.DataFrame:
    px = prices_long.pivot(index="date", columns="ticker", values="adj_close").sort_index()
    return px.pct_change(fill_method=None)


def winsorise(rets: pd.DataFrame, lower: float = WINSOR[0], upper: float = WINSOR[1]):
    lo = rets.quantile(lower, axis=1)
    hi = rets.quantile(upper, axis=1)
    return rets.clip(lower=lo, upper=hi, axis=0)


def momentum_signal(rets: pd.DataFrame, lookback: int = LOOKBACK, skip: int = SKIP):
    growth = (1.0 + rets.fillna(0.0)).cumprod()
    sig = growth.shift(skip) / growth.shift(lookback) - 1.0
    month_end = sig.groupby(sig.index.to_period("M")).tail(1).index
    return sig.loc[month_end].dropna(how="all")


def forward_returns(rets: pd.DataFrame, dates: pd.Index) -> pd.DataFrame:
    growth = (1.0 + rets.fillna(0.0)).cumprod()
    g = growth.loc[dates]
    return g.shift(-1) / g - 1.0


def rank_ic(signal: pd.DataFrame, fwd: pd.DataFrame) -> pd.Series:
    return signal.corrwith(fwd, axis=1, method="spearman").dropna()


if __name__ == "__main__":
    import sys

    prices = pd.read_parquet(sys.argv[1])
    r = winsorise(to_returns(prices))
    s = momentum_signal(r)
    ic = rank_ic(s, forward_returns(r, s.index))
    t = ic.mean() / ic.std() * len(ic) ** 0.5
    print(f"mean IC {ic.mean():.4f}  t-stat {t:.2f}  n={len(ic)}")
