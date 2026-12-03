# Equity Research Platform (skeleton)

A minimal, runnable skeleton of the platform described in *Equity Research Platform:
Architecture in Detail*. Each service is its own process with one job; they coordinate
through a job queue and an event log, and a React app drives them through one API.
It runs on a laptop with Python and Node only: no Docker, database server or cloud account.

The demo project researches **12-1 momentum on the 11 SPDR US sector ETFs** (one asset
class) with daily Yahoo Finance data since 2016. A factor ranks instruments against each
other, so it needs several; a single instrument such as SPY cannot be ranked.

![alt text](<Equity Research Platform AWS solution architecture (production).png>)

## Run it

Needs Python 3.11+ and Node 18+. Two terminals:

```bash
# 1. backend: all services (first start downloads ~30,000 price rows from Yahoo)
cd backend
python -m venv .venv
.venv\Scripts\activate              # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run_local.py                 # API docs at http://localhost:8000/docs
```

```bash
# 2. frontend
cd web
npm install
npm run dev                         # open http://localhost:5173
```

Offline? Set the project's source to `synthetic` (API `PUT /api/projects/sector-momentum`).

## What happens

1. **On first start** the orchestrator schedules a data refresh. Ingestion pulls the ETFs from
   Yahoo, checks and stores them, and fingerprints a snapshot. Data Quality computes the
   statistics. After that, the refresh runs every weekday at `REFRESH_AT`.
2. **Data page:** snapshot, checks, rebased price chart, summary statistics per instrument.
3. **Cleansing page:** cleansing is automatic in every run. Adjust the rules with sliders,
   press *Preview* to see exactly which values change (a dry run by the Data Quality
   service), then *Save*.
4. **Runs page:** pick a model and its parameters and press *Run*. Steps light up live as the
   orchestrator moves the run through the services: cleanse, data gates, model, model gates,
   report. Then see IC, quantile returns, the gate table and the HTML report.

A blocking gate that fails stops the run before the model, but the report is still written.
A service that errors is retried twice with growing waits, then the run is marked failed.

## Services

| Service | Folder | Job |
| --- | --- | --- |
| Research API | `backend/services/research_api` | The one backend for the web app: projects, data, runs, live events (FastAPI) |
| Orchestrator | `backend/services/orchestrator` | Runs each research run step by step; schedules daily refreshes |
| Ingestion | `backend/services/ingestion` | Pulls prices (Yahoo, synthetic; FactSet stub), checks, stores, snapshots |
| Data Quality | `backend/services/data_quality` | Statistics before and after; missing-data rule, winsorisation, jump flags |
| Model Runner | `backend/services/model_runner` | Runs a model through its contract; computes IC, quantiles, look-ahead check |
| Validation | `backend/services/validation` | Evaluates gates (pass / warn / fail) as each metric appears |
| Reporting | `backend/services/reporting` | Writes the HTML project report |
| Web App | `web/` | React + TypeScript UI (Vite, Recharts) |

`backend/models/` holds the research code: `quant_research/signals.py` stands in for the
quants' existing code, untouched, and `registry.py` holds the adapters and manifests that put
it behind the model contract (clean returns in, one score per instrument per rebalance date
out). Adding a model means adding an adapter there.

## Local stand-ins for production components

| Here (local) | Production (see the architecture document) |
| --- | --- |
| SQLite file `data/platform.db` (`shared/db.py`) | PostgreSQL on Amazon RDS |
| Folder `data/store/` (`shared/storage.py`) | S3 data lake |
| `jobs` table (`shared/broker.py`) | RabbitMQ job queues |
| `events` table, streamed to the browser | Kafka event log |
| In-house orchestrator | Prefect |
| Processes started by `run_local.py` | Containers on Kubernetes (EKS) |
| Vite dev server proxy | API gateway and CloudFront |
| No sign-in | Cognito or the client's Entra ID |

Each stand-in sits behind a small module, so swapping it changes that module, not the services.

## Not in this skeleton yet

Tests, Docker, CI/CD and deployment; FactSet and MSCI adapters; PDF and Excel reports;
authentication; notebook and container model modes; the AI research service.

Winsorisation caps genuine extremes as well as errors: with the defaults it caps the
largest March 2020 moves. The quants should choose the method and limits per project.
