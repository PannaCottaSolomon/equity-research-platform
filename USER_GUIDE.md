# User guide: how the platform works, step by step

This guide walks through every main thing you can do on the platform. For each step it says
what you press, what you see, and what happens behind the scenes: which part of the system
talks to which, which code runs, and why. Words that may be new are explained the first time
they appear, and again in the [glossary](#glossary) at the end.

The [README](README.md) explains how to install and start the platform. This guide assumes it is
running locally (Option A in the README: `python run_local.py` in `backend/`, `npm run dev` in
`web/`). [Section 13](#13-the-same-flows-with-docker-and-on-aws) explains what changes with Docker
or on AWS.

## Contents

1. [The parts of the platform](#1-the-parts-of-the-platform)
2. [The round trip every action follows](#2-the-round-trip-every-action-follows)
3. [Flow A: starting the platform](#3-flow-a-starting-the-platform)
4. [Flow B: opening the web app and choosing who you are](#4-flow-b-opening-the-web-app-and-choosing-who-you-are)
5. [Flow C: loading market data (refresh)](#5-flow-c-loading-market-data-refresh)
6. [Flow D: looking at the historical data](#6-flow-d-looking-at-the-historical-data)
7. [Flow E: features and cleansing](#7-flow-e-features-and-cleansing)
8. [Flow F: approving a model](#8-flow-f-approving-a-model)
9. [Flow G: running a research experiment](#9-flow-g-running-a-research-experiment)
10. [Flow H: reading the results](#10-flow-h-reading-the-results)
11. [Flow I: changing the validation gates](#11-flow-i-changing-the-validation-gates)
12. [Flow J: connecting a new model](#12-flow-j-connecting-a-new-model)
13. [The same flows with Docker and on AWS](#13-the-same-flows-with-docker-and-on-aws)
14. [When something goes wrong](#14-when-something-goes-wrong)
15. [Glossary](#glossary)

---

## 1. The parts of the platform

```
 ┌──────────── your browser ────────────┐
 │  React web app (web/src)              │
 │  7 pages + live event listener        │
 └───────┬──────────────────▲────────────┘
         │ HTTP requests     │ live events (SSE)
 ┌───────▼──────────────────┴────────────┐
 │  Vite dev server  :5173  (forwards /api)│
 └───────┬──────────────────▲────────────┘
 ┌───────▼──────────────────┴────────────┐
 │  Research API  :8000                   │──reads──►┌───────────────────────────┐
 │  services/research_api                 │          │ Database (settings,       │
 └───────┬────────────────────────────────┘          │ registry, validation)     │
         │ commands                                   └───────────────────────────┘
 ┌───────▼────────────────────────────────┐          ┌───────────────────────────┐
 │  Message broker: queues + event stream │          │ Object storage (Parquet,  │
 └───────┬────────────────────▲───────────┘          │ JSON, HTML files)         │
         │ jobs                │ replies              └───────────────────────────┘
 ┌───────▼────────────────────┴───────────┐                ▲
 │  Orchestrator (services/orchestrator)  │                │ every service
 └───────┬────────────────────────────────┘                │ reads/writes
         │ one job at a time, to one of:                    │
   Ingestion · Features · Model Runner (→ sandbox) · Portfolio · Validation · Reporting
```

| Part | What it is | Where the code is |
| --- | --- | --- |
| **Web app** | The pages you click on. Written in React, a JavaScript library for building pages out of reusable components. | `web/src/` |
| **Vite dev server** | A small program that serves the web app to your browser and forwards every address starting with `/api` to the Research API. In production a load balancer does this forwarding. | `web/vite.config.ts` |
| **Research API** | The web app's only door into the platform. An *API* (application programming interface) is a set of addresses, called *endpoints*, that programs call to ask for data or actions. Built with FastAPI, a Python web framework. | `backend/services/research_api/main.py` |
| **Message broker** | A post office between programs. A *queue* holds *jobs* (messages asking for work) until a worker takes one; an *event stream* broadcasts news to anyone listening. | `backend/shared/broker.py` |
| **Orchestrator** | The conductor. It decides what happens next in every run, sends jobs to the other services and waits for their answers. It also keeps the *registry*, the official list of runs and model versions. | `backend/services/orchestrator/main.py` |
| **Pipeline services** | Six workers, each doing one kind of job: Ingestion (fetch data), Features (clean data, compute inputs), Model Runner (run models), Portfolio (evaluate and simulate), Validation (check rules), Reporting (write the report). | `backend/services/<name>/main.py` |
| **Sandbox** | A separate, locked-down process that runs a quant's model code, so that code cannot touch the database or the broker. | `backend/runner/` |
| **Database** | Small, structured records in tables: project settings, gate settings, runs, model versions, gate results. | `backend/shared/db.py` |
| **Object storage** | Large files addressed by a *key* (a path such as `hdb/synthetic/prices/...`): price history, features, model outputs, reports. | `backend/shared/storage.py` |

**Local stand-ins.** In local mode nothing needs installing besides Python and Node, because each
infrastructure piece is replaced by something simple in the `data/` folder:

| Piece | Local stand-in | With Docker | On AWS |
| --- | --- | --- | --- |
| Message broker | SQLite file `data/broker.sqlite` (tables `jobs` and `events`) | RabbitMQ | Amazon MQ for RabbitMQ |
| Database | SQLite files `data/db/settings.sqlite`, `registry.sqlite`, `validation.sqlite` | PostgreSQL | Amazon RDS for PostgreSQL |
| Object storage | folder `data/lake/` | MinIO | Amazon S3 |

*SQLite* is a database that lives in a single file and needs no server. *PostgreSQL* is a full
database server. *RabbitMQ* is a widely used message broker. *MinIO* is a program that behaves
exactly like Amazon S3 (Amazon's file storage service) but runs on your own machine.

**Every service is its own process.** A *process* is one running program. `run_local.py` starts
eight of them, one per service, the way each would be its own *container* (an isolated,
packaged program) in Docker or on the cloud. You can watch them work in the backend terminal:
each line says which service did which step, for which run, and on which attempt.

---

## 2. The round trip every action follows

Almost every button that *does* something follows the same eight-step round trip. Later
sections refer back to it instead of repeating it.

1. **Browser → API.** The page sends an *HTTP request* (the standard way a browser asks a server
   for something) to an endpoint such as `POST /api/projects/large-cap-demo/refresh`. *POST*
   means "do something"; *GET* means "give me something"; *PUT* means "replace this with my
   version". The request carries an `X-User` *header* (a label attached to the request) saying who
   you are.
2. **Vite → API.** The Vite dev server forwards the request from port 5173 to the Research API on
   port 8000. A *port* is a numbered door on a computer that one program listens on.
3. **API checks and answers at once.** The API checks that you are allowed (your *role*), checks
   the input, then puts a *command* message in the `orchestrator.commands` queue and replies
   **HTTP 202 Accepted** with an ID. *202* means "I have accepted your request and it will be done
   in the background". The page is never left waiting for slow work.
4. **Orchestrator takes the command.** It records what it is about to do in the registry and
   sends a *job* to the right service's queue, for example `ingestion.jobs`.
5. **A service does the work.** That service's *worker loop* (`backend/shared/worker.py`) has been
   checking its queue every half second. It takes the job, runs the matching Python function,
   and writes any large results to object storage.
6. **Reply.** The worker puts a *reply* (`done` with a small result, or `failed` with the error) in
   the `orchestrator.replies` queue. Services never call each other; they only answer the
   Orchestrator.
7. **Event.** The Orchestrator moves on to the next step and publishes an *event*, a short news
   item such as `run.step_done`, to the event stream.
8. **Browser updates live.** The page holds open one long-lived connection, `GET /api/events`,
   using *SSE* (server-sent events: the server keeps the connection open and pushes each new
   event down it). When an event arrives the page reloads the data it shows. No refresh button
   needed.

Buttons that only *show* something (opening a page, picking a ticker) skip the broker: the page
sends a GET request and the API reads the database or object storage directly and answers.

---

## 3. Flow A: starting the platform

### Step A1 · You run `python run_local.py` in `backend/`

**What you see.** Three lines naming the local backends, then one `listening on ...` line per
service.

**What happens.**

1. **`run_local.py` → database.** It calls `db.migrate()` (`backend/shared/db.py`), which creates the
   database *tables* (grids of rows and columns) if they do not exist yet. They are grouped into
   three *schemas* (named groups of tables), each with exactly one service allowed to write it:

   | Schema | Tables | Only writer |
   | --- | --- | --- |
   | `settings` | `projects`, `gate_settings` | Research API |
   | `registry` | `runs`, `model_versions` | Orchestrator |
   | `validation` | `gate_results` | Validation |

   With PostgreSQL, `migrate()` also creates one database *role* (a login with its own
   permissions) per service, so a bug in one service cannot overwrite another's data.
2. **`run_local.py` starts eight processes**, each told its database role through the `DB_ROLE`
   setting. If one crashes, `run_local.py` starts it again within two seconds.
3. **Research API starts.** Its start-up function `lifespan()` creates the demo project
   `large-cap-demo` (20 US large-cap stocks, synthetic data, two models, portfolio rules) and
   version 1 of its *gate settings* (the pass/fail rules every run is judged by), copied from
   `backend/shared/defaults.py`.
4. **Each pipeline service starts its worker loop** (`worker.run()`), which waits on its own queue:
   `ingestion.jobs`, `features.jobs`, `models.jobs`, `portfolio.jobs`, `validation.jobs` or
   `reporting.jobs`.
5. **Orchestrator starts** (`main()`): it checks object storage is reachable, then calls
   `sync_models()`, which looks in the `models/` folder for every `contract.yaml`. A *contract* is
   the file where a model states what data it needs and what it returns (see
   [Flow J](#12-flow-j-connecting-a-new-model)). Each model version the registry has not seen
   yet is *submitted*: a row is added to `registry.model_versions` with status `in review`, and a
   `check` job is sent to `models.jobs`.
6. **Model Runner checks the two seed models** (about 10 seconds for the function model and 30
   for the notebook). This is the same check described in step J6; both pass, so they become
   `candidate`.
7. The Orchestrator then waits on two queues, `orchestrator.commands` and
   `orchestrator.replies`. Between messages, every 30 seconds, it runs `scheduler()`, which starts
   the daily refresh on weekdays after 07:00 Singapore time ([step C4](#step-c4--the-daily-automatic-refresh)).

---

## 4. Flow B: opening the web app and choosing who you are

### Step B1 · You open http://localhost:5173

**What you see.** The header (project name, the seven page tabs, the latest event, a user
picker) and the *Historical data* page.

**What happens.**

1. **Browser → Vite.** Vite sends the web app's code. `web/src/App.tsx` is the top-level component.
2. **Browser → API (reads).** `App.tsx` calls two endpoints through `web/src/api.ts`:
   * `GET /api/projects/large-cap-demo` → API function `get_project()` reads the
     `settings.projects` row: name, data vendor, tickers, cleansing rules, chosen models,
     portfolio rules.
   * `GET /api/catalogue` → `feature_catalogue()` returns the *feature catalogue* (the list of
     inputs models can ask for, [step E1](#step-e1--you-open-features)), the universes and the vendors.
3. **Browser opens the event stream.** `useEvents()` in `web/src/util.ts` opens
   `GET /api/events`. The API function `events()` keeps this connection open, checks the
   broker's event log every half second and sends each new event. Every 15 seconds without news
   it sends a "keep-alive" line so nothing in between closes the quiet connection. The newest
   event's name is shown at the top right ("● listening for events" until the first one).
4. **Which page?** The part of the address after `#` (for example `/#models`) picks the page, so
   each page can be bookmarked and the browser's back button works.

### Step B2 · You pick a user at the top right

**What you see.** The page redraws. Some buttons (such as **Approve**) are enabled only for the
approver.

**What happens.** Production uses Amazon Cognito, a sign-in service. Locally there are two demo
users instead, and your choice is saved in the browser (`localStorage`):

| User | Roles | Can |
| --- | --- | --- |
| `quant` | researcher | change settings, refresh data, run experiments, register models |
| `approver` | researcher, approver | all of the above, plus approve and retire models |

From now on every request carries the header `X-User: quant` or `X-User: approver`. In the API,
`current_user()` turns the header into a user, and `require("approver")` rejects a request with
**HTTP 403 Forbidden** if the user lacks the role. A *role* here is a named set of permissions.

---

## 5. Flow C: loading market data (refresh)

Market data is the daily *price history* of each stock: open, high, low and close prices, the
number of shares traded (*volume*), and any *dividend* (cash a company pays its shareholders).
A *ticker* is the short code a stock trades under, such as `AAPL` for Apple.

### Step C1 · (Optional) You choose the data source and save

On *Historical data* you can change the **Vendor** (where prices come from), the **Universe** (the
named list of stocks the project studies), the tickers and the start date, then press **Save
settings**.

* `synthetic` (the default) generates realistic made-up prices on your machine: no internet
  needed, and the same ticker and date always give the same price.
* `yahoo` downloads real prices from Yahoo Finance (free and unofficial, fine for demos).
* `factset` is the production vendor; in the skeleton it is a placeholder.

**What happens.** The browser sends `PUT /api/projects/large-cap-demo` with the whole settings
object. `save_project()` checks every field with *Pydantic* (a library that checks data has the
right shape and ranges, answering **HTTP 422** with the reason if not), cleans the tickers
(upper case, no duplicates), updates the `settings.projects` row, and publishes the event
`project.updated`. `App.tsx` hears it and reloads the project, so every page sees the change.
No broker job is needed: saving settings is quick, and settings are the API's own schema.

### Step C2 · You press **Refresh data**

**What you see.** "Refresh refresh-… requested". A new line appears in the *Refresh* table and
moves through the steps `ingest` → `features` → `data_gates` → `completed`, usually within ten
seconds for synthetic data.

**What happens.** This is the round trip from [section 2](#2-the-round-trip-every-action-follows),
three times over.

1. **Browser → API.** `POST /api/projects/large-cap-demo/refresh`. `refresh()` makes an ID such as
   `refresh-20261205-181055-5d11` and puts the command `refresh.requested` in
   `orchestrator.commands`. Reply: **202** with the ID.
2. **Orchestrator: start the run.** `on_command()` → `start_run(kind="refresh")`. It reads the
   project's settings and current gate settings, and stores them in the run's *pinned* record so
   the run cannot be affected by later changes. It adds a row to `registry.runs` with status
   `running`, publishes `run.started`, and enters the first *state*, `ingest`. The Orchestrator
   is a *state machine*: a run is always in exactly one named state, and each reply moves it to
   the next.
3. **Orchestrator → Ingestion.** `go("ingest")` sends a job to `ingestion.jobs` with the vendor,
   universe, tickers and start date, and publishes `run.step`.
4. **Ingestion fetches and stores** (`backend/services/ingestion/main.py`, function `ingest()`):
   1. **What is new?** It reads what the *HDB* already holds. The HDB (historical database) is the
      platform's price history, kept as Parquet files in object storage. *Parquet* is a compressed
      file format for tables that stores each column together, so reading a few columns of many
      rows is fast. Tickers never seen before are fetched from the start date; known tickers only
      from a week before their last stored day, so late corrections by the vendor are caught.
   2. **Fetch through the facade.** `adapters.fetch()` (`ingestion/adapters.py`) picks the
      *adapter* for the chosen vendor. An adapter translates one vendor's format into the
      platform's standard table; a *facade* is the single function the rest of the code calls,
      which hides which adapter is behind it. Adding a vendor means adding one adapter class.
   3. **Keep the raw answer** at `raw/<vendor>/<date>/<time>.parquet`, untouched, for audit.
   4. **Normalise** (`normalise()`): consistent types and ticker spelling, sorted, and only
      *completed* trading days (never today's unfinished prices).
   5. **Check** (`check()`): drop impossible rows (zero or negative prices, a high below the low)
      and repeated rows, counting both.
   6. **Map IDs** (`hdb.map_ids()`): give each ticker a permanent *security ID* such as
      `SEC000004`, kept in `hdb/<vendor>/securities.parquet`. Tickers can change (a company
      renames itself); the security ID never does.
   7. **Stamp `known_at`** (`stamp_known_at()`): the moment the platform could first have known each
      price. A normal daily price gets its trading date at 21:00 UTC (after the US market closes).
      A price that differs from what the HDB already holds is a *restatement* (a correction from
      the vendor) and gets the time it arrived. Unchanged prices are dropped as already stored.
   8. **Append** (`hdb.append_prices()`): write the new rows as a new file,
      `hdb/<vendor>/prices/load_date=<date>/part-<time>.parquet`. Old files are never edited, so
      nothing the platform once knew is ever lost.
   9. **Universe membership** (`hdb.update_universe()`): record from which date each security
      belongs to the universe.
   10. **Snapshot** (`hdb.write_snapshot()`): write `hdb/<vendor>/_snapshots/<id>.json`, a
       *manifest* (a list describing a set of files) naming every price file, the `known_at`
       cutoff, the period covered, counts of new, restated and rejected rows, and a *fingerprint*
       (a short code computed from the file list; if any file changed, the code would differ).
       Runs refer to data by snapshot ID, so a run can be repeated on exactly the same data
       later. If nothing was new, the latest snapshot is reused instead.
   11. **Reply** `done` with the snapshot ID and the counts.
5. **Orchestrator → Features.** `on_reply()` stores the result, pins the snapshot ID on the run,
   publishes `run.step_done` and `data.ingested`, then sends a `build` job to `features.jobs`. The
   Features service builds the feature set as in [step G3](#step-g3--state-features).
6. **Orchestrator → Validation.** It sends the *data gates* job, as in
   [step G4](#step-g4--state-data_gates).
7. **Finish.** A refresh stops after the data gates: `finish()` sets the status `completed` (or
   `blocked` if a blocking data gate failed) and publishes `run.completed`.
8. **Browser.** Each event makes *Historical data* reload its tables and chart.

### Step C3 · What you can check afterwards

* *Historical data → Snapshots*: one row per snapshot with its counts and fingerprint.
* In local mode you can open the files yourself under `data/lake/hdb/` and `data/lake/raw/`.

### Step C4 · The daily automatic refresh

Nothing to press. While the backend runs, the Orchestrator's `scheduler()` checks every 30
seconds. On a weekday after `REFRESH_AT` (07:00) in `REFRESH_TZ` (Singapore), if a project has no
refresh run yet that day, it starts one exactly as in step C2, with `requested_by = scheduler`.
In production a Kubernetes *CronJob* (a task that runs on a timetable) sends the same command.

---

## 6. Flow D: looking at the historical data

### Step D1 · You open *Historical data*

**What happens.** Three GET requests, answered straight from storage (no broker):

| Request | API function | What it reads | Shown as |
| --- | --- | --- | --- |
| `GET /api/projects/{id}/snapshots` | `list_snapshots()` | every manifest in `hdb/<vendor>/_snapshots/` | the *Snapshots* table |
| `GET /api/projects/{id}/runs` | `list_runs()` | `registry.runs` | the *Refresh* table (refresh runs only) |
| `GET /api/projects/{id}/history?tickers=…` | `history()` | the latest snapshot's price files | the *Closing prices* chart |

### Step D2 · You tick or untick tickers on the chart

**What happens.** Each change sends a new `history` request. The API's `history()` calls
`hdb.snapshot_prices()`, which loads the snapshot's Parquet files and asks *DuckDB* (a database
engine that runs inside the Python program and queries Parquet files where they lie, with no
server) for a *point-in-time* read: for each security and date, keep only the latest row whose
`known_at` is at or before the snapshot's cutoff. It returns closing prices for the chosen
tickers, thinned to about 500 dates so the chart stays fast.

> **Why point-in-time matters.** If a price was corrected on 10 March, a backtest of 1 March must
> use the price known on 1 March, not the correction. Otherwise the test uses information from
> the future, which is called *look-ahead bias* or *leakage*, and makes results look better than
> they could ever be in real trading.

---

## 7. Flow E: features and cleansing

A *feature* is a number computed from raw data that a model uses as input, for example "today's
return". The *return* is how much a price changed, as a share of the previous price: from 100 to
102 is a return of 2% (0.02).

### Step E1 · You open *Features*

**What you see.** The feature catalogue, the cleansing rules, and statistics of daily returns
before and after cleansing.

**What happens.**

* The catalogue table comes from `GET /api/catalogue` (already loaded in step B1). It lists
  `ret_1d@v1` (daily total return, including dividends), `close@v1` (closing price),
  `adv_usd_20d@v1` (average daily traded value over 20 days, in US dollars) and `vol_63d@v1`
  (*volatility*: how much returns swing, over about three months, scaled to a year). The `@v1`
  is the feature's *version*. A published version never changes; a new formula would be `@v2`,
  so old runs stay repeatable.
* The statistics come from `GET /api/projects/{id}/features` → `features()`, which reads
  `features/<snapshot>-<cleansing code>/_profile.json` from storage. The *cleansing code* is a
  short hash of the cleansing settings, so each combination of settings has its own feature set.
  A *hash* is a short code computed from some content; the same content always gives the same
  code. The profile was written by the Features service during the last refresh or run.

### Step E2 · Understanding the cleansing rules

Real data has mistakes (a price typed as 1,800 instead of 180) and gaps. Cleansing is applied
to daily returns before any model sees them (`backend/shared/catalogue.py`, `cleanse()`):

| Rule | What it does |
| --- | --- |
| **Drop a security if missing more than** | Removes a stock with too many missing days, counted only while it belonged to the universe. |
| **Winsorisation** | Caps extreme values instead of deleting them. A *percentile* is the value below which a given share of observations fall: the 99.9th percentile is exceeded by only 0.1% of values. Values beyond the lower or upper percentile are pulled back to it. *Time series* compares each stock with its **own past** only (so it never uses the future); *cross-section* compares each day's stocks with each other (better for large universes). |
| **Flag daily moves larger than** | Lists very large moves for a person to look at; it does not change them. |

### Step E3 · You change a rule and press **Preview**

**What you see.** "Preview requested…", then a few seconds later the statistics switch to the
preview's numbers, headed *Preview*. Nothing is saved.

**What happens.** A round trip that writes nothing permanent:

1. **Browser → API.** `POST /api/projects/{id}/preview` with the rules. `preview()` checks them, makes
   a preview ID, sends the command `preview.requested`, and replies **202** with the ID. The page
   remembers this ID.
2. **Orchestrator** (`on_command()`) finds the latest snapshot and sends a `preview` job to
   `features.jobs`, labelled with the preview ID. (If there is no data yet it publishes
   `preview.failed`: "No data yet: refresh first".)
3. **Features** (`preview()` in `backend/services/features/main.py`) reads the snapshot point-in-time,
   applies your rules with `catalogue.build()`, computes before-and-after statistics and the
   data-quality numbers, and writes them to `features/_previews/<preview id>.json`.
4. **Reply → Orchestrator → event** `preview.done` with the preview ID.
5. **Browser.** *Features* sees an event carrying its own preview ID and fetches
   `GET /api/previews/<id>` → `get_preview()`, which reads that JSON file.

### Step E4 · You press **Save as project settings**

Same as step C1: `PUT /api/projects/{id}` updates `settings.projects`. The next refresh or run
builds a feature set with these rules (a new cleansing code, so a new folder under `features/`).
Feature sets built with earlier rules stay where they are, so earlier runs still point at the
exact data they used.

---

## 8. Flow F: approving a model

A *model* (here, a *QR model*, for quantitative research) is code written by a quant that gives
each stock a *score* on each date: higher means "expected to do better than the others". A
model must be approved by a second person before it can be used in runs.

### Step F1 · You open *Models*

**What you see.** The *model registry*: each model version with its mode, author, check results
and status.

**What happens.** `GET /api/models` → `list_models()` reads `registry.model_versions`.

A model version moves through four *statuses*:

| Status | Means | Set by |
| --- | --- | --- |
| `in review` | checks are running, or failed | the Orchestrator, when the version is submitted |
| `candidate` | contract, leakage and parity checks passed | the Orchestrator, when the Model Runner's check passes |
| `approved` | can be used in runs | an approver who is not the author |
| `retired` | kept to repeat old runs, but not offered for new ones | an approver |

### Step F2 · You click a model row

**What you see.** The checks in detail (described in [step J6](#step-j6--automatic-checks)) and the
model's contract. Nothing is requested: the row's data is already in the page.

### Step F3 · As **approver**, you type a reason and press **Approve**

**What you see.** "Approval sent to the Orchestrator." Within a second the status turns `approved`
and *Approved by* shows `approver`.

**What happens.**

1. **Browser → API.** `POST /api/models/<name>/<version>/approve` with your reason. `approve()` first
   runs `require("approver")`: as `quant` you would get **403** and nothing more happens. It sends
   the command `model.approved` and replies **202**.
2. **Orchestrator** (`set_status()`) checks the rules again, because the registry is its
   responsibility:
   * only a `candidate` can be approved;
   * the approver must not be the model's author (the *four-eyes principle*: two different people
     must agree);
   * a reason is required.

   If any rule fails, it publishes `model.rejected` with the reason, and *Models* shows it as a
   message. Otherwise it updates the row: status `approved`, who, when and why.
3. **Event** `model.status` → *Models* and *Experiments* reload the registry.

**Why the API doesn't just update the table itself.** The registry has exactly one writer, the
Orchestrator, so every change to it goes through one place that applies every rule and records
every change. The API only *asks*.

### Step F4 · As **approver**, you press **Retire** on an approved version

`POST /api/models/<name>/<version>/retire` → command `model.retired` → `set_status()` sets
`retired` → event `model.status`. New runs no longer pick it (they only pick `approved` versions);
old runs that pinned it can still be repeated, because its frozen package stays in
`images/<name>@<version>/` (see step J6).

---

## 9. Flow G: running a research experiment

A *research run* (or experiment) takes the project's data, runs each chosen model, judges the
results against the gates, combines the models into one portfolio, simulates trading it on
history, and writes a report.

### Step G1 · You choose models and rules on *Experiments*

**What you see.** Every model with an approved version, a tick box each, and their *parameters*
(settings the model's author allows you to change, within a range from the contract), then the
portfolio rules:

| Setting | Meaning |
| --- | --- |
| **Combine models** | *Equal weights* averages the models' scores. *By each model's past IC* gives more weight to models that have predicted well so far, using only results known before each date. *IC* is explained in [step H3](#step-h3--you-open-model-performance). |
| **Portfolio** | *Long* means buying a stock (profit if it rises); *short* means borrowing and selling it (profit if it falls). *Long-short* buys the top-scoring group and shorts the bottom group; *long-only* only buys. |
| **Quantiles** | How many equal groups stocks are sorted into by score. With 5, the top fifth is bought and the bottom fifth shorted. |
| **Position cap** | The largest share of the portfolio any one stock may take. |
| **Trading lag** | Days between deciding and trading. 1 means a decision made at today's close trades at the next close, which is realistic. |
| **Trading cost** | Cost of trading, in *basis points*: hundredths of a percent, so 10 bps = 0.1% of the amount traded. |

**What happens.** The page loads `GET /api/models` (to list approved versions with their parameter
ranges) and `GET /api/projects/{id}/runs` (for the *Runs* table). Choices stay in the page until
you save.

### Step G2 · You press **Save and run**

**What you see.** "Run run-… accepted (HTTP 202). Opening it…", then *Run detail* opens and its
steps light up one by one over about a minute.

**What happens.**

1. **Save.** `PUT /api/projects/{id}` as in step C1, so the run uses what is on screen.
2. **Start.** `POST /api/projects/{id}/runs` → `start_run()` makes a run ID, sends the command
   `run.requested`, replies **202**.
3. **Orchestrator: pin everything** (`start_run(kind="research")`). It reads the project's settings
   and the latest gate-settings version, then for each chosen model:
   * finds its latest `approved` version (`approved_version()`); if there is none, the run fails
     at once with "has no approved version";
   * checks your parameter values against the contract's ranges (`validate_params()`);
   * records the version and its *digest*. A digest is a fingerprint of the model's code (a
     `sha256` hash of every file). It guarantees the run uses exactly the code that was checked
     and approved.

   It also pins the latest snapshot that covers all the project's tickers, the gate-settings
   version and a hash of all the settings. All of this goes into the run's `pinned` record in
   `registry.runs`. Then: event `run.started`, and the first state: `features` if a snapshot was
   pinned, otherwise `ingest` (the same Ingestion step as in step C2).

The following steps are the run's states, in order. Each one is a round trip: job out, reply in,
event published, *Run detail* reloads.

### Step G3 · State `features`

**Orchestrator → `features.jobs`**, job `build` with the snapshot ID, tickers and cleansing rules.

**Features service** (`build()` in `backend/services/features/main.py`):

1. Works out the feature-set key `features/<snapshot>-<cleansing code>/`. If its `_profile.json`
   already exists (same data, same rules), it **reuses** it and replies at once.
2. Otherwise it reads the snapshot point-in-time with DuckDB (as in step D2), and the universe
   membership.
3. `catalogue.build()` (`backend/shared/catalogue.py`):
   * computes raw daily total returns: (close + dividend) ÷ previous close − 1;
   * applies the cleansing rules (step E2) and records what changed;
   * computes the other catalogue features from the cleansed returns and prices;
   * computes before-and-after statistics: count, mean (average), standard deviation (typical
     distance from the average), *skew* (whether big moves are mostly up or down), *kurtosis*
     (how often extreme moves happen), minimum, percentiles, maximum, missing share.
4. Writes each feature as its own file, `features/<…>/<feature>@v1/part-0.parquet`, one row per
   date and security, with the `known_at` of the price behind it.
5. Computes the **data-quality numbers** the data gates will judge (`quality()`): coverage, rows
   from the future, duplicate rows, missing share, share changed by winsorisation, and securities
   that left the universe.
6. Writes `_profile.json` and replies with the feature-set key and those numbers.

**Why a separate service builds features.** Models never read raw prices. They receive only the
features they declared, all computed one way, by one piece of code, with the same cleansing,
so two models are always compared on the same data.

### Step G4 · State `data_gates`

A *gate* is an automatic pass/fail check with a threshold, for example "coverage ≥ 0.9". A
*blocking* gate that fails stops the run; a *warning* gate that fails is only recorded.

**Orchestrator → `validation.jobs`**, job `evaluate` with stage `data`, the data gates from the
pinned gate settings, and the numbers from step G3.

**Validation service** (`evaluate()` in `backend/services/validation/main.py`) compares each number
with its threshold and writes one row per gate to `validation.gate_results` (the only service
allowed to). A missing number counts as a fail: a check that could not run has not passed. It
replies with `blocked: true/false` and the names of failed blocking gates.

| Data gate | Checks | Default |
| --- | --- | --- |
| `coverage` | share of the project's tickers that have data | ≥ 0.9, block |
| `future_rows` | rows dated or known after the snapshot's cutoff | ≤ 0, block |
| `duplicate_rows` | the same security and date twice | ≤ 0, warn |
| `missing_data` | share of missing returns while a member | ≤ 0.05, warn |
| `winsor_impact` | share of returns changed by winsorisation | ≤ 0.01, warn |
| `survivorship` | securities that left the universe and are kept | ≥ 1, warn |

> **Survivorship bias.** Studying only today's members of an index ignores companies that failed
> or were removed, which flatters backtests. The demo universe is a fixed list of today's
> members, so this gate warns by design, to show the problem.

**Orchestrator.** If blocked, it skips to `report` (step G10) and the run ends `blocked`.
Otherwise it moves on to `models`.

### Step G5 · State `models` (fan-out and join)

**Orchestrator → `models.jobs`**, **one job per model** (this is called *fan-out*). Each job carries
the model name, version, digest, parameters, where the feature set is (`inputs`) and where to write
results (`output`: `runs/<run>/alpha/<model>`). The run records which models it is waiting for;
*Run detail* shows "(waiting: …)".

**Model Runner** (`run()` in `backend/services/model_runner/main.py`) does not run the model itself.
It starts a **sandbox**: a separate Python process, `python -m runner.run_model`, given only the
settings it needs (the model, digest, input and output locations, parameters, and storage
access) and **no** database or broker credentials. Even faulty or malicious model code cannot
change the registry or send messages. In production the sandbox is a Kubernetes *Job* (a
one-off container) started from the model's own image, with its network blocked except for
storage.

**Inside the sandbox** (`main()` in `backend/runner/run_model.py`):

1. **Fetch the frozen package** (`fetch_package()`): copy `images/<model>@<version>/` from storage
   into a temporary folder and recompute its digest. If it differs from the pinned digest, stop
   with an error: the code is not what was approved.
2. **Read the contract and parameters**; check the parameters are within range.
3. **Load only the declared features** (`load_features()`) into one table (one row per date and
   security, one column per feature), and remove securities failing the contract's filters on
   each date (minimum price, minimum daily traded value).
4. **Run the model** (`run_raw()`), in its *mode*:
   * **Function mode** (`momentum_12_1`): for each *rebalance date* (the last trading day of each
     month, when the portfolio would be adjusted), call the model's `generate()` with the data
     **cut at that date** and limited to the look-back window. The model cannot use a future row
     because it never receives one.
   * **Notebook mode** (`reversal_1m`): run the quant's Jupyter notebook once over the whole
     history with *papermill*. A *Jupyter notebook* is a document of code cells run in order,
     popular for research. papermill runs a notebook from code: it finds the cell tagged
     `parameters`, inserts a cell after it with this run's values (input path, output path,
     `window`), runs every cell and saves the executed notebook as a record.
5. **Check the output** (`check_output()`): scores exist, only known security IDs, no infinite values.
6. **Normalise.** `snap()` moves month-end labels (such as 31 May) to the last trading day (Friday
   29 May). `zscore_by_date()` turns each date's scores into *z-scores*: subtract that date's
   average and divide by its standard deviation, so every model's scores have the same scale (0
   is average, +1 is one standard deviation above). Values beyond ±3 are capped so one extreme
   stock cannot dominate. The result is the model's *alpha vector*: one comparable score per
   stock per date ("alpha" means expected performance beyond the market).
7. **Leakage audit** (`leakage_audit()`), two tests:
   * *Timestamp audit*: count input rows that became known after the decision they fed. Must be 0.
   * *Perturbation test*: shuffle every value after a cut-off date, run the model again, and check
     that no score up to the cut-off changed. A model that only looks backwards cannot be affected
     by the future. Run at two cut-offs.
8. **Write results** to `runs/<run>/alpha/<model>/`: `alpha.parquet`, `raw.parquet` (scores before
   normalising), `executed.ipynb` (notebook mode), and `meta.json` (dates covered, *signal
   coverage* = the lowest share of stocks with a score on any date, and the audit results).

**Model Runner** waits for the sandbox to finish, reads `meta.json` and replies.

**Orchestrator (the *join*).** Each reply removes that model from the waiting list. Only when the
list is empty does the run move on. The local stand-in has one Model Runner process, so models
run one after another; on the cluster each would be its own Kubernetes Job, running in parallel.

### Step G6 · State `model_gates`

**Orchestrator** gathers per-model numbers (`model_metrics()`):

* `leakage_failures`: 1 for a failed timestamp audit plus 1 for a failed perturbation test;
* `parity_max_diff`: the parity result stored with the version when it was checked (step J6),
  only if the pinned digest is the one that passed;
* `signal_coverage` from `meta.json`.

**→ Validation** evaluates the `models` gates for each model, as in step G4: `leakage` ≤ 0,
`parity` ≤ 1e-9 (0.000000001) and `signal_coverage` ≥ 0.8, all blocking by default.

### Step G7 · State `portfolio`

**Orchestrator → `portfolio.jobs`**, job `simulate` with each model's alpha-vector location, the
feature set and your portfolio rules.

**Portfolio service** (`simulate()` in `backend/services/portfolio/main.py`):

1. **Model Manager** (`evaluate()`), per model:
   * *Forward returns*: what each stock actually returned over the model's horizon (21 trading
     days, about a month) after each rebalance date. These are computed here, never inside a
     model, so the rules about timing live in one place.
   * *IC per date*: the *rank correlation* between the scores and those forward returns. Rank
     the stocks by score and by what they then returned; +1 means the orders matched perfectly, 0
     means no relation, −1 means exactly reversed.
   * Summary: mean IC, its *t-statistic* (how many standard errors the mean is from zero; above
     about 2 suggests the result is not luck), *hit rate* (share of dates with IC > 0), *IC
     decay* (IC measured 1, 5, 10, 21, 42 and 63 days ahead, showing how long the signal stays
     useful), *quantile returns* (average return of each score group), and *rank autocorrelation*
     (how similar each month's ranking is to the last; high means little trading).
2. **Ensemble Combiner** (`combine()`): one combined score per stock and date, using equal weights
   or past-IC weights (step G1), re-normalised to z-scores.
3. **Portfolio rules** (`target_weights()`): turn the combined scores into *weights* (the share of
   money in each stock, positive for long, negative for short), with the position cap.
4. **Venue** (`BacktestVenue.execute()`): a *backtest* simulates holding those weights through
   history. Weights decided on a rebalance date start earning after the trading lag and are held
   until the next rebalance. Each day's return is the weighted sum of the stocks' returns;
   trading costs are charged on the amount traded. `PortfolioVenue` is a facade: an
   `IBKRPaperVenue` (paper trading through Interactive Brokers) would slot in later without
   changing the code above it.
5. **Statistics** (`stats()`): annual return, *volatility*, *Sharpe ratio* (return per unit of
   risk: average daily return ÷ its standard deviation, scaled to a year; above 1 is good), and
   *maximum drawdown* (the largest fall from a peak). Computed before and after costs.
6. **Walk-forward check**: Sharpe ratio on the first 70% of the period (*in-sample*) and on the last
   30% (*out-of-sample*), and their ratio. A strategy that only worked in the early part was
   probably fitted to noise.
7. Writes `runs/<run>/analytics.json` (everything the pages show), `portfolio/weights.parquet` and
   `portfolio/daily.parquet`, and replies with the headline numbers.

### Step G8 · State `portfolio_gates`

**→ Validation** evaluates the `portfolio` gates: `ic_significance` (t-stat ≥ 2), `walk_forward`
(out-of-sample ÷ in-sample Sharpe ≥ 0.5) and `costs` (Sharpe after costs > 0). All are warnings by
default: they inform the researcher rather than stop the run.

### Step G9 · (Only if blocked or failed) straight to the report

If a blocking gate failed in step G4 or G6, or a job failed three times
([section 14](#14-when-something-goes-wrong)), the Orchestrator records why and jumps to `report`.
Stopped runs are still documented.

### Step G10 · State `report`

**Orchestrator → `reporting.jobs`**, job `build`.

**Reporting service** (`build()` in `backend/services/reporting/main.py`) only reads the database. It
gathers the run's row, its gate results, `analytics.json` and the feature profile, and writes:

* `reports/<run>/report.html`: one self-contained page (what ran, data and cleansing, every gate,
  per-model results, the backtest and its chart, any error);
* `runs/<run>/manifest.json`: everything needed to repeat the run: the pinned snapshot and
  fingerprint, model versions and digests, gate-settings version, settings hash, software
  versions, and where every output is.

**Orchestrator** (`finish()`): status `completed`, `blocked` or `failed`, finish time, event
`run.completed` (or `run.blocked`, `run.failed`). The *Experiments* run list and *Model
performance* reload.

---

## 10. Flow H: reading the results

### Step H1 · You open *Run detail*

**What happens.** `GET /api/runs/<run id>` → `get_run()` joins three sources: the run's row in
`registry.runs` (status, state, pinned record, results, error), its rows in
`validation.gate_results`, and `runs/<run>/analytics.json` from storage. While the run is going,
the page reloads on every event carrying this run's ID.

**What you see.**

* The **steps** strip: green = done, blue = in progress, red = failed, dashed = skipped (for
  example `ingest`, when an existing snapshot was used).
* **Pinned when the run started**: snapshot and fingerprint, gate-settings version, settings hash,
  each model's version, digest and parameters.
* **Gates**: every gate, with its value, rule, severity and outcome (`pass`, `warn`, `fail`). Hover
  over a row for what it checks.
* **Portfolio backtest**: headline numbers and the growth of 1 (dollar) over time, before and
  after costs.
* **Latest target weights**: what the portfolio would hold now (green = long, red = short).

### Step H2 · You press **Open report**

`GET /api/runs/<run id>/report` → `report()` returns `reports/<run>/report.html` from storage. It
opens in a new tab and can be saved or emailed as one file.

### Step H3 · You open *Model performance*

**What happens.** `GET /api/projects/{id}/performance` → `performance()` reads all finished research
runs from `registry.runs` (each run's per-model summary) and the latest run's `analytics.json`.

**What you see, and how to read it.**

| Element | How to read it |
| --- | --- |
| **Table** | Mean IC around 0.02–0.05 is useful in practice; negative means the model points the wrong way. t-stat above 2 suggests it is not luck. |
| **Cumulative IC** | The running total of IC over time. A steady rise means the model keeps being right; a fall means it keeps being wrong. |
| **IC decay** | IC at different horizons. A momentum signal often strengthens over weeks; a reversal signal is about the short term. |
| **Score buckets** | Average next-month return of each fifth of stocks by score (Q1 lowest, Q5 highest). A good model shows a staircase rising from Q1 to Q5. |
| **Across runs** | The same model's results in every run, to see whether settings changes helped. |

With the synthetic demo data, momentum's staircase rises (the made-up prices contain slow
trends) and reversal's falls, so combining them cancels out. That is a realistic lesson: two
signals can work against each other.

---

## 11. Flow I: changing the validation gates

### Step I1 · You open *Validation gates*

`GET /api/projects/{id}/gates` → `get_gates()` reads every version in `settings.gate_settings`: the
newest one is shown for editing, all of them in *History*.

### Step I2 · You change a threshold or severity, give a reason, press **Save as version N**

**What happens.** `PUT /api/projects/{id}/gates` → `save_gates()` checks the input (Pydantic; the
reason is required) and **adds a new row** with the next version number, author, reason and time.
It never edits an old version. Event `gates.updated`.

**Why versions instead of editing.** Each run pins the gate-settings version it started with
(step G2). Loosening a rule later cannot quietly change how an earlier run was judged, and the
history shows who changed what and why: an *audit trail*.

### Step I3 · You run again

The new run pins the new version. Try making `missing_data` blocking with threshold 0: the next
run stops at `data_gates` with status `blocked`, the report's red banner names the gate, and
*Run detail* shows the steps after `data_gates` as skipped.

---

## 12. Flow J: connecting a new model

This is the most involved flow. It follows section 7 of the architecture document: a quant
connects a new model through the web app, the platform checks it automatically, a second person
approves it, and it is used in a run.

### Step J1 · Prepare the notebook (on your own computer)

Add a first cell tagged `parameters` (in Jupyter: *View > Cell Toolbar > Tags*) with the input
path, output path and your parameters' defaults, and a last cell that saves the scores (rows =
dates, columns = security IDs) to the output path. The README's
[section 4.2](README.md#42-path-1-the-register-model-wizard-notebook-no-git-needed) has an example.
No platform code is involved yet.

### Step J2 · You press **Download golden inputs** on *Models*

**What happens.** `GET /api/golden-inputs` → `golden_inputs()` returns `tests/golden/inputs.parquet`.

The *golden inputs* are a frozen extract of data (20 securities, 2019 to 2023, every catalogue
feature) that never changes. You run your notebook on it in your own environment and keep the
result as `expected.parquet`: the *golden output*. Later, the platform runs your code on the same
inputs and must get the same numbers. This is the *parity audit* (step J6).

### Step J3 · You press **Register model** and fill in the wizard

**What you see.** A form. As you type, the *Checks* box lists problems and *The contract it will
create* shows the contract YAML. *YAML* is a plain-text format for settings, using indentation
and `key: value` lines.

**What happens.** About 0.4 seconds after you stop typing (so not on every key press), the page
sends everything so far to `POST /api/models/validate` → `validate_model()` → `_problems()`, which
checks:

* the contract fields (`Contract.problems()` in `backend/runner/contract.py`): a valid name; a
  version in `MAJOR.MINOR.PATCH` form such as `1.0.0`; mode `function` or `notebook`; every feature
  exists in the catalogue; the universe exists; each parameter's default lies within its range;
* the version is higher than any existing version of that model;
* the notebook can be read and has a cell tagged `parameters`;
* the golden output can be read as Parquet and only uses security IDs from the golden inputs.

It answers with the problems and the YAML preview. Nothing is saved. **Submit for review** stays
disabled until there are no problems and both files are attached.

Wizard fields, briefly: **universe** and **filters** decide which stocks the model sees (filters
drop, on each date, stocks below a minimum price or daily traded value); **frequency** is how
often it rebalances; **look-back** is how many trading days of history one date's score needs;
**horizon** is how far ahead the score is meant to predict; **features** are the inputs it receives.

### Step J4 · You press **Submit for review**

**What you see.** The wizard closes with "… submitted: checks are running (status: in review)",
and the new version appears in the registry as `in review`, with checks "running…".

**What happens.**

1. **Browser → API.** `POST /api/models` with the contract, the files (as *base64*, a way of
   writing file contents as plain text inside a request) and the golden output. `register_model()`
   repeats every check from step J3 on the server (never trust the browser alone), sets you as
   the author, then **writes the files**: `models/<name>/` (your notebook and the generated
   `contract.yaml`) and `tests/golden/<name>/expected.parquet`. This is the local stand-in for what
   production does: open a *pull request* (a proposed change to the code repository, reviewed
   before it is accepted) through a GitHub App.
2. **API → Orchestrator.** Command `model.submitted`. Reply **202**.
3. **Orchestrator** (`submit_model()`) adds the version to `registry.model_versions` as `in review`
   (or refuses with `model.rejected` if that version is already a candidate or approved), publishes
   `model.submitted`, and sends a `check` job to `models.jobs`.

### Step J5 · (Behind the scenes) The Model Runner checks the model

**Model Runner** (`check()` in `backend/services/model_runner/main.py`) computes the folder's digest,
then starts another sandbox, `python -m runner.check_model models/<name>`. This is exactly the
command the GitHub Actions workflow (`.github/workflows/model-checks.yml`) runs on every pull
request in production. *GitHub Actions* is GitHub's service for running automatic checks (*CI*,
continuous integration) on every proposed change.

### Step J6 · Automatic checks

**`check_model.check()`** (`backend/runner/check_model.py`) runs three checks on the golden inputs:

1. **Contract**: as in step J3, plus "the model name matches its folder name".
2. **Leakage audit**: runs the model through the platform's path (the same `run_raw()` as in a real
   run), then the timestamp audit and the perturbation test (step G5, point 7). This is what
   catches mistakes such as a *centred rolling window* (an average that uses days on both sides of
   each date) or `shift(-1)` (reading tomorrow's value).
3. **Parity audit** (`parity()`): compares the platform's raw scores with your golden output. They
   must match within 1e-9, with missing values in the same places. Wrapping code can change
   results quietly (different sorting, missing-value handling, library versions); this proves it
   did not. The tolerance is tiny but not zero, because computers store decimals approximately,
   and adding numbers in a different order can change the 15th digit.

It prints a JSON report. *JSON* is a plain-text format for structured data, using `{ }` and `[ ]`.

**If all three pass**, the Model Runner copies the model folder into object storage at
`images/<name>@<version>/`. This frozen copy, with its digest, stands in for the model's
*container image* in Amazon ECR (Elastic Container Registry, where production keeps packaged
programs). Runs always use this frozen copy, never the live folder. It publishes `model.checked`
and replies with the digest and report.

**Orchestrator** (`on_model_checked()`): passed → status `candidate` with the digest; failed →
stays `in review` with the report. Event `model.status` → *Models* reloads, showing "passed" or
"failed". Click the row to see the details.

### Step J7 · Approve, then run

* **Approve**: as approver, exactly as in [Flow F](#8-flow-f-approving-a-model).
* **Run**: on *Experiments* the new model now appears; tick it, set its parameters, press **Save
  and run**: exactly [Flow G](#9-flow-g-running-a-research-experiment). The run pins its digest,
  and the sandbox checks it (step G5, point 1).

### Step J8 · The alternative: connecting through Git and **Sync from models/ folder**

Quants who prefer code repositories write the model folder and contract themselves (README
[section 4.3](README.md#43-path-2-through-git-function-mode-or-a-notebook-without-the-wizard)), run
`python -m runner.check_model ../models/<name>` locally (the same checks), and open a pull request,
where the GitHub Actions workflow runs the checks again and a reviewer merges it.

Locally, pressing **Sync from models/ folder** sends `POST /api/models/sync` → command `models.sync`
→ Orchestrator `sync_models()`, the same function that runs at start-up (step A1). For each
`contract.yaml` in `models/`:

* a version the registry has not seen → submitted, as in step J4 point 3;
* a version still `in review` whose files changed → checked again;
* a version already `candidate` or `approved` whose files changed **without a new version number**
  → not overwritten; the event `model.changed` asks for the version to be raised. Runs keep using
  the frozen package they pinned.

---

## 13. The same flows with Docker and on AWS

The code is identical in all three settings. Only `shared/broker.py`, `shared/db.py` and
`shared/storage.py` switch backend, depending on whether `AMQP_URL`, `DATABASE_URL` and
`S3_ENDPOINT` are set.

| In the steps above | Local | Docker Compose | AWS (the architecture document) |
| --- | --- | --- | --- |
| Browser reaches the API through | Vite dev server | Vite in the `web` container | CloudFront (content delivery), WAF (web firewall), Application Load Balancer |
| Who you are | user picker, `X-User` header | same | Amazon Cognito sign-in |
| Each service runs as | a process from `run_local.py` | a container | a deployment on EKS (Amazon's managed Kubernetes) |
| A job "goes into a queue" | a row in `data/broker.sqlite` table `jobs`, which a worker *leases* (reserves for 15 minutes) | a message published to RabbitMQ's `jobs` *exchange* (a router), delivered to the queue with the same name | the same, on Amazon MQ |
| A retry "waits 2 then 4 seconds" | the row gets a later `available_at` | the message waits in `<queue>.retry` and expires back into the queue | same |
| A job parked after three failures | row in queue `<queue>.dead` | message in RabbitMQ queue `<queue>.dead` | same, plus an alert in Grafana |
| An event is published | a row in table `events`, read by the API every 0.5 s | a message on the `events` *topic exchange*; the API keeps a private queue bound to it | same |
| Database tables | three SQLite files | PostgreSQL schemas, one login role per service | Amazon RDS for PostgreSQL |
| Object storage keys (`hdb/…`, `runs/…`) | files under `data/lake/` | objects in MinIO bucket `alphanorm` | objects in Amazon S3 |
| The model sandbox | a subprocess | a subprocess in the Model Runner container | a Kubernetes Job from the model's ECR image, network blocked except S3 |
| The daily refresh trigger | Orchestrator's `scheduler()` | same | a Kubernetes CronJob |

With Docker you can watch the infrastructure directly: RabbitMQ's management page at
http://localhost:15672 shows each queue filling and emptying during a run, and MinIO's console at
http://localhost:9001 shows the files appearing under `hdb/`, `features/`, `runs/` and `reports/`.

---

## 14. When something goes wrong

### A service hits an error

In `worker.run()` the handler's error is caught and `broker.retry_or_dead()` decides:

1. **First failure** → the job goes back in the queue to be tried again after 2 seconds
   (*attempt 2*).
2. **Second failure** → again after 4 seconds (*attempt 3*). Waiting longer each time gives a
   flaky vendor or network time to recover.
3. **Third failure** → the job is *dead-lettered*: parked in `<queue>.dead` for a person to inspect,
   and a `failed` reply goes to the Orchestrator.

The backend terminal shows each attempt: `... failed, will retry: <error>`, then
`... failed for good, parked in ingestion.jobs.dead`.

**Orchestrator on a failed reply.** A research run records the error and still goes to `report`,
so the report says what broke, then ends `failed`. A refresh ends `failed` at once, and research
runs keep using the previous snapshot, which is still complete and valid.

### A service crashes mid-job

* **Locally**: `run_local.py` restarts the crashed process within two seconds. The job it was
  holding was only *leased*, so after the lease runs out (15 minutes) another worker takes it again.
* **With RabbitMQ**: a job is only *acknowledged* (removed) after the work finishes, so RabbitMQ
  gives an unfinished job to the next worker as soon as the connection drops.

### Duplicate or late replies

The Orchestrator ignores a reply for a run that has already finished, or for a step the run is no
longer in, so a retried job that finishes twice cannot move a run on twice.

### Where to look

| Question | Where |
| --- | --- |
| What step is my run in, and why did it stop? | *Run detail* (steps strip, error line, gate table) |
| What exactly happened, step by step? | the backend terminal |
| Which jobs are waiting or parked? | `GET http://localhost:8000/api/health` (queue sizes), or RabbitMQ's page with Docker |
| What did a model actually compute? | `data/lake/runs/<run>/alpha/<model>/` (with `executed.ipynb` for notebooks) |
| Why is my model stuck `in review`? | click it on *Models*, or run `python -m runner.check_model ../models/<name>` in `backend/` |

---

## Glossary

| Term | Meaning |
| --- | --- |
| **202 Accepted** | HTTP answer meaning "accepted; it will be done in the background". |
| **403 / 422** | HTTP answers: not allowed (missing role) / input failed checks. |
| **Adapter, facade** | An adapter translates one outside system's format into the platform's; a facade is the one entry point that hides which adapter is used. |
| **Alpha vector** | One normalised score per stock per date from a model; higher = more attractive. |
| **API, endpoint** | The set of addresses programs call; one address is an endpoint. |
| **Backtest** | A simulation of a strategy on past data. |
| **Base64** | Writing file contents as plain text so they fit inside a request. |
| **Basis point (bp)** | One hundredth of a percent (0.01%). |
| **Blocking / warning gate** | A failed blocking gate stops the run; a failed warning gate is only recorded. |
| **Broker, queue, job, event** | The post office between services; a queue holds jobs until one worker takes each; an event is news broadcast to all listeners. |
| **Candidate** | A model version whose automatic checks passed, waiting for approval. |
| **CI** | Continuous integration: automatic checks on every proposed code change (here, GitHub Actions). |
| **Cleansing** | Fixing or flagging bad data before use (missing-data rule, winsorisation, jump flags). |
| **Container, image** | A packaged, isolated program; the image is the package, a container is it running. |
| **Contract** | `contract.yaml`: what a model needs (features, universe, look-back, parameters) and returns. |
| **Coverage** | Share of the universe that has data (data gate) or a score (signal coverage). |
| **Dead letter** | A job parked after failing three times. |
| **Digest, hash, fingerprint** | Short codes computed from content; any change to the content changes the code. |
| **Dividend** | Cash a company pays its shareholders. |
| **DuckDB** | A database engine inside the Python program that queries Parquet files directly. |
| **Fan-out, join** | Sending one job per model at once; waiting until all have replied. |
| **Feature, feature catalogue** | A computed input for models; the list of available features with versions. |
| **Forward return** | What a stock returned after a date, over the model's horizon. |
| **Gate** | An automatic pass/fail check with a threshold. |
| **Golden inputs / output** | Frozen test data / your own code's result on it, used for the parity audit. |
| **HDB** | Historical database: append-only price history with `known_at`. |
| **HTTP request (GET, POST, PUT), header** | How a browser asks a server for something (get / do / replace); a header is a label on the request. |
| **IC (information coefficient)** | Rank correlation between scores and what followed; the main measure of a model's skill. |
| **In-sample / out-of-sample** | The part of history used to judge or tune / a later part held back as a fair test. |
| **JSON, YAML** | Plain-text formats for structured data and settings. |
| **`known_at`, point-in-time** | When a value first became known; reading only what was known at each date. |
| **Lease** | A temporary reservation of a job by a worker, so a crashed worker's job is retried. |
| **Leakage (look-ahead bias)** | Using information from the future in a past decision. |
| **Long, short, long-short** | Buying (profit if it rises); selling borrowed shares (profit if it falls); both at once. |
| **Manifest** | A file listing exactly which files and settings something used. |
| **Max drawdown** | The largest fall from a peak to a later low. |
| **MinIO, S3** | Object storage: MinIO on your machine, S3 on Amazon. |
| **Notebook, papermill** | A document of code cells; a tool that runs a notebook from code with injected parameters. |
| **Orchestrator, state machine** | The service that moves each run from state to state. |
| **Parameters** | Settings of a model you may change within the contract's ranges. |
| **Parity audit** | Proof that the platform reproduces the quant's own results within 1e-9. |
| **Parquet** | A compressed, column-by-column file format for tables. |
| **Percentile, winsorisation** | Value below which a given share of observations fall; capping values beyond a percentile. |
| **Perturbation test** | Scrambling the future and checking the past's scores do not change. |
| **Pinned** | Fixed at the start of a run (data, model versions, rules) so it can be repeated exactly. |
| **Port, process** | A numbered door a program listens on; one running program. |
| **PostgreSQL, SQLite** | Database server; single-file database with no server. |
| **Pull request** | A proposed code change, reviewed before it is merged. |
| **Quantile** | One of several equal groups after sorting (quintiles = 5 groups). |
| **RabbitMQ, exchange** | A message broker; an exchange routes each message to the right queues. |
| **Rank correlation** | How similar two orderings are, from −1 (reversed) to +1 (identical). |
| **Rebalance date** | A date on which the portfolio is adjusted (here, each month's last trading day). |
| **Registry** | The official record of runs and model versions (written only by the Orchestrator). |
| **Restatement** | A vendor's correction of an earlier value. |
| **Return** | Price change as a share of the previous price. |
| **Role** | A named set of permissions (for users, and for each service's database login). |
| **Sandbox** | A locked-down process that runs model code with no database or broker access. |
| **Schema, table** | A named group of tables; a grid of rows and columns. |
| **Security ID, ticker** | Permanent internal ID of a stock; its trading code (`AAPL`). |
| **Sharpe ratio** | Return per unit of risk, per year; higher is better. |
| **Snapshot** | A frozen, named view of the HDB that runs refer to. |
| **SSE (server-sent events)** | A connection the server keeps open to push events to the browser. |
| **Survivorship bias** | Flattering results by studying only companies that still exist today. |
| **t-statistic** | How many standard errors a mean is from zero; above ~2 suggests it is not luck. |
| **Universe** | The named list of stocks a project studies. |
| **Volatility, standard deviation** | How much values swing around their average. |
| **Walk-forward** | Comparing results on an earlier and a later part of history. |
| **Weights** | Share of the portfolio's money in each stock (negative = short). |
| **Worker** | A service's loop that takes jobs from its queue, does them and replies. |
| **z-score** | A value minus the average, divided by the standard deviation; 0 = average. |
