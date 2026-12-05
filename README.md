# Equity Research Platform (skeleton)

A small, runnable version of the platform described in the proposal and in *Equity Research
Platform: Architecture in Detail* (both in [`docs/`](docs/)). It keeps the architecture's
shape: a Research API, an Orchestrator, six pipeline services that meet only through messages
and stored data, a sandbox that runs the quants' models, and the web app's seven pages. Each
part is deliberately simple.

The demo project researches two factors on 20 US large-cap stocks:

* `momentum_12_1` (function mode): stocks that rose most over the past year keep rising.
* `reversal_1m` (notebook mode, the notebook from section 7.1 of the architecture document):
  last month's biggest losers bounce back.

![Solution architecture](<docs/Solution Architecture - AWS (Eraser).png>)

For a step-by-step explanation of every flow (what each button does, which services and
infrastructure it involves, and what each term means), see the **[user guide](docs/USER_GUIDE.md)**.

## Contents

1. [What is in the skeleton](#1-what-is-in-the-skeleton)
2. [Run it locally](#2-run-it-locally)
3. [A first session, step by step](#3-a-first-session-step-by-step)
4. [Connect a new QR model](#4-connect-a-new-qr-model)
5. [How a run works](#5-how-a-run-works)
6. [Troubleshooting](#6-troubleshooting)
7. [What the skeleton leaves out](#7-what-the-skeleton-leaves-out)

## 1. What is in the skeleton

```
backend/
  services/
    research_api/   FastAPI: the web app's only door. Commands answer 202; reads; SSE events
    orchestrator/   run state machine, daily 07:00 SGT refresh, the only writer of the registry
    ingestion/      vendor adapters behind a facade (synthetic, Yahoo, FactSet stub) + core pipeline
    features/       profiler, cleanser, versioned feature catalogue, feature store writer
    model_runner/   starts one sandbox per model per run; runs the checks on new model versions
    portfolio/      Model Manager, Ensemble Combiner, portfolio rules, BacktestVenue (IBKR stub)
    validation/     the gate engine; the only writer of gate results
    reporting/      HTML report and run manifest
  runner/           the model sandbox: contract, run_model, leakage and parity audits, check_model
  shared/           settings, database, object storage, broker, worker loop, HDB, feature catalogue
  run_local.py      starts every service as its own process
models/             one folder per model: contract.yaml + the quants' code (notebook or function)
tests/golden/       frozen golden inputs, and each model's golden output
web/                React app (Vite): Historical data, Features, Experiments, Run detail,
                    Model performance, Validation gates, Models
infra/Dockerfile    one image for all backend services
docker-compose.yml  the platform with RabbitMQ, PostgreSQL and MinIO
.github/workflows/  model-checks.yml: contract, leakage and parity checks on every model PR
```

Every infrastructure piece has a production-like backend and a local stand-in. Setting the
environment variable switches to the real one; leaving it empty uses the stand-in, so the
platform also runs with only Python and Node:

| Piece | Production (AWS) | Docker Compose | Local stand-in (no Docker) | Variable |
| --- | --- | --- | --- | --- |
| Message broker | Amazon MQ for RabbitMQ | RabbitMQ | SQLite job table, `data/broker.sqlite` | `AMQP_URL` |
| Settings, registry, gate results | Amazon RDS for PostgreSQL | PostgreSQL | SQLite, one file per schema, `data/db/` | `DATABASE_URL` |
| HDB, features, results, reports | Amazon S3 (Parquet) | MinIO | folder `data/lake/` | `S3_ENDPOINT` |
| Services | EKS deployments | one container each | one process each (`run_local.py`) | |
| Model sandbox | Kubernetes Job from the model's ECR image | subprocess | subprocess | |
| Model images | ECR, by digest | `images/<model>@<version>/` in storage | same | |
| Sign-in | Cognito | `X-User` header (user picker in the web app) | same | |

The same rules hold everywhere: each database schema has one writer (enforced by PostgreSQL
roles), services only talk to the Orchestrator, a job is tried three times and then parked in
`<queue>.dead`, and the model sandbox gets no database or broker credentials.

## 2. Run it locally

### Option A: Python and Node only (quickest)

You need **Python 3.11 or newer** and **Node 18 or newer**. Nothing else: no Docker, no
database server, no cloud account. Use two terminals.

**Terminal 1: the backend**

```bash
cd backend
python -m venv .venv
# Windows:            .venv\Scripts\activate
# macOS or Linux:     source .venv/bin/activate
pip install -r requirements.txt
python run_local.py
```

You should see the three local backends listed, then each service saying `listening on ...`.
The API documentation is at <http://localhost:8000/docs>. Leave this terminal running.

**Terminal 2: the web app**

```bash
cd web
npm install
npm run dev
```

Open <http://localhost:5173>. Then follow [section 3](#3-a-first-session-step-by-step).

Ctrl+C in each terminal stops everything. All data lives in `data/` (ignored by Git); delete
that folder to start again from nothing.

### Option B: Docker Compose (production-like backends)

You need Docker Desktop (or Docker Engine with Compose). From the repository root:

```bash
docker compose up --build
```

This starts RabbitMQ, PostgreSQL and MinIO, creates the database schemas and one role per
service, then starts the eight backend services and the web app, each in its own container.
Open <http://localhost:5173>. While it runs you can look inside the infrastructure:

* RabbitMQ management at <http://localhost:15672> (user and password `alphanorm`): the queues,
  their `.retry` and `.dead` companions, and the `events` exchange.
* MinIO console at <http://localhost:9001> (user `alphanorm`, password `alphanorm-secret`):
  bucket `alphanorm` with `raw/`, `hdb/`, `features/`, `runs/`, `reports/` and `images/`.

`docker compose down` stops it; add `-v` to delete the data too.

### Option C: hybrid (infrastructure in Docker, services on your machine)

Handy for debugging a service in your editor while using the real backends:

```bash
docker compose up rabbitmq postgres minio     # terminal 1
cp .env.example .env                            # then uncomment the AMQP_URL, DATABASE_URL and S3_* lines
cd backend && python run_local.py               # terminal 2 (run_local.py also creates the schemas)
cd web && npm run dev                           # terminal 3
```

### Settings

All optional; see [`.env.example`](.env.example). The ones you may want:

| Variable | Default | Meaning |
| --- | --- | --- |
| `REFRESH_AT`, `REFRESH_TZ` | `07:00`, `Asia/Singapore` | when the weekday refresh runs |
| `API_PORT` | `8000` | Research API port |
| `DATA_DIR` | `./data` | where the local stand-ins keep their files |

## 3. A first session, step by step

The web app has a user picker at the top right. **quant** is a researcher; **approver** is a
researcher who may also approve models. A model's author can never approve it.

1. **Load data.** On *Historical data*, press **Refresh data**. Within a few seconds the refresh
   appears as `completed` and a snapshot is listed. The demo uses the `synthetic` vendor so it
   works offline; switch *Vendor* to `yahoo`, **Save settings** and refresh again for real
   prices from Yahoo Finance. (A refresh also runs by itself every weekday at 07:00 Singapore
   time while the backend is running.)
2. **Look at the features.** On *Features*, see the feature catalogue and how cleansing changed
   the daily returns. Change a rule, press **Preview** (a dry run by the Features service), and
   **Save as project settings** if you like it.
3. **Approve the two models.** On *Models*, both seed models show `candidate`: their contract,
   leakage and parity checks passed when the backend started. Switch the user to **approver**,
   select a model, type a reason and press **Approve**. Do it for both.
4. **Run.** Switch back to **quant**. On *Experiments*, both models are ticked. Adjust their
   parameters or the portfolio rules if you want, then press **Save and run**. The *Run detail*
   page opens and the steps light up live as the Orchestrator moves the run through the
   services (about a minute; the notebook model is the slowest).
5. **Read the results.** *Run detail* shows what the run pinned, every gate, the backtest and the
   latest target weights; **Open report** gives the HTML report. *Model performance* compares
   the models: IC, IC decay and returns by score bucket. With the synthetic data momentum works
   and reversal points the wrong way, so the combined portfolio's gates warn.
6. **Change a rule.** On *Validation gates*, change a threshold or make a gate blocking, give a
   reason and save. This creates gate-settings version 2; the next run uses it, and the old runs
   keep the version they pinned.

## 4. Connect a new QR model

A model never talks to a database, a vendor or a queue. It is a pure function: the platform
hands it the features it asked for, cut so that it cannot see the future, and it hands back
scores. Everything else (data, evaluation, the ensemble, the backtest, the report) is the
platform's job.

### 4.1 What you provide

| Item | What it is |
| --- | --- |
| The code | A Jupyter notebook (**notebook mode**), or a small adapter class around your existing function (**function mode**). |
| The contract | `contract.yaml`: what the model needs and promises. The wizard writes it for you. |
| A golden output | What **your own code** produces on the platform's frozen golden inputs, saved as Parquet. It proves the platform runs your code exactly as you do. |

**Inputs your code receives:** a long table with one row per date and security. Columns are
`date`, `security_id` (a permanent ID such as `SEC000004`), `ticker`, and one column per feature
you declared, named without the version (declare `ret_1d@v1`, read `ret_1d`). The features
available are on the *Features* page:

| Feature | Meaning |
| --- | --- |
| `ret_1d@v1` | daily total return (price change plus dividends), after cleansing |
| `close@v1` | closing price |
| `adv_usd_20d@v1` | average daily traded value over 20 days, in USD |
| `vol_63d@v1` | annualised volatility over 63 days |

**Output your code returns:** a table whose rows are dates (the index), whose columns are
security IDs, and where a higher number means more attractive. Raw units are fine: the platform
converts each date's scores to z-scores (mean 0, standard deviation 1) and caps them at ±3.

**The two modes:**

| | Notebook mode | Function mode |
| --- | --- | --- |
| You write | your notebook, plus a first cell tagged `parameters` and a last cell that saves the result | a class with `generate(inputs, params)` that calls your existing function |
| How it runs | papermill runs the notebook once over the whole history | called once per rebalance date, with inputs cut at that date |
| Look-ahead protection | proven by the leakage audit (the notebook sees everything at once) | built in: the function never receives a future row |
| Best for | new research; code not yet ready to wrap | approved models that run every day |

### 4.2 Path 1: the Register model wizard (notebook, no Git needed)

This follows section 7 of the architecture document, with a new one-week reversal model.

**Step 1. Prepare the notebook.** Add a first cell and give it the tag `parameters` (in Jupyter:
*View > Cell Toolbar > Tags*; in VS Code: *...* menu of the cell > *Add Cell Tag*). papermill
replaces these values at run time:

```python
inputs_path = "inputs.parquet"      # long table: date, security_id, ticker, ret_1d
output_path = "signals.parquet"
window = 5                          # your parameters, with their default values
```

Leave your research cells as they are, reading from `inputs_path`. End with a cell that saves
the scores, rows = dates and columns = security IDs:

```python
import pandas as pd

returns = pd.read_parquet(inputs_path).pivot(index="date", columns="security_id", values="ret_1d")
signals = -returns.rolling(window).sum().resample("ME").last()   # last week's losers score highest
signals.to_parquet(output_path)
```

Month-end labels such as 31 May are fine: the platform moves them to the last trading day.

**Step 2. Make the golden output.** On *Models*, click **Download golden inputs**
(`golden_inputs.parquet`, a frozen extract: 20 securities, 2019 to 2023). Run your notebook on
it in your own environment, with `inputs_path` pointing at the downloaded file and
`output_path = "expected.parquet"`. Keep `expected.parquet`; it is the parity reference.

**Step 3. Fill in the wizard.** On *Models*, press **Register model**:

| Field | Example | Notes |
| --- | --- | --- |
| Name, version | `reversal_1w`, `1.0.0` | lowercase with underscores; a version can never be reused |
| Connection mode | notebook | |
| Notebook | your `.ipynb` | must have a cell tagged `parameters` |
| Universe, filters | `us_large_cap`, 5, 1000000 | securities below the minimum price or daily traded value are removed on that date |
| Frequency, look-back, horizon | monthly, 21, 21 | look-back: trading days of history needed for one date; horizon: how far ahead the score predicts |
| Features | `ret_1d@v1` | only these are handed to your code |
| Parameters | `window`, int, default 5, 2 to 21 | names must match your `parameters` cell; runs can only use values in the range |
| Golden output | `expected.parquet` | from step 2 |

Problems show under **Checks** as you type, checked against the feature catalogue, and the
contract the wizard will create is shown next to them.

**Step 4. Submit.** Press **Submit for review**. Locally, the wizard writes
`models/reversal_1w/` (the notebook and `contract.yaml`) and
`tests/golden/reversal_1w/expected.parquet`, then tells the Orchestrator about the new version.
In production the same request opens a pull request instead.

**Step 5. Wait for the checks.** The version shows `in review` while the Model Runner runs the
same three checks as CI, on the golden inputs (about half a minute for a notebook):

* **Contract:** complete and consistent with the feature catalogue.
* **Leakage audit:** scrambling every value after a cut-off date must not change any score
  before it (perturbation test), and no input row may be dated after the decision it fed
  (timestamp audit). A centred rolling window or a `shift(-1)` fails here.
* **Parity audit:** the platform's run reproduces your golden output within 1e-9, with missing
  values in the same places.

If all pass, the version becomes `candidate` and its files are frozen as its package (the local
stand-in for the image in ECR) with a digest. If not, it stays `in review`; select it to see why.

**Step 6. Approve.** Switch the user to **approver**, select the version, give a reason, press
**Approve**. It is now `approved`.

**Step 7. Run it.** As **quant**, on *Experiments*, tick `reversal_1w`, set `window` and press
**Save and run**. The run pins the version's digest, so it can never pick up different code.
Its results appear on *Run detail* and *Model performance* next to the other models.

### 4.3 Path 2: through Git (function mode, or a notebook without the wizard)

This is the path for code that lives in a repository. Example: a low-volatility model whose
research function already exists.

**Step 1. Create the folder** `models/low_vol/` with your research code unchanged, e.g.
`research.py`:

```python
import pandas as pd


def low_volatility(vol: pd.DataFrame) -> pd.DataFrame:
    """vol: rows = dates, columns = securities. Calmer stocks score higher, month ends only."""
    month_ends = vol.groupby(vol.index.to_period("M")).tail(1)
    return -month_ends
```

**Step 2. Write the adapter**, `models/low_vol/model.py`. It only reshapes the platform's inputs
into what your function expects:

```python
from research import low_volatility
from runner.alpha_model import AlphaModel


class LowVol(AlphaModel):
    def generate(self, inputs, params):
        vol = inputs.pivot(index="date", columns="security_id", values="vol_63d")
        return low_volatility(vol)       # the platform keeps the last row: this rebalance date
```

**Step 3. Write the contract**, `models/low_vol/contract.yaml` (copy one from `models/` and edit):

```yaml
model: low_vol
version: 1.0.0
mode: function
entrypoint: models/low_vol/model.py:LowVol
author: quant
description: Low volatility. Calmer stocks have earned more per unit of risk.
universe: us_large_cap
filters: {min_price: 5, min_adv_usd: 1000000}
frequency: monthly
lookback_days: 5
features: [vol_63d@v1]
horizon_days: 21
parameters: {}
golden_output: tests/golden/low_vol/expected.parquet
output: alpha_vector@v1
```

**Step 4. Make the golden output** by running **your own function** on the golden inputs,
outside the platform:

```bash
cd models/low_vol
python -c "import pandas as pd; from research import low_volatility; g = pd.read_parquet('../../tests/golden/inputs.parquet'); import os; os.makedirs('../../tests/golden/low_vol', exist_ok=True); low_volatility(g.pivot(index='date', columns='security_id', values='vol_63d')).to_parquet('../../tests/golden/low_vol/expected.parquet')"
```

**Step 5. Run the checks yourself**, exactly as CI will (from `backend/`, with the virtual
environment active):

```bash
python -m runner.check_model ../models/low_vol
```

It prints a JSON report and exits with 0 only if contract, leakage and parity all pass.

**Step 6. Register it.** Open a pull request: `.github/workflows/model-checks.yml` runs the same
checks on it, and a reviewer approves the code by merging. Locally, press **Sync from models/
folder** on *Models* (the Orchestrator also scans `models/` each time it starts). The version
appears as `in review`, then `candidate` once the checks pass. Approve and run it as in steps 6
and 7 above.

### 4.4 Changing a model later

Change the code, then **raise the version** in `contract.yaml` (`1.0.1`, `1.1.0`, ...), regenerate
the golden output if the results should change, and register it again. A version that is already
`candidate` or `approved` is never overwritten: if its folder changes without a new version,
*Models* shows a warning, and runs keep using the frozen package they pinned. **Retire** (as
approver) takes a version out of new runs while keeping it for reproducing old ones.

## 5. How a run works

1. The web app calls `POST /api/projects/{id}/runs`; the Research API sends `run.requested` to
   `orchestrator.commands` and answers **202** with a run ID straight away.
2. The Orchestrator pins the snapshot, each model's approved version and digest, the
   gate-settings version and a hash of the settings, then moves the run through its states. Each
   state sends a job to one service's queue and waits for the reply on `orchestrator.replies`:

   `ingest` (only if no snapshot covers the project) → `features` → `data_gates` → `models`
   (one job per model, fanned out, joined when all replies are in) → `model_gates` →
   `portfolio` → `portfolio_gates` → `report` → `completed`, `blocked` or `failed`

3. A failed **blocking** gate, or a job that failed three times, sends the run straight to
   `report`, so the report says what stopped it.
4. Every step publishes an event; the API streams them to the browser over SSE
   (`GET /api/events`), which is how *Run detail* updates live.

Where the results are (keys in object storage):

| Key | Written by | Content |
| --- | --- | --- |
| `raw/<vendor>/<date>/…` | Ingestion | vendor responses as received |
| `hdb/<vendor>/prices/load_date=…/part-….parquet` | Ingestion | append-only prices with `known_at` |
| `hdb/<vendor>/_snapshots/<id>.json` | Ingestion | snapshot manifest: files, cutoff, fingerprint |
| `features/<snapshot>-<cleansing hash>/<feature>/part-0.parquet` | Features | feature store |
| `images/<model>@<version>/` | Model Runner | frozen model package (stand-in for the image) |
| `runs/<run>/alpha/<model>/` | sandbox | alpha vector, raw scores, executed notebook, audit results |
| `runs/<run>/analytics.json`, `runs/<run>/portfolio/` | Portfolio | IC, ensemble, backtest |
| `reports/<run>/report.html`, `runs/<run>/manifest.json` | Reporting | report; everything needed to repeat the run |

## 6. Troubleshooting

| Symptom | Fix |
| --- | --- |
| Web app says *Cannot reach the Research API* | Start the backend first (`python run_local.py`) and check <http://localhost:8000/api/health>. |
| Run fails with *has no approved version* | Approve the model on *Models* as **approver** (step 3 of section 3). |
| Model stays `in review` | Select it on *Models* to see which check failed, or run `python -m runner.check_model ../models/<name>` for the full report. |
| Parity fails | The golden output was not made from the golden inputs, or with different parameters, or the code changed after you made it. Regenerate it with the defaults in the contract. |
| Yahoo refresh fails | Yahoo Finance is unofficial and rate-limits; wait and retry, or use `synthetic`. After three attempts the job is parked and the refresh is marked failed. |
| `Assertion failed: Connection reset by peer` in the backend log on Windows | Harmless: a notebook kernel shutting down. |
| Start again from nothing | Stop the backend and delete `data/` (Docker: `docker compose down -v`). |

The golden inputs are frozen on purpose. `python -m runner.make_golden` (from `backend/`)
rebuilds the seed models' golden outputs; add `--inputs` only if you really mean to rebuild the
inputs, because every model's golden output depends on them.

## 7. What the skeleton leaves out

The skeleton keeps the architecture's boundaries but not its scale or hardening. Not included:
AWS infrastructure (Terraform, EKS, CloudFront, WAF, Cognito, NAT gateway), observability
(OpenTelemetry, Prometheus, Loki, Tempo, Grafana), the daily shadow run and *Model health* page,
the GitHub App that opens pull requests from the wizard, image builds and scans, Kubernetes
network policies for the sandbox, paper trading through Interactive Brokers, the risk model and
convex optimiser, and production vendors (FactSet and MSCI adapters are stubs). Universes are a
fixed list of today's members, so the survivorship gate warns by design.
