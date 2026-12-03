"""Yahoo Finance adapter (yfinance), for development and demos.

Two known traps, handled by the platform rather than here:
- Yahoo omits delisted stocks (survivorship bias), so it is not used for client results.
- Yahoo revises adjusted prices retroactively, so every pull is snapshotted and each run
  points at its snapshot, not at "the latest data".
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from tenacity import retry, stop_after_attempt, wait_exponential

from qrp.contracts import PRICE_COLUMNS

_RENAME = {
    "Open": "open",
    "High": "high",
    "Low": "low",
    "Close": "close",
    "Adj Close": "adj_close",
    "Volume": "volume",
}


class YahooSource:
    name = "yahoo"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=20), reraise=True)
    def _download(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        import yfinance as yf  # imported lazily: only this adapter needs it

        return yf.download(
            tickers,
            start=start,
            end=end + timedelta(days=1),  # yfinance's end date is exclusive
            auto_adjust=False,
            actions=False,
            progress=False,
            group_by="column",
            threads=True,
        )

    def fetch_prices(self, universe: list[str], start: date, end: date, **_: object):
        if not universe:
            raise ValueError("The yahoo source needs an explicit universe of tickers")
        raw = self._download(list(universe), start, end)
        if raw is None or raw.empty:
            raise RuntimeError("Yahoo Finance returned no data")
        if not isinstance(raw.columns, pd.MultiIndex):  # single ticker, older yfinance
            raw.columns = pd.MultiIndex.from_product([raw.columns, universe[:1]])
        long = raw.stack(level=1, future_stack=True)
        long.index.names = ["date", "ticker"]
        long = long.reset_index().rename(columns=_RENAME)
        long = long.dropna(subset=["close"])
        long["date"] = pd.to_datetime(long["date"]).dt.tz_localize(None).dt.normalize()
        return long[PRICE_COLUMNS]
