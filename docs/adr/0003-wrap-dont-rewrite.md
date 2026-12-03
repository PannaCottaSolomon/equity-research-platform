# 0003 Wrap research code, prove it with a golden test

**Status:** proposed

## Context

The research code works and its authors keep developing it. A rewrite would cost weeks,
introduce subtle numerical differences and take ownership away from the quants.

## Decision

Research code stays in its own package. The platform reaches it through a thin adapter
implementing `ResearchModel`, registered as an entry point. In week 1 the quants run their
code once on a frozen input dataset; inputs and outputs are saved as the golden dataset.
CI runs the production pipeline on the same inputs on every commit and fails on any
difference above 1e-9.

## Consequences

- Day-one integration does not wait for a refactor; refactoring happens later, behind the
  golden test.
- Forward returns and factor statistics live in the platform, so look-ahead handling is
  tested once for every model.
- Notebooks not ready for an adapter can run through papermill as an interim step.
