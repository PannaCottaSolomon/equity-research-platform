"""Defaults: the demo project and the gate settings a new project starts with."""

PROJECT_ID = "large-cap-demo"

UNIVERSES = {
    "us_large_cap": ["AAPL", "MSFT", "AMZN", "GOOGL", "META", "NVDA", "JPM", "JNJ", "XOM", "PG",
                     "V", "UNH", "HD", "KO", "PEP", "MRK", "CVX", "WMT", "BAC", "DIS"],
}

DEFAULT_PROJECT = {
    "name": "US large-cap factor research",
    "source": "synthetic",              # synthetic | yahoo | factset
    "universe": "us_large_cap",
    "tickers": UNIVERSES["us_large_cap"],
    "start": "2016-01-01",
    "cleansing": {"max_missing_ratio": 0.10, "winsor_method": "time_series",
                  "winsor_lower": 0.001, "winsor_upper": 0.999, "jump_threshold": 0.25},
    "models": [{"name": "momentum_12_1", "params": {}}, {"name": "reversal_1m", "params": {}}],
    "portfolio": {"quantiles": 5, "combine": "equal", "construction": "long_short",
                  "position_cap": 0.25, "lag_days": 1, "cost_bps": 10, "venue": "backtest"},
}

DEFAULT_GATES = [
    # data: judged on the snapshot and the cleansed features
    {"id": "coverage", "stage": "data", "metric": "coverage", "op": ">=", "threshold": 0.9, "severity": "block",
     "description": "Share of the universe's tickers with data in the snapshot."},
    {"id": "future_rows", "stage": "data", "metric": "future_rows", "op": "<=", "threshold": 0, "severity": "block",
     "description": "Rows dated, or known, after the snapshot's cutoff."},
    {"id": "duplicate_rows", "stage": "data", "metric": "duplicate_rows", "op": "<=", "threshold": 0, "severity": "warn",
     "description": "Repeated (security, date) rows after the point-in-time read."},
    {"id": "missing_data", "stage": "data", "metric": "missing_share", "op": "<=", "threshold": 0.05, "severity": "warn",
     "description": "Share of missing daily returns while securities were universe members."},
    {"id": "winsor_impact", "stage": "data", "metric": "clipped_share", "op": "<=", "threshold": 0.01, "severity": "warn",
     "description": "Share of returns changed by winsorisation; high values mean the caps are too tight."},
    {"id": "survivorship", "stage": "data", "metric": "leavers_recorded", "op": ">=", "threshold": 1, "severity": "warn",
     "description": "Securities that left the universe and are kept. Zero means the universe is today's list, which flatters backtests."},
    # models: judged per model
    {"id": "leakage", "stage": "models", "metric": "leakage_failures", "op": "<=", "threshold": 0, "severity": "block",
     "description": "Timestamp audit and perturbation test: the model used nothing it could not have known."},
    {"id": "parity", "stage": "models", "metric": "parity_max_diff", "op": "<=", "threshold": 1e-9, "severity": "block",
     "description": "The pinned version passed its parity audit: the platform reproduces the quant's own output."},
    {"id": "signal_coverage", "stage": "models", "metric": "signal_coverage", "op": ">=", "threshold": 0.8, "severity": "block",
     "description": "Worst-case share of the universe with a score on a rebalance date."},
    # portfolio: judged on the combined alpha and the backtest
    {"id": "ic_significance", "stage": "portfolio", "metric": "ic_tstat", "op": ">=", "threshold": 2.0, "severity": "warn",
     "description": "t-statistic of the combined signal's mean IC. Below 2 the edge may be luck."},
    {"id": "walk_forward", "stage": "portfolio", "metric": "oos_is_ratio", "op": ">=", "threshold": 0.5, "severity": "warn",
     "description": "Out-of-sample Sharpe (last 30%) over in-sample Sharpe (first 70%)."},
    {"id": "costs", "stage": "portfolio", "metric": "sharpe_after_costs", "op": ">", "threshold": 0, "severity": "warn",
     "description": "Sharpe ratio after trading costs is still positive."},
]

