import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type Performance } from "../api";
import type { PageProps } from "../App";
import { num, PALETTE, pct } from "../util";

// Model performance: how well each model's scores predicted the returns that followed.
export default function PerformancePage({ project, event }: PageProps) {
  const [perf, setPerf] = useState<Performance | null>(null);
  const load = () => api.performance(project.id).then(setPerf);
  useEffect(() => {
    load();
  }, [project.id]);
  useEffect(() => {
    if (event?.topic === "run.completed" || event?.topic === "run.blocked") load();
  }, [event]);

  if (!perf) return <p className="card muted">Loading…</p>;
  if (!perf.latest_run) return <p className="card muted">No finished research run yet. Start one in Experiments.</p>;
  const models = Object.entries(perf.models);

  // one row per date with each model's cumulative IC, for a single chart
  const byDate = new Map<string, Record<string, number | string>>();
  for (const [name, m] of models)
    for (const p of m.ic_series) byDate.set(p.date, { ...(byDate.get(p.date) ?? { date: p.date }), [name]: p.cumulative });
  const cumulative = [...byDate.values()].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const decay = models[0][1].ic_decay.map((d, i) => ({
    days: `${d.days}d`,
    ...Object.fromEntries(models.map(([name, m]) => [name, m.ic_decay[i]?.ic])),
  }));

  return (
    <>
      <section className="card">
        <h2>Latest run: {perf.latest_run}</h2>
        <p className="muted">
          IC (information coefficient) is the rank correlation between a model's scores on a date and the returns that
          followed. Around 0.02 to 0.05 is useful in practice; a negative IC means the model points the wrong way. The t-stat
          says how sure we can be that the mean IC is not luck (above 2 is the usual bar).
        </p>
        <table>
          <thead>
            <tr>
              <th>Model</th>
              <th>Mean IC</th>
              <th>IC t-stat</th>
              <th>Hit rate</th>
              <th>Rank autocorrelation</th>
              <th>Dates</th>
            </tr>
          </thead>
          <tbody>
            {[...models, ...(perf.ensemble ? [["combined", perf.ensemble] as const] : [])].map(([name, m]) => (
              <tr key={name}>
                <td>{name}</td>
                <td>{num(m.ic_mean, 3)}</td>
                <td>{num(m.ic_tstat, 2)}</td>
                <td>{pct(m.ic_hit_rate, 0)}</td>
                <td>{num(m.turnover_rank_autocorr, 2)}</td>
                <td>{m.periods}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <div className="grid2">
        <section className="card">
          <h3>Cumulative IC (rising = the model keeps being right)</h3>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={cumulative}>
              <CartesianGrid stroke="#eee" />
              <XAxis dataKey="date" minTickGap={60} />
              <YAxis width={40} />
              <Tooltip formatter={(v: number) => v.toFixed(3)} />
              <Legend />
              {models.map(([name], i) => (
                <Line isAnimationActive={false} key={name} dataKey={name} dot={false} stroke={PALETTE[i]} connectNulls />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </section>
        <section className="card">
          <h3>IC decay (how long the signal stays useful)</h3>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={decay}>
              <CartesianGrid stroke="#eee" />
              <XAxis dataKey="days" />
              <YAxis width={50} />
              <Tooltip formatter={(v: number) => v.toFixed(3)} />
              <Legend />
              {models.map(([name], i) => (
                <Bar isAnimationActive={false} key={name} dataKey={name} fill={PALETTE[i]} />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </section>
      </div>
      <div className="grid2">
        {models.map(([name, m], i) => (
          <section className="card" key={name}>
            <h3>{name}: average next-period return by score bucket (Q1 = lowest scores)</h3>
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={m.quantiles}>
                <CartesianGrid stroke="#eee" />
                <XAxis dataKey="bucket" />
                <YAxis width={60} tickFormatter={(v: number) => pct(v, 1)} />
                <Tooltip formatter={(v: number) => pct(v, 2)} />
                <Bar isAnimationActive={false} dataKey="mean" fill={PALETTE[i]} />
              </BarChart>
            </ResponsiveContainer>
          </section>
        ))}
      </div>
      <section className="card">
        <h3>Across runs</h3>
        <table>
          <thead>
            <tr>
              <th>Run</th>
              <th>Model</th>
              <th>Mean IC</th>
              <th>t-stat</th>
              <th>Hit rate</th>
            </tr>
          </thead>
          <tbody>
            {perf.history
              .slice()
              .reverse()
              .map((h) => (
                <tr key={h.run_id + h.model}>
                  <td>{h.run_id}</td>
                  <td>{h.model}</td>
                  <td>{num(h.ic_mean, 3)}</td>
                  <td>{num(h.ic_tstat, 2)}</td>
                  <td>{pct(h.ic_hit_rate, 0)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
