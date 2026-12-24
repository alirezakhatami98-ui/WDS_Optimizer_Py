import { useEffect, useRef, useState } from "react";
import {
  sendAdapterMessage,
  startPythonAdapter,
  subscribeAdapter,
  type AdapterMessage,
} from "../services/pythonBridge";
import "./PythonIntegrationPanel.css";

type OptimizationSummary = {
  best_algorithm?: string;
  best_run_index?: number;
  best_cost?: number;
  feasible?: boolean;
  elapsed_seconds?: number;
  status?: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export default function PythonIntegrationPanel() {
  const [inpPath, setInpPath] = useState("");
  const [diameterPath, setDiameterPath] = useState("");
  const [costPath, setCostPath] = useState("");
  const [algorithm, setAlgorithm] = useState("GA");
  const [diamUnit, setDiamUnit] = useState("mm");
  const [population, setPopulation] = useState("20");
  const [generations, setGenerations] = useState("20");
  const [seed, setSeed] = useState("1");
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [activeRequest, setActiveRequest] = useState<string | null>(null);
  const [status, setStatus] = useState("Python adapter is not connected.");
  const [progress, setProgress] = useState<Record<string, unknown> | null>(null);
  const [summary, setSummary] = useState<OptimizationSummary | null>(null);
  const unlistenRef = useRef<(() => void) | null>(null);

  useEffect(() => () => unlistenRef.current?.(), []);

  const handleMessage = (message: AdapterMessage) => {
    if (message.type === "ready") {
      setConnected(true);
      setConnecting(false);
      const warnings = message.payload.plugin_warnings;
      setStatus(Array.isArray(warnings) && warnings.length ? "Python connected with " + warnings.length + " plugin warning(s)." : "Python engine connected.");
      return;
    }
    if (message.type === "progress") {
      setProgress(message.payload);
      return;
    }
    if (message.type === "accepted") {
      setBusy(true);
      setStatus("Optimization accepted by Python.");
      return;
    }
    if (message.type === "ack") {
      setStatus("Cancellation requested.");
      return;
    }
    if (message.type === "protocol_error") {
      setStatus(String(message.payload.message ?? "IPC protocol error."));
      return;
    }
    if (message.type === "error") {
      setBusy(false);
      setActiveRequest(null);
      setStatus(String(message.payload.message ?? "Python operation failed."));
      return;
    }
    if (message.type === "result") {
      setBusy(false);
      setActiveRequest(null);
      const mapPayload = message.payload.map_payload;
      if (isRecord(mapPayload)) {
        window.dispatchEvent(new CustomEvent("wds-network-map-payload", { detail: mapPayload }));
      }
      if (message.payload.operation === "run_optimization") {
        const result = message.payload as OptimizationSummary;
        setSummary(result);
        setStatus(result.status === "cancelled" ? "Optimization stopped; best available result received." : "Optimization completed.");
      } else {
        setStatus("Network loaded: " + String(message.payload.node_count) + " nodes, " + String(message.payload.pipe_count) + " pipes.");
      }
    }
  };

  const connect = async () => {
    try {
      setConnecting(true);
      setStatus("Starting Python adapter…");
      unlistenRef.current?.();
      unlistenRef.current = await subscribeAdapter(
        handleMessage,
        () => {
          setConnected(false);
          setConnecting(false);
          setBusy(false);
          setActiveRequest(null);
          setStatus("Python adapter process exited.");
        },
      );
      await startPythonAdapter();
    } catch (error) {
      setConnected(false);
      setConnecting(false);
      setStatus(error instanceof Error ? error.message : "Could not start Python.");
    }
  };

  const loadNetwork = async () => {
    if (!inpPath.trim()) {
      setStatus("Enter the full path to an INP network file.");
      return;
    }
    try {
      const requestId = await sendAdapterMessage("load_network", { inp_path: inpPath.trim() });
      setActiveRequest(requestId);
      setStatus("Loading WNTR network…");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not send network request.");
    }
  };

  const runOptimization = async () => {
    if (!inpPath.trim() || !diameterPath.trim() || !costPath.trim()) {
      setStatus("Enter the INP, D.txt and Cost.txt file paths.");
      return;
    }
    try {
      setSummary(null);
      setProgress(null);
      const requestId = await sendAdapterMessage("run_optimization", {
        inp_path: inpPath.trim(),
        d_path: diameterPath.trim(),
        cost_path: costPath.trim(),
        algorithms: [algorithm],
        n_runs: 1,
        seed: Number(seed),
        ns: Number(population),
        max_gen: Number(generations),
        diam_unit: diamUnit,
        constraint_units: "network",
        constraints: {
          Pmin: { enabled: true, value: 30 },
          Pmax: { enabled: false, value: 100 },
          Vmin: { enabled: false, value: 0 },
          Vmax: { enabled: true, value: 2.5 },
        },
      });
      setActiveRequest(requestId);
      setBusy(true);
      setStatus("Optimization request sent to Python…");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not send optimization request.");
    }
  };

  const cancel = async () => {
    if (!activeRequest) return;
    try {
      await sendAdapterMessage("cancel", { target_request_id: activeRequest });
      setStatus("Cancellation requested; waiting for Python to stop safely…");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Could not send cancellation.");
    }
  };

  const progressText = progress
    ? String(progress.Algorithm ?? algorithm) + " · generation " + String(progress.Generation ?? "—") + "/" + String(progress.MaxGenerations ?? generations)
    : "No active progress event.";

  return <section className="python-integration-panel">
    <div className="eyebrow">PYTHON ENGINE · M3</div>
    <h2>Engine connection</h2>
    <p className="engine-description">Local Python process · API v2 · JSON-lines IPC</p>
    <div className="engine-connect-row">
      <span className={"connection-indicator " + (connected ? "connected" : "")}/>
      <span>{connected ? "Connected" : "Disconnected"}</span>
      <button type="button" onClick={connect} disabled={connected || connecting}>{connecting ? "Starting…" : "Connect"}</button>
    </div>

    <label>Network INP path<input value={inpPath} onChange={event => setInpPath(event.target.value)} placeholder="C:/project/network.inp"/></label>
    <button type="button" className="secondary" onClick={loadNetwork} disabled={!connected || busy}>Load network and map</button>

    <div className="engine-divider"/>
    <div className="eyebrow">OPTIMIZATION INPUTS</div>
    <label>Diameter options (D.txt)<input value={diameterPath} onChange={event => setDiameterPath(event.target.value)} placeholder="C:/project/D.txt"/></label>
    <label>Pipe costs (Cost.txt)<input value={costPath} onChange={event => setCostPath(event.target.value)} placeholder="C:/project/Cost.txt"/></label>
    <div className="engine-grid">
      <label>Algorithm<select value={algorithm} onChange={event => setAlgorithm(event.target.value)}><option>GA</option><option>PSO</option><option>DE</option><option>SADE</option></select></label>
      <label>D.txt unit<select value={diamUnit} onChange={event => setDiamUnit(event.target.value)}><option value="mm">mm</option><option value="in">in</option></select></label>
      <label>Population<input type="number" min="4" value={population} onChange={event => setPopulation(event.target.value)}/></label>
      <label>Generations<input type="number" min="5" value={generations} onChange={event => setGenerations(event.target.value)}/></label>
      <label>Seed<input type="number" min="0" value={seed} onChange={event => setSeed(event.target.value)}/></label>
    </div>
    <div className="engine-actions">
      <button type="button" onClick={runOptimization} disabled={!connected || busy}>Run optimization</button>
      <button type="button" className="secondary" onClick={cancel} disabled={!busy || !activeRequest}>Cancel</button>
    </div>

    <div className="engine-status" role="status">{status}</div>
    <div className="engine-progress"><b>Progress</b><span>{progressText}</span></div>
    {summary && <div className="engine-result">
      <b>Best result</b>
      <span>{summary.best_algorithm} · run {summary.best_run_index}</span>
      <strong>{typeof summary.best_cost === "number" ? summary.best_cost.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}</strong>
      <span>{summary.feasible ? "Feasible" : "Not feasible"} · {Number(summary.elapsed_seconds ?? 0).toFixed(2)} s</span>
    </div>}
  </section>;
}
