"""Reporting service: the run's report and its manifest. Reads the database, never writes it.

Queue: reporting.jobs. Step `build`, payload {run_id, status}.
    reports/<run>/report.html    one self-contained page: what ran, the gates, the results
    runs/<run>/manifest.json     everything needed to repeat the run exactly: snapshot and its
                                 fingerprint, model versions and digests, gate-settings version,
                                 settings hash, package versions, and where every output is
Production adds PDF and Excel renderings of the same content.
"""

import html
import platform
from importlib import metadata

from shared import db, storage, worker

CSS = """body{font:14px/1.5 system-ui,sans-serif;color:#1f2328;max-width:980px;margin:32px auto;padding:0 16px}
h1{font-size:22px}h2{font-size:17px;border-top:1px solid #e5e7eb;padding-top:12px;margin-top:32px}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
td,th{padding:5px 8px;border-bottom:1px solid #e5e7eb;text-align:right}td:first-child,th:first-child{text-align:left}
th{color:#6e7781}.pass{color:#15803d}.warn{color:#b45309}.fail{color:#b91c1c}.muted{color:#6e7781}
.banner{padding:10px 14px;border-radius:6px;background:#fef2f2;color:#991b1b;margin:12px 0}"""


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:,.4g}" if abs(v) < 1e-3 and v != 0 else f"{v:,.4f}"
    return html.escape(str(v))


def _table(rows: list[dict], cols: list[str]) -> str:
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(
        f"<td class='{html.escape(str(r.get(c)))}'>{_fmt(r.get(c))}</td>" if c == "outcome"
        else f"<td>{_fmt(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def _line_svg(series: dict[str, list[float]], w: int = 900, h: int = 180) -> str:
    colours = ["#2563eb", "#d97706", "#059669"]
    values = [v for s in series.values() for v in s]
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    lines = []
    for (name, s), colour in zip(series.items(), colours):
        pts = " ".join(f"{i * w / max(len(s) - 1, 1):.1f},{h - (v - lo) / span * h:.1f}" for i, v in enumerate(s))
        lines.append(f'<polyline fill="none" stroke="{colour}" stroke-width="2" points="{pts}"><title>{name}</title></polyline>')
    legend = " ".join(f"<span style='color:{c}'>&#9632; {html.escape(n)}</span>" for n, c in zip(series, colours))
    return f'<svg viewBox="0 -4 {w} {h + 8}" width="100%" height="{h}">{"".join(lines)}</svg><p class="muted">{legend}</p>'


def build(payload: dict) -> dict:
    run_id = payload["run_id"]
    with db.connect() as conn:
        run = conn.one("SELECT * FROM registry.runs WHERE id = ?", (run_id,))
        gates = conn.all("SELECT * FROM validation.gate_results WHERE run_id = ? ORDER BY stage, gate_id, subject", (run_id,))
    pinned, results = db.loads(run["pinned"], {}), db.loads(run["results"], {})
    settings = pinned.get("settings", {})
    status = payload.get("status", run["status"])
    analytics_key = f"runs/{run_id}/analytics.json"
    analytics = storage.get_json(analytics_key) if storage.exists(analytics_key) else None
    features = results.get("features", {})
    profile_key = f"{features.get('feature_set', '')}/_profile.json"
    profile = storage.get_json(profile_key) if features.get("feature_set") and storage.exists(profile_key) else None

    parts = [f"<h1>Run report: {html.escape(settings.get('name', run['project_id']))}</h1>",
             f"<p class='muted'>Run {run_id} &middot; {run['kind']} &middot; status <b>{html.escape(status)}</b>"
             f" &middot; requested by {html.escape(run['requested_by'] or '-')} &middot; {run['created_at']}</p>"]
    failed = [g for g in gates if g["outcome"] == "fail"]
    if failed:
        parts.append("<div class='banner'>Stopped by blocking gates: " + ", ".join(
            html.escape(f"{g['gate_id']} ({g['subject']})") for g in failed) + "</div>")
    parts += ["<h2>1. What ran</h2>", _table([
        {"item": "Snapshot", "value": pinned.get("snapshot_id")},
        {"item": "Snapshot fingerprint", "value": pinned.get("fingerprint")},
        {"item": "Gate settings version", "value": pinned.get("gate_settings_version")},
        {"item": "Settings hash", "value": pinned.get("settings_hash")},
        *[{"item": f"Model {m['name']}", "value": f"{m['version']} {m['digest'][:19]}  params {m['params']}"}
          for m in pinned.get("models", [])]], ["item", "value"])]
    if profile:
        parts += ["<h2>2. Data and cleansing</h2>",
                  _table([{"metric": k, "value": v} for k, v in profile["metrics"].items()], ["metric", "value"]),
                  "<p class='muted'>Daily returns before and after cleansing</p>",
                  _table([{"": k, "before": profile["before"]["summary"].get(k), "after": profile["after"]["summary"].get(k)}
                          for k in ("count", "mean", "std", "skew", "kurtosis", "min", "max", "missing_share")],
                         ["", "before", "after"])]
    parts += ["<h2>3. Gates</h2>", _table(gates, ["stage", "gate_id", "subject", "metric", "value", "op",
                                                  "threshold", "severity", "outcome"]) if gates else "<p>No gates ran.</p>"]
    if analytics:
        m = analytics["metrics"]
        parts += ["<h2>4. Models</h2>", _table(
            [{"model": k, **{x: v.get(x) for x in ("ic_mean", "ic_tstat", "ic_hit_rate", "turnover_rank_autocorr", "periods")}}
             for k, v in analytics["models"].items()],
            ["model", "ic_mean", "ic_tstat", "ic_hit_rate", "turnover_rank_autocorr", "periods"]),
            f"<p class='muted'>Ensemble weights: {html.escape(str(analytics['model_weights']))}</p>",
            "<h2>5. Portfolio backtest</h2>", _table([{"metric": k, "value": v} for k, v in m.items()], ["metric", "value"]),
            _line_svg({"gross": [p["gross"] for p in analytics["equity"]], "net of costs": [p["net"] for p in analytics["equity"]]}),
            f"<p class='muted'>Settings: {html.escape(str(analytics['settings']))}. "
            f"Walk-forward split at {analytics['walk_forward']['split']}.</p>"]
    if run["error"]:
        parts.append(f"<h2>Error</h2><pre>{html.escape(run['error'])}</pre>")
    page = f"<!doctype html><html><head><meta charset='utf-8'><title>Run {run_id}</title><style>{CSS}</style></head><body>{''.join(parts)}</body></html>"
    report_key = storage.put_text(f"reports/{run_id}/report.html", page)

    manifest = {"run_id": run_id, "project_id": run["project_id"], "kind": run["kind"], "status": status,
                "requested_by": run["requested_by"], "created_at": run["created_at"], "pinned": pinned,
                "outputs": {"report": report_key, "analytics": analytics_key if analytics else None,
                            "feature_set": features.get("feature_set"),
                            "alpha": {k: v.get("alpha") for k, v in results.get("models", {}).items()}},
                "environment": {"python": platform.python_version(),
                                **{p: metadata.version(p) for p in ("pandas", "numpy", "pyarrow", "duckdb")}}}
    manifest_key = storage.put_json(f"runs/{run_id}/manifest.json", manifest)
    return {"report": report_key, "manifest": manifest_key}


if __name__ == "__main__":
    worker.run("reporting", "reporting.jobs", {"build": build})
