# Extending the platform

Every extension follows one pattern: implement a small interface, register it, pass the
tests every extension of that kind must pass. Platform code does not change.

## A new data source (MSCI, Bloomberg, a client's files)

1. Implement `fetch_prices(universe, start, end, **params)` returning a long frame with
   the columns in `qrp.contracts.PRICE_COLUMNS`.
2. Read credentials from the environment or a secret manager, never from project YAML.
3. Register it:

   ```toml
   [project.entry-points."qrp.sources"]
   msci = "alphanorm_sources.msci:MsciSource"
   ```

4. It must pass the canonical schema (`qrp.io.schema.PriceSchema`) and an ingestion
   integration test.

**Wiring FactSet.** Replace the body of `qrp/io/sources/factset.py` with a call to the
quants' existing FactSet loader (or FactSet's Python SDK), then rename columns to the
canonical schema. Point a project at it with `data.source: factset`.

## A new research model

1. Keep the research code where it is. Write an adapter with `name`, `version` and
   `compute_signals(returns, **params)` returning rebalance dates x tickers.
2. Register it under `qrp.models` (in this package or in the quants' own package).
3. `tests/test_model_contract.py` picks it up automatically: output shape and the
   look-ahead perturbation test.
4. Freeze a golden dataset with the quants (inputs + their outputs) and add a golden
   test like `tests/test_golden.py`.

Code that is not ready to be wrapped can run as a notebook stage through papermill
first, then be moved behind an adapter once the golden test exists.

## A new analytical gate

Add an entry to the project YAML. `metric` is `<stage>.<metric>`, using any metric a
stage returns (see `qrp/stages.py`):

```yaml
- {id: turnover_cap, metric: analytics.top_quantile_turnover, op: "<=", threshold: 0.6,
   severity: warn, description: Share of top-quintile names replaced per rebalance}
```

If the metric does not exist yet, return it from the relevant stage and unit-test it.

## A new pipeline stage

Write a class with `name`, `steps` and `run(ctx) -> dict[str, float]` (see
`qrp/stages.py`), and add it to the stage list. Examples: portfolio construction, a
backtest with transaction costs, risk attribution, or a v3 AI narrative stage.

## An AI agent (v3)

An agent is a stage: it reads the run's results from `ctx` (or, for external agents,
through platform tools exposed by an MCP server), writes narrative or tables, and is
followed by a verification gate that checks every number it wrote against the run's
results. It never changes numbers.

## A new deployment target

Same image. Add a Compose override, Helm values or a Terraform module, then run the
smoke test and `qrp doctor` in the new environment.
