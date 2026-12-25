import { useAppState } from "../state/AppState";
import "./OptimizationWorkspacePanel.css";

export default function OptimizationWorkspacePanel() {
  const { state, dispatch } = useAppState();
  const { config, engine, network, optimization } = state;
  const busy = optimization.status === "running" || optimization.status === "cancelling";
  const canRun = engine.status === "connected" && network.status === "loaded" &&
    Boolean(network.summary) && !busy;
  const update = (field: keyof typeof config, value: string) =>
    dispatch({ type: "config/updated", field, value });
  const request = (action: "run" | "cancel") =>
    dispatch({ type: "optimization/command-requested", command: { id: crypto.randomUUID(), action } });

  const progressText = optimization.progress
    ? String(optimization.progress.Algorithm ?? config.algorithm) +
      " · generation " + String(optimization.progress.Generation ?? "—") +
      "/" + String(optimization.progress.MaxGenerations ?? config.generations)
    : "No active progress event.";
  const statusMessage = engine.status !== "connected"
    ? "Connect the Python Engine before starting an optimization."
    : network.status !== "loaded" || !network.summary
      ? "Load a network in Python Engine before starting an optimization."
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
          <input value={config.diameterPath} onChange={event => update("diameterPath", event.target.value)} placeholder="C:/project/D.txt" disabled={busy}/>
        </label>
        <label>Pipe costs · Cost.txt
          <input value={config.costPath} onChange={event => update("costPath", event.target.value)} placeholder="C:/project/Cost.txt" disabled={busy}/>
        </label>
        <label>Diameter unit
          <select value={config.diameterUnit} onChange={event => update("diameterUnit", event.target.value)} disabled={busy}>
            <option value="mm">Millimetres (mm)</option>
            <option value="in">Inches (in)</option>
          </select>
        </label>
      </section>

      <section className="optimization-section">
        <h3>Algorithm and run settings</h3>
        <label>Algorithm
          <select value={config.algorithm} onChange={event => update("algorithm", event.target.value)} disabled={busy}>
            <option value="GA">Genetic Algorithm (GA)</option>
            <option value="PSO">Particle Swarm Optimization (PSO)</option>
            <option value="DE">Differential Evolution (DE)</option>
            <option value="SADE">Self-adaptive Differential Evolution (SADE)</option>
          </select>
        </label>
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

    <div className="optimization-actions">
      <button type="button" onClick={() => request("run")} disabled={!canRun}>Run optimization</button>
      <button type="button" className="secondary" onClick={() => request("cancel")} disabled={!busy || !optimization.activeRequestId}>Cancel</button>
    </div>

    <div className="optimization-status" role="status">{statusMessage}</div>
    <div className="optimization-progress">
      <div><b>Execution progress</b><span>{progressText}</span></div>
      {optimization.progress && <div className="optimization-progress-details">
        {optimization.progress.BestCost !== undefined && <span>Best cost: {String(optimization.progress.BestCost)}</span>}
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
