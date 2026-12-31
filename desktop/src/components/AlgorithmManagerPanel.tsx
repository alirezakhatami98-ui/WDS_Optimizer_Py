import { useEffect, useMemo, useRef, useState } from "react";
import { open as openDialog } from "@tauri-apps/plugin-dialog";
import { sendAdapterMessage, subscribeAdapter, type AdapterRequestType } from "../services/pythonBridge";
import { useAppState, type AlgorithmManagerStatus } from "../state/AppState";
import CodeEditor from "./CodeEditor";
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

type Inspection = {
  inspectionId: string;
  sourcePath: string;
  sha256: string;
  metadata: Record<string, unknown>;
};

function digestLabel(value: string | null): string {
  if (!value) return "—";
  return value.slice(0, 12) + "…" + value.slice(-8);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export default function AlgorithmManagerPanel() {
  const { state } = useAppState();
  const entries = state.algorithmManagerCatalog;
  const connected = state.engine.status === "connected";
  const [selectedPath, setSelectedPath] = useState("");
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [sourceText, setSourceText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const normalizedSelectedPath = selectedPath.replace(/\\/g, "/").toLowerCase();
  const selectedRegistration = entries.find(item =>
    item.kind === "custom" &&
    (item.source_path ?? "").replace(/\\/g, "/").toLowerCase() === normalizedSelectedPath
  );
  const requestRef = useRef<string | null>(null);
  // The last request, so it can be repeated once the user consents to run it.
  const lastRequestRef = useRef<{ type: AdapterRequestType; payload: Record<string, unknown> } | null>(null);

  const counts = useMemo(() => ({
    builtin: entries.filter(item => item.kind === "builtin").length,
    custom: entries.filter(item => item.kind === "custom").length,
    executable: entries.filter(item => item.selectable).length,
  }), [entries]);

  useEffect(() => {
    if (!connected) {
      requestRef.current = null;
      setBusy(null);
      setInspection(null);
      setSourceText("");
      return;
    }
    let active = true;
    let unlisten: (() => void) | null = null;
    void subscribeAdapter(message => {
      if (!active || message.request_id !== requestRef.current) return;
      if (message.type === "plugin_source_inspected") {
        requestRef.current = null;
        setBusy(null);
        const metadata = message.payload.metadata;
        const inspectionId = message.payload.inspection_id;
        const sourcePath = message.payload.source_path;
        const sha256 = message.payload.sha256;
        const code = message.payload.source_text;
        if (
          typeof inspectionId !== "string" ||
          typeof sourcePath !== "string" ||
          typeof sha256 !== "string" ||
          !/^[0-9a-f]{64}$/i.test(sha256) ||
          !isRecord(metadata) ||
          typeof code !== "string"
        ) {
          setInspection(null);
          setSourceText("");
          setError("Python returned an invalid source inspection response.");
          return;
        }
        setInspection({ inspectionId, sourcePath, sha256, metadata });
        setSourceText(code);
        setError(null);
        setNotice(message.payload.executed === true
          ? "Worker inspection succeeded. Module-level code ran; run() was not called."
          : "Inspection succeeded. The file was read without running any of its code.");
      } else if (message.type === "plugin_source_registered") {
        requestRef.current = null;
        setBusy(null);
        setInspection(null);
        setSourceText("");
        setSelectedPath("");
        setError(null);
        setNotice(
          typeof message.payload.message === "string"
            ? message.payload.message
            : "Registration saved. Execution still requires explicit trust."
        );
      } else if (message.type === "error" && message.payload.code === "INSPECTION_CONSENT_REQUIRED") {
        requestRef.current = null;
        setBusy(null);
        const previous = lastRequestRef.current;
        if (previous && window.confirm(
          "This file's details cannot be read without running its top-level code.\n\n" +
          "Run it now in the restricted Worker, as your Windows user, for inspection only?\n\n" +
          "This does not approve the algorithm for optimization runs."
        )) {
          const requestId = crypto.randomUUID();
          requestRef.current = requestId;
          setBusy("inspect");
          setError(null);
          void sendAdapterMessage(previous.type, { ...previous.payload, allow_execution: true }, requestId)
            .catch(reason => {
              requestRef.current = null;
              setBusy(null);
              setError(reason instanceof Error ? reason.message : "Could not request Worker inspection.");
            });
        } else {
          setError("Inspection cancelled. None of the file's code was run.");
        }
      } else if (message.type === "error") {
        requestRef.current = null;
        setBusy(null);
        setError(String(message.payload.message ?? "Algorithm Manager operation failed."));
        setNotice(null);
      }
    }).then(stop => {
      if (active) unlisten = stop;
      else stop();
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : "Could not subscribe to Algorithm Manager events.");
    });
    return () => {
      active = false;
      unlisten?.();
    };
  }, [connected]);

  const chooseSource = async () => {
    if (!connected || busy) return;
    try {
      const selected = await openDialog({
        title: "Select a custom Python algorithm",
        multiple: false,
        directory: false,
        filters: [{ name: "Python source", extensions: ["py"] }],
      });
      if (!selected || Array.isArray(selected)) return;
      setSelectedPath(selected);
      setInspection(null);
      setSourceText("");
      setError(null);
      setNotice(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not open the native Python file picker.");
    }
  };

  const inspectSource = async () => {
    if (!connected || busy || !selectedPath) return;
    const requestId = crypto.randomUUID();
    requestRef.current = requestId;
    setBusy("inspect");
    setInspection(null);
    setSourceText("");
    setError(null);
    setNotice(null);
    try {
      lastRequestRef.current = { type: "inspect_plugin_source", payload: { path: selectedPath } };
      await sendAdapterMessage("inspect_plugin_source", { path: selectedPath }, requestId);
    } catch (reason) {
      requestRef.current = null;
      setBusy(null);
      setError(reason instanceof Error ? reason.message : "Could not request Worker inspection.");
    }
  };

  const registerSource = async () => {
    if (!connected || busy || !inspection) return;
    const requestId = crypto.randomUUID();
    requestRef.current = requestId;
    setBusy("register");
    setError(null);
    setNotice(null);
    try {
      await sendAdapterMessage(
        "register_inspected_plugin",
        { inspection_id: inspection.inspectionId },
        requestId,
      );
    } catch (reason) {
      requestRef.current = null;
      setBusy(null);
      setError(reason instanceof Error ? reason.message : "Could not register the inspected source.");
    }
  };

  const runLifecycleAction = async (
    item: (typeof entries)[number],
    action: "trust_registered_plugin" | "refresh_registered_plugin" | "revoke_registered_plugin" | "remove_registered_plugin",
  ) => {
    if (!connected || busy || item.kind !== "custom" || !item.sha256 || !item.source_path) return;
    const identity = [
      `Algorithm: ${item.display_name} (${item.id})`,
      `Original source: ${item.source_path}`,
      `Registered SHA-256: ${item.sha256}`,
    ].join("\n");
    const prompts = {
      trust_registered_plugin:
        `Approve this exact Python revision for future optimization runs?\n\n${identity}\n\nModule-level code may execute during Worker validation/loading. The algorithm run() entrypoint is not called until an optimization starts. Plugin code runs as your current Windows user; the Worker is defense in depth, not a hard OS security boundary.`,
      refresh_registered_plugin:
        `Re-check this registered source? If its bytes changed, the file is read without running it; you will be asked first if that is not possible.\n\n${identity}`,
      revoke_registered_plugin:
        `Revoke trust for this exact registered revision and unload it immediately?\n\n${identity}`,
      remove_registered_plugin:
        `Remove this registration and revoke trust for its registered SHA-256? The original source file will NOT be deleted or modified.\n\n${identity}`,
    };
    if (!window.confirm(prompts[action])) return;
    const requestId = crypto.randomUUID();
    requestRef.current = requestId;
    setBusy(action);
    setError(null);
    setNotice(null);
    try {
      lastRequestRef.current = { type: action, payload: { id: item.id, sha256: item.sha256 } };
      await sendAdapterMessage(action, { id: item.id, sha256: item.sha256 }, requestId);
    } catch (reason) {
      requestRef.current = null;
      setBusy(null);
      setError(reason instanceof Error ? reason.message : "Algorithm Manager action failed.");
    }
  };

  return <section className="algorithm-manager-panel">
    <header className="algorithm-manager-header">
      <div>
        <div className="eyebrow">EXTENSIBILITY · M10.3</div>
        <h2>Algorithm Manager</h2>
        <p>Inspect and register custom sources, then manage approval and availability for each exact revision.</p>
      </div>
      <span className={"algorithm-manager-connection " + (connected ? "connected" : "")}>
        {connected ? "Engine connected" : "Engine disconnected"}
      </span>
    </header>

    <div className="algorithm-manager-summary">
      <div><strong>{counts.builtin}</strong><span>Built-in</span></div>
      <div><strong>{counts.custom}</strong><span>Registered custom</span></div>
      <div><strong>{counts.executable}</strong><span>Selectable</span></div>
    </div>

    <section className="algorithm-manager-inspector" aria-label="Inspect custom Python source">
      <div className="algorithm-manager-inspector-heading">
        <div><h3>Add custom algorithm</h3><p>Select one .py file. The file remains at its original location.</p></div>
        <button type="button" onClick={() => void chooseSource()} disabled={!connected || busy !== null}>Choose Python file…</button>
      </div>
      {selectedPath && <div className="algorithm-manager-selected-path" title={selectedPath}>{selectedPath}</div>}
      <div className="algorithm-manager-inspector-actions">
        <button type="button" onClick={() => void inspectSource()} disabled={!connected || !selectedPath || busy !== null}>
          {busy === "inspect" ? "Inspecting in Worker…" : "Inspect source"}
        </button>
        <button type="button" onClick={() => void registerSource()} disabled={!connected || !inspection || busy !== null}>
          {busy === "register"
            ? "Saving registration…"
            : selectedRegistration
              ? "Update existing registration"
              : "Register inspected source"}
        </button>
      </div>
      {inspection && <div className="algorithm-manager-inspection-result">
        <div><strong>{String(inspection.metadata.display_name ?? inspection.metadata.short_id ?? "Custom algorithm")}</strong>
          <span>{String(inspection.metadata.short_id ?? "—")} · API v{String(inspection.metadata.api_version ?? "—")}</span></div>
        <p>{String(inspection.metadata.description ?? "")}</p>
        <dl>
          <dt>Inspected path</dt><dd>{inspection.sourcePath}</dd>
          <dt>SHA-256</dt><dd><code>{digestLabel(inspection.sha256)}</code></dd>
        </dl>
      </div>}
      {sourceText !== "" && <div className="algorithm-manager-source-viewer">
        <div className="eyebrow">READ-ONLY SOURCE · {Math.ceil(new TextEncoder().encode(sourceText).length / 1024)} KiB</div>
        <CodeEditor value={sourceText} onChange={() => undefined} readOnly />
      </div>}
      <p className="algorithm-manager-inspection-warning">
        Inspection imports the module inside the restricted Worker. Python module-level statements can execute during inspection; the algorithm run() function is not called. This Worker is defense in depth, not a hard OS security boundary.
      </p>
    </section>

    {error && <div className="algorithm-manager-error" role="alert">{error}</div>}
    {notice && <div className="algorithm-manager-notice" role="status">{notice}</div>}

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
          {item.kind === "custom" && item.sha256 && <div className="algorithm-manager-entry-actions">
            {item.status === "pending_trust" && <button type="button" disabled={!connected || busy !== null}
              onClick={() => void runLifecycleAction(item, "trust_registered_plugin")}>
              {busy === "trust_registered_plugin" ? "Approving…" : "Trust this revision"}
            </button>}
            <button type="button" disabled={!connected || busy !== null}
              onClick={() => void runLifecycleAction(item, "refresh_registered_plugin")}>
              {busy === "refresh_registered_plugin" ? "Refreshing…" : "Refresh"}
            </button>
            <button type="button" disabled={!connected || busy !== null}
              onClick={() => void runLifecycleAction(item, "revoke_registered_plugin")}>
              {busy === "revoke_registered_plugin" ? "Revoking…" : "Revoke trust"}
            </button>
            <button type="button" className="danger" disabled={!connected || busy !== null}
              onClick={() => void runLifecycleAction(item, "remove_registered_plugin")}>
              {busy === "remove_registered_plugin" ? "Removing…" : "Remove"}
            </button>
          </div>}
        </article>)}
      </div>}

    {state.algorithmManagerCatalogWarnings.length > 0 &&
      <div className="algorithm-manager-warnings">
        {state.algorithmManagerCatalogWarnings.map((warning, index) => <p key={index}>{warning}</p>)}
      </div>}

    <footer className="algorithm-manager-security-note">
      Registration stores the original path and inspected metadata only. It does not grant execution trust, copy the file, or modify its contents.
    </footer>
  </section>;
}
