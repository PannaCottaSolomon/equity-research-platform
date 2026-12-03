"""Dashboard (workflow step m).

Talks only to the REST API, never to the database, so it can later be replaced by a
client-facing React portal without touching the backend.
"""

from __future__ import annotations

import os
from datetime import date

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import yaml

API = os.getenv("API_URL", "http://localhost:8000")
TEMPLATE = os.getenv("DEFAULT_CONFIG", "configs/demo_synthetic.yaml")
REPORTS = {
    "Project report (k)": "project_report.html",
    "Data quality (c-e)": "data_quality.html",
    "Analytics (f-h)": "analytics.html",
    "Validation (i, j)": "validation.html",
}

st.set_page_config(page_title="QRP research platform", layout="wide")


def call(method: str, path: str, **kw) -> requests.Response:
    r = requests.request(method, f"{API}{path}", timeout=60, **kw)
    r.raise_for_status()
    return r


@st.cache_data(ttl=60)
def plugins() -> dict:
    return call("GET", "/plugins").json()


def template() -> dict:
    try:
        with open(TEMPLATE, encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except OSError:
        return {
            "project": "momentum-demo",
            "data": {
                "source": "synthetic",
                "universe": [],
                "start": "2018-01-01",
                "end": "2024-12-31",
                "params": {},
            },
            "model": {"name": "legacy_momentum", "params": {"lookback": 252, "skip": 21}},
            "gates": [],
        }


# --- Projects: configure and submit a run -----------------------------------------
with st.sidebar:
    st.header("New run")
    t, p = template(), plugins()
    with st.form("new_run"):
        project = st.text_input("Project", t["project"])
        src = t["data"]["source"]
        source = st.selectbox(
            "Data source", p["sources"], index=p["sources"].index(src) if src in p["sources"] else 0
        )
        universe = st.text_area(
            "Universe (comma-separated, empty = source default)",
            ", ".join(t["data"].get("universe") or []),
        )
        c1, c2 = st.columns(2)
        start = c1.date_input("Start", date.fromisoformat(str(t["data"]["start"])))
        end = c2.date_input("End", date.fromisoformat(str(t["data"]["end"])))
        st.subheader("Cleansing")
        winsor = st.slider("Winsorise at percentiles", 0.0, 1.0, (0.01, 0.99), 0.005)
        max_missing = st.slider("Drop securities missing more than", 0.0, 1.0, 0.10, 0.05)
        st.subheader("Model")
        model = st.selectbox("Model plugin", p["models"])
        params = t["model"].get("params", {})
        lookback = st.number_input("Lookback (days)", 21, 756, int(params.get("lookback", 252)))
        skip = st.number_input("Skip (days)", 0, 63, int(params.get("skip", 21)))
        quantiles = st.number_input("Quantiles", 2, 10, 5)
        submitted = st.form_submit_button("Submit run", type="primary")

    if submitted:
        cfg = {
            **t,
            "project": project,
            "data": {
                **t["data"],
                "source": source,
                "universe": [u.strip() for u in universe.split(",") if u.strip()],
                "start": str(start),
                "end": str(end),
            },
            "cleansing": {
                "max_missing_ratio": max_missing,
                "winsorise": {"lower": winsor[0], "upper": winsor[1]},
            },
            "model": {"name": model, "params": {"lookback": lookback, "skip": skip}},
            "analytics": {"quantiles": quantiles},
        }
        r = requests.post(f"{API}/runs", json=cfg, timeout=30)
        if r.ok:
            st.success(f"Queued run {r.json()['run_id']}")
        else:
            st.error(f"{r.status_code}: {r.text}")

# --- Runs, validation and reports -------------------------------------------------
st.title("Equity factor research platform")
health = call("GET", "/health").json()
st.caption(f"API {API} · database {health['database']} · version {health['version']}")

runs = call("GET", "/runs").json()
if not runs:
    st.info("No runs yet. Configure one in the sidebar and press Submit run.")
    st.stop()

left, right = st.columns([4, 1])
left.subheader("Run history")
if right.button("Refresh"):
    st.rerun()
table = pd.DataFrame(runs)[
    ["run_id", "project", "status", "snapshot_id", "worker", "created_at", "finished_at"]
]
st.dataframe(table, hide_index=True)

selected = st.selectbox("Open run", table["run_id"])
run = call("GET", f"/runs/{selected}").json()
manifest = run.get("manifest") or {}
analytics = next((s["metrics"] for s in run["stages"] if s["stage"] == "analytics"), None) or {}
gates = pd.DataFrame(run["gates"])

k1, k2, k3, k4 = st.columns(4)
k1.metric("Status", run["status"])
if not gates.empty:
    counts = gates["outcome"].value_counts()
    k2.metric("Gates passed", f"{counts.get('pass', 0)} / {len(gates)}")
    k2.caption(f"{counts.get('warn', 0)} warned, {counts.get('fail', 0)} failed")
if analytics:
    k3.metric("Mean rank IC", f"{analytics.get('ic_mean') or float('nan'):.4f}")
    k4.metric("IC t-statistic", f"{analytics.get('ic_tstat') or float('nan'):.2f}")

available = {a["name"] for a in run["artefacts"]}
tabs = st.tabs([*REPORTS, "Gates", "Manifest"])
for tab, name in zip(tabs, REPORTS.values(), strict=False):
    with tab:
        if name in available:
            html = call("GET", f"/runs/{selected}/reports/{name}").text
            st.download_button(f"Download {name}", html, file_name=name, mime="text/html")
            components.html(html, height=1100, scrolling=True)
        else:
            st.info("Not produced for this run (its stage was not reached).")
with tabs[-2]:
    if gates.empty:
        st.info("No gates recorded yet.")
    else:
        st.dataframe(
            gates[["gate_id", "metric", "value", "op", "threshold", "severity", "outcome"]],
            hide_index=True,
        )
with tabs[-1]:
    st.json(manifest)
