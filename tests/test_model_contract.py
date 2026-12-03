"""Contract tests run against EVERY installed model plugin.

A new model is accepted only if it returns the agreed shape and passes the
look-ahead perturbation test: scrambling data after date T must not change any
signal dated at or before T.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from qrp import registry
from qrp.contracts import ResearchModel
from qrp.io.sources.synthetic import SyntheticSource
from qrp.quality.cleansing import prices_wide, returns_from_prices


@pytest.fixture(scope="module")
def returns() -> pd.DataFrame:
    prices = SyntheticSource().fetch_prices(
        [], date(2019, 1, 1), date(2022, 12, 30), n_securities=20, seed=11
    )
    return returns_from_prices(prices_wide(prices))


@pytest.mark.parametrize("name", registry.available("models"))
def test_output_shape(name, returns):
    model = registry.get_model(name)
    assert isinstance(model, ResearchModel)
    signals = model.compute_signals(returns)
    assert isinstance(signals, pd.DataFrame) and not signals.empty
    assert signals.index.isin(returns.index).all(), "signal dates must be trading dates"
    assert set(signals.columns) <= set(returns.columns)
    assert signals.index.is_monotonic_increasing


@pytest.mark.parametrize("name", registry.available("models"))
def test_no_look_ahead(name, returns):
    model = registry.get_model(name)
    cutoff = returns.index[len(returns) * 2 // 3]
    rng = np.random.default_rng(0)
    shocked = returns.copy()
    after = shocked.index > cutoff
    shocked.loc[after] = rng.normal(0, 0.2, size=shocked.loc[after].shape)

    base = model.compute_signals(returns)
    perturbed = model.compute_signals(shocked)
    past = base.index <= cutoff
    pd.testing.assert_frame_equal(base.loc[past], perturbed.loc[perturbed.index <= cutoff])
