import { useState } from "react";
import { open } from "@tauri-apps/plugin-dialog";
import { useAppState, type AppAction, type OptimizationConfig } from "../state/AppState";
import "./OptimizationWorkspacePanel.css";

export default function OptimizationWorkspacePanel() {
  const { state, dispatch } = useAppState();
  const [pipeFilter, setPipeFilter] = useState("");
  const [filePickerError, setFilePickerError] = useState<string | null>(null);
  const { config, engine, network, optimization } = state;
  const busy = optimization.status === "accepted" || optimization.status === "running" || optimization.status === "cancelling" || ["accepted", "running", "cancelling"].includes(state.sensitivity.status);
  const selectedAlgorithm = state.algorithmCatalog.find(item => item.id === config.algorithm);
  const selectedAlgorithms = state.algorithmCatalog.filter(item => config.selectedAlgorithms.includes(item.id));
  const selectedAlgorithmsTrusted = selectedAlgorithms.length === config.selectedAlgorithms.length &&
    selectedAlgorithms.every(algorithm => {
      const entry = state.algorithmManagerCatalog.find(item => item.id === algorithm.id);
      if (!entry || !entry.selectable) return false;
      if (entry.kind === "builtin") return entry.status === "builtin";
      return entry.status === "trusted" && entry.trusted &&
        Boolean(entry.sha256) && entry.sha256 === entry.current_sha256 &&
        entry.api_version === algorithm.api_version;
    });
  const canRun = engine.status === "connected" && network.status === "loaded" &&
    Boolean(network.summary) && state.algorithmCatalogStatus === "ready" &&
    state.algorithmManagerCatalogStatus === "ready" && selectedAlgorithmsTrusted &&
    selectedAlgorithms.length > 0 &&
    Boolean(selectedAlgorithm) && config.selectedAlgorithms.includes(config.algorithm) && !busy &&
    config.fixedPipeIds.length < (network.summary?.pipeIds.length ?? 0);
  const update = <K extends keyof OptimizationConfig,>(field: K, value: OptimizationConfig[K]) => {
    // Preserve the field/value relationship for callers; TypeScript cannot
    // always retain a mapped-union correlation through a generic callback.
    dispatch({ type: "config/updated", field, value } as AppAction);
  };
  const toggleAlgorithm = (algorithmId: string, checked: boolean) => {
    const next = checked
      ? [...config.selectedAlgorithms, algorithmId]
      : config.selectedAlgorithms.filter(id => id !== algorithmId);
    if (next.length === 0) return;
    dispatch({ type: "config/updated", field: "selectedAlgorithms", value: next });
    if (!next.includes(config.algorithm)) {
      dispatch({ type: "config/updated", field: "algorithm", value: next[0] });
    }
  };
  const updateParameter = (key: string, value: string | number | boolean) =>
    dispatch({ type: "algorithm-param/updated", algorithmId: config.algorithm, key, value });
  const request = (action: "run" | "cancel") =>
    dispatch({ type: "optimization/command-requested", command: { id: crypto.randomUUID(), action } });
  const chooseTextFile = async (field: "diameterPath" | "costPath") => {
    setFilePickerError(null);
    try {
      const selected = await open({
        multiple: false,
        directory: false,
        filters: [{ name: "Text files", extensions: ["txt"] }],
      });
      if (typeof selected === "string") update(field, selected);
    } catch (error) {
      setFilePickerError(error instanceof Error ? error.message : "Native file selection failed.");
    }
  };


  const matchingPipeIds = (network.summary?.pipeIds ?? [])
    .filter(id => id.toLowerCase().includes(pipeFilter.trim().toLowerCase()));
  const visiblePipeIds = matchingPipeIds.slice(0, 200);
  const progressText = optimization.progress
    ? String(optimization.progress.Algorithm ?? config.algorithm) +
      " · run " + String(optimization.progress.RunIndex ?? "—") +
      "/" + String(optimization.progress.NumberOfRuns ?? config.runs) +
      " · generation " + String(optimization.progress.Generation ?? "—") +
      "/" + String(optimization.progress.MaxGenerations ?? config.generations)
    : "No active progress event.";
  const statusMessage = engine.status !== "connected"
    ? "Connect the Python Engine before starting an optimization."
    : network.status !== "loaded" || !network.summary
      ? "Load a network in Python Engine before starting an optimization."
      : state.algorithmManagerCatalogStatus !== "ready"
        ? "Loading the trusted Algorithm Manager catalog…"
        : !selectedAlgorithmsTrusted
          ? "A selected algorithm is not confirmed as the current trusted revision. Review Algorithm Manager."
          : network.summary && network.summary.pipeIds.length > 0 &&
      config.fixedPipeIds.length >= network.summary.pipeIds.length
        ? "At least one pipe must remain variable. Remove one or more fixed-pipe selections."
      : ["accepted", "running", "cancelling"].includes(state.sensitivity.status)
        ? "Sensitivity batch is active. Optimization controls are locked until it finishes."
      : optimization.status === "cancelled"
        ? "Optimization cancelled."
        : optimization.error ?? "Ready to configure an optimization.";

  return <section className="optimization-workspace">
    <header className="optimization-header">
      <div>
        <div className="eyebrow">M7 · OPTIMIZATION</div>
        <h2>Optimization Workspace</h2>
        <p>Configure and run an optimization against the active network.</p>
      </div>
      <span className={"optimization-state " + optimization.status}>{optimization.status}</span>
    </header>

    <div className="optimization-active-network">
      <span className="section-kicker">ACTIVE NETWORK</span>
      {network.summary ? <>
        <strong>{network.summary.name}</strong>
        <small>{network.summary.nodeCount} nodes · {network.summary.pipeCount} pipes</small>
        <code title={network.summary.path}>{network.summary.path}</code>
      </> : <span className="muted">No network loaded. Use Python Engine to load an INP file.</span>}
    </div>

    <div className="optimization-form-grid">
      <section className="optimization-section">
        <h3>Input files</h3>
        <label>Diameter options · D.txt
          <div className="optimization-file-input"><input value={config.diameterPath} onChange={event => update("diameterPath", event.target.value)} placeholder="C:/project/D.txt" disabled={busy}/><button type="button" onClick={() => void chooseTextFile("diameterPath")} disabled={busy}>Browse…</button></div>
        </label>
        <label>Pipe costs · Cost.txt
          <div className="optimization-file-input"><input value={config.costPath} onChange={event => update("costPath", event.target.value)} placeholder="C:/project/Cost.txt" disabled={busy}/><button type="button" onClick={() => void chooseTextFile("costPath")} disabled={busy}>Browse…</button></div>
        </label>
        {filePickerError && <small className="optimization-error">{filePickerError}</small>}
        <label>Diameter unit
          <select value={config.diameterUnit} onChange={event => update("diameterUnit", event.target.value as OptimizationConfig["diameterUnit"])} disabled={busy}>
            <option value="mm">Millimetres (mm)</option>
            <option value="in">Inches (in)</option>
          </select>
        </label>
      </section>

      <section className="optimization-section">
        <h3>Algorithm and run settings</h3>
        <div className="optimization-algorithm-heading">
          <b>Selected algorithms</b>
          <span>{config.selectedAlgorithms.length} selected</span>
        </div>
        <div className="optimization-algorithm-list">
          {state.algorithmCatalog.map(algorithm => {
            const managerEntry = state.algorithmManagerCatalog.find(item => item.id === algorithm.id);
            const originLabel = !managerEntry
              ? "Manager status unavailable"
              : managerEntry.kind === "builtin"
                ? "Built-in"
                : managerEntry.status === "trusted"
                  ? "Custom · API v" + algorithm.api_version + " · Trusted"
                  : "Custom · " + managerEntry.status;
            return <label className="optimization-algorithm-option" key={algorithm.id}>
              <input
                type="checkbox"
                checked={config.selectedAlgorithms.includes(algorithm.id)}
                onChange={event => toggleAlgorithm(algorithm.id, event.target.checked)}
                disabled={busy || state.algorithmCatalogStatus !== "ready"}
              />
              <span><b>{algorithm.display_name}</b><small>{algorithm.id} · {originLabel}</small></span>
            </label>;
          })}
          {state.algorithmCatalog.length === 0 && <small className="muted">No algorithms are available in the active Python registry.</small>}
        </div>
        <small className="optimization-help">
          All selected algorithms use the same run count and common experiment settings.
          Expected total runs: {config.selectedAlgorithms.length} × {Number.isInteger(Number(config.runs)) && Number(config.runs) > 0 ? Number(config.runs) : "—"} = {Number.isInteger(Number(config.runs)) && Number(config.runs) > 0 ? config.selectedAlgorithms.length * Number(config.runs) : "—"}.
          Corresponding run indices use the same generated seed across algorithms.
        </small>
        {state.algorithmCatalogStatus === "loading" && <small className="muted">Loading algorithms from Python…</small>}
        {state.algorithmCatalogStatus === "error" && <small className="optimization-error">{state.algorithmCatalogError ?? "Could not load algorithm catalog."}</small>}
        {state.algorithmCatalogWarnings.map((warning, index) =>
          <small className="optimization-warning" key={index}>{warning}</small>
        )}
        <div className="optimization-number-grid">
          <label>Population
            <input type="number" min="4" step="1" value={config.population} onChange={event => update("population", event.target.value)} disabled={busy}/>
          </label>
          <label>Generations
            <input type="number" min="5" step="1" value={config.generations} onChange={event => update("generations", event.target.value)} disabled={busy}/>
          </label>
          <label>Random seed
            <input type="number" min="0" step="1" value={config.seed} onChange={event => update("seed", event.target.value)} disabled={busy}/>
          </label>
        </div>
      </section>
    </div>

    <div className="optimization-form-grid optimization-problem-grid">
      <section className="optimization-section">
        <h3>Hydraulic constraints</h3>
        <p className="optimization-help">Values use the active network's native display units. Enabled constraints are converted to SI by Python.</p>
        <div className="optimization-constraint-row">
          <label className="optimization-constraint-toggle"><input type="checkbox" checked={config.pminEnabled} onChange={event => update("pminEnabled", event.target.checked)} disabled={busy}/> Minimum pressure</label>
          <div className="optimization-constraint-value"><input type="number" step="any" value={config.pmin} onChange={event => update("pmin", event.target.value)} disabled={busy || !config.pminEnabled}/><small>{network.summary?.units.PressureUnit ?? "network pressure unit"}</small></div>
        </div>
        <div className="optimization-constraint-row">
          <label className="optimization-constraint-toggle"><input type="checkbox" checked={config.pmaxEnabled} onChange={event => update("pmaxEnabled", event.target.checked)} disabled={busy}/> Maximum pressure</label>
          <div className="optimization-constraint-value"><input type="number" step="any" value={config.pmax} onChange={event => update("pmax", event.target.value)} disabled={busy || !config.pmaxEnabled}/><small>{network.summary?.units.PressureUnit ?? "network pressure unit"}</small></div>
        </div>
        <div className="optimization-constraint-row">
          <label className="optimization-constraint-toggle"><input type="checkbox" checked={config.vminEnabled} onChange={event => update("vminEnabled", event.target.checked)} disabled={busy}/> Minimum velocity</label>
          <div className="optimization-constraint-value"><input type="number" step="any" value={config.vmin} onChange={event => update("vmin", event.target.value)} disabled={busy || !config.vminEnabled}/><small>{network.summary?.units.VelocityUnit ?? "network velocity unit"}</small></div>
        </div>
        <div className="optimization-constraint-row">
          <label className="optimization-constraint-toggle"><input type="checkbox" checked={config.vmaxEnabled} onChange={event => update("vmaxEnabled", event.target.checked)} disabled={busy}/> Maximum velocity</label>
          <div className="optimization-constraint-value"><input type="number" step="any" value={config.vmax} onChange={event => update("vmax", event.target.value)} disabled={busy || !config.vmaxEnabled}/><small>{network.summary?.units.VelocityUnit ?? "network velocity unit"}</small></div>
        </div>
        <label>Constraint policy
          <select value={config.constraintPolicy} onChange={event => update("constraintPolicy", event.target.value)} disabled={busy}>
            <option value="deb_prefers">Deb's feasibility rules</option>
            <option value="fixed_penalty_prefers">Fixed penalty</option>
            <option value="simple_cost_only_prefers">Cost only (diagnostic)</option>
          </select>
        </label>
      </section>
      <section className="optimization-section">
        <h3>Experiment and fixed pipes</h3>
        <label>Number of runs
          <input type="number" min="1" step="1" value={config.runs} onChange={event => update("runs", event.target.value)} disabled={busy}/>
        </label>
        <div className="optimization-fixed-heading">
          <b>Fixed pipes</b>
          <span>{config.fixedPipeIds.length} selected / {network.summary?.pipeIds.length ?? 0}</span>
        </div>
        <input aria-label="Filter pipe IDs" value={pipeFilter} onChange={event => setPipeFilter(event.target.value)} placeholder="Filter pipes by ID…" disabled={busy || !network.summary}/>
        <div className="optimization-pipe-list">
          {visiblePipeIds.map(id =>
            <label className="optimization-pipe-option" key={id}>
              <input type="checkbox" checked={config.fixedPipeIds.includes(id)} disabled={busy} onChange={event => update(
                "fixedPipeIds",
                event.target.checked
                  ? [...config.fixedPipeIds, id]
                  : config.fixedPipeIds.filter(item => item !== id)
              )}/>
              <span>{id}</span>
            </label>
          )}
          {network.summary?.pipeIds.length === 0 && <small className="muted">Pipe inventory is unavailable.</small>}
          {matchingPipeIds.length > visiblePipeIds.length && <small className="muted">Showing the first 200 matches. Refine the filter to narrow the list.</small>}
          {matchingPipeIds.length === 0 && (network.summary?.pipeIds.length ?? 0) > 0 && <small className="muted">No pipes match this filter.</small>}
        </div>
        <button type="button" className="optimization-clear-fixed" onClick={() => update("fixedPipeIds", [])} disabled={busy || config.fixedPipeIds.length === 0}>Clear fixed-pipe selection</button>
      </section>
    </div>

    <section className="optimization-section optimization-parameters">
      <div className="optimization-section-heading">
        <div>
          <h3>Algorithm parameters</h3>
          <p>Parameters are maintained independently for each selected algorithm.</p>
        </div>
        <span className="optimization-policy">Shared constraint policy</span>
      </div>
      <label className="optimization-parameter-target">Edit parameters for
        <select value={config.algorithm} onChange={event => update("algorithm", event.target.value)} disabled={busy || selectedAlgorithms.length === 0}>
          {selectedAlgorithms.map(algorithm =>
            <option key={algorithm.id} value={algorithm.id}>{algorithm.display_name} · {algorithm.id}</option>
          )}
        </select>
      </label>
      {selectedAlgorithm && <p className="optimization-help">{selectedAlgorithm.description}</p>}
      {selectedAlgorithm && selectedAlgorithm.params.length > 0
        ? <div className="optimization-parameter-grid">
            {selectedAlgorithm.params.map(spec => {
              const value = state.algorithmParams[config.algorithm]?.[spec.key] ?? spec.default;
              const disabled = busy;
              return <label className="optimization-parameter" key={spec.key}>
                <span>{spec.display_name}</span>
                {spec.type === "bool"
                  ? <span className="optimization-boolean">
                      <input type="checkbox" checked={Boolean(value)} onChange={event => updateParameter(spec.key, event.target.checked)} disabled={disabled}/>
                      <small>{Boolean(value) ? "Enabled" : "Disabled"}</small>
                    </span>
                  : spec.type === "choice"
                    ? <select value={String((spec.choices ?? []).findIndex(choice => Object.is(choice, value)))} onChange={event => {
                        const choice = spec.choices?.[Number(event.target.value)];
                        if (choice !== undefined) updateParameter(spec.key, choice);
                      }} disabled={disabled}>
                        {(spec.choices ?? []).map((choice, index) =>
                          <option key={index} value={index}>{String(choice)}</option>
                        )}
                      </select>
                    : <input
                        type={spec.type === "str" ? "text" : "number"}
                        step={spec.step ?? (spec.type === "int" ? 1 : "any")}
                        min={spec.min}
                        max={spec.max}
                        value={String(value)}
                        onChange={event => updateParameter(
                          spec.key,
                          spec.type === "str"
                            ? event.target.value
                            : event.target.value.trim() === "" ? "" : Number(event.target.value)
                        )}
                        disabled={disabled}
                      />}
                <small>{spec.description}{spec.min !== undefined || spec.max !== undefined
                  ? " · " + (spec.min !== undefined ? "min " + spec.min : "") +
                    (spec.min !== undefined && spec.max !== undefined ? " / " : "") +
                    (spec.max !== undefined ? "max " + spec.max : "")
                  : ""}</small>
              </label>;
            })}
          </div>
        : <p className="muted">{selectedAlgorithm ? "This algorithm declares no tunable parameters." : "Algorithm metadata is not available yet."}</p>}
    </section>

    <div className="optimization-actions">
      <button type="button" onClick={() => request("run")} disabled={!canRun}>Run optimization</button>
      <button type="button" className="secondary" onClick={() => request("cancel")} disabled={!busy || !optimization.activeRequestId}>Cancel</button>
    </div>

    <div className="optimization-status" role="status">{statusMessage}</div>
    <div className="optimization-progress">
      <div><b>Execution progress</b><span>{progressText}</span></div>
      {optimization.progress && <div className="optimization-progress-details">
        {optimization.progress.BestCost !== undefined && <span>Best policy-ranked cost: {String(optimization.progress.BestCost)}</span>}
        {optimization.progress.Feasible !== undefined && <span>Feasibility: {String(optimization.progress.Feasible)}</span>}
        {optimization.progress.Evaluations !== undefined && <span>Evaluations: {String(optimization.progress.Evaluations)}</span>}
      </div>}
    </div>

    {optimization.summary && <div className="optimization-result">
      <div className="section-kicker">BEST RESULT</div>
      <strong>{typeof optimization.summary.best_cost === "number" ? optimization.summary.best_cost.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}</strong>
      <span>{optimization.summary.best_algorithm ?? config.algorithm} · run {optimization.summary.best_run_index ?? "—"}</span>
      <small>{optimization.summary.feasible ? "Feasible solution" : "No feasible solution reported"} · {Number(optimization.summary.elapsed_seconds ?? 0).toFixed(2)} s</small>
    </div>}
  </section>;
}
