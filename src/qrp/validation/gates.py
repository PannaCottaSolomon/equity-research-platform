"""Gate engine. A gate compares one stage metric with a threshold.

The pipeline evaluates each gate as soon as its metric exists, so a failed blocking
gate stops the run immediately - before any analytics or report is built on bad data.
"""

from __future__ import annotations

import math
import operator
from dataclasses import asdict, dataclass

from qrp.config import GateConfig

OPS = {
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
    "==": operator.eq,
}


@dataclass
class GateResult:
    gate_id: str
    metric: str
    value: float | None
    op: str
    threshold: float
    severity: str
    outcome: str  # pass | warn | fail | not_evaluated
    description: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate(gate: GateConfig, metrics: dict[str, float]) -> GateResult | None:
    """Return the result, or None if the gate's metric has not been produced yet."""
    if gate.metric not in metrics:
        return None
    value = metrics[gate.metric]
    ok = value is not None and not math.isnan(value) and OPS[gate.op](value, gate.threshold)
    outcome = "pass" if ok else ("fail" if gate.severity == "block" else "warn")
    return GateResult(
        gate_id=gate.id,
        metric=gate.metric,
        value=None if value is None or math.isnan(value) else float(value),
        op=gate.op,
        threshold=gate.threshold,
        severity=gate.severity,
        outcome=outcome,
        description=gate.description,
    )


def not_evaluated(gate: GateConfig) -> GateResult:
    return GateResult(
        gate.id,
        gate.metric,
        None,
        gate.op,
        gate.threshold,
        gate.severity,
        "not_evaluated",
        gate.description,
    )
