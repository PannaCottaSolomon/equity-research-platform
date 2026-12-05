"""Vendor adapters behind one facade. Each adapter turns its vendor's format into the standard
daily table, so nothing after this file knows which vendor the data came from:

    ticker  date        open  high  low  close  volume  dividend

`close` is the closing price adjusted for splits but not for dividends; `dividend` is the cash
paid on its ex-date. Total return is then (close + dividend) / previous close - 1.

Adding a vendor (FactSet, MSCI, a CSV drop) means writing one class and adding it to ADAPTERS.
"""

import hashlib
from abc import ABC, abstractmethod
from datetime import date, timedelta

import numpy as np
import pandas as pd

COLUMNS = ["ticker", "date", "open", "high", "low", "close", "volume", "dividend"]


class VendorAdapter(ABC):
    name: str
    description: str

    @abstractmethod
    def fetch(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        """Daily bars for start..end inclusive, in the standard columns."""


class YahooAdapter(VendorAdapter):
    name, description = "yahoo", "Yahoo Finance via yfinance: free and unofficial, for development and demos."

    def fetch(self, tickers, start, end):
        import yfinance as yf

        raw = yf.download(tickers, start=start, end=end + timedelta(days=1), auto_adjust=False,
                          actions=True, progress=False, group_by="column", threads=True)
        if raw is None or raw.empty:
            raise RuntimeError("Yahoo Finance returned no data (offline or rate-limited?)")
        if not isinstance(raw.columns, pd.MultiIndex):
            raw.columns = pd.MultiIndex.from_product([raw.columns, tickers[:1]])
        long = raw.stack(level=1, future_stack=True).reset_index()
        long.columns = [str(c) for c in long.columns]
        long = long.rename(columns={"Date": "date", "Ticker": "ticker", "Open": "open", "High": "high",
                                    "Low": "low", "Close": "close", "Volume": "volume",
                                    "Dividends": "dividend"})
        long["date"] = pd.to_datetime(long["date"]).dt.tz_localize(None).dt.normalize()
        if "dividend" not in long:
            long["dividend"] = 0.0
        return long.dropna(subset=["close"])[COLUMNS]


class SyntheticAdapter(VendorAdapter):
    """Offline and reproducible: the same ticker and date always give the same price, so
    incremental loads line up. Prices carry slow-moving trends (so momentum has something to
    find), quarterly dividends, a few missing days and a few bad prints for cleansing to catch."""

    name, description = "synthetic", "Generated offline; reproducible; no network needed."
    ORIGIN = date(2015, 1, 1)

    def _series(self, ticker: str, days: pd.DatetimeIndex) -> pd.DataFrame:
        seed = int(hashlib.sha256(ticker.encode()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        n = len(days)
        vol = rng.uniform(0.18, 0.35) / np.sqrt(252)
        trend = np.zeros(n)
        shocks = rng.normal(0, 0.00008, n)
        for i in range(1, n):  # slowly changing expected return
            trend[i] = 0.997 * trend[i - 1] + shocks[i]
        ret = 0.0003 + trend + rng.normal(0, vol, n)
        close = rng.uniform(40, 300) * np.exp(np.cumsum(ret))
        dividend = np.where((np.arange(n) % 63 == 40), close * 0.004, 0.0)
        bad = rng.random(n) < 0.0007
        printed = np.where(bad, close * rng.choice([0.6, 1.7], size=n), close)
        frame = pd.DataFrame({"ticker": ticker, "date": days, "open": printed * (1 + rng.normal(0, 0.002, n)),
                              "close": printed, "volume": rng.uniform(2e6, 2e7, n), "dividend": dividend})
        frame["high"] = frame[["open", "close"]].max(axis=1) * 1.004
        frame["low"] = frame[["open", "close"]].min(axis=1) * 0.996
        missing = rng.random(n) < 0.002
        return frame[~missing]

    def fetch(self, tickers, start, end):
        days = pd.bdate_range(self.ORIGIN, end)
        frames = [self._series(t, days) for t in tickers]
        out = pd.concat(frames, ignore_index=True)
        return out[(out["date"] >= pd.Timestamp(start)) & (out["date"] <= pd.Timestamp(end))][COLUMNS]


class FactSetAdapter(VendorAdapter):
    """Production vendor. Wrap the quants' existing FactSet loader (or FactSet's SDK, e.g.
    fds.sdk.FactSetPrices) here and return COLUMNS. Credentials come from the environment
    (FACTSET_USERNAME, FACTSET_API_KEY), loaded from AWS Secrets Manager, never from code."""

    name, description = "factset", "FactSet Prices API (production; not wired in the skeleton)."

    def fetch(self, tickers, start, end):
        raise NotImplementedError("The FactSet adapter is a placeholder; use 'yahoo' or 'synthetic'")


ADAPTERS: dict[str, VendorAdapter] = {a.name: a for a in (YahooAdapter(), SyntheticAdapter(), FactSetAdapter())}


def fetch(source: str, tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """The facade: the only function the pipeline calls."""
    adapter = ADAPTERS.get(source)
    if adapter is None:
        raise ValueError(f"Unknown source '{source}' (known: {', '.join(ADAPTERS)})")
    if start > end:
        return pd.DataFrame(columns=COLUMNS)
    return adapter.fetch(list(tickers), start, end)
