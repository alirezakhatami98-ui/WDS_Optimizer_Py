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

function searchIds(item: NetworkInventoryNode | NetworkInventoryLink): string[] {
  // EPANET/WNTR may expose junction IDs as numeric strings while users
  // conventionally refer to them with a J prefix (for example, J12).
  return item.kind === "junction" ? [item.id, `J${item.id}`] : [item.id];
}

function matchesTerms(
  item: NetworkInventoryNode | NetworkInventoryLink,
  terms: SearchTerm[],
  junctionIds: Set<string>,
): boolean {
  return terms.every(term => {
    const ids = searchIds(item);
    const endpointIds = item.kind === "pipe"
      ? {
          from: junctionIds.has(item.source) ? [item.source, "J" + item.source] : [item.source],
          to: junctionIds.has(item.target) ? [item.target, "J" + item.target] : [item.target],
        }
      : { from: [], to: [] };
    const fields: Record<SearchTerm["field"], string[]> = {
      any: [...ids, item.label, item.kind,
        ...(item.kind === "pipe" ? [...endpointIds.from, ...endpointIds.to] : [])],
      id: ids,
      name: [item.label],
      type: [item.kind, item.kind === "pipe" ? "link" : "node"],
      from: endpointIds.from,
      to: endpointIds.to,
    };
    return fields[term.field].some(value => {
      const candidate = value.toLocaleLowerCase();
      // Identifiers and pipe endpoints are tokens, not free-text fragments:
      // from:J3 must not also match J30, J31, or J32.
      if (term.field === "id" || term.field === "from" || term.field === "to") {
        return candidate === term.value;
      }
      return candidate.includes(term.value);
    });
  });
}

function getSearchSuggestions(
  query: string,
  payload: NetworkMapPayload,
): string[] {
  const token = query.match(/\S*$/)?.[0] ?? "";
  const prefix = query.slice(0, query.length - token.length);
  const lower = token.toLocaleLowerCase();
  const suggestions = new Set<string>();
  const addToken = (value: string) => {
    if (value.toLocaleLowerCase().startsWith(lower) && value.toLocaleLowerCase() !== lower) {
      suggestions.add(prefix + value);
    }
  };

  const qualifiers = ["id:", "name:", "type:", "from:", "to:"];
  const typeValues = ["junction", "reservoir", "tank", "pipe", "node", "link"];
  if (!token.includes(":")) {
    qualifiers.forEach(addToken);
    if (!token || /^j/i.test(token)) {
      payload.inventory.nodes
        .filter(item => item.kind === "junction")
        .slice(0, 500)
        .forEach(item => addToken("J" + item.id));
    }
  } else {
    const separator = token.indexOf(":");
    const qualifier = token.slice(0, separator + 1);
    const value = token.slice(separator + 1);
    const lowerField = token.slice(0, separator).toLocaleLowerCase();
    const addValue = (candidate: string) => {
      if (candidate.toLocaleLowerCase().startsWith(value.toLocaleLowerCase()) &&
          candidate.toLocaleLowerCase() !== value.toLocaleLowerCase()) {
        suggestions.add(prefix + qualifier + candidate);
      }
    };
    if (lowerField === "type") {
      typeValues.forEach(addValue);
    } else if (lowerField === "id" || lowerField === "from" || lowerField === "to") {
      const nodes = payload.inventory.nodes;
      const ids = lowerField === "id"
        ? [...nodes, ...payload.inventory.links].map(item => item.id)
        : nodes.map(item => item.id);
      ids.slice(0, 500).forEach(addValue);
      if (lowerField !== "id") {
        nodes.filter(item => item.kind === "junction").slice(0, 500)
          .forEach(item => addValue("J" + item.id));
      }
    } else if (lowerField === "name") {
      [...payload.inventory.nodes, ...payload.inventory.links]
        .map(item => item.label)
        .filter(Boolean)
        .slice(0, 500)
        .forEach(addValue);
    }
  }
  return [...suggestions].slice(0, 12);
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
  const suggestions = useMemo(
    () => payload ? getSearchSuggestions(query, payload) : [],
    [query, payload],
  );

  const junctionIds = useMemo(
    () => new Set(payload?.inventory.nodes.filter(item => item.kind === "junction").map(item => item.id) ?? []),
    [payload],
  );

  const filtered = useMemo(() => {
    if (!payload) return { nodes: [], links: [] };
    return {
      nodes: payload.inventory.nodes.filter(item => matchesTerms(item, terms, junctionIds)),
      links: payload.inventory.links.filter(item => matchesTerms(item, terms, junctionIds)),
    };
  }, [payload, terms, junctionIds]);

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
          aria-describedby="network-search-help" list="network-search-suggestions"/>
        <datalist id="network-search-suggestions">
          {suggestions.map(value => <option key={value} value={value}/>)}
        </datalist>
        {query && <button type="button" onClick={() => setQuery("")} aria-label="Clear search">×</button>}
      </label>
      <p className="network-search-help" id="network-search-help">Type J followed by a junction number (for example, J12), or use suggestions for id:, name:, type:, from: and to:. Terms combine with AND.</p>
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
