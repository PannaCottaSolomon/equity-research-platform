import { useEffect, useState } from "react";
import { api, type ModelVersion, type PortfolioSettings, type ProjectSettings, type RunSummary } from "../api";
import type { PageProps } from "../App";
import { when } from "../util";

// Experiments: choose models and portfolio rules, start runs, and see every run of the project.
export default function ExperimentsPage({ project, event, onSaved, onOpenRun }: PageProps & { onOpenRun: (id: string) => void }) {
  const [draft, setDraft] = useState<ProjectSettings>(project.settings);
  const [models, setModels] = useState<ModelVersion[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [message, setMessage] = useState("");

  const load = () => api.runs(project.id).then((r) => setRuns(r.filter((x) => x.kind === "research")));
  useEffect(() => {
    load();
    api.models().then(setModels);
  }, [project.id]);
  useEffect(() => {
    if (event?.topic.startsWith("run.")) load();
    if (event?.topic.startsWith("model.")) api.models().then(setModels);
  }, [event]);

  const approved = models.filter((m) => m.status === "approved");
  const names = [...new Set(approved.map((m) => m.name))];
  const latest = (name: string) => approved.find((m) => m.name === name);
  const chosen = (name: string) => draft.models.find((m) => m.name === name);
  const toggle = (name: string) =>
    setDraft({
      ...draft,
      models: chosen(name) ? draft.models.filter((m) => m.name !== name) : [...draft.models, { name, params: {} }],
    });
  const setParam = (name: string, key: string, value: number) =>
    setDraft({
      ...draft,
      models: draft.models.map((m) => (m.name === name ? { ...m, params: { ...m.params, [key]: value } } : m)),
    });
  const setPortfolio = (k: keyof PortfolioSettings, v: string | number) =>
    setDraft({ ...draft, portfolio: { ...draft.portfolio, [k]: v } });

  const save = async () => {
    try {
      onSaved(await api.saveProject(project.id, draft));
      return true;
    } catch (e) {
      setMessage(String(e));
      return false;
    }
  };
  const run = async () => {
    if (!(await save())) return;
    const { run_id } = await api.startRun(project.id);
    setMessage(`Run ${run_id} accepted (HTTP 202). Opening it…`);
    setTimeout(() => onOpenRun(run_id), 600);
  };

  return (
    <>
      <section className="card">
        <h2>Models in this project</h2>
        <p className="muted">
          Only approved versions can run. Parameters can be set within the ranges each model's contract declares. Unapproved
          models are on the Models page.
        </p>
        {names.length === 0 && <p className="muted">No approved models yet: approve one on the Models page.</p>}
        {names.map((name) => {
          const version = latest(name)!;
          const pick = chosen(name);
          return (
            <div key={name} className="model-pick">
              <label className="check">
                <input type="checkbox" checked={!!pick} onChange={() => toggle(name)} />
                <b>{name}</b> <span className="muted">
                  {version.version} · {version.mode} mode · {version.contract.description}
                </span>
              </label>
              {pick && (
                <div className="row" style={{ marginLeft: 24 }}>
                  {Object.entries(version.contract.parameters).map(([key, spec]) => (
                    <label key={key} className="inline">
                      {key}
                      <input
                        type="number"
                        min={spec.min}
                        max={spec.max}
                        step={spec.type === "int" ? 1 : 0.01}
                        value={pick.params[key] ?? spec.default}
                        onChange={(e) => setParam(name, key, Number(e.target.value))}
                      />
                      <span className="muted">
                        {spec.min} to {spec.max}
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </section>

      <section className="card">
        <h2>Combining and portfolio rules</h2>
        <div className="form">
          <label>
            Combine models
            <select value={draft.portfolio.combine} onChange={(e) => setPortfolio("combine", e.target.value)}>
              <option value="equal">equal weights</option>
              <option value="ic_weighted">by each model's past IC</option>
            </select>
          </label>
          <label>
            Portfolio
            <select value={draft.portfolio.construction} onChange={(e) => setPortfolio("construction", e.target.value)}>
              <option value="long_short">long top quantile, short bottom</option>
              <option value="long_only">long top quantile only</option>
            </select>
          </label>
          <label>
            Quantiles
            <input type="number" min={2} max={10} value={draft.portfolio.quantiles} onChange={(e) => setPortfolio("quantiles", Number(e.target.value))} />
          </label>
          <label>
            Position cap
            <input type="number" step={0.01} value={draft.portfolio.position_cap} onChange={(e) => setPortfolio("position_cap", Number(e.target.value))} />
          </label>
          <label>
            Trading lag (days)
            <input type="number" min={0} max={10} value={draft.portfolio.lag_days} onChange={(e) => setPortfolio("lag_days", Number(e.target.value))} />
          </label>
          <label>
            Trading cost (basis points)
            <input type="number" min={0} value={draft.portfolio.cost_bps} onChange={(e) => setPortfolio("cost_bps", Number(e.target.value))} />
          </label>
        </div>
        <div className="row">
          <button onClick={save}>Save settings</button>
          <button className="primary" onClick={run} disabled={draft.models.length === 0}>
            Save and run
          </button>
          <span className="muted">{message}</span>
        </div>
      </section>

      <section className="card">
        <h2>Runs</h2>
        <table className="clickable">
          <thead>
            <tr>
              <th>Run</th>
              <th>Requested by</th>
              <th style={{ textAlign: "left" }}>Models</th>
              <th>Snapshot</th>
              <th>Step</th>
              <th>Status</th>
              <th>Started</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} onClick={() => onOpenRun(r.id)} title={r.error ?? "Open the run"}>
                <td>{r.id}</td>
                <td>{r.requested_by}</td>
                <td style={{ textAlign: "left" }}>{r.models.join(", ")}</td>
                <td>{r.snapshot_id ?? "-"}</td>
                <td>{r.state}</td>
                <td>
                  <span className={`badge ${r.status}`}>{r.status}</span>
                </td>
                <td>{when(r.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
