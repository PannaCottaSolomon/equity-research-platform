"""Validation service (workflow steps i, j): automatic pass/fail checks called gates.

A gate compares one metric with a threshold, e.g. "ingest.coverage_ratio >= 0.95".
Severity "block" stops the run when it fails; "warn" only flags it. The orchestrator calls
this service after each stage, and each gate is checked as soon as its metric exists.

Job payload: {run_id, metrics, gates}
"""

import math
import operator

from shared import db, worker

OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt,
       "==": operator.eq}


def evaluate(gate: dict, metrics: dict) -> dict | None:
    if gate["metric"] not in metrics:
        return None  # not produced yet; checked at a later stage
    value = metrics[gate["metric"]]
    ok = value is not None and not math.isnan(value) and OPS[gate["op"]](value, gate["threshold"])
    outcome = "pass" if ok else ("fail" if gate["severity"] == "block" else "warn")
    return {**gate, "value": value, "outcome": outcome}


def handle(p: dict) -> dict:
    with db.connect() as conn:
        done = {r["gate_id"] for r in conn.execute(
            "SELECT gate_id FROM gate_results WHERE run_id = ?", (p["run_id"],))}
    new = [r for g in p["gates"] if g["id"] not in done and (r := evaluate(g, p["metrics"]))]
    with db.transaction() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO gate_results (run_id, gate_id, metric, value, op, threshold,"
            " severity, outcome, description) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(p["run_id"], r["id"], r["metric"], r["value"], r["op"], r["threshold"],
              r["severity"], r["outcome"], r.get("description", "")) for r in new])
        blocked = conn.execute(
            "SELECT COUNT(*) FROM gate_results WHERE run_id = ? AND outcome = 'fail'",
            (p["run_id"],)).fetchone()[0] > 0
    return {"evaluated": [{"id": r["id"], "outcome": r["outcome"]} for r in new],
            "blocked": blocked}


if __name__ == "__main__":
    worker.run("validation", "validation", handle)
