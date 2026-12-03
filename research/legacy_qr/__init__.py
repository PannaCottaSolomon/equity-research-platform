"""Stand-in for the quant team's existing research code.

In the real project this package is the quants' own code (or a notebook exported from
Jupyter), kept in its own repository and owned by them. The platform never edits it:
it imports it through a thin adapter (``qrp.analytics.models.legacy_momentum``) and the
golden test proves the production pipeline reproduces its numbers exactly.
"""

__version__ = "0.3.0"
