import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type GateResult, type PlatformEvent, type Run } from "../api";
import { num, pct, when } from "../util";

const STEPS = ["ingest", "features", "data_gates", "models", "model_gates", "portfolio", "portfolio_gates", "report"];

export function GateTable({ gates }: { gates: GateResult[] }) {
  if (gates.length === 0) return <p className="muted">No gates have run yet.</p>;
  return (
    <table className="gates">
      <thead>
        <tr>
          <th>Stage</th>
          <th>Gate</th>
          <th>Subject</th>
          <th>Value</th>
          <th>Rule</th>
          <th>Severity</th>
          <th>Outcome</th>
        </tr>
      </thead>
      <tbody>
        {gates.map((g) => (
          <tr key={g.stage + g.gate_id + g.subject} title={g.description}>
            <td>{g.stage}</td>
            <td>{g.gate_id}</td>
            <td>{g.subject}</td>
            <td>{num(g.value)}</td>
            <td>
              {g.metric} {g.op} {g.threshold}
            </td>
            <td>{g.severity}</td>
            <td>
              <span className={`badge ${g.outcome}`}>{g.outcome}</span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// One run: its live progress, what it pinned, the gates, and the results.
export default function RunDetailPage({ runId, event, onPickRun }: { runId: string | null; event: PlatformEvent | null; onPickRun: () => void }) {
  const [run, setRun] = useState<Run | null>(null);
  const [missing, setMissing] = useState(false);

  const load = () => {
    if (runId)
      api
        .run(runId)
        .then((r) => {
          setRun(r);
          setMissing(false);
        })
        .catch(() => setMissing(true));
  };
  useEffect(load, [runId]);
  useEffect(() => {
    if (event && event.run_id === runId) load(); // live: reload on every event of this run
  }, [event]);

  if (!runId)
    return (
      <p className="card">
        No run selected. <button onClick={onPickRun}>Pick one in Experiments</button>
      </p>
    );
  if (!run) return <p className="card muted">{missing ? `Run ${runId} is queued; it appears as soon as the Orchestrator takes it.` : "Loading…"}</p>;

  const final = ["completed", "blocked", "failed"].includes(run.status);
  const reached = STEPS.indexOf(final ? "report" : run.state);
  const stepClass = (s: string, i: number) => {
    if (s === "ingest" && !run.results.ingest && i < reached) return "skipped";
    if (run.status === "failed" && s === run.state) return "failed";
    if (final && run.status !== "failed") return run.results[s] || s.endsWith("gates") || s === "report" ? "done" : "skipped";
    return i < reached ? "done" : i === reached ? "active" : "";
  };
  const a = run.analytics;

  return (
    <>
      <section className="card">
        <div className="row">
          <h2>{run.id}</h2>
          <span className={`badge ${run.status}`}>{run.status}</span>
          <span className="muted">
            requested by {run.requested_by} · {when(run.created_at)}
          </span>
          {run.report_ready && (
            <a href={`/api/runs/${run.id}/report`} target="_blank" rel="noreferrer" style={{ marginLeft: "auto" }}>
              Open report
            </a>
          )}
        </div>
        <ol className="steps">
          {STEPS.map((s, i) => (
            <li key={s} className={stepClass(s, i)}>
              {s.replace("_", " ")}
              {s === "models" && run.state === "models" && run.waiting.length > 0 ? ` (waiting: ${run.waiting.join(", ")})` : ""}
            </li>
          ))}
        </ol>
        {run.error && <p className="error">{run.error}</p>}
        <h3>Pinned when the run started</h3>
        <table>
          <tbody>
            <tr>
              <td>Snapshot</td>
              <td className="mono">
                {run.pinned.snapshot_id ?? "(ingesting)"} {run.pinned.fingerprint}
              </td>
            </tr>
            <tr>
              <td>Gate settings</td>
              <td>version {run.pinned.gate_settings_version}</td>
            </tr>
            <tr>
              <td>Settings hash</td>
              <td className="mono">{run.pinned.settings_hash}</td>
            </tr>
            {run.pinned.models.map((m) => (
              <tr key={m.name}>
                <td>{m.name}</td>
                <td className="mono">
                  {m.version} · {m.digest.slice(0, 19)}… · {JSON.stringify(m.params)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>Gates</h2>
        <GateTable gates={run.gates} />
      </section>

      {a && (
        <>
          <section className="card">
            <h2>Portfolio backtest</h2>
            <div className="kpis">
              {[
                ["Sharpe after costs", num(a.metrics.sharpe_after_costs, 2)],
                ["Sharpe before costs", num(a.metrics.sharpe, 2)],
                ["Annual return", pct(a.metrics.annual_return)],
                ["Max drawdown", pct(a.metrics.max_drawdown)],
                ["Combined IC", num(a.metrics.ic_mean, 3)],
                ["IC t-stat", num(a.metrics.ic_tstat, 2)],
              ].map(([label, value]) => (
                <div className="kpi" key={label}>
                  <b>{value}</b>
                  <span className="muted">{label}</span>
                </div>
              ))}
            </div>
            <ResponsiveContainer width="100%" height={300}>
              <LineChart data={a.equity}>
                <CartesianGrid stroke="#eee" />
                <XAxis dataKey="date" minTickGap={60} />
                <YAxis width={50} domain={["auto", "auto"]} />
                <Tooltip formatter={(v: number) => v.toFixed(3)} />
                <Legend />
                <Line isAnimationActive={false} dataKey="gross" name="before costs" dot={false} stroke="#94a3b8" />
                <Line isAnimationActive={false} dataKey="net" name="after costs" dot={false} stroke="#2563eb" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
            <p className="muted">
              Growth of 1 · {a.settings.construction.replace("_", "-")}, {a.settings.quantiles} quantiles, lag {a.settings.lag_days}{" "}
              day(s), {a.settings.cost_bps} bps costs · model weights {JSON.stringify(a.model_weights)} · walk-forward split{" "}
              {a.walk_forward.split}
            </p>
          </section>
          <section className="card">
            <h2>Latest target weights ({a.as_of})</h2>
            <div className="weights">
              {a.latest_weights.map((w) => (
                <span key={w.security_id} className={w.weight > 0 ? "long" : "short"}>
                  {w.ticker} {pct(w.weight, 1)}
                </span>
              ))}
            </div>
          </section>
        </>
      )}
    </>
  );
}
