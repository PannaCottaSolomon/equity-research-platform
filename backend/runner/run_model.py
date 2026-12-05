"""The sandbox: platform code that runs ONE model version on its inputs and writes an alpha vector.

In production this is the entry point of the model's container image (one Kubernetes Job per
model per run, no network except S3, no database credentials). Locally the Model Runner starts
it as a separate process with the same environment variables and nothing else:

    MODEL_REF        reversal_1m@1.0.0
    EXPECTED_DIGEST  sha256:...       the digest pinned when the run started
    INPUT_URI        features/<feature set>/      where the feature set lives (a storage key)
    OUTPUT_URI       runs/<run id>/alpha/<model>  where to write the results
    PARAMS_JSON      {"window": 21}

Steps: fetch the model's frozen package, check its digest, load only the declared features,
run the model (function: once per rebalance date with inputs cut at that date; notebook: once
with papermill), check the output, z-score it per date capped at +/-3, run the leakage audit,
and write alpha.parquet, raw.parquet and meta.json.
"""

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from shared import storage

from .contract import Contract, digest

# --- the model's package ("image") -----------------------------------------------------------
def fetch_package(ref: str, expected_digest: str | None) -> Path:
    """Download the frozen model package (local stand-in for pulling the image by digest)."""
    work = Path(tempfile.mkdtemp(prefix="model-"))
    prefix = f"images/{ref}/"
    for key in storage.list_keys(prefix):
        target = work / key[len(prefix):]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(storage.get_bytes(key))
    if not (work / "contract.yaml").exists():
        raise FileNotFoundError(f"No package for {ref}; has the model passed its checks?")
    found = digest(work)
    if expected_digest and found != expected_digest:
        raise RuntimeError(f"Digest mismatch for {ref}: pinned {expected_digest[:19]}, found {found[:19]}")
    return work


def local_file(contract: Contract, folder: Path) -> Path:
    """The entrypoint file inside the model folder (contracts give repository paths)."""
    path = contract.entrypoint.split(":")[0]
    return folder / path.split(f"models/{contract.model}/")[-1]


# --- inputs ------------------------------------------------------------------------------------
def load_features(input_uri: str, contract: Contract) -> pd.DataFrame:
    """Only the declared features, as one long table: date, security_id, ticker, <features>,
    known_at. Securities failing the contract's filters on a date are removed for that date."""
    frames = []
    for feature in contract.features:
        part = storage.get_parquet(f"{input_uri.rstrip('/')}/{feature}/part-0.parquet")
        frames.append(part.rename(columns={"value": feature.split("@")[0]}))
    out = frames[0]
    for part in frames[1:]:
        out = out.merge(part.drop(columns=["ticker"]), on=["date", "security_id"], how="outer",
                        suffixes=("", "_r"))
        out["known_at"] = out[["known_at", "known_at_r"]].max(axis=1)
        out = out.drop(columns=["known_at_r"])
    filters = contract.filters or {}
    for name, feature, column in (("min_price", "close@v1", "price"), ("min_adv_usd", "adv_usd_20d@v1", "adv")):
        if name in filters:
            f = storage.get_parquet(f"{input_uri.rstrip('/')}/{feature}/part-0.parquet")
            f = f.rename(columns={"value": column})[["date", "security_id", column]]
            out = out.merge(f, on=["date", "security_id"], how="left")
            out = out[out[column].fillna(0) >= filters[name]].drop(columns=[column])
    return out.sort_values(["date", "security_id"]).reset_index(drop=True)


def rebalance_dates(dates: pd.Series | pd.Index, frequency: str) -> list[pd.Timestamp]:
    """The last trading day of each period that has data."""
    days = pd.Series(pd.to_datetime(pd.Index(dates).unique())).sort_values()
    if frequency == "daily":
        return list(days)
    period = days.dt.to_period("M" if frequency == "monthly" else "W")
    return list(days.groupby(period).max())


# --- running the model ------------------------------------------------------------------------
def load_class(contract: Contract, folder: Path):
    path, class_name = local_file(contract, folder), contract.entrypoint.split(":")[1]
    sys.path.insert(0, str(folder))  # lets model.py import its neighbour research.py
    spec = importlib.util.spec_from_file_location(f"model_{contract.model}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, class_name)()


def run_function(contract: Contract, folder: Path, inputs: pd.DataFrame, params: dict) -> pd.DataFrame:
    """Call the adapter once per rebalance date, with inputs cut at that date and limited to the
    look-back window. It never receives a future row, so it cannot use one."""
    model = load_class(contract, folder)
    days = np.sort(inputs["date"].unique())
    rows = []
    for d in rebalance_dates(inputs["date"], contract.frequency):
        position = int(np.searchsorted(days, np.datetime64(d), side="right"))
        start = days[max(0, position - int(contract.lookback_days) - 1)]
        given = inputs[(inputs["date"] >= start) & (inputs["date"] <= d)].drop(columns=["known_at"])
        scores = model.generate(given, params)
        if isinstance(scores, pd.Series):
            scores = scores.to_frame().T
        if len(scores):
            rows.append(scores.iloc[[-1]].set_axis([pd.Timestamp(d)]))
    raw = pd.concat(rows) if rows else pd.DataFrame()
    raw.index.name = "date"
    return raw


def run_notebook(contract: Contract, folder: Path, inputs: pd.DataFrame, params: dict,
                 keep: Path | None = None) -> pd.DataFrame:
    """Execute the notebook once over the whole window with papermill."""
    import papermill

    work = Path(tempfile.mkdtemp(prefix="nb-"))
    inputs.drop(columns=["known_at"]).to_parquet(work / "inputs.parquet", index=False)
    papermill.execute_notebook(
        str(local_file(contract, folder)), str(work / "executed.ipynb"),
        parameters={"inputs_path": str(work / "inputs.parquet"),
                    "output_path": str(work / "signals.parquet"), **params},
        cwd=str(work), progress_bar=False, log_output=False, kernel_name="python3")
    if keep is not None:
        keep.write_bytes((work / "executed.ipynb").read_bytes())
    raw = pd.read_parquet(work / "signals.parquet")
    raw.index = pd.to_datetime(raw.index)
    raw.index.name = "date"
    return raw


def run_raw(contract: Contract, folder: Path, inputs: pd.DataFrame, params: dict,
            keep: Path | None = None) -> pd.DataFrame:
    """Raw scores: rows are dates, columns are security IDs, higher = more attractive."""
    if contract.mode == "function":
        raw = run_function(contract, folder, inputs, params)
    else:
        raw = run_notebook(contract, folder, inputs, params, keep)
    raw.columns = [str(c) for c in raw.columns]
    return raw.astype(float).sort_index()


# --- output -----------------------------------------------------------------------------------
def snap(raw: pd.DataFrame, trading_days) -> pd.DataFrame:
    """Move each row to the last trading day on or before its label (a notebook's month-end
    label such as 31 May becomes Friday 29 May)."""
    days = pd.DatetimeIndex(sorted(pd.to_datetime(pd.Index(trading_days).unique())))
    position = days.searchsorted(raw.index, side="right") - 1
    keep = position >= 0
    out = raw[keep].copy()
    out.index = days[position[keep]]
    out.index.name = "date"
    return out[~out.index.duplicated(keep="last")]


def check_output(raw: pd.DataFrame, inputs: pd.DataFrame) -> None:
    if raw.empty:
        raise ValueError("The model returned no scores")
    unknown = set(raw.columns) - set(inputs["security_id"].unique())
    if unknown:
        raise ValueError(f"The model returned unknown security IDs: {sorted(unknown)[:5]}")
    if np.isinf(raw.to_numpy()).any():
        raise ValueError("The model returned infinite scores")


def zscore_by_date(scores: pd.DataFrame) -> pd.DataFrame:
    """Each date ends with mean 0 and standard deviation 1, capped at +/-3."""
    z = scores.sub(scores.mean(axis=1), axis=0).div(scores.std(axis=1), axis=0)
    return z.clip(-3, 3)


# --- leakage audit ----------------------------------------------------------------------------
def timestamp_audit(inputs: pd.DataFrame, dates: list[pd.Timestamp]) -> int:
    """Rows the model was given for a date that only became known after that date's decision
    time (end of the trading day, UTC). The gate requires 0."""
    leaked = 0
    known = pd.to_datetime(inputs["known_at"])
    for d in dates:
        given = inputs["date"] <= d
        leaked += int((known[given] > pd.Timestamp(d) + pd.Timedelta(hours=23, minutes=59)).sum())
    return leaked


def perturbation_test(contract: Contract, folder: Path, inputs: pd.DataFrame, params: dict,
                      raw: pd.DataFrame, cutoffs: list[pd.Timestamp], seed: int = 0) -> dict:
    """Shuffle every value after a cut-off and run again: if the model only looks backwards,
    no score up to the cut-off can change."""
    values = [c for c in inputs.columns if c not in ("date", "security_id", "ticker", "known_at")]
    worst = 0.0
    for cutoff in cutoffs:
        rng = np.random.default_rng(seed)
        scrambled = inputs.copy()
        future = scrambled["date"] > cutoff
        scrambled.loc[future, values] = rng.permutation(scrambled.loc[future, values].to_numpy())
        again = run_raw(contract, folder, scrambled, params)
        a, b = raw.loc[:cutoff].align(again.loc[:cutoff], join="outer")
        same_gaps = a.isna().equals(b.isna())
        gaps = np.abs((a - b).to_numpy(dtype=float))
        diff = float(np.nanmax(gaps)) if np.isfinite(gaps).any() else 0.0
        worst = max(worst, diff if same_gaps else float("inf"))
    return {"cutoffs": [str(c.date()) for c in cutoffs], "max_abs_change": worst, "passed": worst <= 1e-9}


def leakage_audit(contract: Contract, folder: Path, inputs: pd.DataFrame, params: dict,
                  raw: pd.DataFrame, dates: list[pd.Timestamp]) -> dict:
    labels = list(raw.index)
    cutoffs = [labels[len(labels) // 2], labels[len(labels) * 3 // 4]] if len(labels) >= 4 else []
    perturbation = perturbation_test(contract, folder, inputs, params, raw, cutoffs) if cutoffs else {
        "cutoffs": [], "max_abs_change": 0.0, "passed": True}
    leaked = timestamp_audit(inputs, dates)
    return {"leaked_rows": leaked, "perturbation": perturbation,
            "passed": leaked == 0 and perturbation["passed"]}


# --- entry point ------------------------------------------------------------------------------
def main() -> None:
    ref, out = os.environ["MODEL_REF"], os.environ["OUTPUT_URI"].rstrip("/")
    folder = fetch_package(ref, os.environ.get("EXPECTED_DIGEST"))
    contract = Contract.load(folder)
    params = contract.validate_params(json.loads(os.environ.get("PARAMS_JSON") or "{}"))
    inputs = load_features(os.environ["INPUT_URI"], contract)

    executed = Path(tempfile.mkdtemp()) / "executed.ipynb"
    raw = run_raw(contract, folder, inputs, params, keep=executed)
    check_output(raw, inputs)
    alpha = zscore_by_date(snap(raw, inputs["date"])).dropna(how="all")
    if alpha.empty:
        raise ValueError("No date had enough scores to normalise")
    members = inputs.groupby("date")["security_id"].nunique()
    coverage = float((alpha.notna().sum(axis=1) / members.reindex(alpha.index)).min())
    audit = leakage_audit(contract, folder, inputs, params, raw, list(alpha.index))

    storage.put_parquet(f"{out}/alpha.parquet", alpha)
    storage.put_parquet(f"{out}/raw.parquet", raw)
    if executed.exists():
        storage.put_bytes(f"{out}/executed.ipynb", executed.read_bytes())
    meta = {"model": contract.model, "version": contract.version, "params": params,
            "dates": len(alpha), "first": str(alpha.index.min().date()), "last": str(alpha.index.max().date()),
            "signal_coverage": coverage, "leakage": audit, "horizon_days": contract.horizon_days}
    storage.put_json(f"{out}/meta.json", meta)
    print(json.dumps({"status": "done", **{k: meta[k] for k in ("model", "dates", "signal_coverage")}}))


if __name__ == "__main__":
    main()
