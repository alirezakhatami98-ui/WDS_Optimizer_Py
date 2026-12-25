import { useEffect, useRef } from "react";
import {
  sendAdapterMessage,
  startPythonAdapter,
  stopPythonAdapter,
  subscribeAdapter,
  type AdapterMessage,
} from "../services/pythonBridge";
import { useAppState, type OptimizationSummary } from "../state/AppState";
import "./PythonIntegrationPanel.css";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export default function PythonIntegrationPanel() {
  const { state, dispatch } = useAppState();
  const { config, engine, network, optimization } = state;
  const unlistenRef = useRef<(() => void) | null>(null);
  const pendingNetworkRequestRef = useRef<string | null>(null);
  const pendingNetworkClearRequestRef = useRef<string | null>(null);
  const activeOptimizationRequestRef = useRef<string | null>(null);
  const fatalProtocolErrorRef = useRef(false);
  const connected = engine.status === "connected";
  const connecting = engine.status === "connecting" || engine.status === "disconnecting";
  const busy = optimization.status === "running" || optimization.status === "cancelling";

  useEffect(() => () => unlistenRef.current?.(), []);

  const failAdapter = (message: string) => {
    if (fatalProtocolErrorRef.current) return;
    fatalProtocolErrorRef.current = true;
    dispatch({ type: "engine/disconnecting" });
    pendingNetworkRequestRef.current = null;
    pendingNetworkClearRequestRef.current = null;
    activeOptimizationRequestRef.current = null;

    // A protocol fault makes the adapter session untrustworthy. Stop the
    // process before exposing the recoverable error state to the user.
    void stopPythonAdapter()
      .catch(() => undefined)
      .finally(() => dispatch({ type: "engine/faulted", message }));
  };

  const handleMessage = (message: AdapterMessage) => {
    if (message.type === "ready") {
      const warnings = message.payload.plugin_warnings;
      dispatch({
        type: "engine/connected",
        message: Array.isArray(warnings) && warnings.length
          ? "Python connected with " + warnings.length + " plugin warning(s)."
          : "Python engine connected.",
      });
      return;
    }
    if (message.type === "progress") {
      if (message.request_id !== activeOptimizationRequestRef.current) return;
      dispatch({ type: "optimization/progress", progress: message.payload });
      return;
    }
    // ACK belongs to a control command (cancel, shutdown, or network unload),
    // not to the optimization request. Cancellation state is set before sending;
    // allowing
    // a late ACK to mutate state can resurrect "cancelling" after a terminal
    // error/result has already cleared the active request.
    if (message.type === "ack") {
      if (message.request_id === pendingNetworkClearRequestRef.current) {
        pendingNetworkClearRequestRef.current = null;
        dispatch({ type: "network/cleared" });
      }
      return;
    }
    if (message.type === "protocol_error") {
      failAdapter(String(message.payload.message ?? "IPC protocol error."));
      return;
    }
    if (message.type === "error") {
      const error = String(message.payload.message ?? "Python operation failed.");
      if (message.request_id && message.request_id === pendingNetworkRequestRef.current) {
        pendingNetworkRequestRef.current = null;
        dispatch({ type: "network/failed", message: error });
      } else if (message.request_id && message.request_id === pendingNetworkClearRequestRef.current) {
        pendingNetworkClearRequestRef.current = null;
        dispatch({ type: "network/failed", message: error });
      } else if (message.request_id && message.request_id === activeOptimizationRequestRef.current) {
        activeOptimizationRequestRef.current = null;
        if (message.payload.code === "CANCELLED") {
          dispatch({ type: "optimization/cancelled" });
        } else {
          dispatch({ type: "optimization/failed", message: error });
        }
      }
      // Ignore stale or unrelated errors; they must not terminate another
      // operation that happens to be active now.
      return;
    }
    if (message.type === "result") {
      const mapPayload = message.payload.map_payload;
      if (message.payload.operation === "run_optimization") {
        if (message.request_id !== activeOptimizationRequestRef.current) return;
        activeOptimizationRequestRef.current = null;
        if (isRecord(mapPayload)) {
          dispatch({ type: "network/map-updated", mapPayload });
        }
        dispatch({ type: "optimization/completed", summary: message.payload as OptimizationSummary });
      } else {
        if (message.request_id !== pendingNetworkRequestRef.current) return;
        pendingNetworkRequestRef.current = null;
        if (!isRecord(mapPayload)) {
          dispatch({ type: "network/failed", message: "Python returned an invalid network-map payload." });
          return;
        }
        dispatch({
          type: "network/loaded",
          summary: {
            name: String(message.payload.network_name ?? ""),
            path: String(message.payload.network_path ?? ""),
            nodeCount: Number(message.payload.node_count ?? 0),
            pipeCount: Number(message.payload.pipe_count ?? 0),
            mapPayload,
          },
        });
      }
    }
  };

  const connect = async () => {
    try {
      dispatch({ type: "engine/connecting" });
      unlistenRef.current?.();
      fatalProtocolErrorRef.current = false;
      unlistenRef.current = await subscribeAdapter(
        handleMessage,
        () => {
          pendingNetworkRequestRef.current = null;
          pendingNetworkClearRequestRef.current = null;
          activeOptimizationRequestRef.current = null;
          if (!fatalProtocolErrorRef.current) {
            dispatch({ type: "engine/disconnected", message: "Python adapter process exited unexpectedly." });
          }
        },
      );
      await startPythonAdapter();
    } catch (error) {
      unlistenRef.current?.();
      unlistenRef.current = null;
      dispatch({
        type: "engine/failed",
        message: error instanceof Error ? error.message : "Could not start Python.",
      });
    }
  };

  const disconnect = async () => {
    if (!connected || busy) return;
    dispatch({ type: "engine/disconnecting" });
    try {
      await stopPythonAdapter();
      pendingNetworkRequestRef.current = null;
      pendingNetworkClearRequestRef.current = null;
      activeOptimizationRequestRef.current = null;
      dispatch({ type: "engine/disconnected", message: "Python engine disconnected." });
    } catch (error) {
      dispatch({
        type: "engine/failed",
        message: error instanceof Error ? error.message : "Could not stop Python.",
      });
    }
  };

  const loadNetwork = async () => {
    if (!config.inpPath.trim()) {
      dispatch({ type: "network/failed", message: "Enter the full path to an INP network file." });
      return;
    }
    try {
      dispatch({ type: "network/loading" });
      const requestId = crypto.randomUUID();
      pendingNetworkRequestRef.current = requestId;
      await sendAdapterMessage("load_network", { inp_path: config.inpPath.trim() }, requestId);
    } catch (error) {
      pendingNetworkRequestRef.current = null;
      dispatch({
        type: "network/failed",
        message: error instanceof Error ? error.message : "Could not send network request.",
      });
    }
  };

  const clearNetwork = async () => {
    if (!connected || busy || !network.summary || network.status !== "loaded") return;
    const requestId = crypto.randomUUID();
    pendingNetworkClearRequestRef.current = requestId;
    dispatch({ type: "network/clearing" });
    try {
      await sendAdapterMessage("unload_network", {}, requestId);
    } catch (error) {
      pendingNetworkClearRequestRef.current = null;
      dispatch({
        type: "network/failed",
        message: error instanceof Error ? error.message : "Could not unload the network.",
      });
    }
  };

  const runOptimization = async () => {
    if (network.status !== "loaded" || !network.summary) {
      dispatch({ type: "optimization/failed", message: "Load a valid network before running optimization." });
      return;
    }
    if (!config.inpPath.trim() || !config.diameterPath.trim() || !config.costPath.trim()) {
      dispatch({ type: "optimization/failed", message: "Enter the INP, D.txt and Cost.txt file paths." });
      return;
    }
    const population = Number(config.population);
    const generations = Number(config.generations);
    const seed = Number(config.seed);
    if (!Number.isInteger(population) || population < 4 ||
        !Number.isInteger(generations) || generations < 5 ||
        !Number.isInteger(seed) || seed < 0) {
      dispatch({ type: "optimization/failed", message: "Population must be an integer ≥ 4, generations ≥ 5, and seed a non-negative integer." });
      return;
    }
    const requestId = crypto.randomUUID();
    try {
      dispatch({ type: "optimization/clear" });
      activeOptimizationRequestRef.current = requestId;
      dispatch({ type: "optimization/started", requestId });
      await sendAdapterMessage("run_optimization", {
        inp_path: config.inpPath.trim(),
        d_path: config.diameterPath.trim(),
        cost_path: config.costPath.trim(),
        algorithms: [config.algorithm],
        n_runs: 1,
        seed,
        ns: population,
        max_gen: generations,
        diam_unit: config.diameterUnit,
        constraint_units: "network",
        constraints: {
          Pmin: { enabled: true, value: 30 },
          Pmax: { enabled: false, value: 100 },
          Vmin: { enabled: false, value: 0 },
          Vmax: { enabled: true, value: 2.5 },
        },
      }, requestId);
    } catch (error) {
      if (activeOptimizationRequestRef.current === requestId) {
        activeOptimizationRequestRef.current = null;
      }
      dispatch({
        type: "optimization/failed",
        message: error instanceof Error ? error.message : "Could not send optimization request.",
      });
    }
  };

  const cancel = async () => {
    if (!optimization.activeRequestId) return;
    // Transition before sending: the worker may finish and emit its terminal
    // event as soon as the adapter receives the cancel command.
    dispatch({ type: "optimization/cancelling" });
    try {
      await sendAdapterMessage("cancel", { target_request_id: optimization.activeRequestId });
    } catch (error) {
      // The optimization itself may still be running; keep its request ID so
      // the user can retry cancellation and so terminal events remain matched.
      dispatch({
        type: "optimization/cancel-failed",
        message: error instanceof Error ? error.message : "Could not send cancellation.",
      });
    }
  };

  const progressText = optimization.progress
    ? String(optimization.progress.Algorithm ?? config.algorithm) +
      " · generation " + String(optimization.progress.Generation ?? "—") +
      "/" + String(optimization.progress.MaxGenerations ?? config.generations)
    : "No active progress event.";

  const statusMessage = engine.status === "error"
    ? engine.message
    : optimization.status === "cancelled"
      ? "Optimization cancelled."
      : optimization.error ?? network.error ??
        (network.status === "loading" ? "Loading network…" :
          network.status === "clearing" ? "Clearing active network…" : engine.message);

  return <section className="python-integration-panel">
    <div className="eyebrow">PYTHON ENGINE · M5</div>
    <h2>Engine connection</h2>
    <p className="engine-description">Local Python process · API v2 · JSON-lines IPC</p>
    <div className="engine-connect-row">
      <span className={"connection-indicator " + (connected ? "connected" : "")}/>
      <span>{connected ? "Connected" : engine.status === "connecting" ? "Connecting" : engine.status === "disconnecting" ? "Disconnecting" : engine.status === "error" ? "Connection error" : "Disconnected"}</span>
      <button type="button" onClick={connect} disabled={connected || connecting}>{engine.status === "disconnecting" ? "Stopping…" : connecting ? "Starting…" : "Connect"}</button>
      <button type="button" className="secondary" onClick={disconnect} disabled={!connected || busy}>Disconnect</button>
    </div>

    <label>Network INP path<input value={config.inpPath} onChange={event => dispatch({ type: "config/updated", field: "inpPath", value: event.target.value })} placeholder="C:/project/network.inp"/></label>
    <div className="engine-actions">
      <button type="button" className="secondary" onClick={loadNetwork} disabled={!connected || busy || network.status === "loading" || network.status === "clearing"}>Load network and map</button>
      <button type="button" className="secondary" onClick={clearNetwork} disabled={!connected || busy || !network.summary || network.status !== "loaded"}>Clear network</button>
    </div>
    {network.summary && <div className="engine-progress"><b>{network.summary.name}</b><span>{network.summary.nodeCount} nodes · {network.summary.pipeCount} pipes</span><small>{network.summary.path}</small></div>}

    <div className="engine-divider"/>
    <div className="eyebrow">OPTIMIZATION INPUTS</div>
    <label>Diameter options (D.txt)<input value={config.diameterPath} onChange={event => dispatch({ type: "config/updated", field: "diameterPath", value: event.target.value })} placeholder="C:/project/D.txt"/></label>
    <label>Pipe costs (Cost.txt)<input value={config.costPath} onChange={event => dispatch({ type: "config/updated", field: "costPath", value: event.target.value })} placeholder="C:/project/Cost.txt"/></label>
    <div className="engine-grid">
      <label>Algorithm<select value={config.algorithm} onChange={event => dispatch({ type: "config/updated", field: "algorithm", value: event.target.value })}><option>GA</option><option>PSO</option><option>DE</option><option>SADE</option></select></label>
      <label>D.txt unit<select value={config.diameterUnit} onChange={event => dispatch({ type: "config/updated", field: "diameterUnit", value: event.target.value })}><option value="mm">mm</option><option value="in">in</option></select></label>
      <label>Population<input type="number" min="4" value={config.population} onChange={event => dispatch({ type: "config/updated", field: "population", value: event.target.value })}/></label>
      <label>Generations<input type="number" min="5" value={config.generations} onChange={event => dispatch({ type: "config/updated", field: "generations", value: event.target.value })}/></label>
      <label>Seed<input type="number" min="0" value={config.seed} onChange={event => dispatch({ type: "config/updated", field: "seed", value: event.target.value })}/></label>
    </div>
    <div className="engine-actions">
      <button type="button" onClick={runOptimization} disabled={!connected || busy || network.status !== "loaded"}>Run optimization</button>
      <button type="button" className="secondary" onClick={cancel} disabled={!busy || !optimization.activeRequestId}>Cancel</button>
    </div>

    <div className="engine-status" role="status">{statusMessage}</div>
    <div className="engine-progress"><b>Progress</b><span>{progressText}</span></div>
    {optimization.summary && <div className="engine-result">
      <b>Best result</b>
      <span>{optimization.summary.best_algorithm} · run {optimization.summary.best_run_index}</span>
      <strong>{typeof optimization.summary.best_cost === "number" ? optimization.summary.best_cost.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}</strong>
      <span>{optimization.summary.feasible ? "Feasible" : "Not feasible"} · {Number(optimization.summary.elapsed_seconds ?? 0).toFixed(2)} s</span>
    </div>}
  </section>;
}
