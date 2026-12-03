"""The loop every pipeline service runs: take a job, do it, report back.

A job may carry `reply_to` (normally "orchestrator"). The worker then posts a
`step_done` or `step_failed` message to that queue, echoing the job's `context`, so the
orchestrator can move the run on. Services never call each other directly.
"""

import logging
import os
import time
from collections.abc import Callable

from . import broker, db
from .settings import POLL_SECONDS


def setup_logging(service: str) -> logging.Logger:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)-14s %(message)s",
                        datefmt="%H:%M:%S")
    for noisy in ("yfinance", "urllib3", "peewee"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger(service)


def _reply(payload: dict, job_id: int, *, result: dict | None = None, error: str | None = None):
    reply_to = payload.get("reply_to")
    if not reply_to:
        return
    message = {"type": "step_failed" if error else "step_done", "job_id": job_id,
               "context": payload.get("context", {})}
    if error:
        message["error"] = error
    else:
        message["result"] = result
    broker.publish_job(reply_to, message)


def run(service: str, queue: str, handler: Callable[[dict], dict]) -> None:
    db.init()
    log = setup_logging(service)
    worker_id = f"{service}:{os.getpid()}"
    log.info("listening on queue '%s'", queue)
    while True:
        job = broker.claim_job(queue, worker_id)
        if job is None:
            time.sleep(POLL_SECONDS)
            continue
        payload = job["payload"]
        label = f"job {job['id']} ({payload.get('type', queue)})"
        if job["status"] == "dead":
            log.error("%s dead-lettered after repeated worker loss", label)
            _reply(payload, job["id"], error="worker lost too many times")
            continue
        log.info("%s started, attempt %s", label, job["attempts"])
        try:
            result = handler(payload) or {}
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if broker.fail_job(job["id"], error):
                log.warning("%s failed, will retry: %s", label, error)
            else:
                log.error("%s failed for good: %s", label, error)
                _reply(payload, job["id"], error=error)
            continue
        broker.complete_job(job["id"], result)
        log.info("%s done", label)
        _reply(payload, job["id"], result=result)
