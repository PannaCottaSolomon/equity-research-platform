from __future__ import annotations

import numpy as np
import pandas as pd

from legacy_qr import momentum_notebook as nb
from qrp.quality.cleansing import winsorise_cross_section


def _panel(seed: int = 0, n_dates: int = 60, n_sec: int = 25) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    data = rng.standard_t(df=3, size=(n_dates, n_sec)) * 0.02
    data[rng.random(data.shape) < 0.05] = np.nan
    idx = pd.bdate_range("2024-01-01", periods=n_dates)
    return pd.DataFrame(data, index=idx, columns=[f"S{i}" for i in range(n_sec)])


def test_values_stay_within_each_dates_own_percentiles():
    rets = _panel()
    clipped, n_clipped = winsorise_cross_section(rets, 0.05, 0.95)
    lo, hi = rets.quantile(0.05, axis=1), rets.quantile(0.95, axis=1)
    assert (clipped.min(axis=1) >= lo - 1e-15).all()
    assert (clipped.max(axis=1) <= hi + 1e-15).all()
    assert n_clipped > 0


def test_missing_values_stay_missing():
    rets = _panel()
    clipped, _ = winsorise_cross_section(rets, 0.01, 0.99)
    pd.testing.assert_frame_equal(clipped.isna(), rets.isna())


def test_no_look_ahead_future_dates_do_not_change_the_past():
    rets = _panel()
    shocked = rets.copy()
    shocked.iloc[40:] *= 50  # wild data after date 40
    a, _ = winsorise_cross_section(rets, 0.01, 0.99)
    b, _ = winsorise_cross_section(shocked, 0.01, 0.99)
    pd.testing.assert_frame_equal(a.iloc[:40], b.iloc[:40])


def test_matches_research_code_implementation():
    rets = _panel(seed=3)
    platform, _ = winsorise_cross_section(rets, 0.01, 0.99)
    pd.testing.assert_frame_equal(platform, nb.winsorise(rets, 0.01, 0.99))
