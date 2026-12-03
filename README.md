# Equity Research Platform (sample)

A working thin slice of the proposed production platform for Alpha Norm's equity factor
research: existing research code is **wrapped, not rewritten**, and runs through a
containerised pipeline that sources data, stores it, cleanses it, runs the model,
validates the results through analytical gates and writes reports, with a manifest
that makes every number traceable.

It accompanies the proposal *Equity Factor Research Platform: Production Architecture
and Delivery Proposal*. It is a sample to make the architecture concrete, not the
platform itself: one model, one storage backend, no PDF export or authentication.

## What it shows

| Workflow step | Where | What happens |
| --- | --- | --- |
| a. Download data | `qrp.io.sources.*` | `synthetic` (offline), `yahoo`, `file`, and a `factset` stub, all behind one `DataSource` contract |
| b. Structure database | `qrp.storage` | Security master, `prices_daily` keyed by (security, date, source), immutable snapshots, runs, gates, artefacts |
| c, e. Statistics and charts | `qrp.quality.stats`, `qrp.reporting.charts` | The same statistics before and after cleansing, side by side |
| d. Cleansing | `qrp.quality.cleansing` | Sparse-security rule and **per-date** winsorisation (no look-ahead) |
| f, g. Bespoke analysis and charts | `qrp.analytics` | The quants' code runs as a plugin; the platform computes forward returns, rank IC, quantile returns, stability, turnover |
| h. Analytics report | `analytics.html` | |
| i, j. Validation gates and report | `qrp.validation.gates`, `validation.html` | Gates from YAML, evaluated after every stage; a failed `block` gate stops the run |
| k. Project report | `project_report.html` | Everything above plus the run manifest |
| l. Save results | artefact store + DB | Parquet datasets, reports and `manifest.json` per run |
| m. UI | `qrp.dashboard`, `qrp.api`, `qrp.cli` | Streamlit dashboard over a FastAPI API; Typer CLI |

## Quick start

### Docker (the way it is deployed)

```bash
docker compose up --build
```

- Dashboard: http://localhost:8501 (submit a run from the sidebar)
- API docs: http://localhost:8000/docs
- More parallel runs: `docker compose up --scale worker=4`

Compose starts PostgreSQL, the API, two workers and the dashboard from **one image**.

### Local Python (no Docker)

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,dashboard]"
pip install ./native                              # optional C++ kernels (needs a C++17 compiler)
qrp doctor                                        # checks database, storage, plugins, kernels
qrp run configs/demo_synthetic.yaml               # whole workflow, offline, ~10 s
qrp run configs/us_largecap_yahoo.yaml            # real data from Yahoo (internet needed)
```

`qrp run` prints each stage, the gate outcomes and the path of the project report.
Without `DATABASE_URL` it uses SQLite under `./.qrp/`. Without the C++ kernels (for example
on Windows with no Visual Studio Build Tools) the platform uses the pure-Python path
automatically and gives the same results; the Docker image always includes them.

To try the API, queue and dashboard locally, run each in its own terminal:

```bash
qrp api
qrp worker
qrp dashboard
```

## How the research code plugs in

`research/legacy_qr/momentum_notebook.py` stands in for the quants' existing code. The
platform never edits it. A 15-line adapter puts it behind the `ResearchModel` contract:

```python
from legacy_qr import __version__ as legacy_version
from legacy_qr import momentum_notebook as nb  # the quants' code, unchanged


class LegacyMomentum:
    name, version = "legacy_momentum", legacy_version

    def compute_signals(self, returns, lookback=252, skip=21):
        return nb.momentum_signal(returns, lookback=lookback, skip=skip)
```

and one line in `pyproject.toml` registers it:

```toml
[project.entry-points."qrp.models"]
legacy_momentum = "qrp.analytics.models.legacy_momentum:LegacyMomentum"
```

A new model, data source or gate is added the same way, without touching platform code.
See [docs/extending.md](docs/extending.md).

## Why the results can be trusted

- **Golden regression test** (`tests/test_golden.py`). `scripts/make_golden.py` froze the
  research code's inputs and outputs once. CI runs the full pipeline (database, cleansing
  module, adapter, toolkit) on the same inputs and fails if any signal or IC differs by
  more than 1e-9.
- **Look-ahead contract test** (`tests/test_model_contract.py`). For every installed
  model, scrambling data after date T must leave every signal at or before T unchanged.
- **Run manifest**. Each run records its data snapshot (content hash), code version, image,
  plugin versions, config hash, stage timings and gate outcomes.
- **Gates before reports**. A failed blocking gate stops the run; the validation report
  and project report are still written so the failure explains itself.

## Languages: Python first, C++ where it pays

The platform is Python because the research code, the quants and the data ecosystem
(pandas, NumPy, SciPy, pyarrow) are Python, and the quants must be able to read and change
everything around their models. Other languages are added only where they do a job Python
cannot do well, behind the same interfaces, so each one can be swapped or removed.

| Language | Where | Why | In this sample |
| --- | --- | --- | --- |
| Python | Orchestration, research models, API, dashboard, tests | The quants' language; richest quant and data ecosystem; fastest to change | Everything except the kernel |
| C++ (pybind11, OpenMP) | Numeric hot paths with per-element loops | No interpreter overhead; real multi-core threads without the GIL | `native/src/kernels.cpp`: cross-sectional winsorisation |
| SQL | Storage, point-in-time queries, the run queue | The database does the work; portable across PostgreSQL versions and managed services | Schema, upserts, `FOR UPDATE SKIP LOCKED` queue |
| q (kdb+) | Production tier for tick or intraday data, if that comes into scope | Columnar time-series engine used across trading firms | Not included (commercial licence); would plug in as a storage/`DataSource` adapter through PyKX |
| Java or Kotlin | Only if a client's middleware is JVM-based (Kafka Streams, Flink) or a vendor offers only a Java SDK | Native fit with that middleware | Not included: in v1 it would add a second runtime and a network hop for no gain. It would run as its own service talking over Kafka or REST, never in-process |
| Rust (PyO3, maturin) | Alternative to C++ for kernels | Memory safety with C++-level speed; Polars is written in it | Not included: one native language is enough, and C++ has the larger pool of quant developers |
| TypeScript | v3 client-facing portal (React) | Standard for rich web front ends | Not included; Streamlit covers v1 |

### How the C++ kernel is wired

- `native/` is its own small package (`pip install ./native`), built with pybind11. The
  Docker build stage compiles it; the runtime image carries the compiled wheel plus the
  OpenMP runtime, not a compiler.
- `qrp/quality/cleansing.py` uses it when it is installed and falls back to pandas when it
  is not. `QRP_NATIVE=0` forces the Python path.
- `tests/test_native.py` checks the two give the same numbers (to 1e-12, same clipped
  count) on panels with gaps, ties and single-value dates. CI runs the whole suite with
  and without the kernel, and the golden test passes either way.
- Every run manifest records which implementation produced its numbers
  (`code.kernels`: `cpp 0.1.0` or `python`), and `qrp doctor --require-native` fails an
  image that silently lost its kernel (CI uses it).

### What it buys: measured

`python benchmarks/bench_winsorise.py`, Linux container on a 16-core laptop, best of
three runs, about 3% missing values:

| Panel (days x securities) | pandas | C++, 1 core | C++, 16 cores |
| --- | --- | --- | --- |
| 1,260 x 500 (5 years, S&P 500) | 0.09 s | 0.011 s (9.6x) | 0.012 s (7.8x) |
| 5,040 x 3,000 (20 years, Russell 3000) | 1.20 s | 0.41 s (2.8x) | 0.24 s (5.0x) |
| 5,040 x 8,000 | 2.85 s | 1.17 s (2.4x) | 0.77 s (3.7x) |

The gain is real but modest, because pandas already runs its quantiles in compiled code.
The lesson for the project: rewrite a step in C++ only when a profiler shows it is the
bottleneck and it cannot be vectorised. The best candidates are path-dependent loops
(backtests with transaction costs, event-driven rebalancing, simulations), not steps that
NumPy and pandas already do well.

### Trade-offs of staying pure Python

| Pure Python: for | Pure Python: against |
| --- | --- |
| One language for quants and platform: everyone can read, review and debug everything | Python-level loops are 10-100x slower than compiled code, which hurts path-dependent logic |
| Simplest build: pure wheels, no compiler on Windows laptops or in client environments | The GIL keeps CPU-bound Python on one core per process; multiprocessing copies data and costs memory |
| Fastest to write and change, which matters with about 10 hours a week | Higher memory use per row and object than C++ or Java |
| pandas, NumPy, Polars and DuckDB already run their inner loops in C, C++ or Rust | Dynamic typing finds some errors only at run time (offset by Pydantic, mypy and tests) |
| Easiest handover: the client's team needs one skill set | Not suited to low-latency or tick-level work, where q or C++ is the norm |

Before adding a language, the cheaper steps come first: vectorise with NumPy, move heavy
transforms to Polars or DuckDB, JIT loops with Numba, and spread independent runs across
workers (already built in). C++ is the next step only for what is still slow after that.

**Rules for any non-Python component:** it implements an existing interface; a
pure-Python twin or fallback exists; a parity test proves they agree; CI builds and tests
it; the run manifest records that it was used.

## Tests

```bash
pytest                                  # SQLite (C++ parity tests skip if native/ is not built)
QRP_NATIVE=0 pytest                     # force the pure-Python path
TEST_DATABASE_URL=postgresql+psycopg://qrp:qrp@localhost:5432/qrp pytest   # PostgreSQL
ruff check . && ruff format --check .
```

CI (`.github/workflows/ci.yml`) runs lint, builds the C++ kernel, runs the tests with and
without it on SQLite and with it on PostgreSQL, builds the image, smoke-tests it with
`qrp doctor --require-native` and scans it with Trivy.

## Layout

```
configs/                 project YAML: data, cleansing, model, gates
research/legacy_qr/      stand-in for the quants' existing code (not platform code)
src/qrp/
  contracts.py           DataSource and ResearchModel protocols
  registry.py            plugin discovery via entry points
  config.py              Pydantic project config + config hash
  pipeline.py            stage runner, gates after each stage, run close-out
  stages.py              ingest, profile, cleanse, profile, analytics
  io/                    canonical schema (pandera) and source adapters
  storage/               schema (SQLAlchemy) and repository (upserts, queue)
  quality/  analytics/  validation/  reporting/
  api/  worker.py  cli.py  dashboard/
native/                  optional C++ kernels (pybind11 + OpenMP), own package
benchmarks/              pandas vs C++ timing
tests/                   unit, contract, golden, C++ parity, end-to-end, API
docs/                    architecture notes, extension guide, decision records
```

## Not in this sample (planned in the proposal)

FactSet and MSCI adapters wired to real credentials, Alembic migrations, PDF and Excel
exports, MinIO/S3 artefact storage, authentication and TLS, Prefect scheduling,
monitoring, Helm/Terraform client deployment kit, and the v3 AI research modules.
