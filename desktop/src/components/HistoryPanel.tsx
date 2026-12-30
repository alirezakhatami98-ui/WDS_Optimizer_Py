import { useCallback, useEffect, useRef, useState } from "react";
import { open as openDialog, save as saveDialog } from "@tauri-apps/plugin-dialog";
import { sendAdapterMessage, subscribeAdapter, type AdapterMessage } from "../services/pythonBridge";
import {
  useAppState,
  type DesktopOptimizationResult,
  type HistoricalResultView,
} from "../state/AppState";
import "./HistoryPanel.css";

type OptimizationHistoryEntry = {
  kind?: "optimization"; id: string; name: string; created_at: string;
  status: "completed" | "partial" | "cancelled" | "failed"; network_name: string;
  algorithms: string[]; requested_run_count: number; completed_run_count: number;
  best_algorithm: string | null; best_run_index: number | null; best_cost: number | null;
  feasible: boolean | null; input_fingerprints: Record<string, string | null>;
};
type SensitivityHistoryEntry = {
  kind: "sensitivity_batch"; id: string; name: string; created_at: string;
  status: "completed" | "cancelled" | "failed"; network_name: string;
  points_done: number; total_points: number; n_runs: number; elapsed_seconds: number;
  input_fingerprints: Record<string, string | null>; batch_schema_version: number;
};
type HistoryEntry = OptimizationHistoryEntry | SensitivityHistoryEntry;
type OptimizationHistoryArchive = OptimizationHistoryEntry & {
  has_snapshot: boolean;
  failure?: { diagnostic: string; configuration: Record<string, unknown> } | null;
};
type SensitivityHistoryPoint = {
  id: string; point_index: number; row_id: string; parameter: string; algorithm: string;
  value: string | number | boolean | null; status: string; best_score: number | null;
  mean_score: number | null; std_score: number | null; feasible_pct: number | null;
  elapsed_seconds: number | null; error: string; diagnostics: Record<string, unknown>;
};
type SensitivityHistoryArchive = SensitivityHistoryEntry & {
  manifest: { catalogue_revision: string; selected_algorithms: string[];
    plan_rows: Array<{row_id:string;parameter:string;algorithm:string;values:unknown[]}>;
    n_runs: number; experiment_seed: number; base_optimization: Record<string, unknown> };
  points: SensitivityHistoryPoint[]; has_more_points: boolean;
};
type HistoryArchive = OptimizationHistoryArchive | SensitivityHistoryArchive;

const PAGE_SIZE = 50;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function formatCost(value: number | null): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: 3 })
    : "—";
}

export default function HistoryPanel() {
  const { state, dispatch } = useAppState();
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [subscribed, setSubscribed] = useState(false);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [snapshotBusy, setSnapshotBusy] = useState(false);
  const [exportBusy, setExportBusy] = useState(false);
  const [reportAvailable, setReportAvailable] = useState<boolean | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [archive, setArchive] = useState<HistoryArchive | null>(null);
  const [batchPointsOffset, setBatchPointsOffset] = useState(0);
  const [batchPointsLoading, setBatchPointsLoading] = useState(false);
  const [renameId, setRenameId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [openingResult, setOpeningResult] = useState(false);
  const [deleteCandidate, setDeleteCandidate] = useState<HistoryEntry | null>(null);
  const listRequestRef = useRef<string | null>(null);
  const itemRequestRef = useRef<string | null>(null);
  const mutationRequestRef = useRef<string | null>(null);
  const openResultRequestRef = useRef<string | null>(null);
  const snapshotRequestRef = useRef<string | null>(null);
  const exportRequestRef = useRef<string | null>(null);
  const reportCapabilityRequestRef = useRef<string | null>(null);
  const batchPointsRequestRef = useRef<string | null>(null);
  const selectedIdRef = useRef<string | null>(null);
  const connected = state.engine.status === "connected";

  const requestList = useCallback(async (nextOffset = 0, append = false) => {
    if (!connected) return;
    const requestId = crypto.randomUUID();
    listRequestRef.current = requestId;
    setLoading(true);
    setError(null);
    try {
      await sendAdapterMessage("list_history", {
        query: query.trim(),
        status: status || null,
        limit: PAGE_SIZE,
        offset: nextOffset,
      }, requestId);
    } catch (reason) {
      if (listRequestRef.current === requestId) {
        listRequestRef.current = null;
        setLoading(false);
        setError(reason instanceof Error ? reason.message : "Could not request experiment history.");
      }
    }
    if (!append) setOffset(0);
  }, [connected, query, status]);

  useEffect(() => {
    if (!connected) {
      setSubscribed(false);
      setEntries([]);
      setArchive(null);
      setSelectedId(null);
      openResultRequestRef.current = null;
      snapshotRequestRef.current = null;
      exportRequestRef.current = null;
      setOpeningResult(false);
      setSnapshotBusy(false);
      setExportBusy(false);
      setReportAvailable(null);
      reportCapabilityRequestRef.current = null;
      batchPointsRequestRef.current = null;
      setBatchPointsLoading(false);
      setBatchPointsOffset(0);
      setError(null);
      setNotice(null);
      return;
    }
    let active = true;
    let unlisten: (() => void) | null = null;
    void subscribeAdapter((message: AdapterMessage) => {
      if (!active || !message.request_id) return;
      if (message.type === "error" && message.payload.operation === "run_optimization") {
        setRefreshVersion(version => version + 1);
      }
      if (message.type === "history_list" && message.request_id === listRequestRef.current) {
        listRequestRef.current = null;
        const rows = Array.isArray(message.payload.entries) ? message.payload.entries : [];
        const safeRows = rows.filter(isRecord) as unknown as HistoryEntry[];
        const requestedOffset = Number(message.payload.offset ?? 0);
        setEntries(current => requestedOffset > 0 ? [...current, ...safeRows] : safeRows);
        setOffset(requestedOffset);
        setHasMore(safeRows.length === PAGE_SIZE);
        setLoading(false);
      } else if (message.type === "history_item" && message.request_id === itemRequestRef.current) {
        itemRequestRef.current = null;
        const value = message.payload.archive;
        if (isRecord(value)) {
          const loaded = value as unknown as HistoryArchive;
          setArchive(loaded);
          setBatchPointsOffset(loaded.kind === "sensitivity_batch" ? loaded.points.length : 0);
        } else setError("Python returned an invalid history archive.");
      } else if (message.type === "history_batch_points" && message.request_id === batchPointsRequestRef.current) {
        batchPointsRequestRef.current = null;
        setBatchPointsLoading(false);
        const rows = Array.isArray(message.payload.points) ? message.payload.points.filter(isRecord) as unknown as SensitivityHistoryPoint[] : [];
        const requestedOffset = Number(message.payload.offset ?? 0);
        setArchive(current => current?.kind === "sensitivity_batch" &&
          current.id === message.payload.batch_id
          ? { ...current, points: requestedOffset > 0 ? [...current.points, ...rows] : rows,
              has_more_points: message.payload.has_more_points === true }
          : current);
        setBatchPointsOffset(requestedOffset + rows.length);
      } else if (message.type === "history_result" && message.request_id === openResultRequestRef.current) {
        openResultRequestRef.current = null;
        setOpeningResult(false);
        const archiveMeta = message.payload.archive;
        const result = message.payload.result;
        if (isRecord(archiveMeta) && isRecord(result)) {
          dispatch({
            type: "history/result-opened",
            archive: archiveMeta as unknown as HistoricalResultView["archive"],
            result: result as unknown as DesktopOptimizationResult,
            networkMatches: typeof message.payload.network_matches === "boolean"
              ? message.payload.network_matches : null,
          });
        } else {
          setError("Python returned an invalid historical result payload.");
        }
      } else if (message.type === "history_snapshot_exported" && message.request_id === snapshotRequestRef.current) {
        snapshotRequestRef.current = null;
        setSnapshotBusy(false);
        setError(null);
        setNotice(`Portable snapshot exported: ${String(message.payload.file_name ?? "file")}`);
      } else if (message.type === "report_capability" && message.request_id === reportCapabilityRequestRef.current) {
        reportCapabilityRequestRef.current = null;
        setReportAvailable(message.payload.available === true);
      } else if ((message.type === "result_exported" || message.type === "report_exported" || message.type === "sensitivity_report_exported") && message.request_id === exportRequestRef.current) {
        exportRequestRef.current = null;
        setExportBusy(false);
        setError(null);
        setNotice(message.type === "report_exported"
          ? `ZIP report exported: ${String(message.payload.file_name ?? "file")}`
          : message.type === "sensitivity_report_exported"
            ? `Sensitivity ${String(message.payload.format ?? "report")} exported: ${String(message.payload.file_name ?? "file")}`
            : `${String(message.payload.format ?? "File").toUpperCase()} exported: ${String(message.payload.file_name ?? "file")}`);
      } else if (message.type === "history_snapshot_imported" && message.request_id === snapshotRequestRef.current) {
        snapshotRequestRef.current = null;
        setSnapshotBusy(false);
        setError(null);
        const value = message.payload.archive;
        if (isRecord(value)) {
          const imported = value as unknown as HistoryArchive;
          selectedIdRef.current = imported.id;
          setSelectedId(imported.id);
          setArchive(imported);
          setNotice(`Imported snapshot: ${imported.name}`);
          setRefreshVersion(version => version + 1);
        } else {
          setError("Python imported the snapshot but returned invalid archive metadata.");
        }
      } else if (message.type === "ack" && message.request_id === mutationRequestRef.current) {
        mutationRequestRef.current = null;
        setPendingId(null);
        setRenameId(null);
        setDeleteCandidate(null);
        setRefreshVersion(value => value + 1);
        if (selectedIdRef.current) {
          selectedIdRef.current = null;
          setSelectedId(null);
          setArchive(null);
        }
      } else if (message.type === "error" &&
          [listRequestRef.current, itemRequestRef.current, mutationRequestRef.current, openResultRequestRef.current, snapshotRequestRef.current, exportRequestRef.current, batchPointsRequestRef.current].includes(message.request_id)) {
        const failedId = message.request_id;
        if (failedId === listRequestRef.current) {
          listRequestRef.current = null;
          setLoading(false);
        }
        if (failedId === itemRequestRef.current) itemRequestRef.current = null;
        if (failedId === mutationRequestRef.current) {
          mutationRequestRef.current = null;
          setPendingId(null);
        }
        if (failedId === openResultRequestRef.current) {
          openResultRequestRef.current = null;
          setOpeningResult(false);
        }
        if (failedId === snapshotRequestRef.current) {
          snapshotRequestRef.current = null;
          setSnapshotBusy(false);
        }
        if (failedId === batchPointsRequestRef.current) { batchPointsRequestRef.current = null; setBatchPointsLoading(false); }
        if (failedId === exportRequestRef.current) {
          exportRequestRef.current = null;
          setExportBusy(false);
        }
        setNotice(null);
        setError(String(message.payload.message ?? "History operation failed."));
      }
    }).then(stop => {
      if (active) {
        unlisten = stop;
        setSubscribed(true);
        const capabilityRequestId = crypto.randomUUID();
        reportCapabilityRequestRef.current = capabilityRequestId;
        void sendAdapterMessage("get_report_capability", {}, capabilityRequestId).catch(() => {
          if (reportCapabilityRequestRef.current === capabilityRequestId) {
            reportCapabilityRequestRef.current = null;
            setReportAvailable(false);
          }
        });
      } else stop();
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : "Could not subscribe to history events.");
    });
    return () => {
      active = false;
      setSubscribed(false);
      unlisten?.();
    };
  }, [connected]);

  useEffect(() => {
    if (connected && subscribed) void requestList(0, false);
  }, [connected, subscribed, requestList, refreshVersion]);

  const openItem = async (entry: HistoryEntry) => {
    const id = entry.id;
    selectedIdRef.current = id;
    setSelectedId(id);
    setArchive(null);
    batchPointsRequestRef.current = null;
    setBatchPointsLoading(false);
    setBatchPointsOffset(0);
    setError(null);
    const requestId = crypto.randomUUID();
    itemRequestRef.current = requestId;
    try {
      await sendAdapterMessage("get_history_item", { id, kind: entry.kind ?? "optimization" }, requestId);
    } catch (reason) {
      itemRequestRef.current = null;
      setError(reason instanceof Error ? reason.message : "Could not open history item.");
    }
  };

  const openHistoricalResult = async (id: string) => {
    if (openingResult) return;
    const requestId = crypto.randomUUID();
    openResultRequestRef.current = requestId;
    setOpeningResult(true);
    setError(null);
    try {
      await sendAdapterMessage("open_history_result", { id }, requestId);
    } catch (reason) {
      openResultRequestRef.current = null;
      setOpeningResult(false);
      setError(reason instanceof Error ? reason.message : "Could not restore historical experiment.");
    }
  };

  const loadMoreBatchPoints = async (batch: SensitivityHistoryArchive) => {
    if (!connected || batchPointsLoading || !batch.has_more_points) return;
    const requestId = crypto.randomUUID();
    batchPointsRequestRef.current = requestId;
    setBatchPointsLoading(true);
    try {
      await sendAdapterMessage("list_sensitivity_batch_points", {
        id: batch.id, limit: PAGE_SIZE, offset: batchPointsOffset,
      }, requestId);
    } catch (reason) {
      batchPointsRequestRef.current = null;
      setBatchPointsLoading(false);
      setError(reason instanceof Error ? reason.message : "Could not load more sensitivity points.");
    }
  };

  const importPortableSnapshot = async () => {
    if (!connected || snapshotBusy) return;
    try {
      const selected = await openDialog({
        title: "Import WDS Optimizer snapshot",
        multiple: false,
        directory: false,
        filters: [{ name: "WDS Optimizer snapshot", extensions: ["wdsnapshot", "json"] }],
      });
      if (!selected || Array.isArray(selected)) return;
      const requestId = crypto.randomUUID();
      snapshotRequestRef.current = requestId;
      setSnapshotBusy(true);
      setError(null);
      setNotice(null);
      await sendAdapterMessage("import_history_snapshot", { path: selected }, requestId);
    } catch (reason) {
      snapshotRequestRef.current = null;
      setSnapshotBusy(false);
      setError(reason instanceof Error ? reason.message : "Could not import portable snapshot.");
    }
  };

  const exportPortableSnapshot = async (entry: OptimizationHistoryArchive) => {
    if (!connected || snapshotBusy || !entry.has_snapshot) return;
    const safeName = entry.name.replace(/[<>:"\\/\\\\|?*]/g, "-").trim().slice(0, 120) || "experiment";
    try {
      const destination = await saveDialog({
        title: "Export portable WDS Optimizer snapshot",
        defaultPath: `${safeName}.wdsnapshot`,
        filters: [{ name: "WDS Optimizer snapshot", extensions: ["wdsnapshot", "json"] }],
      });
      if (!destination) return;
      const requestId = crypto.randomUUID();
      snapshotRequestRef.current = requestId;
      setSnapshotBusy(true);
      setError(null);
      setNotice(null);
      await sendAdapterMessage("export_history_snapshot", {
        id: entry.id,
        path: destination,
      }, requestId);
    } catch (reason) {
      snapshotRequestRef.current = null;
      setSnapshotBusy(false);
      setError(reason instanceof Error ? reason.message : "Could not export portable snapshot.");
    }
  };

  const exportTabular = async (entry: OptimizationHistoryArchive, format: "csv" | "xlsx") => {
    if (!connected || exportBusy || !entry.has_snapshot) return;
    const safeName = entry.name.replace(/[<>:"\\/|?*]/g, "-").trim().slice(0, 100) || "experiment";
    try {
      const destination = await saveDialog({
        title: `Export experiment ${format.toUpperCase()}`,
        defaultPath: `${safeName}.${format}`,
        filters: [{ name: format.toUpperCase(), extensions: [format] }],
      });
      if (!destination) return;
      const requestId = crypto.randomUUID();
      exportRequestRef.current = requestId;
      setExportBusy(true);
      setError(null);
      setNotice(null);
      await sendAdapterMessage("export_result", {
        archive_id: entry.id,
        format,
        path: destination,
        // Tauri's native save dialog returns a path only after the user accepts replacement.
        overwrite_confirmed: true,
      }, requestId);
    } catch (reason) {
      exportRequestRef.current = null;
      setExportBusy(false);
      setError(reason instanceof Error ? reason.message : `Could not export ${format.toUpperCase()}.`);
    }
  };

  const exportReport = async (entry: OptimizationHistoryArchive) => {
    if (!connected || exportBusy || !entry.has_snapshot || reportAvailable !== true) return;
    const safeName = entry.name.replace(/[<>:"\\/|?*]/g, "-").trim().slice(0, 100) || "experiment";
    try {
      const destination = await saveDialog({
        title: "Export reproducibility ZIP report",
        defaultPath: `${safeName}_report.zip`,
        filters: [{ name: "ZIP report", extensions: ["zip"] }],
      });
      if (!destination) return;
      const requestId = crypto.randomUUID();
      exportRequestRef.current = requestId;
      setExportBusy(true);
      setError(null);
      setNotice(null);
      await sendAdapterMessage("export_report", {
        archive_id: entry.id,
        path: destination,
        overwrite_confirmed: true,
      }, requestId);
    } catch (reason) {
      exportRequestRef.current = null;
      setExportBusy(false);
      setError(reason instanceof Error ? reason.message : "Could not export ZIP report.");
    }
  };

  const exportSensitivityBatch = async (
    entry: SensitivityHistoryArchive,
    format: "csv" | "markdown",
  ) => {
    if (!connected || exportBusy) return;
    const safeName = entry.name.replace(/[<>:"\\/|?*]/g, "-").trim().slice(0, 100) || "sensitivity-batch";
    const extension = format === "markdown" ? "md" : "csv";
    try {
      const destination = await saveDialog({
        title: format === "markdown" ? "Export sensitivity Markdown report" : "Export sensitivity CSV data",
        defaultPath: `${safeName}.${extension}`,
        filters: [{ name: format === "markdown" ? "Markdown report" : "CSV data", extensions: [extension] }],
      });
      if (!destination) return;
      const requestId = crypto.randomUUID();
      exportRequestRef.current = requestId;
      setExportBusy(true);
      setError(null);
      setNotice(null);
      await sendAdapterMessage("export_sensitivity_batch", {
        batch_id: entry.id,
        format,
        path: destination,
        overwrite_confirmed: true,
      }, requestId);
    } catch (reason) {
      exportRequestRef.current = null;
      setExportBusy(false);
      setError(reason instanceof Error ? reason.message : "Could not export sensitivity batch report.");
    }
  };

  const renameItem = async (entry: HistoryEntry) => {
    const id = entry.id;
    const name = renameValue.trim();
    if (!name || name.length > 256) {
      setError("Name must contain 1–256 characters.");
      return;
    }
    const requestId = crypto.randomUUID();
    mutationRequestRef.current = requestId;
    setPendingId(id);
    try {
      await sendAdapterMessage("rename_history_item", { id, name, kind: entry.kind ?? "optimization" }, requestId);
    } catch (reason) {
      mutationRequestRef.current = null;
      setPendingId(null);
      setError(reason instanceof Error ? reason.message : "Could not rename experiment.");
    }
  };

  const confirmDelete = async () => {
    const entry = deleteCandidate;
    if (!entry || pendingId !== null) return;
    const requestId = crypto.randomUUID();
    mutationRequestRef.current = requestId;
    setPendingId(entry.id);
    setError(null);
    try {
      await sendAdapterMessage("delete_history_item", { id: entry.id, kind: entry.kind ?? "optimization" }, requestId);
    } catch (reason) {
      mutationRequestRef.current = null;
      setPendingId(null);
      setError(reason instanceof Error ? reason.message : "Could not delete experiment.");
    }
  };

  return <section className="history-panel">
    <header className="history-header">
      <div><div className="eyebrow">M9 · LOCAL STORAGE</div><h2>Experiment History</h2>
        <p>Archived experiments on this device. History remains available after restarting the app.</p></div>
      <div className="history-header-actions">
        <button type="button" onClick={() => void importPortableSnapshot()} disabled={!connected || snapshotBusy}>
          {snapshotBusy ? "Processing snapshot…" : "Import snapshot"}
        </button>
        <button type="button" onClick={() => void requestList(0, false)} disabled={!connected || loading}>Refresh</button>
      </div>
    </header>

    {!connected ? <div className="history-empty">Connect the Python Engine to browse local experiment history.</div> : <>
      <div className="history-toolbar">
        <input aria-label="Search experiment history" value={query} placeholder="Search name, network or algorithm"
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => { if (event.key === "Enter") void requestList(0, false); }}/>
        <select aria-label="Filter history by status" value={status}
          onChange={event => { setStatus(event.target.value); setOffset(0); }}>
          <option value="">All statuses</option>
          <option value="completed">Completed</option>
          <option value="partial">Partial</option>
          <option value="cancelled">Cancelled</option>
          <option value="failed">Failed</option>
        </select>
        <button type="button" onClick={() => void requestList(0, false)} disabled={loading}>Search</button>
      </div>
      {error && <p className="history-error" role="alert">{error}</p>}
      {notice && <p className="history-notice" role="status">{notice}</p>}
      <div className="history-layout">
        <div className="history-list" aria-busy={loading}>
          {entries.map(entry => <article key={(entry.kind === "sensitivity_batch" ? "batch-" : "optimization-") + entry.id} className={"history-entry" + (selectedId === entry.id ? " selected" : "")}>
            <button type="button" className="history-entry-main" onClick={() => void openItem(entry)}>
              <span className="history-kind">{entry.kind === "sensitivity_batch" ? "Sensitivity Batch" : "Optimization"}</span>
              <span className={"history-status status-" + entry.status}>{entry.status}</span>
              <strong>{entry.name}</strong>
              <span>{entry.network_name}</span>
              {entry.kind === "sensitivity_batch"
                ? <small>{entry.points_done}/{entry.total_points} points · {entry.n_runs} runs per point</small>
                : <><small>{entry.completed_run_count}/{entry.requested_run_count} runs</small><small>Best: {entry.best_algorithm ?? "—"} · {formatCost(entry.best_cost)}</small></>}
              <small>{formatDate(entry.created_at)}</small>
            </button>
            <div className="history-entry-actions">
              <button type="button" onClick={() => { setRenameId(entry.id); setRenameValue(entry.name); }} disabled={pendingId !== null}>Rename</button>
              <button type="button" onClick={() => { setDeleteCandidate(entry); setRenameId(null); setError(null); }}
                disabled={pendingId !== null}>Delete</button>
            </div>
            {deleteCandidate?.id === entry.id && <div className="history-delete-confirm" role="group"
              aria-label={`Confirm deletion of ${entry.name}`}>
              <p>Delete “{entry.name}” from local history? This cannot be undone.</p>
              <div>
                <button type="button" className="history-delete-confirm-action" onClick={() => void confirmDelete()}
                  disabled={pendingId !== null}>Confirm delete</button>
                <button type="button" onClick={() => setDeleteCandidate(null)} disabled={pendingId !== null}>Cancel</button>
              </div>
            </div>}
            {renameId === entry.id && <form className="history-rename" onSubmit={event => { event.preventDefault(); void renameItem(entry); }}>
              <input aria-label="New experiment name" autoFocus maxLength={256} value={renameValue} onChange={event => setRenameValue(event.target.value)}/>
              <button type="submit" disabled={pendingId !== null}>Save</button>
              <button type="button" onClick={() => setRenameId(null)}>Cancel</button>
            </form>}
          </article>)}
          {!entries.length && !loading && <div className="history-empty">No archived experiments match this search.</div>}
          {loading && <div className="history-loading">Loading history…</div>}
          {hasMore && <button className="history-load-more" type="button" disabled={loading}
            onClick={() => void requestList(offset + PAGE_SIZE, true)}>Load more</button>}
        </div>

        <aside className="history-detail">
          {!archive ? <div className="history-detail-empty">Select an experiment or sensitivity batch to inspect its archived metadata and point results.</div> : archive.kind === "sensitivity_batch" ? <>
            <div className="eyebrow">SENSITIVITY BATCH · ARCHIVE DETAILS</div>
            <h3>{archive.name}</h3>
            <dl>
              <dt>Status</dt><dd>{archive.status}</dd><dt>Created</dt><dd>{formatDate(archive.created_at)}</dd>
              <dt>Network</dt><dd>{archive.network_name}</dd><dt>Algorithms</dt><dd>{archive.manifest.selected_algorithms.join(", ")}</dd>
              <dt>Points</dt><dd>{archive.points_done} / {archive.total_points}</dd><dt>Runs per point</dt><dd>{archive.n_runs}</dd>
              <dt>Seed</dt><dd>{archive.manifest.experiment_seed}</dd><dt>Elapsed</dt><dd>{archive.elapsed_seconds.toFixed(2)} s</dd>
            </dl>
            <h4>Plan</h4>
            {archive.manifest.plan_rows.map(row => <div className="history-batch-plan" key={row.row_id}>
              <strong>{row.parameter}</strong><span>{row.algorithm}</span>
              <small>{row.values.map(value => String(value)).join(", ")}</small>
            </div>)}
            <h4>Point results</h4>
            <div className="history-batch-points"><table>
              <thead><tr><th>#</th><th>Parameter</th><th>Algorithm</th><th>Value</th><th>Status</th><th>Best</th><th>Mean</th><th>Std</th><th>Feasible</th><th>Time</th><th>Execution diagnostics</th></tr></thead>
              <tbody>{archive.points.map(point => <tr key={point.id}>
                <td>{point.point_index + 1}</td><td>{point.parameter}</td><td>{point.algorithm}</td><td>{String(point.value)}</td>
                <td><span className={"history-status status-" + point.status.toLowerCase()}>{point.status}</span></td>
                <td>{formatCost(point.best_score)}</td><td>{formatCost(point.mean_score)}</td><td>{formatCost(point.std_score)}</td>
                <td>{point.feasible_pct === null ? "—" : point.feasible_pct.toFixed(1) + "%"}</td>
                <td>{point.elapsed_seconds === null ? "—" : point.elapsed_seconds.toFixed(1) + " s"}</td>
                <td>{Object.keys(point.diagnostics ?? {}).length > 0
                  ? <details className="history-execution-diagnostics"><summary>Inspect</summary><pre>{JSON.stringify(point.diagnostics, null, 2)}</pre></details>
                  : "—"}</td>
              </tr>)}</tbody>
            </table>
            {archive.points.some(point => point.error) && <details><summary>Point errors</summary>
              {archive.points.filter(point => point.error).map(point => <p key={point.id}>#{point.point_index + 1}: {point.error}</p>)}
            </details>}</div>
            {archive.has_more_points && <button type="button" className="history-load-more" disabled={batchPointsLoading}
              onClick={() => void loadMoreBatchPoints(archive)}>{batchPointsLoading ? "Loading points…" : "Load more points"}</button>}
            <div className="history-export-actions">
              <button type="button" onClick={() => void exportSensitivityBatch(archive, "markdown")}
                disabled={exportBusy || !connected}>{exportBusy ? "Exporting…" : "Export report · Markdown"}</button>
              <button type="button" onClick={() => void exportSensitivityBatch(archive, "csv")}
                disabled={exportBusy || !connected}>Export data · CSV</button>
            </div>
            <h4>Source input fingerprints</h4>
            {(["inp", "diameter", "cost"] as const).map(key => <div className="history-fingerprint" key={key}>
              <span>{key === "inp" ? "INP" : key === "diameter" ? "Diameter" : "Cost"}</span>
              <code>{archive.input_fingerprints?.[key] ?? "Unavailable"}</code>
            </div>)}
            <p className="history-detail-note">This archive stores point summaries, not full hydraulic experiment snapshots. Opening it does not rerun optimization or modify the loaded network.</p>
          </> : <>
            <div className="eyebrow">ARCHIVE DETAILS</div>
            <h3>{archive.name}</h3>
            <dl>
              <dt>Status</dt><dd>{archive.status}</dd>
              <dt>Created</dt><dd>{formatDate(archive.created_at)}</dd>
              <dt>Network</dt><dd>{archive.network_name}</dd>
              <dt>Algorithms</dt><dd>{archive.algorithms.join(", ")}</dd>
              <dt>Runs</dt><dd>{archive.completed_run_count} / {archive.requested_run_count}</dd>
              <dt>Best run</dt><dd>{archive.best_algorithm ?? "—"} · {archive.best_run_index ?? "—"}</dd>
              <dt>Best cost</dt><dd>{formatCost(archive.best_cost)}</dd>
              <dt>Feasible</dt><dd>{archive.feasible === null ? "Unavailable" : archive.feasible ? "Yes" : "No"}</dd>
            </dl>
            <h4>Source input fingerprints</h4>
            {(["inp", "diameter", "cost"] as const).map(key => <div className="history-fingerprint" key={key}>
              <span>{key === "inp" ? "INP" : key === "diameter" ? "Diameter" : "Cost"}</span>
              <code>{archive.input_fingerprints?.[key] ?? "Unavailable"}</code>
            </div>)}
            {archive.failure?.diagnostic && <>
              <h4>Execution diagnostic</h4>
              <p className="history-detail-note">{archive.failure.diagnostic}</p>
              <details className="history-detail-note">
                <summary>Failed request configuration</summary>
                <pre>{JSON.stringify(archive.failure.configuration, null, 2)}</pre>
              </details>
            </>}
            {archive.has_snapshot
              ? <>
                  <button type="button" className="history-open-result" onClick={() => void openHistoricalResult(archive.id)}
                    disabled={openingResult || !connected}>
                    {openingResult ? "Restoring result…" : "Open in Results Analysis"}
                  </button>
                  <div className="history-export-actions">
                    <button type="button" onClick={() => void exportTabular(archive, "csv")}
                      disabled={exportBusy || !connected}>{exportBusy ? "Exporting…" : "Export all runs · CSV"}</button>
                    <button type="button" onClick={() => void exportTabular(archive, "xlsx")}
                      disabled={exportBusy || !connected}>Export workbook · XLSX</button>
                    <button type="button" onClick={() => void exportReport(archive)}
                      disabled={exportBusy || !connected || reportAvailable !== true}>Export reproducibility report · ZIP</button>
                    {reportAvailable === false && <p className="history-detail-note">ZIP reports require Matplotlib. Install with: pip install wds-optimizer[report].</p>}
                    <button type="button" className="history-export-snapshot" onClick={() => void exportPortableSnapshot(archive)}
                      disabled={snapshotBusy || !connected}>Export portable snapshot</button>
                  </div>
                </>
              : <p className="history-detail-note">This archive has no scientific result snapshot. Its request metadata and execution diagnostic are retained for inspection.</p>}
            <p className="history-detail-note">The historical result opens separately from the live experiment and never reruns optimization or changes the loaded network.</p>
          </>}
        </aside>
      </div>
    </>}
  </section>;
}
