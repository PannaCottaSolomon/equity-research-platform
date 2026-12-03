"""Render report sections into self-describing HTML (PDF/Excel exports come in v1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import plotly.graph_objects as go
from jinja2 import Environment, PackageLoader, select_autoescape
from plotly.offline import get_plotlyjs_version

_env = Environment(
    loader=PackageLoader("qrp", "reporting/templates"),
    autoescape=select_autoescape(["html", "j2"]),
)


@dataclass
class Section:
    title: str
    step: str  # workflow step letter(s), e.g. "c"
    body: str  # trusted HTML built by the helpers below


def table_html(df: pd.DataFrame, digits: int = 4) -> str:
    def fmt(x: float) -> str:  # counts as integers, everything else to `digits` places
        return f"{x:,.0f}" if float(x).is_integer() and abs(x) >= 1 else f"{x:,.{digits}f}"

    return df.to_html(classes="tbl", border=0, float_format=fmt, na_rep="-")


def fig_html(fig: go.Figure) -> str:
    return fig.to_html(full_html=False, include_plotlyjs=False, config={"displaylogo": False})


def para(text: str) -> str:
    from html import escape

    return f"<p>{escape(text)}</p>"


def render_report(
    *,
    title: str,
    run: dict[str, Any],
    sections: list[Section],
    gates: list[dict[str, Any]] | None = None,
    manifest: dict[str, Any] | None = None,
) -> str:
    template = _env.get_template("report.html.j2")
    return template.render(
        title=title,
        run=run,
        sections=sections,
        gates=gates or [],
        manifest=manifest,
        generated_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        plotly_version=get_plotlyjs_version(),
    )
