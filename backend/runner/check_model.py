"""The three checks every new model version must pass before it can become a candidate.
CI runs them on each pull request that touches models/ (.github/workflows/model-checks.yml);
locally the Model Runner runs the same code when a model is submitted or synced.

    1. contract  the YAML is complete and matches the feature catalogue
    2. leakage   on the golden inputs: perturbation test (scrambling the future must not change
                 the past) and timestamp audit
    3. parity    the platform's path reproduces the quant's own golden output within 1e-9,
                 with missing values in the same places

Usage, from backend/:
    python -m runner.check_model ../models/reversal_1m
Prints a JSON report; exit code 0 only if all checks pass.
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from shared.settings import GOLDEN_DIR

from .contract import REPO, Contract
from .run_model import leakage_audit, rebalance_dates, run_raw

TOLERANCE = 1e-9


def golden_inputs() -> pd.DataFrame:
    """The frozen extract every model is checked on. It never changes."""
    inputs = pd.read_parquet(GOLDEN_DIR / "inputs.parquet")
    inputs["date"] = pd.to_datetime(inputs["date"])
    return inputs


def declared(inputs: pd.DataFrame, contract: Contract) -> pd.DataFrame:
    cols = [f.split("@")[0] for f in contract.features]
    return inputs[["date", "security_id", "ticker", *cols, "known_at"]]


def parity(contract: Contract, folder: Path, inputs: pd.DataFrame, raw: pd.DataFrame) -> dict:
    path = REPO / contract.golden_output
    if not contract.golden_output or not path.exists():
        return {"passed": False, "reason": f"golden output not found: {contract.golden_output}"}
    expected = pd.read_parquet(path)
    expected.index = pd.to_datetime(expected.index)
    expected.columns = [str(c) for c in expected.columns]
    expected = expected.astype(float).dropna(how="all")
    actual = raw.dropna(how="all")
    expected, actual = expected.align(actual, join="outer")
    gaps = np.abs((actual - expected).to_numpy(dtype=float))
    max_diff = float(np.nanmax(gaps)) if np.isfinite(gaps).any() else 0.0
    same_gaps = bool(expected.isna().equals(actual.isna()))
    return {"passed": max_diff <= TOLERANCE and same_gaps, "max_abs_diff": max_diff,
            "same_missing": same_gaps, "rows": int(len(expected)), "tolerance": TOLERANCE}


def check(folder: Path, universes: list[str] | None = None) -> dict:
    folder = Path(folder).resolve()
    report: dict = {"model": folder.name, "passed": False}
    try:
        contract = Contract.load(folder)
    except Exception as exc:
        report["contract"] = {"passed": False, "problems": [f"cannot read contract.yaml: {exc}"]}
        return report
    report.update(model=contract.model, version=contract.version)
    problems = contract.problems(universes)
    if contract.model != folder.name:
        problems.append(f"model: '{contract.model}' must match its folder name '{folder.name}'")
    report["contract"] = {"passed": not problems, "problems": problems}
    if problems:
        return report
    try:
        inputs = declared(golden_inputs(), contract)
        params = contract.defaults()
        raw = run_raw(contract, folder, inputs, params)
        dates = rebalance_dates(inputs["date"], contract.frequency)
        report["leakage"] = leakage_audit(contract, folder, inputs, params, raw, dates)
        report["parity"] = parity(contract, folder, inputs, raw)
    except Exception as exc:
        report["run"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
        return report
    report["passed"] = report["leakage"]["passed"] and report["parity"]["passed"]
    return report


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: python -m runner.check_model <model folder> [<model folder> ...]")
    results = [check(Path(arg)) for arg in sys.argv[1:]]
    print(json.dumps(results if len(results) > 1 else results[0], indent=2, default=str))
    sys.exit(0 if all(r["passed"] for r in results) else 1)


if __name__ == "__main__":
    main()
