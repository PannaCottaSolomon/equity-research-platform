"""Reporting service (workflow steps h, j, k): one self-contained HTML project report per run.

Job payload: {run_id, status}. Production adds PDF (WeasyPrint) and Excel (XlsxWriter)
renderings of the same content.
"""

import html
import json

from shared import db, storage, worker

CSS = """body{font:14px/1.5 system-ui,sans-serif;color:#1f2328;max-width:960px;margin:32px auto;padding:0 16px}
h1{font-size:22px}h2{font-size:17px;border-top:1px solid #e5e7eb;padding-top:12px;margin-top:32px}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
td,th{padding:5px 8px;border-bottom:1px solid #e5e7eb;text-align:right}td:first-child,th:first-child{text-align:left}
th{color:#6e7781}.pass{color:#15803d}.warn{color:#b45309}.fail{color:#b91c1c}.muted{color:#6e7781}
pre{background:#f6f8fa;padding:12px;border-radius:6px;overflow:auto;font-size:12px}"""


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:,.4f}"
    return html.escape(str(v))


def _table(rows: list[dict], cols: list[str]) -> str:
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{_fmt(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def _line_svg(values: list[float], w: int = 900, h: int = 160) -> str:
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    pts = " ".join(f"{i * w / (len(values) - 1):.1f},{h - (v - lo) / span * h:.1f}"
                   for i, v in enumerate(values))
    return (f'<svg viewBox="0 -4 {w} {h + 8}" width="100%" height="{h}">'
            f'<polyline fill="none" stroke="#2563eb" stroke-width="2" points="{pts}"/></svg>')


def handle(p: dict) -> dict:
    with db.connect() as conn:
        run = dict(conn.execute("SELECT * FROM runs WHERE id = ?", (p["run_id"],)).fetchone())
        gates = [dict(r) for r in conn.execute(
            "SELECT * FROM gate_results WHERE run_id = ? ORDER BY rowid", (p["run_id"],))]
    settings, results = json.loads(run["settings"]), json.loads(run["results"])
    ingest, cleanse, model = (results.get(k, {}) for k in ("ingest", "cleanse", "model"))

    parts = [f"<h1>Project report: {html.escape(settings['name'])}</h1>",
             f"<p class='muted'>Run {run['id']} &middot; status <b>{p['status']}</b> &middot; "
             f"data snapshot {run['snapshot_id']} &middot; source {settings['source']} &middot; "
             f"model {model.get('model', settings['model']['name'])}</p>",
             "<h2>1. Data (steps a, b)</h2>",
             _table([{"metric": k, "value": v} for k, v in ingest.get("metrics", {}).items()],
                    ["metric", "value"])]
    if cleanse:
        stats = [{"statistic": k, "before": cleanse["before"].get(k), "after": cleanse["after"].get(k)}
                 for k in cleanse["before"]]
        dropped = ", ".join(d["ticker"] for d in cleanse["report"]["dropped"]) or "none"
        parts += ["<h2>2. Cleansing (steps c, d, e)</h2>",
                  f"<p>Dropped for missing data: {dropped}. Values capped by winsorisation: "
                  f"{cleanse['report']['clipped_count']} "
                  f"({cleanse['report']['clipped_share']:.2%}).</p>",
                  _table(stats, ["statistic", "before", "after"])]
    if model:
        series = model["series"]
        parts += ["<h2>3. Analytics (steps f, g, h)</h2>",
                  _table([{"metric": k, "value": v} for k, v in model["metrics"].items()],
                         ["metric", "value"]),
                  "<p>Cumulative rank IC</p>", _line_svg([r["cumulative"] for r in series["ic"]]),
                  "<p>Top-minus-bottom bucket, growth of 1</p>",
                  _line_svg([r["growth"] for r in series["long_short"]]),
                  _table(series["quantiles"], ["bucket", "mean"])]
    gate_rows = [{**g, "rule": f"{g['op']} {g['threshold']}"} for g in gates]
    evaluated = {g["gate_id"] for g in gates}
    gate_rows += [{"gate_id": g["id"], "metric": g["metric"], "rule": f"{g['op']} {g['threshold']}",
                   "severity": g["severity"], "outcome": "not evaluated"}
                  for g in settings["gates"] if g["id"] not in evaluated]
    gate_html = _table(gate_rows, ["gate_id", "metric", "value", "rule", "severity", "outcome"])
    for outcome in ("pass", "warn", "fail"):
        gate_html = gate_html.replace(f"<td>{outcome}</td>", f"<td class='{outcome}'>{outcome}</td>")
    parts += ["<h2>4. Validation gates (steps i, j)</h2>", gate_html,
              "<h2>5. Settings used</h2>", f"<pre>{html.escape(json.dumps(settings, indent=2))}</pre>"]

    page = (f"<!doctype html><html><head><meta charset='utf-8'><title>Run {run['id']}</title>"
            f"<style>{CSS}</style></head><body>{''.join(parts)}</body></html>")
    return {"report_key": storage.put_text(f"runs/{p['run_id']}/report.html", page)}


if __name__ == "__main__":
    worker.run("reporting", "reporting", handle)
