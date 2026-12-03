"""Data quality business logic: describe the data, clean it, describe it again.

Winsorisation caps extreme values at a percentile instead of deleting them. Two methods:
- time_series: each instrument is capped at percentiles of its OWN PAST returns
  (expanding window, shifted one day), so no future data is used. Suits small universes.
- cross_section: each date is capped at that date's percentiles across instruments.
  Suits large universes (hundreds of stocks); with ten instruments it would clip the
  top and bottom name nearly every day.
"""

import numpy as np
import pandas as pd


def wide_returns(prices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    px = prices.pivot(index="date", columns="ticker", values="adj_close").sort_index()
    px.index = pd.to_datetime(px.index)
    return px, px.pct_change(fill_method=None)  # a missing price stays a missing return


def _num(x) -> float | None:
    return None if x is None or pd.isna(x) else float(x)


def profile(rets: pd.DataFrame) -> dict:
    """Descriptive statistics overall and per instrument (steps c and e)."""
    body = rets.iloc[1:]
    values = body.stack(future_stack=True).dropna()
    q = values.quantile([0.01, 0.5, 0.99]) if len(values) else pd.Series(np.nan, [0.01, 0.5, 0.99])
    summary = {"count": int(values.size), "mean": _num(values.mean()), "std": _num(values.std()),
               "skew": _num(values.skew()), "kurtosis": _num(values.kurt()),
               "min": _num(values.min()), "p01": _num(q.loc[0.01]), "median": _num(q.loc[0.5]),
               "p99": _num(q.loc[0.99]), "max": _num(values.max()),
               "missing_share": _num(body.isna().to_numpy().mean())}
    by_ticker = [{"ticker": t, "obs": int(body[t].count()), "mean": _num(body[t].mean()),
                  "std": _num(body[t].std()), "min": _num(body[t].min()),
                  "max": _num(body[t].max()), "missing_share": _num(body[t].isna().mean())}
                 for t in body.columns]
    period = {"start": str(rets.index.min().date()), "end": str(rets.index.max().date()),
              "days": int(len(rets))}
    return {"summary": summary, "by_ticker": by_ticker, "period": period}


def _winsorise(rets: pd.DataFrame, method: str, lower: float, upper: float):
    if method == "cross_section":
        lo = rets.quantile(lower, axis=1).to_numpy()[:, None]
        hi = rets.quantile(upper, axis=1).to_numpy()[:, None]
    elif method == "time_series":
        expanding = rets.expanding(min_periods=252)
        lo = expanding.quantile(lower).shift(1).to_numpy()  # yesterday's view: no look-ahead
        hi = expanding.quantile(upper).shift(1).to_numpy()
    else:
        return rets, 0
    x = rets.to_numpy()
    capped = np.where(~np.isnan(lo) & (x < lo), lo, x)
    capped = np.where(~np.isnan(hi) & (capped > hi), hi, capped)
    changed = ~np.isnan(x) & (capped != x)
    return pd.DataFrame(capped, index=rets.index, columns=rets.columns), int(changed.sum())


def cleanse(prices: pd.DataFrame, s: dict) -> tuple[pd.DataFrame, dict]:
    """Apply the project's cleansing rules in order (step d). Returns clean returns + report."""
    px, raw = wide_returns(prices)
    missing = px.isna().mean()
    dropped = missing[missing > s["max_missing_ratio"]]
    rets = raw.drop(columns=dropped.index)

    jumps = (rets.abs() > s["jump_threshold"]).stack(future_stack=True)  # flagged, not removed
    jumps = jumps[jumps]
    clean, n_clipped = _winsorise(rets, s["winsor_method"], s["winsor_lower"], s["winsor_upper"])

    body = rets.iloc[1:]
    n_obs = int(body.notna().to_numpy().sum())
    diff = (clean - rets).abs().stack(future_stack=True).dropna()
    largest = diff[diff > 0].sort_values(ascending=False).head(10)
    report = {
        "dropped": [{"ticker": t, "missing_share": float(m)} for t, m in dropped.items()],
        "clipped_count": n_clipped,
        "clipped_share": n_clipped / n_obs if n_obs else 0.0,
        "jumps_flagged": [{"date": str(d.date()), "ticker": t, "return": float(rets.at[d, t])}
                          for d, t in jumps.index[:20]],
        "largest_changes": [{"date": str(d.date()), "ticker": t, "before": float(rets.at[d, t]),
                             "after": float(clean.at[d, t])} for d, t in largest.index],
    }
    return clean, report


def metrics(clean: pd.DataFrame, report: dict) -> dict:
    return {"missing_share": float(clean.iloc[1:].isna().to_numpy().mean()),
            "clipped_share": report["clipped_share"], "dropped_count": len(report["dropped"]),
            "jumps_flagged": len(report["jumps_flagged"]), "instruments": clean.shape[1]}
