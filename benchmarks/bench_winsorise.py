"""Time cross-sectional winsorisation: pandas vs the C++ kernel, on universe-sized panels.

python benchmarks/bench_winsorise.py
"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd

from qrp.quality import cleansing

SHAPES = [(1_260, 500), (5_040, 3_000), (5_040, 8_000)]  # (days, securities)


def best_of(fn, repeats: int = 3) -> float:
    times = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return min(times)


def main() -> None:
    print(f"{'days x securities':>20} {'pandas s':>10} {'C++ s':>8} {'speed-up':>9}")
    for days, secs in SHAPES:
        rng = np.random.default_rng(0)
        data = rng.standard_t(3, size=(days, secs)) * 0.02
        data[rng.random(data.shape) < 0.03] = np.nan
        rets = pd.DataFrame(data)
        py = best_of(
            lambda r=rets: cleansing.winsorise_cross_section(r, 0.01, 0.99, engine="python")
        )
        if cleansing.qrp_native is None:
            print(f"{days:>9} x {secs:<8} {py:>10.3f} {'n/a':>8} {'(not built)':>9}")
            continue
        cpp = best_of(
            lambda r=rets: cleansing.winsorise_cross_section(r, 0.01, 0.99, engine="native")
        )
        print(f"{days:>9} x {secs:<8} {py:>10.3f} {cpp:>8.3f} {py / cpp:>8.1f}x")


if __name__ == "__main__":
    main()
