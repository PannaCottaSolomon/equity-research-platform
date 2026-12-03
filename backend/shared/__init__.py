"""Shared library used by every service: settings, database, object store, broker, worker loop.

Local stand-ins and their production counterparts:
    db.py       SQLite file          ->  PostgreSQL (Amazon RDS)
    storage.py  local folder         ->  S3 data lake
    broker.py   SQLite job table     ->  RabbitMQ (jobs) and Kafka (events)
"""
