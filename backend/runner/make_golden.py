"""Build the golden inputs and the seed models' golden outputs.

    tests/golden/inputs.parquet               frozen inputs: 20 securities, 2019-2023, every
                                              catalogue feature (synthetic, so anyone can rebuild
                                              it byte for byte offline)
    tests/golden/<model>/expected.parquet     what the quant's OWN code produces on those inputs:
                                              research.py called directly, the notebook run as-is

The golden inputs are frozen: rebuild them only on purpose (--inputs), because every model's
golden output depends on them. Usage, from backend/:
    python -m runner.make_golden                 golden outputs for the seed models
    python -m runner.make_golden --inputs        also rebuild the inputs (rarely)
"""

import importlib.util
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

from services.ingestion.adapters import SyntheticAdapter
from shared import catalogue
from shared.defaults import UNIVERSES
from shared.settings import GOLDEN_DIR, MODELS_DIR

START, END = date(2019, 1, 1), date(2023, 12, 29)


def build_inputs() -> pd.DataFrame:
    tickers = sorted(UNIVERSES["us_large_cap"])
    raw = SyntheticAdapter().fetch(tickers, START, END)
    ids = {t: f"SEC{i + 1:06d}" for i, t in enumerate(tickers)}
    prices = raw.assign(security_id=raw["ticker"].map(ids), known_at=raw["date"] + pd.Timedelta(hours=21))
    members = pd.DataFrame({"universe": "us_large_cap", "security_id": list(ids.values()),
                            "valid_from": pd.Timestamp(START), "valid_to": pd.NaT})
    features, _ = catalogue.build(prices, members, catalogue.DEFAULT_CLEANSING)
    inputs = catalogue.to_long(features, dict(zip(prices["security_id"], prices["ticker"])))
    known = prices[["date", "security_id", "known_at"]]
    return inputs.merge(known, on=["date", "security_id"], how="left")


def momentum_expected(inputs: pd.DataFrame) -> pd.DataFrame:
    spec = importlib.util.spec_from_file_location("research", MODELS_DIR / "momentum_12_1" / "research.py")
    research = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(research)
    returns = inputs.pivot(index="date", columns="security_id", values="ret_1d")
    return research.momentum_12_1(returns, 12, 1)


def reversal_expected(inputs: pd.DataFrame) -> pd.DataFrame:
    import papermill

    work = Path(tempfile.mkdtemp())
    inputs[["date", "security_id", "ret_1d"]].to_parquet(work / "inputs.parquet", index=False)
    papermill.execute_notebook(str(MODELS_DIR / "reversal_1m" / "reversal_1m.ipynb"), str(work / "out.ipynb"),
                               parameters={"inputs_path": str(work / "inputs.parquet"),
                                           "output_path": str(work / "signals.parquet"), "window": 21},
                               cwd=str(work), progress_bar=False, kernel_name="python3")
    out = pd.read_parquet(work / "signals.parquet")
    shutil.rmtree(work, ignore_errors=True)
    return out


def main() -> None:
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    path = GOLDEN_DIR / "inputs.parquet"
    if "--inputs" in sys.argv or not path.exists():
        build_inputs().to_parquet(path, index=False)
        print("wrote", path)
    inputs = pd.read_parquet(path)
    for name, make in (("momentum_12_1", momentum_expected), ("reversal_1m", reversal_expected)):
        target = GOLDEN_DIR / name / "expected.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        make(inputs).to_parquet(target)
        print("wrote", target)


if __name__ == "__main__":
    main()
