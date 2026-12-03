"""Pipeline stages, one per group of workflow steps (a-h). Each returns its metrics.

A stage reads what earlier stages left in ``ctx.state``, writes its datasets to the
artefact store, adds sections to the reports and returns flat metrics that the gates
check. Adding a stage (portfolio construction, a backtest with costs, an AI narrative)
means adding a class with the same shape.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

import pandas as pd

from qrp import registry
from qrp.analytics import toolkit
from qrp.io.schema import content_hash, validate_prices
from qrp.quality.cleansing import cleanse, prices_wide, returns_from_prices
from qrp.quality.stats import describe_panel
from qrp.reporting import charts
from qrp.reporting.render import Section, fig_html, para, table_html
from qrp.storage import repository as repo
from qrp.storage.db import utcnow

if TYPE_CHECKING:
    from qrp.pipeline import RunContext


class Stage(Protocol):
    name: str
    steps: str

    def run(self, ctx: RunContext) -> dict[str, float]: ...


class Ingest:
    """a, b: pull from the configured source, validate, snapshot, upsert, read back."""

    name, steps = "ingest", "a, b"

    def run(self, ctx: RunContext) -> dict[str, float]:
        dc = ctx.config.data
        source = registry.get_source(dc.source)
        ctx.plugins["source"] = dc.source

        raw = source.fetch_prices(dc.universe, dc.start, dc.end, **dc.params)
        raw = raw.assign(date=pd.to_datetime(raw["date"]))
        requested = len(dc.universe) or raw["ticker"].nunique()
        duplicates = int(raw.duplicated(["ticker", "date"]).sum())
        as_of = min(pd.Timestamp(dc.end), pd.Timestamp.today().normalize())
        future_rows = int((raw["date"] > as_of).sum())

        prices = validate_prices(raw.drop_duplicates(["ticker", "date"], keep="last"))
        snapshot_id = content_hash(prices)
        key = f"snapshots/{dc.source}/{snapshot_id}.parquet"
        if not ctx.store.exists(key):  # snapshots are immutable
            ctx.store.write_parquet(key, prices)
        tickers = sorted(prices["ticker"].unique())

        with ctx.engine.begin() as conn:
            repo.record_snapshot(
                conn,
                snapshot_id=snapshot_id,
                source=dc.source,
                universe=tickers,
                start_date=dc.start,
                end_date=dc.end,
                row_count=len(prices),
                uri=key,
                created_at=utcnow(),
            )
            repo.upsert_prices(conn, prices, dc.source, snapshot_id)
        # The database is the system of record: downstream stages read what was stored.
        with ctx.engine.connect() as conn:
            stored = repo.load_prices(conn, tickers, dc.start, dc.end, dc.source)

        ctx.state["prices"] = stored
        ctx.snapshot = {"snapshot_id": snapshot_id, "source": dc.source, "rows": len(prices)}
        ctx.snapshot["uri"] = key
        repo.update_run(ctx.engine, ctx.run_id, snapshot_id=snapshot_id)
        ctx.save("input_snapshot.parquet", key, "dataset")
        return {
            "rows": float(len(stored)),
            "securities": float(stored["ticker"].nunique()),
            "coverage_ratio": stored["ticker"].nunique() / requested if requested else 0.0,
            "duplicate_keys": float(duplicates),
            "future_dated_rows": float(future_rows),
        }


class ProfileRaw:
    """c: descriptive statistics and charts on the data as stored."""

    name, steps = "profile_raw", "c"

    def run(self, ctx: RunContext) -> dict[str, float]:
        px = prices_wide(ctx.state["prices"])
        raw = returns_from_prices(px)
        stats = describe_panel(raw, "raw returns")
        ctx.state["stats_raw"] = stats
        worst = stats.by_security.sort_values("missing_share", ascending=False).head(5)
        ctx.add_section(
            "data_quality",
            Section(
                "Raw data: descriptive statistics",
                "c",
                para(
                    f"{px.shape[1]} securities, {px.shape[0]} trading days "
                    f"({px.index.min():%d %b %Y} to {px.index.max():%d %b %Y})."
                )
                + table_html(stats.summary.T)
                + fig_html(charts.normalised_prices(px))
                + para("Securities with the most missing returns:")
                + table_html(worst),
            ),
        )
        summary = stats.summary.iloc[0]
        return {
            "missing_share": float(summary["missing_share"]),
            "std": float(summary["std"]),
            "max_abs_return": float(max(abs(summary["min"]), abs(summary["max"]))),
        }


class Cleanse:
    """d: missing-data rules and cross-sectional winsorisation, as configured."""

    name, steps = "cleanse", "d"

    def run(self, ctx: RunContext) -> dict[str, float]:
        cfg = ctx.config.cleansing
        res = cleanse(ctx.state["prices"], cfg)
        ctx.state["returns_raw"], ctx.state["returns"] = res.returns_raw, res.returns_clean
        key = ctx.store.write_parquet(f"{ctx.prefix}/data/returns_clean.parquet", res.returns_clean)
        ctx.save("returns_clean.parquet", key, "dataset")

        w = cfg.winsorise
        actions = pd.DataFrame(
            {
                "rule": ["Drop sparse securities", "Cross-sectional winsorisation"],
                "setting": [
                    f"missing share > {cfg.max_missing_ratio:.0%}",
                    f"{w.lower:.1%} / {w.upper:.1%} per date" if w else "off",
                ],
                "effect": [
                    f"{len(res.dropped_securities)} dropped "
                    f"{res.dropped_securities[:5] if res.dropped_securities else ''}",
                    f"{res.metrics['clipped_share']:.2%} of observations clipped",
                ],
            }
        ).set_index("rule")
        ctx.add_section(
            "data_quality",
            Section("Cleansing applied", "d", table_html(actions)),
        )
        return res.metrics


class ProfileClean:
    """e: the same statistics after cleansing, side by side with the raw data."""

    name, steps = "profile_clean", "e"

    def run(self, ctx: RunContext) -> dict[str, float]:
        raw, clean = ctx.state["returns_raw"], ctx.state["returns"]
        stats = describe_panel(clean, "clean returns")
        before = ctx.state["stats_raw"].summary
        comparison = pd.concat([before, stats.summary]).T
        comparison["change"] = comparison["clean returns"] - comparison["raw returns"]
        ctx.add_section(
            "data_quality",
            Section(
                "After cleansing: statistics compared",
                "e",
                table_html(comparison)
                + fig_html(charts.return_histogram(raw, clean))
                + fig_html(charts.cross_sectional_dispersion(raw, clean)),
            ),
        )
        ctx.write_report("data_quality.html", "Data quality report", ["data_quality"])
        s = stats.summary.iloc[0]
        return {"std": float(s["std"]), "kurtosis": float(s["kurtosis"])}


class Analytics:
    """f, g, h: run the model plugin, then the platform's factor toolkit and report."""

    name, steps = "analytics", "f, g, h"

    def run(self, ctx: RunContext) -> dict[str, float]:
        mc, q = ctx.config.model, ctx.config.analytics.quantiles
        model = registry.get_model(mc.name)
        ctx.plugins["model"] = f"{model.name}@{model.version}"
        returns = ctx.state["returns"]

        signals = model.compute_signals(returns, **mc.params)
        if signals.empty:
            raise ValueError(f"Model '{mc.name}' produced no signals")
        fwd = toolkit.forward_returns(returns, signals.index)
        ic = toolkit.rank_ic(signals, fwd)
        summary = toolkit.ic_summary(ic)
        qr = toolkit.quantile_returns(signals, fwd, q)
        spread = (qr.iloc[:, -1] - qr.iloc[:, 0]).dropna()

        for name, frame in (
            ("signals", signals),
            ("rank_ic", ic.to_frame()),
            ("quantile_returns", qr),
        ):
            key = ctx.store.write_parquet(f"{ctx.prefix}/data/{name}.parquet", frame)
            ctx.save(f"{name}.parquet", key, "dataset")

        metrics = {
            **summary,
            "rank_autocorr": toolkit.rank_autocorrelation(signals),
            "signal_coverage_min": toolkit.signal_coverage(signals, returns.shape[1]),
            "top_quantile_turnover": toolkit.top_quantile_turnover(signals, q),
            "long_short_mean": float(spread.mean()) if spread.size else float("nan"),
            "n_rebalances": float(len(signals)),
        }
        table = pd.DataFrame({"value": metrics}).rename_axis("metric")
        ctx.add_section(
            "analytics",
            Section(
                f"Model {model.name} {model.version}: factor statistics",
                "f",
                para(
                    f"{len(signals)} rebalance dates from {signals.index.min():%b %Y} "
                    f"to {signals.index.max():%b %Y}; parameters {mc.params or 'default'}."
                )
                + table_html(table),
            ),
        )
        ctx.add_section(
            "analytics",
            Section(
                "Results charts",
                "g",
                fig_html(charts.ic_chart(ic))
                + fig_html(charts.quantile_bar(qr))
                + fig_html(charts.long_short_chart(qr)),
            ),
        )
        ctx.write_report("analytics.html", "Analytics report", ["analytics"])
        return metrics


DEFAULT_STAGES: list[Stage] = [Ingest(), ProfileRaw(), Cleanse(), ProfileClean(), Analytics()]
