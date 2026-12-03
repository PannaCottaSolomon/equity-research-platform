"""Plotly charts shared by the reports and the dashboard."""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go

INK, MUTED, ACCENT, ACCENT_2, GRID = "#1f2328", "#6e7781", "#2563eb", "#d97706", "#e5e7eb"


def _layout(fig: go.Figure, title: str, y_title: str = "", height: int = 340) -> go.Figure:
    fig.update_layout(
        title={"text": title, "font": {"size": 15, "color": INK}, "x": 0, "xanchor": "left"},
        height=height,
        margin={"l": 56, "r": 16, "t": 48, "b": 40},
        paper_bgcolor="white",
        plot_bgcolor="white",
        font={"family": "Inter, Segoe UI, sans-serif", "size": 12, "color": MUTED},
        legend={"orientation": "h", "y": -0.18, "x": 0},
        yaxis_title=y_title,
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID)
    fig.update_yaxes(gridcolor=GRID, zerolinecolor="#9ca3af")
    return fig


def return_histogram(raw: pd.DataFrame, clean: pd.DataFrame, bins: int = 120) -> go.Figure:
    # Bin here rather than in the browser: the report carries 120 counts, not every return.
    raw_v = raw.iloc[1:].to_numpy().ravel()
    raw_v = raw_v[~np.isnan(raw_v)]
    edges = np.histogram_bin_edges(raw_v, bins=bins)
    mids, width = (edges[:-1] + edges[1:]) / 2, edges[1] - edges[0]
    fig = go.Figure()
    for frame, name, colour in ((raw, "Before cleansing", ACCENT_2), (clean, "After", ACCENT)):
        v = frame.iloc[1:].to_numpy().ravel()
        counts, _ = np.histogram(v[~np.isnan(v)], bins=edges)
        fig.add_bar(x=mids, y=counts, width=width, name=name, marker_color=colour, opacity=0.55)
    fig.update_layout(barmode="overlay", bargap=0)
    fig.update_yaxes(type="log")
    return _layout(fig, "Daily returns before and after cleansing", "count (log scale)")


def cross_sectional_dispersion(raw: pd.DataFrame, clean: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(x=raw.index, y=raw.std(axis=1), name="Before", line_color=ACCENT_2)
    fig.add_scatter(x=clean.index, y=clean.std(axis=1), name="After", line_color=ACCENT)
    return _layout(fig, "Cross-sectional standard deviation of daily returns", "std")


def normalised_prices(px: pd.DataFrame, max_lines: int = 8) -> go.Figure:
    fig = go.Figure()
    for ticker in px.columns[:max_lines]:
        s = px[ticker].dropna()
        fig.add_scatter(x=s.index, y=100 * s / s.iloc[0], name=ticker, mode="lines")
    return _layout(fig, f"Prices rebased to 100 (first {max_lines} securities)", "index")


def ic_chart(ic: pd.Series) -> go.Figure:
    fig = go.Figure()
    fig.add_bar(x=ic.index, y=ic.values, name="Rank IC", marker_color="#93c5fd")
    fig.add_scatter(x=ic.index, y=ic.cumsum(), name="Cumulative IC", yaxis="y2", line_color=ACCENT)
    fig.update_layout(yaxis2={"overlaying": "y", "side": "right", "showgrid": False})
    return _layout(fig, "Rank IC per rebalance date, and cumulative", "rank IC")


def quantile_bar(qr: pd.DataFrame) -> go.Figure:
    means = qr.mean() * 100
    colours = [ACCENT if c == qr.columns[-1] else "#93c5fd" for c in qr.columns]
    fig = go.Figure(go.Bar(x=list(means.index), y=means.values, marker_color=colours))
    return _layout(fig, "Mean next-period return by signal quantile", "% per period")


def long_short_chart(qr: pd.DataFrame) -> go.Figure:
    spread = (qr.iloc[:, -1] - qr.iloc[:, 0]).dropna()
    fig = go.Figure()
    fig.add_scatter(x=spread.index, y=(1 + spread).cumprod(), line_color=ACCENT, name="Q top - Q1")
    return _layout(fig, "Cumulative top-minus-bottom quantile return", "growth of 1")
