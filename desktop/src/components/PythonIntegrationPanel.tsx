import { useEffect, useRef } from "react";
import {
  sendAdapterMessage,
  startPythonAdapter,
  stopPythonAdapter,
  subscribeAdapter,
  type AdapterMessage,
} from "../services/pythonBridge";
import { useAppState, type AlgorithmMetadata, type OptimizationSummary } from "../state/AppState";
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
  const pendingCatalogRequestRef = useRef<string | null>(null);
  const activeOptimizationRequestRef = useRef<string | null>(null);
  const fatalProtocolErrorRef = useRef(false);
  const connected = engine.status === "connected";
  const connecting = engine.status === "connecting" || engine.status === "disconnecting";
  const busy = optimization.status === "accepted" || optimization.status === "running" || optimization.status === "cancelling";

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
      dispatch({ type: "algorithm-catalog/loading" });
      const catalogRequestId = crypto.randomUUID();
      pendingCatalogRequestRef.current = catalogRequestId;
      void sendAdapterMessage("list_algorithms", {}, catalogRequestId).catch(error => {
        if (pendingCatalogRequestRef.current === catalogRequestId) {
          pendingCatalogRequestRef.current = null;
          dispatch({ type: "algorithm-catalog/failed", message: error instanceof Error ? error.message : "Could not load algorithm catalog." });
        }
      });
      dispatch({
        type: "engine/connected",
        message: Array.isArray(warnings) && warnings.length
          ? "Python connected with " + warnings.length + " plugin warning(s)."
          : "Python engine connected.",
      });
      return;
    }
    if (message.type === "accepted") {
      if (!message.request_id || message.request_id !== activeOptimizationRequestRef.current) return;
      dispatch({ type: "optimization/accepted", requestId: message.request_id });
      return;
    }
    if (message.type === "progress") {
      if (!message.request_id || message.request_id !== activeOptimizationRequestRef.current) return;
      dispatch({ type: "optimization/progress", requestId: message.request_id, progress: message.payload });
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
      if (message.request_id && message.request_id === pendingCatalogRequestRef.current) {
        pendingCatalogRequestRef.current = null;
        dispatch({ type: "algorithm-catalog/failed", message: error });
      } else if (message.request_id && message.request_id === pendingNetworkRequestRef.current) {
        pendingNetworkRequestRef.current = null;
        dispatch({ type: "network/failed", message: error });
      } else if (message.request_id && message.request_id === pendingNetworkClearRequestRef.current) {
        pendingNetworkClearRequestRef.current = null;
        dispatch({ type: "network/failed", message: error });
      } else if (message.request_id && message.request_id === activeOptimizationRequestRef.current) {
        activeOptimizationRequestRef.current = null;
        if (message.payload.code === "CANCELLED") {
          dispatch({ type: "optimization/cancelled", requestId: message.request_id });
        } else {
          dispatch({ type: "optimization/failed", requestId: message.request_id, message: error });
        }
      }
      // Ignore stale or unrelated errors; they must not terminate another
      // operation that happens to be active now.
      return;
    }
    if (message.type === "result") {
      if (message.payload.operation === "algorithm_catalog") {
        if (message.request_id !== pendingCatalogRequestRef.current) return;
        pendingCatalogRequestRef.current = null;
        if (!Array.isArray(message.payload.algorithms)) {
          dispatch({ type: "algorithm-catalog/failed", message: "Python returned an invalid algorithm catalog." });
          return;
        }
        dispatch({
          type: "algorithm-catalog/loaded",
          algorithms: message.payload.algorithms as AlgorithmMetadata[],
          warnings: Array.isArray(message.payload.warnings)
            ? message.payload.warnings.filter((item): item is string => typeof item === "string")
            : [],
        });
        return;
      }
      const mapPayload = message.payload.map_payload;
      if (message.payload.operation === "run_optimization") {
        if (!message.request_id || message.request_id !== activeOptimizationRequestRef.current) return;
        activeOptimizationRequestRef.current = null;
        if (isRecord(mapPayload)) {
          dispatch({ type: "network/map-updated", mapPayload });
        }
        dispatch({ type: "optimization/completed", requestId: message.request_id, summary: message.payload as OptimizationSummary });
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
            units: isRecord(message.payload.units)
              ? Object.fromEntries(Object.entries(message.payload.units).filter((entry): entry is [string, string] => typeof entry[1] === "string"))
              : {},
            pipeIds: (() => {
              const inventory = isRecord(mapPayload.inventory) ? mapPayload.inventory : {};
              const links = Array.isArray(inventory.links) ? inventory.links : [];
              return links.filter(isRecord)
                .filter(item => item.kind === "pipe" && typeof item.id === "string")
                .map(item => String(item.id));
            })(),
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
          pendingCatalogRequestRef.current = null;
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
    if (!connected) {
      dispatch({ type: "optimization/failed", message: "Connect the Python Engine before running optimization." });
      return;
    }
    if (network.status !== "loaded" || !network.summary) {
      dispatch({ type: "optimization/failed", message: "Load a valid network before running optimization." });
      return;
    }
    if (!network.summary.path.trim() || !config.diameterPath.trim() || !config.costPath.trim()) {
      dispatch({ type: "optimization/failed", message: "Enter the INP, D.txt and Cost.txt file paths." });
      return;
    }
    const population = Number(config.population);
    const generations = Number(config.generations);
    const seed = Number(config.seed);
    const runs = Number(config.runs);
    if (!Number.isInteger(population) || population < 4 ||
        !Number.isInteger(generations) || generations < 5 ||
        !Number.isInteger(seed) || seed < 0 ||
        !Number.isInteger(runs) || runs < 1) {
      dispatch({ type: "optimization/failed", message: "Population must be ≥ 4, generations ≥ 5, runs ≥ 1, and seed a non-negative integer." });
      return;
    }
    const constraints = {
      Pmin: { enabled: config.pminEnabled, value: Number(config.pmin) },
      Pmax: { enabled: config.pmaxEnabled, value: Number(config.pmax) },
      Vmin: { enabled: config.vminEnabled, value: Number(config.vmin) },
      Vmax: { enabled: config.vmaxEnabled, value: Number(config.vmax) },
    };
    const enabledConstraints = Object.entries(constraints).filter(([, item]) => item.enabled);
    if (enabledConstraints.length === 0 ||
        enabledConstraints.some(([key, item]) =>
          !Number.isFinite(item.value) ||
          (key === "Pmin" && !config.pmin.trim()) ||
          (key === "Pmax" && !config.pmax.trim()) ||
          (key === "Vmin" && !config.vmin.trim()) ||
          (key === "Vmax" && !config.vmax.trim())
        )) {
      dispatch({ type: "optimization/failed", message: "Enable at least one constraint and enter finite values for every enabled constraint." });
      return;
    }
    if (constraints.Pmin.enabled && constraints.Pmax.enabled && constraints.Pmin.value >= constraints.Pmax.value) {
      dispatch({ type: "optimization/failed", message: "Minimum pressure must be lower than maximum pressure." });
      return;
    }
    if (constraints.Vmin.enabled && constraints.Vmax.enabled && constraints.Vmin.value >= constraints.Vmax.value) {
      dispatch({ type: "optimization/failed", message: "Minimum velocity must be lower than maximum velocity." });
      return;
    }
    if (config.fixedPipeIds.some(id => !network.summary?.pipeIds.includes(id))) {
      dispatch({ type: "optimization/failed", message: "The fixed-pipe selection no longer matches the loaded network. Reload the network and review the selection." });
      return;
    }
    const selectedAlgorithm = state.algorithmCatalog.find(item => item.id === config.algorithm);
    if (!selectedAlgorithm) {
      dispatch({ type: "optimization/failed", message: "The selected algorithm is not present in the Python catalog. Refresh the engine connection." });
      return;
    }
    const selectedParams = state.algorithmParams[config.algorithm] ?? {};
    for (const spec of selectedAlgorithm.params) {
      const value = selectedParams[spec.key] ?? spec.default;
      if (spec.type === "int" && (typeof value !== "number" || !Number.isInteger(value))) {
        dispatch({ type: "optimization/failed", message: spec.display_name + " must be an integer." });
        return;
      }
      if (spec.type === "float" && (typeof value !== "number" || !Number.isFinite(value))) {
        dispatch({ type: "optimization/failed", message: spec.display_name + " must be a finite number." });
        return;
      }
      if (spec.type === "bool" && typeof value !== "boolean") {
        dispatch({ type: "optimization/failed", message: spec.display_name + " must be true or false." });
        return;
      }
      if (spec.type === "str" && typeof value !== "string") {
        dispatch({ type: "optimization/failed", message: spec.display_name + " must be text." });
        return;
      }
      if (spec.type === "choice" && !(spec.choices ?? []).some(choice => Object.is(choice, value))) {
        dispatch({ type: "optimization/failed", message: "Choose a valid value for " + spec.display_name + "." });
        return;
      }
      if ((spec.type === "int" || spec.type === "float") &&
          ((spec.min !== undefined && Number(value) < spec.min) ||
           (spec.max !== undefined && Number(value) > spec.max))) {
        dispatch({ type: "optimization/failed", message: spec.display_name + " is outside its declared bounds." });
        return;
      }
    }
    const requestId = crypto.randomUUID();
    try {
      dispatch({ type: "optimization/clear" });
      activeOptimizationRequestRef.current = requestId;
      dispatch({ type: "optimization/started", requestId });
      await sendAdapterMessage("run_optimization", {
        inp_path: network.summary.path,
        d_path: config.diameterPath.trim(),
        cost_path: config.costPath.trim(),
        algorithms: [config.algorithm],
        constraint_policy: config.constraintPolicy,
        algorithm_params: { [config.algorithm]: selectedParams },
        n_runs: runs,
        seed,
        ns: population,
        max_gen: generations,
        diam_unit: config.diameterUnit,
        constraint_units: "network",
        fixed_pipe_ids: config.fixedPipeIds,
        constraints,
      }, requestId);
    } catch (error) {
      if (activeOptimizationRequestRef.current === requestId) {
        activeOptimizationRequestRef.current = null;
      }
      dispatch({
        type: "optimization/failed",
        requestId,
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

  useEffect(() => {
    const command = optimization.command;
    if (!command) return;
    dispatch({ type: "optimization/command-cleared", id: command.id });
    if (command.action === "run") void runOptimization();
    else void cancel();
  }, [optimization.command]);

  return <section className="python-integration-panel">
    <div className="eyebrow">PYTHON ENGINE · M5</div>
    <h2>Engine connection</h2>
    <p className="engine-description">Local Python process · Algorithm API v1/v2 · JSON-lines IPC</p>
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


  </section>;
}
