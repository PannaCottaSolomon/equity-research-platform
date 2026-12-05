"""The feature catalogue and the cleansing rules, shared by the Features service and the
model sandbox (which builds golden inputs with exactly the same code).

A feature has a name and a version, e.g. ret_1d@v1. A version never changes once published:
a new formula is a new version, so old runs stay reproducible. Models list the features they
need in their contract; the platform computes them, models never read raw prices.

Cleansing (applied to ret_1d before anything else uses it):
    missing rule   drop a security whose share of missing days, counted only while it was a
                   universe member, is above max_missing_ratio
    jump flags     returns larger than jump_threshold are flagged for review (not removed)
    winsorise      cap extremes at percentiles. time_series: each security against its OWN
                   PAST returns (expanding window, shifted a day: no look-ahead). cross_section:
                   each date against that date's securities (suits large universes).
"""

import hashlib
import json

import numpy as np
import pandas as pd

CATALOGUE = {
    "ret_1d@v1": {"description": "Daily total return: (close + dividend) / previous close - 1, after cleansing.",
                  "unit": "return", "lookback_days": 1},
    "close@v1": {"description": "Closing price, adjusted for splits but not for dividends.", "unit": "price", "lookback_days": 0},
    "adv_usd_20d@v1": {"description": "Average daily traded value (close x volume) over 20 days.",
                       "unit": "USD", "lookback_days": 20},
    "vol_63d@v1": {"description": "Annualised volatility of ret_1d over 63 days (about 3 months).",
                   "unit": "return", "lookback_days": 63},
}

DEFAULT_CLEANSING = {"max_missing_ratio": 0.10, "winsor_method": "time_series",
                     "winsor_lower": 0.001, "winsor_upper": 0.999, "jump_threshold": 0.25}


def cleansing_hash(cleansing: dict) -> str:
    return hashlib.sha256(json.dumps(cleansing, sort_keys=True).encode()).hexdigest()[:8]


def _num(x) -> float | None:
    return None if x is None or pd.isna(x) else float(x)


def wide(prices: pd.DataFrame, column: str) -> pd.DataFrame:
    out = prices.pivot(index="date", columns="security_id", values=column).sort_index()
    out.index = pd.to_datetime(out.index)
    return out


def raw_returns(prices: pd.DataFrame) -> pd.DataFrame:
    close, dividend = wide(prices, "close"), wide(prices, "dividend").fillna(0.0)
    return (close + dividend) / close.shift(1) - 1.0  # a missing price stays a missing return


def member_mask(index: pd.DatetimeIndex, columns, members: pd.DataFrame) -> pd.DataFrame:
    """True where a security was a universe member on that date."""
    mask = pd.DataFrame(False, index=index, columns=columns)
    for row in members.itertuples():
        if row.security_id in mask.columns:
            end = row.valid_to if pd.notna(row.valid_to) else index.max()
            mask.loc[(index >= pd.Timestamp(row.valid_from)) & (index <= pd.Timestamp(end)),
                     row.security_id] = True
    return mask


def profile(rets: pd.DataFrame, mask: pd.DataFrame | None = None, names: dict | None = None) -> dict:
    """Descriptive statistics overall and per security."""
    body = rets.iloc[1:]
    inside = mask.iloc[1:] if mask is not None else body.notna() | True
    values = body.where(inside).stack(future_stack=True).dropna()
    q = values.quantile([0.01, 0.5, 0.99]) if len(values) else pd.Series(np.nan, [0.01, 0.5, 0.99])
    missing = (body.isna() & inside).sum() / inside.sum().replace(0, np.nan)
    summary = {"count": int(values.size), "mean": _num(values.mean()), "std": _num(values.std()),
               "skew": _num(values.skew()), "kurtosis": _num(values.kurt()),
               "min": _num(values.min()), "p01": _num(q.loc[0.01]), "median": _num(q.loc[0.5]),
               "p99": _num(q.loc[0.99]), "max": _num(values.max()),
               "missing_share": _num((body.isna() & inside).to_numpy().sum() / max(inside.to_numpy().sum(), 1))}
    names = names or {}
    by_security = [{"security_id": s, "ticker": names.get(s, s), "obs": int(body[s].count()),
                    "mean": _num(body[s].mean()), "std": _num(body[s].std()),
                    "min": _num(body[s].min()), "max": _num(body[s].max()),
                    "missing_share": _num(missing.get(s))} for s in body.columns]
    period = {"start": str(rets.index.min().date()), "end": str(rets.index.max().date()),
              "days": int(len(rets))} if len(rets) else {}
    return {"summary": summary, "by_security": by_security, "period": period}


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


def cleanse(rets: pd.DataFrame, mask: pd.DataFrame, s: dict, names: dict) -> tuple[pd.DataFrame, dict]:
    inside = mask.iloc[1:]
    missing = (rets.iloc[1:].isna() & inside).sum() / inside.sum().replace(0, np.nan)
    dropped = missing[missing > s["max_missing_ratio"]]
    kept = rets.drop(columns=dropped.index)

    jumps = (kept.abs() > s["jump_threshold"]).stack(future_stack=True)
    jumps = jumps[jumps]
    clean, n_clipped = _winsorise(kept, s["winsor_method"], s["winsor_lower"], s["winsor_upper"])

    n_obs = int(kept.iloc[1:].notna().to_numpy().sum())
    diff = (clean - kept).abs().stack(future_stack=True).dropna()
    largest = diff[diff > 0].sort_values(ascending=False).head(10)
    report = {
        "dropped": [{"security_id": t, "ticker": names.get(t, t), "missing_share": float(m)}
                    for t, m in dropped.items()],
        "clipped_count": n_clipped,
        "clipped_share": n_clipped / n_obs if n_obs else 0.0,
        "jumps_flagged": [{"date": str(d.date()), "ticker": names.get(t, t), "return": float(kept.at[d, t])}
                          for d, t in jumps.index[:20]],
        "largest_changes": [{"date": str(d.date()), "ticker": names.get(t, t),
                             "before": float(kept.at[d, t]), "after": float(clean.at[d, t])}
                            for d, t in largest.index],
    }
    return clean, report


def build(prices: pd.DataFrame, members: pd.DataFrame, cleansing: dict) -> tuple[dict, dict]:
    """All catalogue features from point-in-time prices. Returns ({feature: wide frame}, report)."""
    names = dict(zip(prices["security_id"], prices["ticker"]))
    raw = raw_returns(prices)
    mask = member_mask(raw.index, raw.columns, members) if len(members) else raw.notna() | True
    ret, report = cleanse(raw, mask, cleansing, names)
    keep = list(ret.columns)
    close = wide(prices, "close")[keep]
    traded = (close * wide(prices, "volume")[keep])
    features = {
        "ret_1d@v1": ret,
        "close@v1": close,
        "adv_usd_20d@v1": traded.rolling(20, min_periods=15).mean(),
        "vol_63d@v1": ret.rolling(63, min_periods=50).std() * np.sqrt(252),
    }
    report["before"] = profile(raw, mask, names)
    report["after"] = profile(ret, mask[keep], names)
    report["metrics"] = {
        "missing_share": report["after"]["summary"]["missing_share"] or 0.0,
        "clipped_share": report["clipped_share"], "dropped_count": len(report["dropped"]),
        "jumps_flagged": len(report["jumps_flagged"]), "instruments": len(keep),
    }
    return features, report


def to_long(features: dict[str, pd.DataFrame], names: dict, wanted: list[str] | None = None) -> pd.DataFrame:
    """The table a model receives: one row per (date, security), one column per feature
    (named without the version, e.g. ret_1d)."""
    wanted = wanted or list(features)
    parts = {f.split("@")[0]: features[f].stack(future_stack=True) for f in wanted}
    out = pd.concat(parts, axis=1)
    out.index.names = ["date", "security_id"]
    out = out.reset_index()
    out.insert(2, "ticker", out["security_id"].map(names))
    return out.sort_values(["date", "security_id"]).reset_index(drop=True)
