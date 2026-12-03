import { useEffect, useState } from "react";
import { api, type PlatformEvent, type Project } from "./api";
import { useEvents } from "./util";
import DataPage from "./pages/DataPage";
import CleansingPage from "./pages/CleansingPage";
import RunsPage from "./pages/RunsPage";

const PROJECT_ID = "sector-momentum";
const TABS = { data: "Data", cleansing: "Cleansing", runs: "Runs" } as const;
type Tab = keyof typeof TABS;

function describe(e: PlatformEvent): string {
  const step = e.payload.step ? ` · ${String(e.payload.step)}` : "";
  return `${e.topic}${e.run_id ? ` · run ${e.run_id}` : ""}${step}`;
}

export default function App() {
  const [tab, setTab] = useState<Tab>("data");
  const [project, setProject] = useState<Project | null>(null);
  const [dataVersion, setDataVersion] = useState(0); // bumps when new data arrives
  const [runVersion, setRunVersion] = useState(0); // bumps on every run event
  const [lastEvent, setLastEvent] = useState("waiting for events");
  const [error, setError] = useState("");

  useEffect(() => {
    api.project(PROJECT_ID).then(setProject).catch((e) => setError(String(e)));
  }, []);

  useEvents((e) => {
    setLastEvent(describe(e));
    if (e.topic.startsWith("data.") || e.topic.startsWith("refresh.")) setDataVersion((v) => v + 1);
    if (e.topic.startsWith("run.")) setRunVersion((v) => v + 1);
  });

  if (error) return <p className="error page">Cannot reach the Research API: {error}</p>;
  if (!project) return <p className="page">Loading…</p>;

  return (
    <>
      <header>
        <div>
          <h1>Equity Research Platform</h1>
          <span className="muted">
            {project.settings.name} · {project.settings.tickers.length} instruments · source {project.settings.source}
          </span>
        </div>
        <nav>
          {(Object.keys(TABS) as Tab[]).map((t) => (
            <button key={t} className={tab === t ? "tab active" : "tab"} onClick={() => setTab(t)}>
              {TABS[t]}
            </button>
          ))}
        </nav>
        <span className="live" title="Latest platform event">● {lastEvent}</span>
      </header>
      <main className="page">
        {tab === "data" && <DataPage projectId={project.id} version={dataVersion} />}
        {tab === "cleansing" && <CleansingPage project={project} onSaved={setProject} />}
        {tab === "runs" && <RunsPage project={project} onSaved={setProject} version={runVersion} />}
      </main>
    </>
  );
}
