"""Multi-model and simulation service: evaluate each model, combine them, build a portfolio,
simulate it.

Queue: portfolio.jobs. Step `simulate`, payload {run_id, feature_set, models: [{model, alpha}],
settings: {quantiles, combine, construction, position_cap, lag_days, cost_bps, venue}}.

    Model Manager      per model: rank IC per rebalance date, IC decay, quantile returns, turnover
    Ensemble Combiner  one combined alpha: equal weights, or weights from each model's PAST IC
                       only (an expanding mean up to the previous date, so no look-ahead)
    Portfolio rules    long the top quantile, short the bottom (or long-only), equal weights,
                       each position capped
    PortfolioVenue     the facade every venue implements. BacktestVenue simulates the weights on
                       history with a trading lag and costs; IBKRPaperVenue is where paper
                       trading would plug in later, without changing anything above it

Forward returns are computed here, never in a model, so the timing rules live in one place.
Writes runs/<run>/analytics.json and runs/<run>/portfolio/{weights,daily}.parquet.
"""

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd

from shared import storage, worker

DECAY_HORIZONS = [1, 5, 10, 21, 42, 63]


# --- Model Manager ---------------------------------------------------------------------------
def forward_returns(ret: pd.DataFrame, dates: pd.DatetimeIndex, days: int) -> pd.DataFrame:
    """Compounded return from the close of each date over the next `days` trading days."""
    growth = (1.0 + ret.fillna(0.0)).cumprod()
    ahead = growth.shift(-days)
    out = (ahead / growth - 1.0).reindex(dates)
    return out.where(ahead.reindex(dates).notna())


def rank_ic(alpha: pd.DataFrame, fwd: pd.DataFrame) -> pd.Series:
    """Per date: rank correlation between the scores and the returns that followed."""
    return alpha.corrwith(fwd, axis=1, method="spearman").dropna()


def ic_summary(ic: pd.Series) -> dict:
    n, mean, std = len(ic), float(ic.mean()) if len(ic) else np.nan, float(ic.std()) if len(ic) > 1 else np.nan
    return {"ic_mean": mean, "ic_std": std,
            "ic_tstat": mean / std * np.sqrt(n) if n > 1 and std > 0 else None,
            "ic_hit_rate": float((ic > 0).mean()) if n else None, "periods": n}


def quantile_returns(alpha: pd.DataFrame, fwd: pd.DataFrame, q: int) -> list[dict]:
    """Mean next-period return of each score bucket (Q1 = lowest scores)."""
    buckets = np.ceil(alpha.rank(axis=1, pct=True) * q).clip(1, q)
    long = pd.concat({"bucket": buckets.stack(future_stack=True), "fwd": fwd.stack(future_stack=True)},
                     axis=1).dropna()
    means = long.groupby("bucket")["fwd"].mean()
    return [{"bucket": f"Q{int(b)}", "mean": float(m)} for b, m in means.items()]


def evaluate(alpha: pd.DataFrame, ret: pd.DataFrame, horizon: int, q: int) -> dict:
    dates = alpha.index
    fwd = forward_returns(ret, dates, horizon)
    ic = rank_ic(alpha, fwd[alpha.columns.intersection(fwd.columns)])
    decay = [{"days": h, "ic": float(rank_ic(alpha, forward_returns(ret, dates, h)).mean())}
             for h in DECAY_HORIZONS]
    return {**ic_summary(ic),
            "turnover_rank_autocorr": float(alpha.corrwith(alpha.shift(1), axis=1, method="spearman").mean()),
            "ic_series": [{"date": str(d.date()), "ic": float(v), "cumulative": float(c)}
                          for d, v, c in zip(ic.index, ic, ic.cumsum())],
            "ic_decay": decay, "quantiles": quantile_returns(alpha, fwd, q), "ic": ic}


# --- Ensemble Combiner -----------------------------------------------------------------------
def combine(alphas: dict[str, pd.DataFrame], ics: dict[str, pd.Series], method: str) -> tuple[pd.DataFrame, dict]:
    dates = sorted(set().union(*(a.index for a in alphas.values())))
    columns = sorted(set().union(*(a.columns for a in alphas.values())))
    aligned = {m: a.reindex(index=dates, columns=columns) for m, a in alphas.items()}
    if method == "ic_weighted" and len(alphas) > 1:
        # the IC for date d is only known once d's forward period has ended: shift by one date
        past = pd.DataFrame({m: ics[m].reindex(dates).expanding().mean().shift(1) for m in alphas})
        weights = past.clip(lower=0).fillna(0)
        weights = weights.div(weights.sum(axis=1).replace(0, np.nan), axis=0).fillna(1 / len(alphas))
    else:
        weights = pd.DataFrame(1 / len(alphas), index=dates, columns=list(alphas))
    total = sum(aligned[m].mul(weights[m], axis=0).fillna(0) for m in alphas)
    present = sum(aligned[m].notna().astype(float).mul(weights[m], axis=0) for m in alphas)
    combined = (total / present.replace(0, np.nan))
    combined = combined.sub(combined.mean(axis=1), axis=0).div(combined.std(axis=1), axis=0).clip(-3, 3)
    last = weights.iloc[-1].to_dict() if len(weights) else {}
    return combined.dropna(how="all"), {m: float(w) for m, w in last.items()}


# --- Portfolio rules ---------------------------------------------------------------------------
def target_weights(alpha: pd.DataFrame, q: int, construction: str, cap: float) -> pd.DataFrame:
    rank = alpha.rank(axis=1, pct=True)
    longs = (rank > 1 - 1 / q).astype(float)
    shorts = (rank <= 1 / q).astype(float) if construction == "long_short" else longs * 0
    w = longs.div(longs.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
    w -= shorts.div(shorts.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
    return w.clip(-cap, cap)


# --- Venues ------------------------------------------------------------------------------------
class PortfolioVenue(ABC):
    """Where target weights go: a simulation today; paper or live trading later."""

    @abstractmethod
    def execute(self, weights: pd.DataFrame, ret: pd.DataFrame, settings: dict) -> pd.DataFrame: ...


class BacktestVenue(PortfolioVenue):
    def execute(self, weights, ret, settings):
        """Weights decided at a rebalance date's close start earning after `lag_days` more days
        (lag 0 = from the next day's return), and are held until the next rebalance."""
        lag = int(settings.get("lag_days", 1))
        held = weights.reindex(ret.index).ffill().shift(1 + lag).fillna(0)
        held = held.reindex(columns=ret.columns, fill_value=0)
        gross = (held * ret.fillna(0)).sum(axis=1)
        traded = held.diff().abs().sum(axis=1).fillna(held.abs().sum(axis=1))
        cost = traded * settings.get("cost_bps", 10) / 1e4
        start = held.abs().sum(axis=1).gt(0).idxmax() if held.abs().sum().sum() else ret.index[-1]
        return pd.DataFrame({"gross": gross, "cost": cost, "net": gross - cost, "turnover": traded}).loc[start:]


class IBKRPaperVenue(PortfolioVenue):
    def execute(self, weights, ret, settings):
        raise NotImplementedError("Paper trading through Interactive Brokers is a later phase")


VENUES: dict[str, PortfolioVenue] = {"backtest": BacktestVenue(), "ibkr_paper": IBKRPaperVenue()}


def stats(daily: pd.Series) -> dict:
    if daily.empty or daily.std() == 0:
        return {"annual_return": None, "annual_vol": None, "sharpe": None, "max_drawdown": None}
    growth = (1 + daily).cumprod()
    return {"annual_return": float(growth.iloc[-1] ** (252 / len(daily)) - 1),
            "annual_vol": float(daily.std() * np.sqrt(252)),
            "sharpe": float(daily.mean() / daily.std() * np.sqrt(252)),
            "max_drawdown": float((growth / growth.cummax() - 1).min())}


# --- the step ----------------------------------------------------------------------------------
def simulate(payload: dict) -> dict:
    s = {"quantiles": 5, "combine": "equal", "construction": "long_short", "position_cap": 0.25,
         "lag_days": 1, "cost_bps": 10, "venue": "backtest", **(payload.get("settings") or {})}
    ret_long = storage.get_parquet(f"{payload['feature_set']}/ret_1d@v1/part-0.parquet")
    ret = ret_long.pivot(index="date", columns="security_id", values="value").sort_index()
    names = dict(zip(ret_long["security_id"], ret_long["ticker"]))

    alphas, ics, per_model = {}, {}, {}
    for m in payload["models"]:
        alpha = storage.get_parquet(m["alpha"])
        alpha.index = pd.to_datetime(alpha.index)
        result = evaluate(alpha, ret, int(m.get("horizon_days", 21)), s["quantiles"])
        ics[m["model"]] = result.pop("ic")
        alphas[m["model"]], per_model[m["model"]] = alpha, result

    combined, model_weights = combine(alphas, ics, s["combine"])
    horizon = int(np.median([m.get("horizon_days", 21) for m in payload["models"]]))
    ensemble = evaluate(combined, ret, horizon, s["quantiles"])
    ensemble_ic = ensemble.pop("ic")

    weights = target_weights(combined, s["quantiles"], s["construction"], s["position_cap"])
    daily = VENUES[s["venue"]].execute(weights, ret, s)
    split = daily.index[int(len(daily) * 0.7)] if len(daily) > 10 else daily.index[-1]
    in_sample, out_sample = stats(daily["net"].loc[:split]), stats(daily["net"].loc[split:])
    after, before = stats(daily["net"]), stats(daily["gross"])
    ratio = (out_sample["sharpe"] / in_sample["sharpe"]
             if in_sample["sharpe"] and in_sample["sharpe"] > 0 and out_sample["sharpe"] is not None else None)

    run = payload["run_id"]
    storage.put_parquet(f"runs/{run}/portfolio/weights.parquet", weights)
    storage.put_parquet(f"runs/{run}/portfolio/daily.parquet", daily)
    latest = weights.iloc[-1] if len(weights) else pd.Series(dtype=float)
    metrics = {"ic_mean": ensemble["ic_mean"], "ic_tstat": ensemble["ic_tstat"],
               "sharpe": before["sharpe"], "sharpe_after_costs": after["sharpe"],
               "annual_return": after["annual_return"], "max_drawdown": after["max_drawdown"],
               "is_sharpe": in_sample["sharpe"], "oos_sharpe": out_sample["sharpe"], "oos_is_ratio": ratio,
               "avg_turnover": float(daily["turnover"][daily["turnover"] > 0].mean()) if len(daily) else None}
    equity = (1 + daily[["gross", "net"]]).cumprod()
    step = max(1, len(equity) // 400)
    analytics = {
        "settings": s, "models": per_model, "model_weights": model_weights,
        "ensemble": {**ensemble, "ic_series": ensemble["ic_series"]},
        "metrics": metrics, "walk_forward": {"split": str(split.date()), "in_sample": in_sample, "out_of_sample": out_sample},
        "equity": [{"date": str(d.date()), "gross": float(r.gross), "net": float(r.net)}
                   for d, r in equity.iloc[::step].iterrows()],
        "latest_weights": [{"security_id": k, "ticker": names.get(k, k), "weight": float(v)}
                           for k, v in latest[latest != 0].sort_values(ascending=False).items()],
        "as_of": str(weights.index.max().date()) if len(weights) else None,
        "ensemble_ic_periods": len(ensemble_ic),
    }
    storage.put_json(f"runs/{run}/analytics.json", analytics)
    model_metrics = {m: {k: r[k] for k in ("ic_mean", "ic_tstat", "ic_hit_rate", "turnover_rank_autocorr")}
                     for m, r in per_model.items()}
    return {"analytics": f"runs/{run}/analytics.json", "metrics": metrics, "model_metrics": model_metrics}


if __name__ == "__main__":
    worker.run("portfolio", "portfolio.jobs", {"simulate": simulate})
