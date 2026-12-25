import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { useAppState } from "../state/AppState";
import {
  type NetworkMapPayload,
  type NetworkElementSelection,
  type NetworkInventoryNode,
  type NetworkInventoryLink,
} from "../network/networkTypes";
import "./NetworkWorkspace.css";

const NODE_GROUPS: Array<{ kind: NetworkInventoryNode["kind"]; label: string }> = [
  { kind: "junction", label: "Junctions" },
  { kind: "reservoir", label: "Reservoirs" },
  { kind: "tank", label: "Tanks" },
];
const PAGE_SIZE = 100;

type SearchTerm = { field: "any" | "id" | "name" | "type" | "from" | "to"; value: string };

function parseSearchQuery(query: string): SearchTerm[] {
  return query.trim().split(/\s+/).filter(Boolean).map(token => {
    const match = /^(id|name|type|from|to):(.+)$/i.exec(token);
    return match
      ? { field: match[1].toLowerCase() as SearchTerm["field"], value: match[2].toLocaleLowerCase() }
      : { field: "any", value: token.toLocaleLowerCase() };
  });
}

function matchesTerms(item: NetworkInventoryNode | NetworkInventoryLink, terms: SearchTerm[]): boolean {
  return terms.every(term => {
    const fields: Record<SearchTerm["field"], string[]> = {
      any: [item.id, item.label, item.kind,
        ...(item.kind === "pipe" ? [item.source, item.target] : [])],
      id: [item.id],
      name: [item.label],
      type: [item.kind, item.kind === "pipe" ? "link" : "node"],
      from: [item.kind === "pipe" ? item.source : ""],
      to: [item.kind === "pipe" ? item.target : ""],
    };
    return fields[term.field].some(value => value.toLocaleLowerCase().includes(term.value));
  });
}

export default function NetworkExplorerPanel() {
  const { state, dispatch } = useAppState();
  const [query, setQuery] = useState("");
  const deferredQuery = useDeferredValue(query);
  const [visibleCounts, setVisibleCounts] = useState<Record<string, number>>({});
  const selectedItemRef = useRef<HTMLButtonElement | null>(null);
  const payload = state.network.summary?.mapPayload as unknown as NetworkMapPayload | null;
  const terms = useMemo(() => parseSearchQuery(deferredQuery), [deferredQuery]);
  const normalizedQuery = deferredQuery.trim();

  const filtered = useMemo(() => {
    if (!payload) return { nodes: [], links: [] };
    return {
      nodes: payload.inventory.nodes.filter(item => matchesTerms(item, terms)),
      links: payload.inventory.links.filter(item => matchesTerms(item, terms)),
    };
  }, [payload, terms]);

  useEffect(() => {
    setVisibleCounts({});
  }, [normalizedQuery, payload?.model_revision]);

  useEffect(() => {
    selectedItemRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [state.network.selection, deferredQuery]);

  const select = (selection: NetworkElementSelection) =>
    dispatch({ type: "network/selection-changed", selection });
  const visibleFor = (key: string, count: number) => visibleCounts[key] ?? Math.min(PAGE_SIZE, count);
  const showMore = (key: string, count: number) =>
    setVisibleCounts(current => ({ ...current, [key]: Math.min(count, visibleFor(key, count) + PAGE_SIZE) }));

  const renderNodeGroup = (group: typeof NODE_GROUPS[number]) => {
    const items = filtered.nodes.filter(item => item.kind === group.kind);
    const visible = items.slice(0, visibleFor(group.kind, items.length));
    const selectedItem = state.network.selection?.kind === "node"
      ? items.find(item => item.id === state.network.selection?.id)
      : undefined;
    const displayed = selectedItem && !visible.some(item => item.id === selectedItem.id)
      ? [selectedItem, ...visible.slice(0, Math.max(0, visible.length - 1))] : visible;
    return <section className="network-tree-group" key={group.kind}>
      <div className="network-tree-heading"><span>{group.label}</span><span>{items.length}</span></div>
      {displayed.length ? displayed.map(item => {
        const selected = state.network.selection?.kind === "node" && state.network.selection.id === item.id;
        return <button type="button" key={item.id}
          ref={selected ? selectedItemRef : undefined}
          className={selected ? "network-tree-item selected" : "network-tree-item"}
          aria-current={selected ? "true" : undefined}
          onClick={() => select({ kind: "node", id: item.id })}>
          <span className={`network-kind-mark node-${item.kind}`}>{group.kind === "junction" ? "J" : group.kind === "reservoir" ? "R" : "T"}</span>
          <span className="network-tree-name">{item.label || item.id}</span>
          <span className="network-tree-meta">{item.id}</span>
        </button>;
      }) : <p className="network-tree-empty">{normalizedQuery ? "No matches" : "None"}</p>}
      {visible.length < items.length && <button type="button" className="network-show-more"
        onClick={() => showMore(group.kind, items.length)}>Show {Math.min(PAGE_SIZE, items.length - visible.length)} more ({items.length - visible.length} remaining)</button>}
    </section>;
  };

  const pipeItems = filtered.links;
  const visiblePipes = pipeItems.slice(0, visibleFor("pipes", pipeItems.length));
  const selectedPipe = state.network.selection?.kind === "link"
    ? pipeItems.find(item => item.id === state.network.selection?.id)
    : undefined;
  const displayedPipes = selectedPipe && !visiblePipes.some(item => item.id === selectedPipe.id)
    ? [selectedPipe, ...visiblePipes.slice(0, Math.max(0, visiblePipes.length - 1))] : visiblePipes;
  const selectedIsInResults = !state.network.selection ||
    (state.network.selection.kind === "node"
      ? filtered.nodes.some(item => item.id === state.network.selection?.id)
      : filtered.links.some(item => item.id === state.network.selection?.id));
  const selectedElement = state.network.selection
    ? (state.network.selection.kind === "node"
      ? payload?.inventory.nodes.find(item => item.id === state.network.selection?.id)
      : payload?.inventory.links.find(item => item.id === state.network.selection?.id))
    : null;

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
        <input value={query} onChange={event => setQuery(event.target.value)}
          placeholder="Search: id:J12 type:pipe from:J12…" aria-label="Search network elements"
          aria-describedby="network-search-help"/>
        {query && <button type="button" onClick={() => setQuery("")} aria-label="Clear search">×</button>}
      </label>
      <p className="network-search-help" id="network-search-help">Use id:, name:, type:, from: or to: to narrow results. Terms combine with AND.</p>
      <div className="network-search-status" role="status" aria-live="polite">
        {normalizedQuery
          ? `${filtered.nodes.length + filtered.links.length} matching elements`
          : `${payload.inventory.nodes.length + payload.inventory.links.length} elements in model`}
        {deferredQuery !== query && <span> · Searching…</span>}
      </div>
      {selectedElement && !selectedIsInResults && <div className="network-selection-hidden" role="status">
        Selected {selectedElement.label || selectedElement.id} is hidden by the current search.
        <button type="button" onClick={() => setQuery(`id:${selectedElement.id}`)}>Show selected</button>
      </div>}
      <div className="network-explorer-scroll">
        {NODE_GROUPS.map(renderNodeGroup)}
        <section className="network-tree-group">
          <div className="network-tree-heading"><span>Pipes</span><span>{pipeItems.length}</span></div>
          {displayedPipes.length ? displayedPipes.map(item => {
            const selected = state.network.selection?.kind === "link" && state.network.selection.id === item.id;
            return <button type="button" key={item.id}
              ref={selected ? selectedItemRef : undefined}
              className={selected ? "network-tree-item selected" : "network-tree-item"}
              aria-current={selected ? "true" : undefined}
              onClick={() => select({ kind: "link", id: item.id })}>
              <span className="network-kind-mark pipe-mark">P</span>
              <span className="network-tree-name">{item.label || item.id}</span>
              <span className="network-tree-meta">{item.source} → {item.target}</span>
            </button>;
          }) : <p className="network-tree-empty">{normalizedQuery ? "No matches" : "None"}</p>}
          {visiblePipes.length < pipeItems.length && <button type="button" className="network-show-more"
            onClick={() => showMore("pipes", pipeItems.length)}>Show {Math.min(PAGE_SIZE, pipeItems.length - visiblePipes.length)} more ({pipeItems.length - visiblePipes.length} remaining)</button>}
        </section>
        {normalizedQuery && filtered.nodes.length + filtered.links.length === 0 &&
          <p className="network-no-results">No network elements match this search.</p>}
      </div>
      <footer className="network-explorer-footer">
        <span>{filtered.nodes.length} nodes</span><span>{filtered.links.length} pipes</span>
        {(payload.diagnostics?.length ?? 0) > 0 && <span className="network-diagnostic-count">{payload.diagnostics.length} diagnostics</span>}
      </footer>
    </>}
  </section>;
}
