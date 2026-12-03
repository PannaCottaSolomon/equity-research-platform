"""Model Runner service (workflow steps f, g): feed clean data to a model, judge its signals.

Job payload: {run_id, clean_key, model, params, quantiles}. Data arrives by pointer
(clean_key), never inside the message.
"""

import numpy as np
import pandas as pd

from models.registry import REGISTRY, check_params
from services.model_runner import toolkit
from shared import storage, worker


def _check_output(signals: pd.DataFrame, rets: pd.DataFrame) -> None:
    """Enforce the output side of the model contract."""
    if not isinstance(signals, pd.DataFrame) or signals.empty:
        raise ValueError("Model returned no signals")
    if not signals.index.isin(rets.index).all():
        raise ValueError("Signal dates must be trading dates")
    if not set(signals.columns) <= set(rets.columns):
        raise ValueError("Signals contain unknown instruments")
    if np.isinf(signals.to_numpy(dtype=float)).any():
        raise ValueError("Signals contain infinite values")


def _series(frame: pd.Series | pd.DataFrame) -> list[dict]:
    frame = frame.to_frame() if isinstance(frame, pd.Series) else frame
    return [{"date": str(d.date()), **{c: float(v) for c, v in row.items()}}
            for d, row in frame.iterrows()]


def handle(p: dict) -> dict:
    rets = storage.get_parquet(p["clean_key"])
    model = REGISTRY[p["model"]]
    params = check_params(model.manifest, p.get("params", {}))

    signals = model.compute_signals(rets, **params)  # the quants' code runs here, as is
    _check_output(signals, rets)

    fwd = toolkit.forward_returns(rets, signals.index)
    ic = toolkit.rank_ic(signals, fwd)
    quantiles = toolkit.quantile_returns(signals, fwd, p["quantiles"])
    spread = (quantiles.iloc[:, -1] - quantiles.iloc[:, 0]).dropna()

    metrics = {**toolkit.ic_summary(ic),
               "rank_autocorr": toolkit.rank_autocorr(signals),
               "signal_coverage": toolkit.coverage(signals, rets.shape[1]),
               "long_short_mean": float(spread.mean()),
               "lookahead_ok": 1.0 if toolkit.lookahead_ok(model, rets, params) else 0.0}
    signals_key = storage.put_parquet(f"runs/{p['run_id']}/signals.parquet", signals)
    return {
        "model": f"{model.manifest['name']}@{model.manifest['version']}",
        "params": params,
        "signals_key": signals_key,
        "metrics": metrics,
        "series": {
            "ic": _series(pd.DataFrame({"ic": ic, "cumulative": ic.cumsum()})),
            "quantiles": [{"bucket": c, "mean": float(quantiles[c].mean())} for c in quantiles],
            "long_short": _series(pd.DataFrame({"growth": (1 + spread).cumprod()})),
        },
    }


if __name__ == "__main__":
    worker.run("model_runner", "model_runner", handle)
