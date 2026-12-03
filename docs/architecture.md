# Architecture notes

The full design, delivery plan and diagrams are in the proposal. This page maps the
design onto this repository.

```
 Dashboard (Streamlit) ─┐
 REST API (FastAPI) ────┼──> runs table (queue) ──> worker x N ──> stage runner
 CLI (Typer) ───────────┘                                            │
                                                                     v
   ingest (a,b) -> profile_raw (c) -> cleanse (d) -> profile_clean (e) -> analytics (f,g,h)
        │  gates checked after every stage; a failed block gate stops the run
        v
   close-out, always: gate results, validation report (i,j), manifest + project report (k,l)

 Storage: PostgreSQL (system of record, queue, audit) + artefact store (Parquet, HTML, JSON)
 Packaging: one image; roles chosen by command: qrp api | qrp worker | qrp dashboard
```

## Run lifecycle

`queued -> running -> succeeded | blocked | failed`

- **succeeded**: every stage ran; no blocking gate failed (warnings allowed).
- **blocked**: a blocking gate failed; later stages were skipped on purpose.
- **failed**: an error; the stage, exception and logs (tagged with the run ID) say where.

## Decision records

- [0001 Modular monolith, one image](adr/0001-modular-monolith.md)
- [0002 PostgreSQL + Parquet rather than KDB+](adr/0002-postgres-parquet.md)
- [0003 Wrap research code, prove it with a golden test](adr/0003-wrap-dont-rewrite.md)
- [0004 Python first; C++ kernels where profiling justifies them](adr/0004-languages.md)
