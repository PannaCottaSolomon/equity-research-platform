"""Golden regression: production pipeline == research code, on frozen data.

The pipeline takes the frozen input through the database, the platform's cleansing
module and the model adapter, then compares every signal and every IC value with the
outputs the research code produced. Any refactor or dependency upgrade that moves a
number by more than 1e-9 fails CI.
"""

from __future__ import annotations

import pandas as pd

from qrp.pipeline import execute_run, submit_run

from .conftest import GOLDEN

TOL = 1e-9


def test_pipeline_reproduces_research_outputs(engine, store, golden_config):
    run_id = submit_run(engine, golden_config, status="running")
    manifest = execute_run(engine, store, run_id, golden_config)
    assert manifest["status"] == "succeeded", manifest["error"]

    signals = pd.read_parquet(store.path(manifest["artefacts"]["signals.parquet"]))
    ic = pd.read_parquet(store.path(manifest["artefacts"]["rank_ic.parquet"]))["rank_ic"]
    expected_signals = pd.read_parquet(GOLDEN / "expected_signals.parquet")
    expected_ic = pd.read_parquet(GOLDEN / "expected_ic.parquet")["rank_ic"]

    assert list(signals.index) == list(expected_signals.index)
    assert list(signals.columns) == list(expected_signals.columns)
    pd.testing.assert_frame_equal(
        signals, expected_signals, check_exact=False, rtol=0, atol=TOL, check_names=False
    )
    pd.testing.assert_series_equal(
        ic, expected_ic, check_exact=False, rtol=0, atol=TOL, check_names=False
    )
