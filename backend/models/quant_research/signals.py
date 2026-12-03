"""Stand-in for the quant team's existing research code (as exported from a notebook).

The platform never edits this file. It calls these functions through the adapters in
models/registry.py, which is the whole integration.
"""

import pandas as pd

LOOKBACK = 252  # about 12 months of trading days
SKIP = 21  # skip the latest month (short-term reversal effect)


def _month_ends(frame: pd.DataFrame) -> pd.Index:
    return frame.groupby(frame.index.to_period("M")).tail(1).index


def momentum_signal(rets: pd.DataFrame, lookback: int = LOOKBACK, skip: int = SKIP) -> pd.DataFrame:
    """12-1 momentum: return from 12 months ago to 1 month ago, sampled at month ends."""
    growth = (1.0 + rets.fillna(0.0)).cumprod()
    sig = growth.shift(skip) / growth.shift(lookback) - 1.0
    sig = sig.where(rets.notna())  # no score for an instrument without data that day
    return sig.loc[_month_ends(sig)].dropna(how="all")


def reversal_signal(rets: pd.DataFrame, window: int = 21) -> pd.DataFrame:
    """Short-term reversal: last month's losers are expected to bounce back."""
    growth = (1.0 + rets.fillna(0.0)).cumprod()
    sig = -(growth / growth.shift(window) - 1.0)
    sig = sig.where(rets.notna())
    return sig.loc[_month_ends(sig)].dropna(how="all")
