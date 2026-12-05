import { useEffect, useState } from "react";
import { api, fileToBase64, type Contract, type ModelVersion, type ParamSpec, type Upload } from "../api";
import type { PageProps } from "../App";
import { num, when } from "../util";

const STATUS_HELP: Record<string, string> = {
  in_review: "checks running or failed",
  candidate: "checks passed; waiting for an approver who is not the author",
  approved: "can be used in runs",
  retired: "kept to reproduce old runs; not offered for new ones",
};

// Models: the registry, approvals, and the Register model wizard.
export default function ModelsPage({ event, user, catalogue }: PageProps & { user: string }) {
  const [models, setModels] = useState<ModelVersion[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState("");
  const [wizard, setWizard] = useState(false);

  const load = () => api.models().then(setModels);
  useEffect(() => {
    load();
  }, []);
  useEffect(() => {
    if (!event?.topic.startsWith("model.")) return;
    load();
    if (event.topic === "model.rejected" || event.topic === "model.changed") setMessage(`${event.payload.model}: ${event.payload.reason}`);
  }, [event]);

  const key = (m: ModelVersion) => `${m.name}@${m.version}`;
  const current = models.find((m) => key(m) === selected) ?? null;
  const approve = async (m: ModelVersion) => {
    try {
      await api.approve(m.name, m.version, reason);
      setMessage("Approval sent to the Orchestrator.");
      setReason("");
    } catch (e) {
      setMessage(String(e));
    }
  };

  return (
    <>
      <section className="card">
        <div className="row">
          <h2>Model registry</h2>
          <button className="primary" onClick={() => setWizard(!wizard)}>
            {wizard ? "Close the wizard" : "Register model"}
          </button>
          <button onClick={() => api.syncModels().then(() => setMessage("Scanning models/ for new or changed versions…"))}>
            Sync from models/ folder
          </button>
          <a href="/api/golden-inputs">Download golden inputs</a>
          <span className="muted">{message}</span>
        </div>
        <table className="clickable" style={{ marginTop: 12 }}>
          <thead>
            <tr>
              <th>Model</th>
              <th>Version</th>
              <th>Mode</th>
              <th>Author</th>
              <th>Checks</th>
              <th>Status</th>
              <th>Approved by</th>
              <th>Updated</th>
            </tr>
          </thead>
          <tbody>
            {models.map((m) => (
              <tr key={key(m)} className={key(m) === selected ? "selected" : ""} onClick={() => setSelected(key(m))}>
                <td>{m.name}</td>
                <td>{m.version}</td>
                <td>{m.mode}</td>
                <td>{m.author}</td>
                <td>{m.checks == null ? "running…" : m.checks.passed ? "passed" : "failed"}</td>
                <td title={STATUS_HELP[m.status]}>
                  <span className={`badge ${m.status}`}>{m.status.replace("_", " ")}</span>
                </td>
                <td>{m.approved_by ?? "-"}</td>
                <td>{when(m.updated_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {current && (
        <section className="card">
          <div className="row">
            <h2>
              {current.name} {current.version}
            </h2>
            <span className="muted">
              {STATUS_HELP[current.status]} · source {current.source} · digest <span className="mono">{current.digest.slice(0, 23) || "-"}</span>
            </span>
          </div>
          <p>{current.contract.description}</p>
          <div className="grid2">
            <div>
              <h3>Checks</h3>
              {current.checks == null ? (
                <p className="muted">Running…</p>
              ) : (
                <table>
                  <tbody>
                    <tr>
                      <td>Contract</td>
                      <td>{current.checks.contract?.passed ? "passed" : (current.checks.contract?.problems ?? []).join("; ") || "failed"}</td>
                    </tr>
                    {current.checks.run && (
                      <tr>
                        <td>Run on golden inputs</td>
                        <td className="error">{current.checks.run.error}</td>
                      </tr>
                    )}
                    {current.checks.leakage && (
                      <tr>
                        <td>Leakage audit</td>
                        <td>
                          {current.checks.leakage.passed ? "passed" : "FAILED"} · {current.checks.leakage.leaked_rows} late rows ·
                          perturbation change {num(current.checks.leakage.perturbation.max_abs_change)}
                        </td>
                      </tr>
                    )}
                    {current.checks.parity && (
                      <tr>
                        <td>Parity audit</td>
                        <td>
                          {current.checks.parity.passed ? "passed" : "FAILED"} · max difference {num(current.checks.parity.max_abs_diff)}
                          {current.checks.parity.reason ? ` · ${current.checks.parity.reason}` : ""}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              )}
              {current.status === "candidate" && (
                <div className="row" style={{ marginTop: 12 }}>
                  <input placeholder="Reason for approving" value={reason} onChange={(e) => setReason(e.target.value)} style={{ flex: 1 }} />
                  <button
                    className="primary"
                    disabled={user !== "approver" || !reason.trim()}
                    title={user !== "approver" ? "Switch to the approver user (top right)" : ""}
                    onClick={() => approve(current)}
                  >
                    Approve
                  </button>
                </div>
              )}
              {current.status === "candidate" && user !== "approver" && (
                <p className="muted">Approving needs the approver role, and the approver must not be the author.</p>
              )}
              {current.status === "approved" && (
                <p className="muted">
                  Approved by {current.approved_by} on {when(current.approved_at)}: “{current.approval_reason}”{" "}
                  {user === "approver" && <button onClick={() => api.retire(current.name, current.version)}>Retire</button>}
                </p>
              )}
            </div>
            <div>
              <h3>Contract</h3>
              <pre>{JSON.stringify(current.contract, null, 2)}</pre>
            </div>
          </div>
        </section>
      )}

      {wizard && <RegisterWizard features={catalogue.features.map((f) => f.name)} universes={Object.keys(catalogue.universes)} onDone={(m) => {
        setWizard(false);
        setMessage(m);
      }} />}
    </>
  );
}

type ParamRow = { name: string } & ParamSpec;

// The Register model wizard. Production turns it into a pull request; locally it writes the files
// into models/<name>/ and tests/golden/<name>/, then the Orchestrator runs the same checks CI would.
function RegisterWizard({ features, universes, onDone }: { features: string[]; universes: string[]; onDone: (m: string) => void }) {
  const [c, setC] = useState({
    model: "",
    version: "1.0.0",
    mode: "notebook" as Contract["mode"],
    className: "",
    description: "",
    universe: universes[0] ?? "",
    min_price: 5,
    min_adv_usd: 1000000,
    frequency: "monthly",
    lookback_days: 63,
    horizon_days: 21,
    features: ["ret_1d@v1"],
  });
  const [params, setParams] = useState<ParamRow[]>([{ name: "window", type: "int", default: 21, min: 5, max: 63 }]);
  const [files, setFiles] = useState<Upload[]>([]);
  const [entry, setEntry] = useState("");
  const [golden, setGolden] = useState<string | undefined>();
  const [check, setCheck] = useState<{ problems: string[]; yaml: string | null }>({ problems: [], yaml: null });
  const [busy, setBusy] = useState(false);

  const contract = (): Partial<Contract> => ({
    model: c.model,
    version: c.version,
    mode: c.mode,
    entrypoint: `models/${c.model}/${entry}${c.mode === "function" ? `:${c.className}` : ""}`,
    description: c.description,
    universe: c.universe,
    filters: { min_price: c.min_price, min_adv_usd: c.min_adv_usd },
    frequency: c.frequency,
    lookback_days: c.lookback_days,
    features: c.features,
    horizon_days: c.horizon_days,
    parameters: Object.fromEntries(params.filter((p) => p.name).map(({ name, ...spec }) => [name, spec])),
    golden_output: `tests/golden/${c.model}/expected.parquet`,
    output: "alpha_vector@v1",
  });

  useEffect(() => {
    const t = setTimeout(() => api.validateModel(contract(), files, golden).then(setCheck).catch(() => undefined), 400);
    return () => clearTimeout(t);
  }, [c, params, files, entry, golden]);

  const pickFiles = async (list: FileList | null) => {
    const uploads = await Promise.all([...(list ?? [])].map(async (f) => ({ name: f.name, content_b64: await fileToBase64(f) })));
    setFiles(uploads);
    const main = uploads.find((u) => (c.mode === "notebook" ? u.name.endsWith(".ipynb") : u.name === "model.py")) ?? uploads[0];
    setEntry(main?.name ?? "");
  };
  const submit = async () => {
    setBusy(true);
    try {
      const r = await api.registerModel(contract(), files, golden!);
      onDone(`${r.model} ${r.version} submitted: checks are running (status: in review).`);
    } catch (e) {
      setCheck({ ...check, problems: [String(e)] });
    } finally {
      setBusy(false);
    }
  };
  const set = (k: string, v: unknown) => setC({ ...c, [k]: v });

  return (
    <section className="card">
      <h2>Register model</h2>
      <p className="muted">
        1. Add a cell tagged <span className="mono">parameters</span> to your notebook (or write a small adapter class for function
        mode). 2. Download the golden inputs above, run your code on them, and save the result as Parquet: rows are dates, columns
        are security IDs. 3. Fill in this form. Each field is checked against the feature catalogue as you type.
      </p>
      <div className="form">
        <label>
          Name
          <input value={c.model} placeholder="e.g. value_btm" onChange={(e) => set("model", e.target.value.toLowerCase())} />
        </label>
        <label>
          Version
          <input value={c.version} onChange={(e) => set("version", e.target.value)} />
        </label>
        <label>
          Connection mode
          <select value={c.mode} onChange={(e) => set("mode", e.target.value)}>
            <option value="notebook">notebook (run by papermill)</option>
            <option value="function">function (AlphaModel adapter class)</option>
          </select>
        </label>
        <label>
          {c.mode === "notebook" ? "Notebook (.ipynb)" : "Files: model.py and the code it imports"}
          <input type="file" multiple={c.mode === "function"} accept={c.mode === "notebook" ? ".ipynb" : ".py"} onChange={(e) => pickFiles(e.target.files)} />
        </label>
        {c.mode === "function" && (
          <>
            <label>
              Entry file
              <select value={entry} onChange={(e) => setEntry(e.target.value)}>
                {files.map((f) => (
                  <option key={f.name}>{f.name}</option>
                ))}
              </select>
            </label>
            <label>
              Adapter class name
              <input value={c.className} placeholder="e.g. ValueBtm" onChange={(e) => set("className", e.target.value)} />
            </label>
          </>
        )}
        <label style={{ gridColumn: "1 / -1" }}>
          What it does
          <input value={c.description} onChange={(e) => set("description", e.target.value)} />
        </label>
        <label>
          Universe
          <select value={c.universe} onChange={(e) => set("universe", e.target.value)}>
            {universes.map((u) => (
              <option key={u}>{u}</option>
            ))}
          </select>
        </label>
        <label>
          Filters: minimum price / daily traded value (USD)
          <span className="row">
            <input type="number" value={c.min_price} onChange={(e) => set("min_price", Number(e.target.value))} />
            <input type="number" value={c.min_adv_usd} onChange={(e) => set("min_adv_usd", Number(e.target.value))} />
          </span>
        </label>
        <label>
          Rebalance frequency
          <select value={c.frequency} onChange={(e) => set("frequency", e.target.value)}>
            <option>monthly</option>
            <option>weekly</option>
            <option>daily</option>
          </select>
        </label>
        <label>
          Look-back / horizon (trading days)
          <span className="row">
            <input type="number" value={c.lookback_days} onChange={(e) => set("lookback_days", Number(e.target.value))} />
            <input type="number" value={c.horizon_days} onChange={(e) => set("horizon_days", Number(e.target.value))} />
          </span>
        </label>
        <label style={{ gridColumn: "1 / -1" }}>
          Features
          <span className="row">
            {features.map((f) => (
              <label key={f} className="check">
                <input
                  type="checkbox"
                  checked={c.features.includes(f)}
                  onChange={() => set("features", c.features.includes(f) ? c.features.filter((x) => x !== f) : [...c.features, f])}
                />
                <span className="mono">{f}</span>
              </label>
            ))}
          </span>
        </label>
      </div>
      <h3>Parameters (names must match your parameters cell or params keys)</h3>
      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Type</th>
            <th>Default</th>
            <th>Min</th>
            <th>Max</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {params.map((p, i) => (
            <tr key={i}>
              {(["name", "type", "default", "min", "max"] as const).map((k) => (
                <td key={k}>
                  {k === "type" ? (
                    <select value={p.type} onChange={(e) => setParams(params.map((x, j) => (i === j ? { ...x, type: e.target.value } : x)))}>
                      <option>int</option>
                      <option>float</option>
                    </select>
                  ) : (
                    <input
                      value={p[k]}
                      type={k === "name" ? "text" : "number"}
                      onChange={(e) =>
                        setParams(params.map((x, j) => (i === j ? { ...x, [k]: k === "name" ? e.target.value : Number(e.target.value) } : x)))
                      }
                    />
                  )}
                </td>
              ))}
              <td>
                <button onClick={() => setParams(params.filter((_, j) => j !== i))}>Remove</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button style={{ marginTop: 8 }} onClick={() => setParams([...params, { name: "", type: "int", default: 0, min: 0, max: 1 }])}>
        Add parameter
      </button>
      <div className="form">
        <label>
          Golden output (.parquet: your own code's result on the golden inputs)
          <input type="file" accept=".parquet" onChange={async (e) => setGolden(e.target.files?.[0] ? await fileToBase64(e.target.files[0]) : undefined)} />
        </label>
      </div>
      <div className="grid2">
        <div>
          <h3>Checks</h3>
          {check.problems.length === 0 ? (
            <p style={{ color: "var(--pass)" }}>No problems found.</p>
          ) : (
            <ul className="error">
              {check.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
          <button className="primary" disabled={busy || check.problems.length > 0 || !files.length || !golden} onClick={submit}>
            Submit for review
          </button>
        </div>
        <div>
          <h3>The contract it will create</h3>
          <pre>{check.yaml ?? "-"}</pre>
        </div>
      </div>
    </section>
  );
}
