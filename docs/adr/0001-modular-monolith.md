# 0001 Modular monolith, one image

**Status:** proposed

## Context

Four people (two quant developers, the project lead and one part-time platform engineer)
and about 80 build hours. The platform must run internally first, then be handed over to
run in a client's environment.

## Decision

One Python codebase with clear module boundaries (I/O, storage, quality, analytics,
validation, reporting, interfaces), packaged as one container image that runs as the API,
a worker or the dashboard depending on its command.

## Consequences

- One build, one version, one thing to deploy and hand over.
- No network calls between modules, so no service versioning or distributed debugging.
- Scaling is by worker replicas, which covers the expected load.
- Module boundaries are typed interfaces, so a module (for example ingestion) can become
  its own service later if load or team structure requires it.
