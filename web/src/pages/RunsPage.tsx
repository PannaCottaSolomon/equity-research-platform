import { useEffect, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, ComposedChart, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, type ModelManifest, type Project, type Run, type RunSummary } from "../api";
import { num, pct, when } from "../util";
import { Kpi } from "./DataPage";

const STEPS = ["ingest", "cleanse", "validate_data", "model", "validate_model", "report"];
const STEP_LABELS: Record<string, string> = {
  ingest: "Data", cleanse: "Cleanse", validate_data: "Data gates", model: "Model",
  validate_model: "Model gates", report: "Report",
};

export default function RunsPage({ project, onSaved, version }: {
  project: Project; onSaved: (p: Project) => void; version: number;
}) {
  const [models, setModels] = useState<ModelManifest[]>([]);
  const [modelName, setModelName] = useState(project.settings.model.name);
  const [params, setParams] = useState<Record<string, number>>(project.settings.model.params);
  const [quantiles, setQuantiles] = useState(project.settings.quantiles);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState("");

  useEffect(() => { api.models().then(setModels); }, []);
  useEffect(() => {
    api.runs(project.id).then((list) => {
      setRuns(list);
      setSelected((s) => s ?? list[0]?.id ?? null);
    });
  }, [project.id, version]);
  useEffect(() => {
    if (selected) api.run(selected).then(setRun);
  }, [selected, version]);

  const manifest = models.find((m) => m.name === modelName);
  const chooseModel = (name: string) => {
    const m = models.find((x) => x.name === name)!;
    setModelName(name);
    setParams(Object.fromEntries(Object.entries(m.parameters).map(([k, s]) => [k, s.default])));
  };

  const start = async () => {
    setError("");
    try {
      const saved = await api.saveProject(project.id, {
        ...project.settings, model: { name: modelName, params }, quantiles,
      });
      onSaved(saved);
      const { run_id } = await api.startRun(project.id);
      setSelected(run_id);
    } catch (e) {
      setError(String(e));
    }
  };

  return (
    <>
      <section className="card">
        <h2>Start a run</h2>
        <p className="muted">
          A run cleans the latest data snapshot with the saved settings, runs the model, checks the validation gates
          and writes a report. Models plug in through a contract: clean returns in, one score per instrument out.
        </p>
        <div className="form">
          <label>
            Model
            <select value={modelName} onChange={(e) => chooseModel(e.target.value)}>
              {models.map((m) => <option key={m.name} value={m.name}>{m.name} v{m.version}</option>)}
            </select>
            <span className="muted">{manifest?.description}</span>
          </label>
          {manifest && Object.entries(manifest.parameters).map(([key, spec]) => (
            <label key={key}>
              {key} <span className="muted">({spec.description}, {spec.min} to {spec.max})</span>
              <input type="number" min={spec.min} max={spec.max} value={params[key] ?? spec.default}
                onChange={(e) => setParams({ ...params, [key]: Number(e.target.value) })} />
            </label>
          ))}
          <label>
            Signal buckets (quantiles)
            <input type="number" min={2} max={10} value={quantiles} onChange={(e) => setQuantiles(Number(e.target.value))} />
          </label>
        </div>
        <div className="row">
          <button className="primary" onClick={start}>Run</button>
          {error && <span className="error">{error}</span>}
        </div>
      </section>

      <div className="split">
        <section className="card">
          <h2>Runs</h2>
          <table className="clickable">
            <thead><tr><th>Run</th><th>Model</th><th>Status</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id} className={r.id === selected ? "selected" : ""} onClick={() => setSelected(r.id)}>
                  <td>{r.id}</td><td>{r.model}</td><td><span className={`badge ${r.status}`}>{r.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        {run ? <RunDetail run={run} /> : <section className="card muted">No runs yet.</section>}
      </div>
    </>
  );
}

function RunDetail({ run }: { run: Run }) {
  const model = run.results.model;
  const cleanse = run.results.cleanse;
  const state = (step: string) =>
    run.results[step] ? "done" : run.step === step && run.status === "running" ? "active" :
      run.status === "failed" && run.step === step ? "failed" : "";
  return (
    <section className="card">
      <div className="row">
        <h2>Run {run.id}</h2>
        <span className={`badge ${run.status}`}>{run.status}</span>
        {run.results.report && <a href={`/api/runs/${run.id}/report`} target="_blank" rel="noreferrer">Open report</a>}
      </div>
      <ol className="steps">
        {STEPS.map((s) => <li key={s} className={state(s)}>{STEP_LABELS[s]}</li>)}
      </ol>
      {run.error && <p className="error">{run.error}</p>}
      {run.results.blocked && <p className="error">A blocking gate failed, so the model results were not produced or should not be used.</p>}

      {cleanse && (
        <p className="muted">
          Snapshot {run.snapshot_id}: {cleanse.metrics.instruments} instruments after cleansing,
          {" "}{cleanse.report.dropped.map((d) => d.ticker).join(", ") || "none"} dropped,
          {" "}{pct(cleanse.report.clipped_share)} of values capped.
        </p>
      )}

      {model && (
        <>
          <div className="kpis">
            <Kpi label="Mean rank IC" value={num(model.metrics.ic_mean, 3)} />
            <Kpi label="IC t-statistic" value={num(model.metrics.ic_tstat, 2)} />
            <Kpi label="IC positive" value={pct(model.metrics.ic_hit_rate, 0)} />
            <Kpi label="Top minus bottom, per month" value={pct(model.metrics.long_short_mean)} />
            <Kpi label="Signal stability" value={num(model.metrics.rank_autocorr, 2)} />
          </div>
          <div className="grid2">
            <div>
              <h3>Rank IC each month, and cumulative</h3>
              <ResponsiveContainer width="100%" height={220}>
                <ComposedChart data={model.series.ic}>
                  <CartesianGrid stroke="#eee" />
                  <XAxis dataKey="date" minTickGap={50} />
                  <YAxis yAxisId="ic" />
                  <YAxis yAxisId="cum" orientation="right" />
                  <Tooltip />
                  <Bar yAxisId="ic" dataKey="ic" fill="#93c5fd" />
                  <Line yAxisId="cum" dataKey="cumulative" stroke="#2563eb" dot={false} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
            <div>
              <h3>Mean next-month return by signal bucket</h3>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={model.series.quantiles}>
                  <CartesianGrid stroke="#eee" />
                  <XAxis dataKey="bucket" />
                  <YAxis tickFormatter={(v: number) => pct(v, 1)} />
                  <Tooltip formatter={(v: number) => pct(v)} />
                  <Bar dataKey="mean" fill="#2563eb" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <h3>Top bucket minus bottom bucket, growth of 1</h3>
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={model.series.long_short}>
              <CartesianGrid stroke="#eee" />
              <XAxis dataKey="date" minTickGap={50} />
              <YAxis domain={["auto", "auto"]} />
              <Tooltip />
              <Line dataKey="growth" stroke="#2563eb" dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </>
      )}

      {run.gates.length > 0 && (
        <>
          <h3>Validation gates</h3>
          <table className="gates">
            <thead><tr><th>Gate</th><th>What it checks</th><th>Value</th><th>Rule</th><th>Severity</th><th>Outcome</th></tr></thead>
            <tbody>
              {run.gates.map((g) => (
                <tr key={g.gate_id}>
                  <td>{g.gate_id}</td><td>{g.description}</td><td>{num(g.value, 3)}</td>
                  <td>{g.op} {g.threshold}</td><td>{g.severity}</td>
                  <td><span className={`badge ${g.outcome}`}>{g.outcome}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <p className="muted">Started {when(run.created_at)} · finished {when(run.finished_at)}</p>
    </section>
  );
}
