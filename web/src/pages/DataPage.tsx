import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type Snapshot } from "../api";
import { num, PALETTE, pct, when } from "../util";

const STATS: [string, string, "pct" | "num"][] = [
  ["count", "Observations", "num"], ["mean", "Mean daily return", "pct"], ["std", "Standard deviation", "pct"],
  ["skew", "Skew", "num"], ["kurtosis", "Excess kurtosis", "num"], ["min", "Minimum", "pct"],
  ["p01", "1st percentile", "pct"], ["median", "Median", "pct"], ["p99", "99th percentile", "pct"],
  ["max", "Maximum", "pct"], ["missing_share", "Missing", "pct"],
];

export default function DataPage({ projectId, version }: { projectId: string; version: number }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null | undefined>(undefined);
  const [prices, setPrices] = useState<Record<string, string | number | null>[]>([]);
  const [message, setMessage] = useState("");

  useEffect(() => {
    api.data(projectId).then((d) => setSnapshot(d.snapshot));
    api.prices(projectId).then(setPrices);
  }, [projectId, version]);

  const refresh = async () => {
    await api.refresh(projectId);
    setMessage("Refresh requested: the orchestrator queued an ingestion job.");
  };

  if (snapshot === undefined) return <p>Loading…</p>;
  if (snapshot === null)
    return (
      <section className="card">
        <h2>No data yet</h2>
        <p>The orchestrator starts the first data refresh automatically; this page updates when it finishes.</p>
        <button onClick={refresh}>Refresh now</button> <span className="muted">{message}</span>
      </section>
    );

  const m = snapshot.metrics;
  const tickers = Object.keys(prices[0] ?? {}).filter((k) => k !== "date");
  const profile = snapshot.profile;
  return (
    <>
      <section className="card">
        <div className="row">
          <h2>Market data</h2>
          <button onClick={refresh}>Refresh now</button>
        </div>
        <p className="muted">{message || "Refreshed automatically on weekdays (REFRESH_AT); every refresh is checked and versioned."}</p>
        <div className="kpis">
          <Kpi label="Snapshot" value={snapshot.id} />
          <Kpi label="Last refreshed" value={when(snapshot.created_at)} />
          <Kpi label="Period" value={`${snapshot.start_date} to ${snapshot.end_date}`} />
          <Kpi label="Rows" value={snapshot.rows.toLocaleString()} />
          <Kpi label="Coverage" value={pct(m.coverage_ratio, 0)} />
          <Kpi label="New rows in last pull" value={String(m.new_rows)} />
          <Kpi label="Duplicates / rejected" value={`${m.duplicate_rows} / ${m.rejected_rows}`} />
        </div>
      </section>

      <section className="card">
        <h2>Prices, rebased to 100</h2>
        <ResponsiveContainer width="100%" height={320}>
          <LineChart data={prices}>
            <CartesianGrid stroke="#eee" />
            <XAxis dataKey="date" minTickGap={60} />
            <YAxis />
            <Tooltip />
            <Legend />
            {tickers.map((t, i) => (
              <Line key={t} dataKey={t} dot={false} stroke={PALETTE[i % PALETTE.length]} strokeWidth={1.5} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </section>

      {profile ? (
        <div className="grid2">
          <section className="card">
            <h2>Summary statistics, raw daily returns</h2>
            <table>
              <tbody>
                {STATS.map(([key, label, kind]) => {
                  const v = profile.summary[key as keyof typeof profile.summary];
                  return (
                    <tr key={key}>
                      <td>{label}</td>
                      <td>{kind === "pct" ? pct(v) : num(v, key === "count" ? 0 : 2)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
          <section className="card">
            <h2>By instrument</h2>
            <table>
              <thead>
                <tr><th>Ticker</th><th>Days</th><th>Mean</th><th>Std</th><th>Worst</th><th>Best</th><th>Missing</th></tr>
              </thead>
              <tbody>
                {profile.by_ticker.map((t) => (
                  <tr key={t.ticker}>
                    <td>{t.ticker}</td><td>{t.obs}</td><td>{pct(t.mean, 3)}</td><td>{pct(t.std)}</td>
                    <td>{pct(t.min)}</td><td>{pct(t.max)}</td><td>{pct(t.missing_share, 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </div>
      ) : (
        <p className="muted">Statistics are being computed by the Data Quality service…</p>
      )}
    </>
  );
}

export function Kpi({ label, value }: { label: string; value: string }) {
  return (
    <div className="kpi">
      <span className="muted">{label}</span>
      <strong>{value}</strong>
    </div>
  );
}
