// Typed client for the Research API. Commands answer 202 at once; progress arrives as events.

export type Cleansing = {
  max_missing_ratio: number;
  winsor_method: "time_series" | "cross_section" | "off";
  winsor_lower: number;
  winsor_upper: number;
  jump_threshold: number;
};
export type PortfolioSettings = {
  quantiles: number;
  combine: "equal" | "ic_weighted";
  construction: "long_short" | "long_only";
  position_cap: number;
  lag_days: number;
  cost_bps: number;
  venue: "backtest";
};
export type ProjectSettings = {
  name: string;
  source: "synthetic" | "yahoo" | "factset";
  universe: string;
  tickers: string[];
  start: string;
  cleansing: Cleansing;
  models: { name: string; params: Record<string, number> }[];
  portfolio: PortfolioSettings;
};
export type Project = { id: string; settings: ProjectSettings; updated_by: string; updated_at: string };

export type Feature = { name: string; description: string; unit: string; lookback_days: number };
export type Catalogue = { features: Feature[]; universes: Record<string, string[]>; sources: string[] };

export type Snapshot = {
  id: string;
  source: string;
  universe: string;
  known_at_cutoff: string;
  fingerprint: string;
  created_at: string;
  rows: number;
  securities: number;
  start_date: string;
  end_date: string;
  new_rows: number;
  restated_rows: number;
  rejected_rows: number;
  files: number;
};

export type Summary = Record<string, number | null>;
export type SecurityStats = {
  security_id: string;
  ticker: string;
  obs: number;
  mean: number | null;
  std: number | null;
  min: number | null;
  max: number | null;
  missing_share: number | null;
};
export type Profile = {
  before: { summary: Summary; by_security: SecurityStats[]; period: { start: string; end: string; days: number } };
  after: { summary: Summary; by_security: SecurityStats[] };
  metrics: Record<string, number>;
  dropped: { ticker: string; missing_share: number }[];
  clipped_count: number;
  clipped_share: number;
  jumps_flagged: { date: string; ticker: string; return: number }[];
  largest_changes: { date: string; ticker: string; before: number; after: number }[];
  snapshot_id: string;
  cleansing: Cleansing;
};

export type Gate = {
  id: string;
  stage: "data" | "models" | "portfolio";
  metric: string;
  op: ">=" | ">" | "<=" | "<" | "==";
  threshold: number;
  severity: "block" | "warn";
  description: string;
};
export type GateSettings = {
  current: { version: number; gates: Gate[]; author: string; reason: string; created_at: string };
  history: { version: number; author: string; reason: string; created_at: string }[];
};
export type GateResult = {
  stage: string;
  gate_id: string;
  subject: string;
  metric: string;
  value: number | null;
  op: string;
  threshold: number;
  severity: string;
  outcome: "pass" | "warn" | "fail";
  description: string;
};

export type ParamSpec = { type: string; default: number; min: number; max: number };
export type Contract = {
  model: string;
  version: string;
  mode: "function" | "notebook";
  entrypoint: string;
  author: string;
  description: string;
  universe: string;
  filters: Record<string, number>;
  frequency: string;
  lookback_days: number;
  features: string[];
  horizon_days: number;
  parameters: Record<string, ParamSpec>;
  golden_output: string;
  output: string;
};
export type ModelVersion = {
  name: string;
  version: string;
  mode: string;
  status: "in_review" | "candidate" | "approved" | "retired";
  contract: Contract;
  digest: string;
  author: string;
  checks: Record<string, any> | null;
  source: string;
  approved_by: string | null;
  approval_reason: string | null;
  approved_at: string | null;
  updated_at: string;
};

export type RunSummary = {
  id: string;
  kind: "research" | "refresh";
  status: string;
  state: string;
  requested_by: string | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  snapshot_id: string | null;
  models: string[];
};
export type ModelAnalytics = {
  ic_mean: number | null;
  ic_std: number | null;
  ic_tstat: number | null;
  ic_hit_rate: number | null;
  periods: number;
  turnover_rank_autocorr: number | null;
  ic_series: { date: string; ic: number; cumulative: number }[];
  ic_decay: { days: number; ic: number }[];
  quantiles: { bucket: string; mean: number }[];
};
export type Analytics = {
  settings: PortfolioSettings;
  models: Record<string, ModelAnalytics>;
  model_weights: Record<string, number>;
  ensemble: ModelAnalytics;
  metrics: Record<string, number | null>;
  walk_forward: { split: string };
  equity: { date: string; gross: number; net: number }[];
  latest_weights: { security_id: string; ticker: string; weight: number }[];
  as_of: string | null;
};
export type Run = Omit<RunSummary, "models" | "snapshot_id"> & {
  project_id: string;
  pinned: {
    snapshot_id: string | null;
    fingerprint?: string;
    gate_settings_version: number | null;
    settings_hash: string;
    models: { name: string; version: string; digest: string; params: Record<string, number> }[];
  };
  results: Record<string, any>;
  analytics: Analytics | null;
  gates: GateResult[];
  report_ready: boolean;
  waiting: string[];
};
export type Performance = {
  history: { run_id: string; created_at: string; model: string; ic_mean: number; ic_tstat: number; ic_hit_rate: number }[];
  latest_run: string | null;
  models: Record<string, ModelAnalytics>;
  ensemble: ModelAnalytics | null;
};
export type PlatformEvent = { id: number; topic: string; run_id: string | null; payload: Record<string, any> };
export type Upload = { name: string; content_b64: string };

// The signed-in user. Production uses Cognito; locally you switch between two demo users.
let currentUser = localStorage.getItem("user") ?? "quant";
export const getUser = () => currentUser;
export const setUser = (u: string) => {
  currentUser = u;
  localStorage.setItem("user", u);
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-User": currentUser, ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    const body = await res.text();
    let detail: unknown = body;
    try {
      detail = JSON.parse(body).detail;
    } catch {
      /* not JSON */
    }
    throw new Error(Array.isArray(detail) ? detail.map((d) => (typeof d === "string" ? d : d.msg)).join("; ") : String(detail));
  }
  return res.json() as Promise<T>;
}
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
const put = <T>(path: string, body: unknown) => request<T>(path, { method: "PUT", body: JSON.stringify(body) });

export const api = {
  health: () => request<{ backends: Record<string, string>; queues: Record<string, number> }>("/health"),
  catalogue: () => request<Catalogue>("/catalogue"),
  project: (id: string) => request<Project>(`/projects/${id}`),
  saveProject: (id: string, settings: ProjectSettings) => put<Project>(`/projects/${id}`, settings),
  refresh: (id: string) => post<{ run_id: string }>(`/projects/${id}/refresh`),
  snapshots: (id: string) => request<Snapshot[]>(`/projects/${id}/snapshots`),
  history: (id: string, tickers: string[]) =>
    request<{ snapshot: Snapshot | null; rows: Record<string, number | string | null>[]; tickers: string[] }>(
      `/projects/${id}/history?tickers=${encodeURIComponent(tickers.join(","))}`,
    ),
  features: (id: string) => request<{ profile: Profile | null; feature_set: string | null }>(`/projects/${id}/features`),
  preview: (id: string, c: Cleansing) => post<{ preview_id: string }>(`/projects/${id}/preview`, c),
  getPreview: (previewId: string) => request<Profile>(`/previews/${previewId}`),
  gates: (id: string) => request<GateSettings>(`/projects/${id}/gates`),
  saveGates: (id: string, gates: Gate[], reason: string) => put<GateSettings>(`/projects/${id}/gates`, { gates, reason }),
  models: () => request<ModelVersion[]>("/models"),
  validateModel: (contract: Partial<Contract>, files: Upload[], golden?: string) =>
    post<{ problems: string[]; yaml: string | null }>("/models/validate", { contract, files, golden_output_b64: golden }),
  registerModel: (contract: Partial<Contract>, files: Upload[], golden: string) =>
    post<{ model: string; version: string }>("/models", { contract, files, golden_output_b64: golden }),
  approve: (name: string, version: string, reason: string) => post(`/models/${name}/${version}/approve`, { reason }),
  retire: (name: string, version: string) => post(`/models/${name}/${version}/retire`),
  syncModels: () => post("/models/sync"),
  runs: (id: string) => request<RunSummary[]>(`/projects/${id}/runs`),
  run: (runId: string) => request<Run>(`/runs/${runId}`),
  startRun: (id: string) => post<{ run_id: string }>(`/projects/${id}/runs`),
  performance: (id: string) => request<Performance>(`/projects/${id}/performance`),
};

export async function fileToBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}
