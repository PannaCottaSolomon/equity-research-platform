import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type ProjectSettings, type RunSummary, type Snapshot } from "../api";
import type { PageProps } from "../App";
import { PALETTE, when } from "../util";

// The HDB: where the data comes from, its snapshots, and what it looks like.
export default function HistoricalDataPage({ project, catalogue, event, onSaved }: PageProps) {
  const [draft, setDraft] = useState<ProjectSettings>(project.settings);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [refreshes, setRefreshes] = useState<RunSummary[]>([]);
  const [shown, setShown] = useState<string[]>(project.settings.tickers.slice(0, 4));
  const [chart, setChart] = useState<{ rows: Record<string, number | string | null>[]; tickers: string[] }>({ rows: [], tickers: [] });
  const [message, setMessage] = useState("");

  const load = () => {
    api.snapshots(project.id).then(setSnapshots);
    api.runs(project.id).then((r) => setRefreshes(r.filter((x) => x.kind === "refresh").slice(0, 5)));
  };
  useEffect(load, [project.id, project.settings.source]);
  useEffect(() => {
    if (event && (event.topic.startsWith("run.") || event.topic === "data.ingested")) load();
  }, [event]);
  useEffect(() => {
    api.history(project.id, shown).then(setChart);
  }, [project.id, shown, snapshots[0]?.id]);

  const save = async () => {
    try {
      onSaved(await api.saveProject(project.id, draft));
      setMessage("Saved. Press Refresh data to load anything new.");
    } catch (e) {
      setMessage(String(e));
    }
  };
  const refresh = async () => {
    const { run_id } = await api.refresh(project.id);
    setMessage(`Refresh ${run_id} requested; progress appears below.`);
  };

  return (
    <>
      <section className="card">
        <div className="row">
          <h2>Data source</h2>
          <span className="muted">
            Ingestion fetches new days, checks them, stamps known_at and appends them to the HDB, then writes a snapshot. A
            refresh also runs every weekday at 07:00 Singapore time.
          </span>
        </div>
        <div className="form">
          <label>
            Vendor
            <select value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value as ProjectSettings["source"] })}>
              {catalogue.sources.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <label>
            Universe
            <select
              value={draft.universe}
              onChange={(e) => setDraft({ ...draft, universe: e.target.value, tickers: catalogue.universes[e.target.value] })}
            >
              {Object.keys(catalogue.universes).map((u) => (
                <option key={u}>{u}</option>
              ))}
            </select>
          </label>
          <label>
            History from
            <input type="date" value={draft.start} onChange={(e) => setDraft({ ...draft, start: e.target.value })} />
          </label>
          <label style={{ gridColumn: "1 / -1" }}>
            Tickers (comma separated)
            <input
              value={draft.tickers.join(", ")}
              onChange={(e) => setDraft({ ...draft, tickers: e.target.value.split(",").map((t) => t.trim()).filter(Boolean) })}
            />
          </label>
        </div>
        <div className="row">
          <button onClick={save}>Save settings</button>
          <button className="primary" onClick={refresh}>
            Refresh data
          </button>
          <span className="muted">{message}</span>
        </div>
        {refreshes.length > 0 && (
          <table style={{ marginTop: 12 }}>
            <thead>
              <tr>
                <th>Refresh</th>
                <th>Requested by</th>
                <th>Step</th>
                <th>Status</th>
                <th>Started</th>
              </tr>
            </thead>
            <tbody>
              {refreshes.map((r) => (
                <tr key={r.id} title={r.error ?? ""}>
                  <td>{r.id}</td>
                  <td>{r.requested_by}</td>
                  <td>{r.state}</td>
                  <td>
                    <span className={`badge ${r.status}`}>{r.status}</span>
                  </td>
                  <td>{when(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="card">
        <div className="row">
          <h2>Closing prices</h2>
          <span className="muted">From the latest snapshot, read point-in-time with DuckDB.</span>
        </div>
        <div className="row" style={{ margin: "8px 0" }}>
          {project.settings.tickers.map((t) => (
            <label key={t} className="check">
              <input
                type="checkbox"
                checked={shown.includes(t)}
                onChange={() => setShown(shown.includes(t) ? shown.filter((x) => x !== t) : [...shown, t])}
              />
              {t}
            </label>
          ))}
        </div>
        {chart.rows.length === 0 ? (
          <p className="muted">No data yet. Press Refresh data.</p>
        ) : (
          <ResponsiveContainer width="100%" height={320}>
            <LineChart data={chart.rows}>
              <CartesianGrid stroke="#eee" />
              <XAxis dataKey="date" minTickGap={60} />
              <YAxis width={60} />
              <Tooltip />
              <Legend />
              {chart.tickers.map((t, i) => (
                <Line isAnimationActive={false} key={t} dataKey={t} dot={false} stroke={PALETTE[i % PALETTE.length]} strokeWidth={1.5} />
              ))}
            </LineChart>
          </ResponsiveContainer>
        )}
      </section>

      <section className="card">
        <h2>Snapshots</h2>
        <p className="muted">
          A snapshot lists the exact files and the known_at cutoff a run used, so any run can be repeated. Rows are only ever
          appended: a restated price is a new row with a later known_at.
        </p>
        <table>
          <thead>
            <tr>
              <th>Snapshot</th>
              <th>Period</th>
              <th>Securities</th>
              <th>Rows</th>
              <th>New</th>
              <th>Restated</th>
              <th>Rejected</th>
              <th>Files</th>
              <th>Fingerprint</th>
            </tr>
          </thead>
          <tbody>
            {snapshots.map((s) => (
              <tr key={s.id}>
                <td>{s.id}</td>
                <td>
                  {s.start_date} to {s.end_date}
                </td>
                <td>{s.securities}</td>
                <td>{s.rows?.toLocaleString()}</td>
                <td>{s.new_rows?.toLocaleString()}</td>
                <td>{s.restated_rows}</td>
                <td>{s.rejected_rows}</td>
                <td>{s.files}</td>
                <td className="mono">{s.fingerprint}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
