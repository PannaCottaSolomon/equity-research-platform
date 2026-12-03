"""Descriptive statistics for a date x security panel (steps c and e)."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class PanelStats:
    summary: pd.DataFrame  # one row: overall distribution
    by_date: pd.DataFrame  # cross-sectional mean / std / count per date
    by_security: pd.DataFrame  # time-series stats per security


def describe_panel(wide: pd.DataFrame, label: str = "value") -> PanelStats:
    body = wide.iloc[1:] if len(wide) > 1 else wide  # first row of returns is structurally NaN
    values = body.stack(future_stack=True).dropna()
    q = values.quantile([0.01, 0.5, 0.99])
    summary = pd.DataFrame(
        {
            "count": [values.size],
            "mean": [values.mean()],
            "std": [values.std()],
            "skew": [values.skew()],
            "kurtosis": [values.kurt()],
            "min": [values.min()],
            "p01": [q.loc[0.01]],
            "median": [q.loc[0.5]],
            "p99": [q.loc[0.99]],
            "max": [values.max()],
            "missing_share": [float(body.isna().to_numpy().mean())],
        },
        index=[label],
    )
    by_date = pd.DataFrame(
        {"cs_mean": body.mean(axis=1), "cs_std": body.std(axis=1), "count": body.count(axis=1)}
    )
    by_security = pd.DataFrame(
        {
            "mean": body.mean(),
            "std": body.std(),
            "min": body.min(),
            "max": body.max(),
            "missing_share": body.isna().mean(),
        }
    )
    return PanelStats(summary=summary, by_date=by_date, by_security=by_security)
