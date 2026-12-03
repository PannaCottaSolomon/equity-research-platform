"""The C++ kernel must give the same numbers as the pure-Python path it replaces.

Skipped where qrp_native is not built (for example Windows without a C++ compiler);
CI and the Docker image build it, so these always run there.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from qrp.quality import cleansing

pytestmark = pytest.mark.skipif(cleansing.qrp_native is None, reason="qrp_native not built")


def _panel(seed: int, n_dates: int, n_sec: int, nan_share: float = 0.05) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    data = rng.standard_t(df=3, size=(n_dates, n_sec)) * 0.02
    data[rng.random(data.shape) < nan_share] = np.nan
    data[0] = np.nan  # first row of returns is structurally empty
    data[1, 1:] = np.nan  # a date with a single observation
    data[2, :] = 0.01  # a date where every value ties
    idx = pd.bdate_range("2020-01-01", periods=n_dates)
    return pd.DataFrame(data, index=idx, columns=[f"S{i}" for i in range(n_sec)])


@pytest.mark.parametrize(
    ("seed", "n_sec", "lower", "upper"),
    [(0, 7, 0.01, 0.99), (1, 60, 0.01, 0.99), (2, 501, 0.05, 0.95), (3, 40, 0.0, 1.0)],
)
def test_native_matches_python(seed, n_sec, lower, upper):
    rets = _panel(seed, 250, n_sec)
    py_vals, py_n = cleansing.winsorise_cross_section(rets, lower, upper, engine="python")
    cpp_vals, cpp_n = cleansing.winsorise_cross_section(rets, lower, upper, engine="native")
    assert cpp_n == py_n
    pd.testing.assert_frame_equal(cpp_vals, py_vals, check_exact=False, rtol=0, atol=1e-12)


def test_rejects_bad_input():
    with pytest.raises(ValueError):
        cleansing.qrp_native.winsorise_rows(np.zeros(5), 0.01, 0.99)
    with pytest.raises(ValueError):
        cleansing.qrp_native.winsorise_rows(np.zeros((2, 2)), 0.9, 0.1)
