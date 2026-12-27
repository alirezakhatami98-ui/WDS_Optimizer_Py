import { useMemo } from "react";
import { useAppState, type AlgorithmManagerStatus } from "../state/AppState";
import "./AlgorithmManagerPanel.css";

const STATUS_LABELS: Record<AlgorithmManagerStatus, string> = {
  builtin: "Built-in",
  trusted: "Trusted · ready",
  pending_trust: "Pending trust",
  changed: "Source changed",
  missing: "Source missing",
  unavailable: "Unavailable",
  invalid: "Invalid / not restored",
};

function digestLabel(value: string | null): string {
  if (!value) return "—";
  return value.slice(0, 12) + "…" + value.slice(-8);
}

export default function AlgorithmManagerPanel() {
  const { state } = useAppState();
  const entries = state.algorithmManagerCatalog;
  const counts = useMemo(() => ({
    builtin: entries.filter(item => item.kind === "builtin").length,
    custom: entries.filter(item => item.kind === "custom").length,
    executable: entries.filter(item => item.selectable).length,
  }), [entries]);

  return <section className="algorithm-manager-panel">
    <header className="algorithm-manager-header">
      <div>
        <div className="eyebrow">EXTENSIBILITY · M10.1</div>
        <h2>Algorithm Manager</h2>
        <p>Authoritative catalog of built-in algorithms and explicitly registered custom sources.</p>
      </div>
      <span className={"algorithm-manager-connection " + (state.engine.status === "connected" ? "connected" : "")}>
        {state.engine.status === "connected" ? "Engine connected" : "Engine disconnected"}
      </span>
    </header>

    <div className="algorithm-manager-summary">
      <div><strong>{counts.builtin}</strong><span>Built-in</span></div>
      <div><strong>{counts.custom}</strong><span>Registered custom</span></div>
      <div><strong>{counts.executable}</strong><span>Selectable</span></div>
    </div>

    {state.algorithmManagerCatalogStatus === "loading" &&
      <div className="algorithm-manager-empty">Loading authoritative algorithm catalog…</div>}
    {state.algorithmManagerCatalogStatus === "idle" &&
      <div className="algorithm-manager-empty">Connect the Python Engine to load the algorithm catalog.</div>}
    {state.algorithmManagerCatalogStatus === "error" &&
      <div className="algorithm-manager-error">{state.algorithmManagerCatalogError ?? "The Algorithm Manager catalog could not be loaded."}</div>}

    {state.algorithmManagerCatalogStatus === "ready" && entries.length === 0 &&
      <div className="algorithm-manager-empty">No algorithms were returned by the Python adapter.</div>}

    {state.algorithmManagerCatalogStatus === "ready" && entries.length > 0 &&
      <div className="algorithm-manager-list">
        {entries.map(item => <article className="algorithm-manager-entry" key={item.kind + ":" + item.id}>
          <div className="algorithm-manager-entry-heading">
            <div className="algorithm-manager-name">
              <strong>{item.display_name}</strong>
              <span>{item.id} · API v{item.api_version}</span>
            </div>
            <span className={"algorithm-manager-status status-" + item.status}>{STATUS_LABELS[item.status]}</span>
          </div>
          {item.description && <p>{item.description}</p>}
          {item.kind === "custom" && <dl>
            <dt>Original source</dt><dd title={item.source_path ?? ""}>{item.source_path ?? "—"}</dd>
            <dt>Registered SHA-256</dt><dd><code title={item.sha256 ?? ""}>{digestLabel(item.sha256)}</code></dd>
            {item.current_sha256 && item.current_sha256 !== item.sha256 &&
              <><dt>Current SHA-256</dt><dd><code title={item.current_sha256}>{digestLabel(item.current_sha256)}</code></dd></>}
          </dl>}
          {item.error && <div className="algorithm-manager-diagnostic">{item.error}</div>}
          <div className="algorithm-manager-execution">
            {item.selectable ? "Available to the optimizer" : "Not available for execution"}
          </div>
        </article>)}
      </div>}

    {state.algorithmManagerCatalogWarnings.length > 0 &&
      <div className="algorithm-manager-warnings">
        {state.algorithmManagerCatalogWarnings.map((warning, index) => <p key={index}>{warning}</p>)}
      </div>}

    <footer className="algorithm-manager-security-note">
      This view reads registration and trust metadata only. It does not inspect, import, or execute custom source files.
      Registration and trust controls will be added in the next milestones.
    </footer>
  </section>;
}
