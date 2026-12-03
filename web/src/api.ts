// Typed client for the Research API. These types mirror the API's Pydantic contract.

export type Gate = {
  id: string;
  metric: string;
  op: string;
  threshold: number;
  severity: "block" | "warn";
  description: string;
};
export type Cleansing = {
  max_missing_ratio: number;
  winsor_method: "time_series" | "cross_section" | "off";
  winsor_lower: number;
  winsor_upper: number;
  jump_threshold: number;
};
export type ProjectSettings = {
  name: string;
  source: "yahoo" | "synthetic" | "factset";
  tickers: string[];
  start: string;
  cleansing: Cleansing;
  model: { name: string; params: Record<string, number> };
  quantiles: number;
  gates: Gate[];
};
export type Project = { id: string; settings: ProjectSettings; updated_at: number };

export type Summary = Record<
  "count" | "mean" | "std" | "skew" | "kurtosis" | "min" | "p01" | "median" | "p99" | "max" | "missing_share",
  number | null
>;
export type TickerStats = {
  ticker: string;
  obs: number;
  mean: number | null;
  std: number | null;
  min: number | null;
  max: number | null;
  missing_share: number | null;
};
export type Profile = { summary: Summary; by_ticker: TickerStats[]; period: { start: string; end: string; days: number } };
export type Snapshot = {
  id: string;
  source: string;
  rows: number;
  start_date: string;
  end_date: string;
  created_at: number;
  metrics: Record<string, number>;
  profile: Profile | null;
};
export type CleanseResult = {
  before: Summary;
  after: Summary;
  metrics: Record<string, number>;
  report: {
    dropped: { ticker: string; missing_share: number }[];
    clipped_count: number;
    clipped_share: number;
    jumps_flagged: { date: string; ticker: string; return: number }[];
    largest_changes: { date: string; ticker: string; before: number; after: number }[];
  };
};
export type ParamSpec = { type: string; default: number; min: number; max: number; description: string };
export type ModelManifest = {
  name: string;
  version: string;
  owner: string;
  mode: string;
  description: string;
  parameters: Record<string, ParamSpec>;
};
export type ModelResult = {
  model: string;
  params: Record<string, number>;
  metrics: Record<string, number | null>;
  series: {
    ic: { date: string; ic: number; cumulative: number }[];
    quantiles: { bucket: string; mean: number }[];
    long_short: { date: string; growth: number }[];
  };
};
export type RunSummary = {
  id: string;
  status: string;
  step: string | null;
  model: string;
  snapshot_id: string | null;
  error: string | null;
  created_at: number;
  finished_at: number | null;
};
export type GateResult = {
  gate_id: string;
  metric: string;
  value: number | null;
  op: string;
  threshold: number;
  severity: string;
  outcome: string;
  description: string;
};
export type Run = RunSummary & {
  settings: ProjectSettings;
  metrics: Record<string, number | null>;
  results: {
    ingest?: { snapshot_id: string; metrics: Record<string, number>; reused?: boolean };
    cleanse?: CleanseResult;
    model?: ModelResult;
    report?: { report_key: string };
    blocked?: boolean;
    [step: string]: unknown;
  };
  manifest: Record<string, unknown> | null;
  gates: GateResult[];
};
export type Job<T> = { id: number; status: string; result: T | null; error: string | null };
export type PlatformEvent = { topic: string; run_id: string | null; payload: Record<string, unknown> };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { headers: { "Content-Type": "application/json" }, ...init });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export const api = {
  project: (id: string) => request<Project>(`/projects/${id}`),
  saveProject: (id: string, settings: ProjectSettings) =>
    request<Project>(`/projects/${id}`, { method: "PUT", body: JSON.stringify(settings) }),
  data: (id: string) => request<{ snapshot: Snapshot | null }>(`/projects/${id}/data`),
  prices: (id: string) => request<Record<string, string | number | null>[]>(`/projects/${id}/prices`),
  refresh: (id: string) => request<{ status: string }>(`/projects/${id}/refresh`, { method: "POST" }),
  preview: (id: string, cleansing: Cleansing) =>
    request<{ job_id: number }>(`/projects/${id}/cleansing/preview`, {
      method: "POST",
      body: JSON.stringify(cleansing),
    }),
  job: <T>(jobId: number) => request<Job<T>>(`/jobs/${jobId}`),
  models: () => request<ModelManifest[]>("/models"),
  runs: (id: string) => request<RunSummary[]>(`/projects/${id}/runs`),
  run: (runId: string) => request<Run>(`/runs/${runId}`),
  startRun: (id: string) => request<{ run_id: string }>(`/projects/${id}/runs`, { method: "POST" }),
};

// Wait for an asynchronous job (e.g. a cleansing preview) to finish.
export async function waitForJob<T>(jobId: number): Promise<T> {
  for (;;) {
    const job = await api.job<T>(jobId);
    if (job.status === "done" && job.result) return job.result;
    if (job.status === "dead") throw new Error(job.error ?? "Job failed");
    await new Promise((r) => setTimeout(r, 500));
  }
}
