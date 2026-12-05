import { useEffect, useState } from "react";
import { api, getUser, setUser, type Catalogue, type PlatformEvent, type Project } from "./api";
import { useEvents } from "./util";
import HistoricalDataPage from "./pages/HistoricalDataPage";
import FeaturesPage from "./pages/FeaturesPage";
import ExperimentsPage from "./pages/ExperimentsPage";
import RunDetailPage from "./pages/RunDetailPage";
import PerformancePage from "./pages/PerformancePage";
import GatesPage from "./pages/GatesPage";
import ModelsPage from "./pages/ModelsPage";

const PROJECT_ID = "large-cap-demo";
const TABS = {
  data: "Historical data",
  features: "Features",
  experiments: "Experiments",
  run: "Run detail",
  performance: "Model performance",
  gates: "Validation gates",
  models: "Models",
} as const;
export type Tab = keyof typeof TABS;

function describe(e: PlatformEvent): string {
  const extra = e.payload.step ?? e.payload.model ?? e.payload.status ?? "";
  return `${e.topic}${e.run_id ? ` · ${e.run_id}` : ""}${extra ? ` · ${extra}` : ""}`;
}

export default function App() {
  const [tab, setTabState] = useState<Tab>(() => {
    const fromUrl = window.location.hash.slice(1);
    return fromUrl in TABS ? (fromUrl as Tab) : "data";
  });
  const setTab = (t: Tab) => {
    window.location.hash = t; // each page has its own address, e.g. /#models
    setTabState(t);
  };
  const [project, setProject] = useState<Project | null>(null);
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const [user, setUserState] = useState(getUser());
  const [runId, setRunId] = useState<string | null>(() => new URLSearchParams(window.location.search).get("run"));
  const [events, setEvents] = useState<PlatformEvent | null>(null); // latest event, passed to pages
  const [error, setError] = useState("");

  useEffect(() => {
    const follow = () => {
      const fromUrl = window.location.hash.slice(1);
      if (fromUrl in TABS) setTabState(fromUrl as Tab); // back/forward buttons and pasted links
    };
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  useEffect(() => {
    api.project(PROJECT_ID).then(setProject).catch((e) => setError(String(e)));
    api.catalogue().then(setCatalogue).catch(() => undefined);
  }, []);

  useEvents((e) => {
    setEvents(e);
    if (e.topic === "project.updated") api.project(PROJECT_ID).then(setProject);
  });

  const openRun = (id: string) => {
    setRunId(id);
    setTab("run");
  };

  if (error) return <p className="error page">Cannot reach the Research API: {error}. Is the backend running?</p>;
  if (!project || !catalogue) return <p className="page">Loading…</p>;
  const props = { project, catalogue, event: events, onSaved: setProject };

  return (
    <>
      <header>
        <div>
          <h1>Equity Research Platform</h1>
          <span className="muted">
            {project.settings.name} · {project.settings.tickers.length} securities · source {project.settings.source}
          </span>
        </div>
        <nav>
          {(Object.keys(TABS) as Tab[]).map((t) => (
            <button key={t} className={tab === t ? "tab active" : "tab"} onClick={() => setTab(t)}>
              {TABS[t]}
            </button>
          ))}
        </nav>
        <span className="live" title="Latest platform event">● {events ? describe(events) : "listening for events"}</span>
        <label className="user">
          <span className="muted">Signed in as</span>
          <select
            value={user}
            onChange={(e) => {
              setUser(e.target.value);
              setUserState(e.target.value);
            }}
          >
            <option value="quant">quant (researcher)</option>
            <option value="approver">approver (can approve)</option>
          </select>
        </label>
      </header>
      <main className="page" key={user}>
        {tab === "data" && <HistoricalDataPage {...props} />}
        {tab === "features" && <FeaturesPage {...props} />}
        {tab === "experiments" && <ExperimentsPage {...props} onOpenRun={openRun} />}
        {tab === "run" && <RunDetailPage runId={runId} event={events} onPickRun={() => setTab("experiments")} />}
        {tab === "performance" && <PerformancePage {...props} />}
        {tab === "gates" && <GatesPage {...props} />}
        {tab === "models" && <ModelsPage {...props} user={user} />}
      </main>
    </>
  );
}

export type PageProps = {
  project: Project;
  catalogue: Catalogue;
  event: PlatformEvent | null;
  onSaved: (p: Project) => void;
};
