"""Freeze the golden dataset: the research code's inputs and outputs, saved once.

In the real project the quants run their notebook on a frozen input file in week 1 and
save its outputs; this script plays that role for the stand-in model. Re-run it only
when the research team deliberately changes the model, and review the diff.

    python scripts/make_golden.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from legacy_qr import momentum_notebook as nb
from qrp.io.schema import validate_prices
from qrp.io.sources.synthetic import SyntheticSource

OUT = Path(__file__).resolve().parents[1] / "tests" / "golden"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    prices = SyntheticSource().fetch_prices(
        [], date(2019, 1, 1), date(2023, 12, 29), n_securities=40, seed=42
    )
    prices = validate_prices(prices)
    prices.to_parquet(OUT / "prices.parquet")

    # Exactly the research code's own steps, nothing from the platform.
    rets = nb.winsorise(nb.to_returns(prices))
    signals = nb.momentum_signal(rets)
    ic = nb.rank_ic(signals, nb.forward_returns(rets, signals.index))
    signals.to_parquet(OUT / "expected_signals.parquet")
    ic.rename("rank_ic").to_frame().to_parquet(OUT / "expected_ic.parquet")
    print(f"golden: {len(prices)} price rows, {signals.shape} signals, mean IC {ic.mean():.4f}")


if __name__ == "__main__":
    main()
