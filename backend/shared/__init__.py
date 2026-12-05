"""Code shared by every service: settings, the relational store (db), object storage
(storage), the message broker (broker), the worker loop (worker), the historical database
(hdb) and the feature catalogue (catalogue).

Each infrastructure module has a production-like backend (PostgreSQL, S3/MinIO, RabbitMQ)
and a local stand-in (SQLite, a folder, a SQLite job table), chosen by environment variables.
"""
