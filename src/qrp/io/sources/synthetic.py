"""Deterministic synthetic prices, so tests, CI and demos never depend on a vendor.

Each security has its own persistent drift, which creates a genuine (if mild) momentum
effect for the demo model to find. A few bad ticks and gaps are injected on purpose so
the cleansing and validation modules have something real to do.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from qrp.contracts import PRICE_COLUMNS


class SyntheticSource:
    name = "synthetic"

    def fetch_prices(
        self,
        universe: list[str],
        start: date,
        end: date,
        n_securities: int = 60,
        seed: int = 7,
        annual_vol: float = 0.30,
        drift_dispersion: float = 0.20,
        bad_tick_rate: float = 0.0005,
        missing_rate: float = 0.002,
    ) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        dates = pd.bdate_range(start, end)
        tickers = list(universe) or [f"SYN{i:03d}" for i in range(1, n_securities + 1)]
        n, t = len(tickers), len(dates)

        mu = rng.normal(0.06, drift_dispersion, n)  # annual drift, persistent per stock
        vol = rng.uniform(0.6, 1.4, n) * annual_vol
        dt = 1 / 252
        log_ret = (mu - 0.5 * vol**2) * dt + vol * np.sqrt(dt) * rng.standard_normal((t, n))
        log_ret[0] = 0.0
        close = 100.0 * np.exp(np.cumsum(log_ret, axis=0))

        bad = rng.random((t, n)) < bad_tick_rate  # fat-finger prints: x0.5 or x1.8
        observed = np.where(bad, close * rng.choice([0.5, 1.8], size=(t, n)), close)
        observed = np.where(rng.random((t, n)) < missing_rate, np.nan, observed)

        open_ = observed * (1 + rng.normal(0, 0.003, (t, n)))
        high = np.fmax(open_, observed) * (1 + np.abs(rng.normal(0, 0.004, (t, n))))
        low = np.fmin(open_, observed) * (1 - np.abs(rng.normal(0, 0.004, (t, n))))
        volume = np.round(rng.lognormal(13, 0.5, (t, n)))

        frame = {
            "open": open_,
            "high": high,
            "low": low,
            "close": observed,
            "adj_close": observed,
            "volume": np.where(np.isnan(observed), np.nan, volume),
        }
        long = pd.concat(
            {
                k: pd.DataFrame(v, index=dates, columns=tickers).stack(future_stack=True)
                for k, v in frame.items()
            },
            axis=1,
        )
        long.index.names = ["date", "ticker"]
        long = long.reset_index().dropna(subset=["close"])
        return long[PRICE_COLUMNS]
