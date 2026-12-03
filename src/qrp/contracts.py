"""The two contracts the platform depends on.

Any data vendor and any research model plugs in by implementing one of these and
registering an entry point (see pyproject.toml). The platform never imports a
concrete source or model directly.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol, runtime_checkable

import pandas as pd

# Canonical long-format price schema every DataSource must return.
PRICE_COLUMNS = ["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]


@runtime_checkable
class DataSource(Protocol):
    name: str

    def fetch_prices(
        self, universe: list[str], start: date, end: date, **params: Any
    ) -> pd.DataFrame:
        """Long frame in the canonical schema (PRICE_COLUMNS), one row per ticker and date."""
        ...


@runtime_checkable
class ResearchModel(Protocol):
    name: str
    version: str

    def compute_signals(self, returns: pd.DataFrame, **params: Any) -> pd.DataFrame:
        """Wide frame: rebalance dates x tickers.

        Row t may use returns up to and including t only. The platform enforces this
        with a perturbation test (tests/test_model_contract.py) and computes forward
        returns and factor statistics itself, so look-ahead handling lives in one place.
        """
        ...
