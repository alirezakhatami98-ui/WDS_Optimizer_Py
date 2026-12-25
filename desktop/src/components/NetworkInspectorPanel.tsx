import { useAppState } from "../state/AppState";
import {
  type NetworkMapPayload,
  type NetworkInventoryNode,
  type NetworkInventoryLink,
  findNetworkElement,
  formatNetworkValue,
  networkElementTitle,
} from "../network/networkTypes";
import "./NetworkWorkspace.css";

function PropertyList({ values }: { values: Record<string, unknown> }) {
  const entries = Object.entries(values);
  if (!entries.length) return <p className="network-inspector-empty">No data available.</p>;
  return <dl className="network-property-list">
    {entries.map(([key, value]) => <div className="network-property" key={key}>
      <dt>{key.replaceAll("_", " ")}</dt><dd>{formatNetworkValue(value)}</dd>
    </div>)}
  </dl>;
}

export default function NetworkInspectorPanel() {
  const { state, dispatch } = useAppState();
  const payload = state.network.summary?.mapPayload as unknown as NetworkMapPayload | null;
  const selection = state.network.selection;
  const element = findNetworkElement(payload, selection) as NetworkInventoryNode | NetworkInventoryLink | null;

  if (!state.network.summary) return <section className="network-workspace-panel network-inspector">
    <header className="network-workspace-header"><div><span className="eyebrow">NETWORK WORKSPACE</span><h2>Inspector</h2></div></header>
    <div className="network-workspace-empty"><span className="network-empty-symbol">◎</span><strong>No network loaded</strong><p>Load a network to inspect its model properties.</p></div>
  </section>;

  if (!element || !selection) return <section className="network-workspace-panel network-inspector">
    <header className="network-workspace-header"><div><span className="eyebrow">NETWORK WORKSPACE</span><h2>Inspector</h2></div></header>
    <div className="network-workspace-empty"><span className="network-empty-symbol">◎</span><strong>No selection</strong><p>Select a node or pipe in the explorer or on the map.</p></div>
  </section>;

  const isPipe = element.kind === "pipe";
  const model = element.model ?? {};
  const run = element.run ?? {};
  const identity: Record<string, unknown> = { ID: element.id, Type: isPipe ? "Pipe" : element.kind };
  if (element.kind === "pipe") {
    identity.From = element.source;
    identity.To = element.target;
  } else {
    identity["Model coordinates"] = element.coordinates
      ? element.coordinates.join(", ")
      : "Unavailable — element is not drawable on the map";
  }

  return <section className="network-workspace-panel network-inspector">
    <header className="network-workspace-header">
      <div><span className="eyebrow">SELECTED ELEMENT</span><h2>{networkElementTitle(element)}</h2></div>
      <button type="button" className="network-clear-selection" onClick={() => dispatch({ type: "network/selection-changed", selection: null })}>Clear</button>
    </header>
    <div className="network-inspector-scroll">
      <section className="network-property-section">
        <h3>Identity</h3>
        <PropertyList values={identity}/>
      </section>
      <section className="network-property-section">
        <h3>Model properties</h3><PropertyList values={model}/>
      </section>
      <section className="network-property-section">
        <h3>Run data</h3><PropertyList values={run}/>
      </section>
    </div>
    <footer className="network-inspector-footer">
      <span>{state.network.summary?.name}</span>
      <span>{payload?.run_label ?? "No optimization result"}</span>
    </footer>
  </section>;
}
