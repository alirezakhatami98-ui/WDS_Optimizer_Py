import { useAppState } from "../state/AppState";
import { usePythonEngineController } from "./PythonEngineController";
import "./PythonIntegrationPanel.css";

export default function PythonIntegrationPanel() {
  const { state, dispatch } = useAppState();
  const { connect, disconnect, loadNetwork, clearNetwork } = usePythonEngineController();
  const { config, engine, network, optimization } = state;
  const connected = engine.status === "connected";
  const connecting = engine.status === "connecting" || engine.status === "disconnecting";
  const busy = optimization.status === "accepted" || optimization.status === "running" || optimization.status === "cancelling";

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
