# 0002 PostgreSQL + Parquet rather than KDB+

**Status:** proposed

## Context

Daily equity data for factor research: about 3,000 US stocks over 20 years is roughly
15 million rows per field. The system must be transferable to client environments.

## Options

| Option | For | Against |
| --- | --- | --- |
| KDB+/q | Industry standard for tick data; very fast time-series queries | Commercial licence; scarce q skills; hard to hand over to client IT |
| DuckDB only | Zero setup; fast columnar analytics | One writer at a time; does not suit an API plus several workers |
| PostgreSQL + Parquet | Free; managed in every cloud; known to client IT; concurrent writers; Parquet is what quants already use | Slower than KDB+ on tick data, which is out of scope |

## Decision

PostgreSQL is the system of record (reference data, prices, runs, gates, artefact
index). Immutable snapshots and results are Parquet files on object storage, read with
DuckDB or Polars for heavy analytics.

## Revisit when

Intraday or tick data comes into scope. Then evaluate KDB+ or ArcticDB for that data only,
beside PostgreSQL.
