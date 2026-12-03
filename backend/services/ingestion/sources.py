"""Data source adapters. Each returns one standard long table:
ticker, date, open, high, low, close, adj_close, volume.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd

COLUMNS = ["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]


def fetch_yahoo(tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """Yahoo Finance through yfinance: free, unofficial, for development and demos."""
    import yfinance as yf

    raw = yf.download(tickers, start=start, end=end + timedelta(days=1), auto_adjust=False,
                      actions=False, progress=False, group_by="column", threads=True)
    if raw is None or raw.empty:
        raise RuntimeError("Yahoo Finance returned no data (offline or rate-limited?)")
    if not isinstance(raw.columns, pd.MultiIndex):
        raw.columns = pd.MultiIndex.from_product([raw.columns, tickers[:1]])
    long = raw.stack(level=1, future_stack=True).reset_index()
    long.columns = [str(c) for c in long.columns]
    long = long.rename(columns={"Date": "date", "Ticker": "ticker", "Open": "open", "High": "high",
                                "Low": "low", "Close": "close", "Adj Close": "adj_close",
                                "Volume": "volume"})
    long["date"] = pd.to_datetime(long["date"]).dt.tz_localize(None).dt.normalize()
    return long.dropna(subset=["adj_close"])[COLUMNS]


def fetch_synthetic(tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """Offline, reproducible prices with a mild momentum effect and a few bad ticks."""
    rng = np.random.default_rng(7)
    dates = pd.bdate_range(start, end)
    n = len(tickers)
    drift = rng.normal(0.06, 0.15, n)  # each instrument keeps its own drift
    vol = rng.uniform(0.15, 0.30, n)
    log_ret = (drift - vol**2 / 2) / 252 + vol / np.sqrt(252) * rng.standard_normal((len(dates), n))
    close = 100 * np.exp(np.cumsum(log_ret, axis=0))
    bad = rng.random(close.shape) < 0.0005  # fat-finger prints for cleansing to catch
    close = np.where(bad, close * rng.choice([0.5, 1.8], size=close.shape), close)
    frames = []
    for i, ticker in enumerate(tickers):
        c = close[:, i]
        frames.append(pd.DataFrame({"ticker": ticker, "date": dates, "open": c, "high": c * 1.005,
                                    "low": c * 0.995, "close": c, "adj_close": c,
                                    "volume": 1_000_000.0}))
    return pd.concat(frames, ignore_index=True)[COLUMNS]


def fetch_factset(tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """Production source. Wrap the quants' existing FactSet loader (or FactSet's Python SDK,
    e.g. fds.sdk.FactSetPrices) here and return COLUMNS. Credentials come from the
    environment (FACTSET_USERNAME, FACTSET_API_KEY) or a secret manager, never from code."""
    raise NotImplementedError("FactSet adapter not wired in this skeleton; use 'yahoo' or 'synthetic'")


SOURCES = {"yahoo": fetch_yahoo, "synthetic": fetch_synthetic, "factset": fetch_factset}
