"""Adapter: the quants' existing momentum code, unchanged, behind the platform contract.

This is the whole integration. The research code keeps its own structure and owner;
the golden test (tests/test_golden.py) proves the pipeline reproduces its numbers.
"""

from __future__ import annotations

import pandas as pd

from legacy_qr import __version__ as legacy_version
from legacy_qr import momentum_notebook as nb  # the quants' code, imported as-is


class LegacyMomentum:
    name = "legacy_momentum"
    version = legacy_version

    def compute_signals(
        self, returns: pd.DataFrame, lookback: int = nb.LOOKBACK, skip: int = nb.SKIP
    ) -> pd.DataFrame:
        return nb.momentum_signal(returns, lookback=lookback, skip=skip)
