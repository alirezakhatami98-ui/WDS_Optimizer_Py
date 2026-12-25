import { useMemo, useState } from "react";
import { useAppState } from "../state/AppState";
import {
  type NetworkMapPayload,
  type NetworkElementSelection,
  type NetworkInventoryNode,
} from "../network/networkTypes";
import "./NetworkWorkspace.css";

const NODE_GROUPS: Array<{ kind: NetworkInventoryNode["kind"]; label: string }> = [
  { kind: "junction", label: "Junctions" },
  { kind: "reservoir", label: "Reservoirs" },
  { kind: "tank", label: "Tanks" },
];

export default function NetworkExplorerPanel() {
  const { state, dispatch } = useAppState();
  const [query, setQuery] = useState("");
  const payload = state.network.summary?.mapPayload as unknown as NetworkMapPayload | null;
  const normalizedQuery = query.trim().toLocaleLowerCase();

  const filtered = useMemo(() => {
    if (!payload) return { nodes: [], links: [] };
    const nodes = payload.inventory.nodes.filter(item =>
      !normalizedQuery || item.id.toLocaleLowerCase().includes(normalizedQuery) ||
      item.kind.toLocaleLowerCase().includes(normalizedQuery)
    );
    const links = payload.inventory.links.filter(item =>
      !normalizedQuery ||
      item.id.toLocaleLowerCase().includes(normalizedQuery) ||
      item.label.toLocaleLowerCase().includes(normalizedQuery) ||
      item.kind.toLocaleLowerCase().includes(normalizedQuery) ||
      item.source.toLocaleLowerCase().includes(normalizedQuery) ||
      item.target.toLocaleLowerCase().includes(normalizedQuery)
    );
    return { nodes, links };
  }, [payload, normalizedQuery]);

  const select = (selection: NetworkElementSelection) =>
    dispatch({ type: "network/selection-changed", selection });

  return <section className="network-workspace-panel network-explorer">
    <header className="network-workspace-header">
      <div><span className="eyebrow">NETWORK WORKSPACE</span><h2>Network Explorer</h2></div>
      {payload && <span className="network-count">{payload.inventory.nodes.length + payload.inventory.links.length} elements</span>}
    </header>
    {!payload ? (
      <div className="network-workspace-empty">
        <span className="network-empty-symbol">⌁</span>
        <strong>No network loaded</strong>
        <p>Connect the Python engine and load an INP file to browse its elements.</p>
      </div>
    ) : <>
      <label className="network-search">
        <span aria-hidden="true">⌕</span>
        <input value={query} onChange={event => setQuery(event.target.value)} placeholder="Search nodes, pipes or endpoints…" aria-label="Search network elements"/>
        {query && <button type="button" onClick={() => setQuery("")} aria-label="Clear search">×</button>}
      </label>
      <div className="network-explorer-scroll">
        {NODE_GROUPS.map(group => {
          const items = filtered.nodes.filter(item => item.kind === group.kind);
          return <section className="network-tree-group" key={group.kind}>
            <div className="network-tree-heading"><span>{group.label}</span><span>{items.length}</span></div>
            {items.length ? items.map(item => {
              const selected = state.network.selection?.kind === "node" && state.network.selection.id === item.id;
              return <button type="button" key={item.id} className={selected ? "network-tree-item selected" : "network-tree-item"}
                onClick={() => select({ kind: "node", id: item.id })}>
                <span className={`network-kind-mark node-${item.kind}`}>{group.kind === "junction" ? "J" : group.kind === "reservoir" ? "R" : "T"}</span>
                <span className="network-tree-name">{item.label || item.id}</span>
                <span className="network-tree-meta">{item.id}</span>
              </button>;
            }) : <p className="network-tree-empty">{normalizedQuery ? "No matches" : "None"}</p>}
          </section>;
        })}
        <section className="network-tree-group">
          <div className="network-tree-heading"><span>Pipes</span><span>{filtered.links.length}</span></div>
          {filtered.links.length ? filtered.links.map(item => {
            const selected = state.network.selection?.kind === "link" && state.network.selection.id === item.id;
            return <button type="button" key={item.id} className={selected ? "network-tree-item selected" : "network-tree-item"}
              onClick={() => select({ kind: "link", id: item.id })}>
              <span className="network-kind-mark pipe-mark">P</span>
              <span className="network-tree-name">{item.label || item.id}</span>
              <span className="network-tree-meta">{item.source} → {item.target}</span>
            </button>;
          }) : <p className="network-tree-empty">{normalizedQuery ? "No matches" : "None"}</p>}
        </section>
      </div>
      <footer className="network-explorer-footer">
        <span>{filtered.nodes.length} nodes</span><span>{filtered.links.length} pipes</span>
        {(payload.diagnostics?.length ?? 0) > 0 && <span className="network-diagnostic-count">{payload.diagnostics.length} diagnostics</span>}
      </footer>
    </>}
  </section>;
}
