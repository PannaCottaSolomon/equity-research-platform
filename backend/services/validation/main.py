"""Validation service: the gate engine. The only writer of the `validation` schema.

Queue: validation.jobs. Step `evaluate`, payload {run_id, stage, gates, metrics}:
    gates    this stage's gate settings, pinned when the run started
    metrics  {subject: {metric: value}}; subject is "run" or a model name

Each gate compares one metric to a threshold. A failed `block` gate stops the run (it goes
straight to the report, which explains why); a failed `warn` gate is recorded and shown.
A missing metric counts as a failure: a check that could not run has not passed.
The default gate settings are in shared/defaults.py; each project versions its own copy.
"""

import operator

from shared import db, worker

OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt, "==": operator.eq}


def evaluate(payload: dict) -> dict:
    run_id, stage = payload["run_id"], payload["stage"]
    results = []
    for gate in payload["gates"]:
        for subject, values in payload["metrics"].items():
            value = values.get(gate["metric"])
            passed = value is not None and OPS[gate["op"]](float(value), float(gate["threshold"]))
            outcome = "pass" if passed else ("fail" if gate["severity"] == "block" else "warn")
            results.append({"run_id": run_id, "stage": stage, "gate_id": gate["id"], "subject": subject,
                            "metric": gate["metric"], "value": None if value is None else float(value),
                            "op": gate["op"], "threshold": float(gate["threshold"]),
                            "severity": gate["severity"], "outcome": outcome,
                            "description": gate.get("description", "")})
    with db.connect() as conn:
        conn.execute("DELETE FROM validation.gate_results WHERE run_id = ? AND stage = ?", (run_id, stage))
        cols = list(results[0]) if results else []
        if results:
            conn.executemany(f"INSERT INTO validation.gate_results ({', '.join(cols)}) VALUES "
                             f"({', '.join('?' * len(cols))})", [tuple(r[c] for c in cols) for r in results])
    failed = [f"{r['gate_id']} ({r['subject']})" for r in results if r["outcome"] == "fail"]
    return {"blocked": bool(failed), "failed": failed,
            "warnings": sum(r["outcome"] == "warn" for r in results), "checked": len(results)}


if __name__ == "__main__":
    worker.run("validation", "validation.jobs", {"evaluate": evaluate})
