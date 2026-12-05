import { useEffect, useState } from "react";
import { api, type Cleansing, type Profile } from "../api";
import type { PageProps } from "../App";
import { num, pct } from "../util";

const STATS = ["count", "mean", "std", "skew", "kurtosis", "min", "p01", "median", "p99", "max", "missing_share"];

// EDA and features: the feature catalogue, and how cleansing changes the daily returns.
export default function FeaturesPage({ project, catalogue, event, onSaved }: PageProps) {
  const [current, setCurrent] = useState<Profile | null>(null);
  const [draft, setDraft] = useState<Cleansing>(project.settings.cleansing);
  const [preview, setPreview] = useState<Profile | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [message, setMessage] = useState("");

  const load = () => api.features(project.id).then((f) => setCurrent(f.profile));
  useEffect(() => {
    load();
  }, [project.id, project.settings.cleansing]);
  useEffect(() => {
    if (!event) return;
    if (event.topic.startsWith("run.")) load();
    if (pending && event.payload.preview_id === pending) {
      if (event.topic === "preview.done") api.getPreview(pending).then(setPreview);
      else setMessage(`Preview failed: ${event.payload.error}`);
      setPending(null);
    }
  }, [event]);

  const runPreview = async () => {
    setPreview(null);
    setMessage("Preview requested: the Features service is computing it…");
    const { preview_id } = await api.preview(project.id, draft);
    setPending(preview_id);
  };
  const save = async () => {
    onSaved(await api.saveProject(project.id, { ...project.settings, cleansing: draft }));
    setMessage("Saved. The next run or refresh builds features with these settings.");
  };
  const shown = preview ?? current;
  const set = (k: keyof Cleansing, v: string) => setDraft({ ...draft, [k]: k === "winsor_method" ? v : Number(v) });

  return (
    <>
      <section className="card">
        <h2>Feature catalogue</h2>
        <p className="muted">
          Models declare the features they need, with versions, in their contract. A published version never changes; a new
          formula is a new version.
        </p>
        <table>
          <thead>
            <tr>
              <th>Feature</th>
              <th style={{ textAlign: "left" }}>Definition</th>
              <th>Unit</th>
              <th>Look-back (days)</th>
            </tr>
          </thead>
          <tbody>
            {catalogue.features.map((f) => (
              <tr key={f.name}>
                <td className="mono">{f.name}</td>
                <td style={{ textAlign: "left" }}>{f.description}</td>
                <td>{f.unit}</td>
                <td>{f.lookback_days}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>Cleansing rules</h2>
        <p className="muted">
          Applied to daily returns before any feature or model uses them. Try settings with Preview, which changes nothing; Save
          makes them the project's settings.
        </p>
        <div className="form">
          <label>
            Drop a security if missing more than
            <input type="number" step="0.01" value={draft.max_missing_ratio} onChange={(e) => set("max_missing_ratio", e.target.value)} />
          </label>
          <label>
            Winsorisation
            <select value={draft.winsor_method} onChange={(e) => set("winsor_method", e.target.value)}>
              <option value="time_series">time series (each security against its own past)</option>
              <option value="cross_section">cross-section (each day across securities)</option>
              <option value="off">off</option>
            </select>
          </label>
          <label>
            Lower / upper percentile
            <span className="row">
              <input type="number" step="0.001" value={draft.winsor_lower} onChange={(e) => set("winsor_lower", e.target.value)} />
              <input type="number" step="0.001" value={draft.winsor_upper} onChange={(e) => set("winsor_upper", e.target.value)} />
            </span>
          </label>
          <label>
            Flag daily moves larger than
            <input type="number" step="0.01" value={draft.jump_threshold} onChange={(e) => set("jump_threshold", e.target.value)} />
          </label>
        </div>
        <div className="row">
          <button onClick={runPreview} disabled={!!pending}>
            Preview
          </button>
          <button className="primary" onClick={save}>
            Save as project settings
          </button>
          <span className="muted">{message}</span>
        </div>
      </section>

      {!shown ? (
        <p className="muted card">No feature set yet for the current settings. Refresh the data or start a run.</p>
      ) : (
        <>
          <section className="card">
            <div className="row">
              <h2>{preview ? "Preview" : "Current feature set"}: daily returns before and after cleansing</h2>
              <span className="muted">snapshot {shown.snapshot_id}</span>
            </div>
            <div className="kpis">
              <div className="kpi">
                <b>{shown.dropped.length}</b>
                <span className="muted">securities dropped</span>
              </div>
              <div className="kpi">
                <b>{shown.clipped_count}</b>
                <span className="muted">returns capped ({pct(shown.clipped_share, 3)})</span>
              </div>
              <div className="kpi">
                <b>{shown.jumps_flagged.length}</b>
                <span className="muted">large moves flagged</span>
              </div>
              <div className="kpi">
                <b>{pct(shown.metrics.missing_share)}</b>
                <span className="muted">missing while a member</span>
              </div>
            </div>
            <table>
              <thead>
                <tr>
                  <th>Statistic</th>
                  <th>Before</th>
                  <th>After</th>
                </tr>
              </thead>
              <tbody>
                {STATS.map((s) => (
                  <tr key={s}>
                    <td>{s}</td>
                    <td>{num(shown.before.summary[s])}</td>
                    <td>{num(shown.after.summary[s])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <div className="grid2">
            <section className="card">
              <h3>Largest changes made by winsorisation</h3>
              <table>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Ticker</th>
                    <th>Before</th>
                    <th>After</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.largest_changes.map((c) => (
                    <tr key={c.date + c.ticker}>
                      <td>{c.date}</td>
                      <td>{c.ticker}</td>
                      <td>{pct(c.before)}</td>
                      <td>{pct(c.after)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
            <section className="card">
              <h3>Per security (before cleansing)</h3>
              <table>
                <thead>
                  <tr>
                    <th>Ticker</th>
                    <th>Days</th>
                    <th>Mean</th>
                    <th>Std</th>
                    <th>Min</th>
                    <th>Max</th>
                    <th>Missing</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.before.by_security.map((s) => (
                    <tr key={s.security_id}>
                      <td>{s.ticker}</td>
                      <td>{s.obs}</td>
                      <td>{pct(s.mean, 3)}</td>
                      <td>{pct(s.std)}</td>
                      <td>{pct(s.min)}</td>
                      <td>{pct(s.max)}</td>
                      <td>{pct(s.missing_share)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </div>
        </>
      )}
    </>
  );
}
