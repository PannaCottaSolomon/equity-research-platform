# 0004 Python first; C++ kernels where profiling justifies them

**Status:** proposed

## Context

The research code and the quants are Python. The platform must stay readable by them,
build on Windows laptops and in client environments, and be handed over to a client's
team. Some numeric steps loop over every date and security, and Python cannot use
several cores inside one process for CPU-bound work.

## Decision

- Python for orchestration, models, API, dashboard and tests.
- C++ (pybind11, OpenMP) for numeric kernels that profiling shows are bottlenecks and that
  cannot be vectorised. Each kernel lives in `native/`, is optional, has a pure-Python
  twin, and is proven equal to it by a parity test.
- No JVM component in v1. Java or Kotlin is added only as a separate service if a
  client's middleware (Kafka Streams, Flink) or a vendor SDK requires it.
- q/kdb+ only as a production storage tier for tick or intraday data, behind the existing
  storage and `DataSource` interfaces.

## Consequences

- Quants can read and debug almost everything; one native toolchain to maintain.
- The first kernel (winsorisation) is 2.4-9.6x faster on one core and up to 5x on 16
  cores; pandas was already compiled underneath, so the gain is modest. Bigger gains are
  expected for path-dependent loops such as backtests with costs.
- CI builds the kernel, runs the suite with and without it, and the image smoke test
  fails if the kernel is not loaded.
