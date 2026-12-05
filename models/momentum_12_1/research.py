"""The quants' research code, unchanged: 12-1 momentum.

Stocks that rose most over the past twelve months, skipping the most recent month (which
tends to reverse), are expected to keep outperforming.
"""

import numpy as np
import pandas as pd


def momentum_12_1(returns: pd.DataFrame, lookback_months: int = 12, skip_months: int = 1) -> pd.DataFrame:
    """returns: daily returns, rows = dates, columns = securities.
    Result: one row per month (its last trading day), the compounded return from
    `lookback_months` ago up to `skip_months` ago."""
    window = (lookback_months - skip_months) * 21
    past = np.log1p(returns).shift(skip_months * 21).rolling(window, min_periods=int(window * 0.8)).sum()
    month_ends = past.groupby(past.index.to_period("M")).tail(1)
    return np.expm1(month_ends)
