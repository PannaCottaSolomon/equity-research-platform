import { useEffect, useState } from "react";
import { api, type Gate, type GateSettings } from "../api";
import type { PageProps } from "../App";
import { when } from "../util";

// Validation gates: the rules every run is judged by. Each save is a new version with a reason.
export default function GatesPage({ project, event }: PageProps) {
  const [settings, setSettings] = useState<GateSettings | null>(null);
  const [draft, setDraft] = useState<Gate[]>([]);
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState("");

  const load = () =>
    api.gates(project.id).then((g) => {
      setSettings(g);
      setDraft(g.current.gates);
    });
  useEffect(() => {
    load();
  }, [project.id]);
  useEffect(() => {
    if (event?.topic === "gates.updated") load();
  }, [event]);

  const edit = (i: number, change: Partial<Gate>) => setDraft(draft.map((g, j) => (i === j ? { ...g, ...change } : g)));
  const save = async () => {
    try {
      await api.saveGates(project.id, draft, reason);
      setReason("");
      setMessage("Saved as a new version. Runs started from now on use it; earlier runs keep the version they pinned.");
    } catch (e) {
      setMessage(String(e));
    }
  };
  if (!settings) return <p className="card muted">Loading…</p>;
  const changed = JSON.stringify(draft) !== JSON.stringify(settings.current.gates);

  return (
    <>
      <section className="card">
        <div className="row">
          <h2>Gate settings · version {settings.current.version}</h2>
          <span className="muted">
            by {settings.current.author}: “{settings.current.reason}”
          </span>
        </div>
        <p className="muted">
          A failed <b>block</b> gate stops the run and sends it to the report; a failed <b>warn</b> gate is recorded and shown.
          Data gates judge the snapshot and features, model gates each model, portfolio gates the combined backtest.
        </p>
        {(["data", "models", "portfolio"] as const).map((stage) => (
          <div key={stage}>
            <h3>{stage}</h3>
            <table className="gates">
              <thead>
                <tr>
                  <th>Gate</th>
                  <th>Rule</th>
                  <th>Threshold</th>
                  <th>Severity</th>
                  <th style={{ textAlign: "left" }}>What it checks</th>
                </tr>
              </thead>
              <tbody>
                {draft.map((g, i) =>
                  g.stage !== stage ? null : (
                    <tr key={g.id}>
                      <td>{g.id}</td>
                      <td className="mono">
                        {g.metric} {g.op}
                      </td>
                      <td>
                        <input
                          type="number"
                          step="any"
                          style={{ width: 110 }}
                          value={g.threshold}
                          onChange={(e) => edit(i, { threshold: Number(e.target.value) })}
                        />
                      </td>
                      <td>
                        <select value={g.severity} onChange={(e) => edit(i, { severity: e.target.value as Gate["severity"] })}>
                          <option value="block">block</option>
                          <option value="warn">warn</option>
                        </select>
                      </td>
                      <td style={{ textAlign: "left" }}>{g.description}</td>
                    </tr>
                  ),
                )}
              </tbody>
            </table>
          </div>
        ))}
        <div className="row" style={{ marginTop: 12 }}>
          <input
            style={{ flex: 1, minWidth: 260 }}
            placeholder="Reason for the change (required)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <button className="primary" disabled={!changed || reason.trim().length < 3} onClick={save}>
            Save as version {settings.current.version + 1}
          </button>
        </div>
        <p className="muted">{message}</p>
      </section>
      <section className="card">
        <h2>History</h2>
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>Author</th>
              <th style={{ textAlign: "left" }}>Reason</th>
              <th>When</th>
            </tr>
          </thead>
          <tbody>
            {settings.history.map((h) => (
              <tr key={h.version}>
                <td>{h.version}</td>
                <td>{h.author}</td>
                <td style={{ textAlign: "left" }}>{h.reason}</td>
                <td>{when(h.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
