import { useState } from "react";
import { api, waitForJob, type Cleansing, type CleanseResult, type Project } from "../api";
import { pct } from "../util";

const ROWS: [string, string][] = [
  ["mean", "Mean"], ["std", "Standard deviation"], ["min", "Minimum"], ["p01", "1st percentile"],
  ["p99", "99th percentile"], ["max", "Maximum"], ["kurtosis", "Excess kurtosis"], ["missing_share", "Missing"],
];

export default function CleansingPage({ project, onSaved }: { project: Project; onSaved: (p: Project) => void }) {
  const [form, setForm] = useState<Cleansing>(project.settings.cleansing);
  const [preview, setPreview] = useState<CleanseResult | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const set = <K extends keyof Cleansing>(key: K, value: Cleansing[K]) => setForm({ ...form, [key]: value });

  const runPreview = async () => {
    setBusy("Previewing (Data Quality service, dry run)…");
    setError("");
    try {
      const { job_id } = await api.preview(project.id, form);
      setPreview(await waitForJob<CleanseResult>(job_id));
    } catch (e) {
      setError(String(e));
    }
    setBusy("");
  };

  const save = async () => {
    setBusy("Saving…");
    try {
      onSaved(await api.saveProject(project.id, { ...project.settings, cleansing: form }));
      setBusy("Saved. Every new run uses these settings.");
    } catch (e) {
      setError(String(e));
      setBusy("");
    }
  };

  return (
    <>
      <section className="card">
        <h2>Cleansing settings</h2>
        <p className="muted">
          Cleansing is automatic: every run applies the saved settings. Change them here, preview the effect on the
          latest data, then save. Winsorisation caps extreme returns at a percentile instead of deleting them.
        </p>
        <div className="form">
          <label>
            <span>Drop instruments missing more than <b>{pct(form.max_missing_ratio, 0)}</b> of days</span>
            <input type="range" min={0} max={0.5} step={0.01} value={form.max_missing_ratio}
              onChange={(e) => set("max_missing_ratio", Number(e.target.value))} />
          </label>
          <label>
            Winsorisation method
            <select value={form.winsor_method}
              onChange={(e) => set("winsor_method", e.target.value as Cleansing["winsor_method"])}>
              <option value="time_series">Per instrument, using its own past (small universes)</option>
              <option value="cross_section">Per date, across instruments (large universes)</option>
              <option value="off">Off</option>
            </select>
          </label>
          <label>
            <span>Cap below percentile <b>{pct(form.winsor_lower, 1)}</b></span>
            <input type="range" min={0} max={0.1} step={0.005} value={form.winsor_lower}
              onChange={(e) => set("winsor_lower", Number(e.target.value))} />
          </label>
          <label>
            <span>Cap above percentile <b>{pct(form.winsor_upper, 1)}</b></span>
            <input type="range" min={0.9} max={1} step={0.005} value={form.winsor_upper}
              onChange={(e) => set("winsor_upper", Number(e.target.value))} />
          </label>
          <label>
            <span>Flag daily moves larger than <b>{pct(form.jump_threshold, 0)}</b></span>
            <input type="range" min={0.05} max={1} step={0.05} value={form.jump_threshold}
              onChange={(e) => set("jump_threshold", Number(e.target.value))} />
          </label>
        </div>
        <div className="row">
          <button onClick={runPreview} disabled={!!busy && busy.endsWith("…")}>Preview</button>
          <button className="primary" onClick={save} disabled={!!busy && busy.endsWith("…")}>Save settings</button>
          <span className="muted">{busy}</span>
          {error && <span className="error">{error}</span>}
        </div>
      </section>

      {preview && (
        <div className="grid2">
          <section className="card">
            <h2>Before and after</h2>
            <table>
              <thead><tr><th>Statistic</th><th>Before</th><th>After</th></tr></thead>
              <tbody>
                {ROWS.map(([key, label]) => {
                  const b = preview.before[key as keyof typeof preview.before];
                  const a = preview.after[key as keyof typeof preview.after];
                  const fmt = key === "kurtosis" ? (v: number | null) => (v == null ? "-" : v.toFixed(2)) : pct;
                  return <tr key={key}><td>{label}</td><td>{fmt(b)}</td><td>{fmt(a)}</td></tr>;
                })}
              </tbody>
            </table>
          </section>
          <section className="card">
            <h2>What the rules changed</h2>
            <p>
              Dropped for missing data:{" "}
              <b>{preview.report.dropped.map((d) => `${d.ticker} (${pct(d.missing_share, 0)} missing)`).join(", ") || "none"}</b>
            </p>
            <p>
              Values capped: <b>{preview.report.clipped_count}</b> ({pct(preview.report.clipped_share)} of observations).
              Large moves flagged: <b>{preview.report.jumps_flagged.length}</b>.
            </p>
            <table>
              <thead><tr><th>Date</th><th>Ticker</th><th>Return before</th><th>After cap</th></tr></thead>
              <tbody>
                {preview.report.largest_changes.map((c) => (
                  <tr key={c.date + c.ticker}><td>{c.date}</td><td>{c.ticker}</td><td>{pct(c.before)}</td><td>{pct(c.after)}</td></tr>
                ))}
              </tbody>
            </table>
          </section>
        </div>
      )}
    </>
  );
}
