"""FactSet adapter: where the quants' existing FactSet loader plugs in.

In the real project this class wraps the existing FactSet access code (or FactSet's
Python SDK, the `fds.sdk.*` packages) and maps its output to the canonical schema in
qrp.contracts.PRICE_COLUMNS. Nothing else in the platform changes when it is wired in.

Credentials come from the environment or a secret manager (e.g. FACTSET_USERNAME,
FACTSET_API_KEY), never from project YAML. In a client deployment the client's own
FactSet entitlements are used, so no vendor data ships with the platform.
"""

from __future__ import annotations

from datetime import date


class FactSetSource:
    name = "factset"

    def fetch_prices(self, universe: list[str], start: date, end: date, **params):
        raise NotImplementedError(
            "FactSet adapter not wired in this sample. Wrap the existing FactSet loader here "
            "and return the canonical schema - see docs/extending.md."
        )
