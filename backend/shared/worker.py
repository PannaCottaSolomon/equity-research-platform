"""The loop every pipeline service runs: take a job from its queue, do it, reply.

On success the worker sends {status: done, result} to the job's `reply_to` queue (normally
orchestrator.replies), echoing `correlation_id`, `step` and `context` so the Orchestrator can
move the run on. On an error the job is retried twice with a growing wait; after the third
failure it is parked in <queue>.dead and a {status: failed} reply is sent instead.
Services never call each other: they only answer the Orchestrator.
"""

import logging
import traceback
from collections.abc import Callable

from . import broker


def setup_logging(service: str) -> logging.Logger:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)-13s %(message)s",
                        datefmt="%H:%M:%S")
    for noisy in ("yfinance", "urllib3", "peewee", "pika", "papermill", "traitlets", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger(service)


def reply(msg: dict, *, result: dict | None = None, error: str | None = None) -> None:
    if not msg.get("reply_to"):
        return
    body = {"correlation_id": msg["correlation_id"], "step": msg["step"],
            "context": msg.get("context", {}), "status": "failed" if error else "done"}
    body.update({"error": error} if error else {"result": result or {}})
    broker.publish(msg["reply_to"], body)


def run(service: str, queue: str, handlers: dict[str, Callable[[dict], dict]]) -> None:
    """Serve `queue`. `handlers` maps a job's `step` to a function(payload) -> result."""
    log = setup_logging(service)

    def handle(_queue: str, msg: dict) -> None:
        ctx = msg.get("context") or {}
        subject = ctx.get("run_id") or ctx.get("preview_id") or ctx.get("name") or msg["correlation_id"][:8]
        label = f"{msg['step']} ({subject}{' ' + ctx['model'] if ctx.get('model') else ''}, attempt {msg.get('attempt', 1)})"
        log.info("%s started", label)
        try:
            handler = handlers.get(msg["step"])
            if handler is None:
                raise ValueError(f"{service} has no step '{msg['step']}'")
            result = handler(msg["payload"]) or {}
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            log.debug(traceback.format_exc())
            if broker.retry_or_dead(queue, msg, error):
                log.warning("%s failed, will retry: %s", label, error)
            else:
                log.error("%s failed for good, parked in %s.dead: %s", label, queue, error)
                reply(msg, error=error)
            return
        log.info("%s done", label)
        reply(msg, result=result)

    log.info("listening on %s", queue)
    broker.get().consume([queue], handle)
