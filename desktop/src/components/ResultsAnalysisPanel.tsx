import { useEffect, useMemo, useRef, useState } from "react";
import { save as saveDialog } from "@tauri-apps/plugin-dialog";
import { sendAdapterMessage, subscribeAdapter, type AdapterMessage } from "../services/pythonBridge";
import { matchesResultFilter, parseResultFilter, resultFilterSuggestions } from "./resultRunFilter";
import { buildConvergencePath, finiteConvergenceValues, isolatedConvergenceSamples } from "./convergenceChart.mjs";
import EngineeringResultsPanel from "./EngineeringResultsPanel";
import { useAppState, type OptimizationRunResult } from "../state/AppState";
import "./ResultsAnalysisPanel.css";

type StatusGroup = "Success" | "Partial" | "Failed" | "Cancelled" | "NotStarted" | "Other";
type SortKey = "algorithm" | "run_index" | "seed" | "status" | "feasible" | "cost" | "elapsed_seconds" | "nfe" | "simulations";

function classifyStatus(raw: string): StatusGroup {
  const value = raw.trim().toLowerCase().replace(/[ _-]+/g, "");
  if (["success", "succeeded", "complete", "completed"].includes(value)) return "Success";
  if (value === "partial") return "Partial";
  if (["failed", "failure", "error"].includes(value)) return "Failed";
  if (["cancelled", "canceled"].includes(value)) return "Cancelled";
  if (["notstarted", "pending", "queued"].includes(value)) return "NotStarted";
  return "Other";
}

function formatDateForHistory(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function displayNumber(value: number | null | undefined, digits = 3): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : "—";
}

function statusLabel(run: OptimizationRunResult): string {
  const group = classifyStatus(run.status);
  return group === "Other" ? `Unclassified · ${run.status || "unknown"}` : group;
}

function StatusCount({ label, value }: { label: string; value: number }) {
  return <div className="results-count"><span>{label}</span><strong>{value.toLocaleString()}</strong></div>;
}


type ConvergenceSeries = {
  run: OptimizationRunResult;
  values: number[];
};

const SERIES_CLASSES = ["series-a", "series-b", "series-c", "series-d", "series-e"];

function ConvergenceAnalysis({ selectedRun, runs }: {
  selectedRun: OptimizationRunResult | null;
  runs: OptimizationRunResult[];
}) {
  const [comparisonIds, setComparisonIds] = useState<string[]>([]);
  const candidates = runs.filter(run =>
    run.id !== selectedRun?.id &&
    run.convergence.status === "available" &&
    run.convergence.x_axis === selectedRun?.convergence.x_axis &&
    run.convergence.values.some(value => typeof value === "number" && Number.isFinite(value))
  );
  const comparisonRuns = comparisonIds
    .map(id => candidates.find(run => run.id === id))
    .filter((run): run is OptimizationRunResult => Boolean(run));
  const series: ConvergenceSeries[] = [
    ...(selectedRun && selectedRun.convergence.status === "available" ? [{
      run: selectedRun,
      values: finiteConvergenceValues(selectedRun.convergence.values),
    }] : []),
    ...comparisonRuns.map(run => ({
      run,
      values: finiteConvergenceValues(run.convergence.values),
    })),
  ];
  const sampleCount = Math.max(0, ...series.map(item => item.run.convergence.values.length));
  const allValues = series.flatMap(item => item.values);
  const minValue = allValues.length
    ? allValues.reduce((minimum, value) => Math.min(minimum, value), Number.POSITIVE_INFINITY)
    : 0;
  const maxValue = allValues.length
    ? allValues.reduce((maximum, value) => Math.max(maximum, value), Number.NEGATIVE_INFINITY)
    : 1;
  const range = maxValue - minValue || Math.max(Math.abs(maxValue) * 0.05, 1);
  const yMin = minValue - range * 0.08;
  const yMax = maxValue + range * 0.08;
  const width = 820;
  const height = 330;
  const left = 78;
  const right = 22;
  const top = 22;
  const bottom = 54;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const x = (index: number) => left + (sampleCount <= 1 ? plotWidth / 2 : index * plotWidth / (sampleCount - 1));
  const y = (value: number) => top + (yMax - value) * plotHeight / (yMax - yMin);
  const yTicks = Array.from({ length: 5 }, (_, index) => yMin + (yMax - yMin) * index / 4);
  const xTicks = [...new Set([0, Math.floor((sampleCount - 1) / 2), sampleCount - 1])]
    .filter(index => index >= 0 && index < sampleCount);
  const toggleComparison = (id: string, checked: boolean) => {
    setComparisonIds(current => checked
      ? current.length < 4 ? [...current, id] : current
      : current.filter(value => value !== id));
  };

  return <section className="results-convergence">
    <div className="results-section-heading">
      <div><h3>Convergence &amp; Performance</h3>
        <span>{selectedRun ? `Selected: ${selectedRun.algorithm} · Run ${selectedRun.run_index}` : "Select a run to inspect its convergence history."}</span>
      </div>
      {selectedRun && <span className="results-chart-count">{selectedRun.convergence.status === "available" ? `${selectedRun.convergence.values.length} recorded samples` : selectedRun.convergence.status === "empty" ? "Empty history" : "History unavailable"}</span>}
    </div>
    {!selectedRun ? <p className="results-note">No run is selected. Select a usable run in the Run explorer.</p>
      : selectedRun.convergence.status !== "available" ? <p className="results-note">No convergence history was recorded for this run. The chart will not fabricate or interpolate missing samples.</p>
      : !selectedRun.convergence.values.some(value => typeof value === "number" && Number.isFinite(value)) ? <p className="results-note">The recorded convergence history contains no finite cost samples to plot.</p>
      : <>
        <div className="results-chart-controls">
          <span>Compare up to four additional runs with the same recorded axis semantics.</span>
          <details>
            <summary>Compare runs ({comparisonRuns.length}/4)</summary>
            <div className="results-compare-options">
              {candidates.map(run => <label key={run.id}>
                <input type="checkbox" checked={comparisonIds.includes(run.id)}
                  disabled={!comparisonIds.includes(run.id) && comparisonIds.length >= 4}
                  onChange={event => toggleComparison(run.id, event.target.checked)}/>
                <span>{run.algorithm} · Run {run.run_index}</span>
              </label>)}
              {candidates.length === 0 && <small>No other runs have compatible convergence data.</small>}
            </div>
          </details>
        </div>
        <div className="results-chart-wrap">
          <svg className="results-convergence-svg" viewBox={`0 0 ${width} ${height}`} role="img"
            aria-label="Best cost convergence plotted against recorded sample number">
            {yTicks.map((tick, index) => <g key={index}>
              <line x1={left} x2={width-right} y1={y(tick)} y2={y(tick)} className="chart-grid"/>
              <text x={left-10} y={y(tick)+4} textAnchor="end" className="chart-axis-label">{displayNumber(tick, 2)}</text>
            </g>)}
            {xTicks.map(index => <g key={index}>
              <line x1={x(index)} x2={x(index)} y1={top} y2={height-bottom} className="chart-grid chart-grid-vertical"/>
              <text x={x(index)} y={height-bottom+20} textAnchor="middle" className="chart-axis-label">{index+1}</text>
            </g>)}
            <line x1={left} x2={width-right} y1={height-bottom} y2={height-bottom} className="chart-axis"/>
            <line x1={left} x2={left} y1={top} y2={height-bottom} className="chart-axis"/>
            {series.map((item, index) => {
              const colorClass = SERIES_CLASSES[index % SERIES_CLASSES.length];
              const values = item.run.convergence.values;
              return <g key={item.run.id} className={colorClass}>
                <path d={buildConvergencePath(values, x, y)} className="chart-series-line"/>
                {isolatedConvergenceSamples(values).map(sample =>
                  <circle key={sample.index} cx={x(sample.index)} cy={y(sample.value)} r={3.2} className="chart-series-point"/>
                )}
              </g>;
            })}
            <text x={(left+width-right)/2} y={height-10} textAnchor="middle" className="chart-axis-title">Recorded sample number (1-based display)</text>
            <text transform={`translate(18 ${top+plotHeight/2}) rotate(-90)`} textAnchor="middle" className="chart-axis-title">Best policy-ranked cost</text>
          </svg>
        </div>
        <div className="results-chart-legend">
          {series.map((item, index) => <span key={item.run.id} className={SERIES_CLASSES[index % SERIES_CLASSES.length]}>
            <i/> {item.run.algorithm} · Run {item.run.run_index} ({item.values.length} finite samples)
          </span>)}
        </div>
        <p className="results-chart-footnote">Each point is an actual value from the Python run record. For sandboxed custom algorithms, it is the cost of the best-so-far candidate under the configured constraint policy, matching final candidate selection. Constraint violation is considered before cost, so the plotted cost may increase when a candidate with lower violation becomes the policy-ranked best. Null/non-finite samples create gaps; unequal history lengths are not padded with estimated values. The horizontal axis is the recorded sample order, not an assumed evaluation count.</p>
      </>}
    {selectedRun && <div className="results-performance-grid">
      <div><span>Best cost</span><strong>{displayNumber(selectedRun.cost)}</strong></div>
      <div><span>Feasibility</span><strong>{selectedRun.feasible === null ? "Unavailable" : selectedRun.feasible ? "Feasible" : "Infeasible"}</strong></div>
      <div><span>NFE</span><strong>{displayNumber(selectedRun.nfe, 0)}</strong></div>
      <div><span>Hydraulic simulations</span><strong>{displayNumber(selectedRun.simulations, 0)}</strong></div>
      <div><span>NFE to best</span><strong>{displayNumber(selectedRun.nfe_to_best, 0)}</strong></div>
      <div><span>Elapsed</span><strong>{displayNumber(selectedRun.elapsed_seconds)} s</strong></div>
    </div>}
  </section>;
}

export default function ResultsAnalysisPanel() {
  const { state, dispatch } = useAppState();
  const isHistorical = state.historicalResult !== null;
  const result = state.historicalResult?.result ?? state.optimization.result;
  const selectedResultRunId = isHistorical
    ? state.historicalResult?.selectedRunId ?? null
    : state.optimization.selectedResultRunId;
  const [filter, setFilter] = useState("");
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [activeSuggestion, setActiveSuggestion] = useState(0);
  const filterInput = useRef<HTMLInputElement>(null);
  const [sortKey, setSortKey] = useState<SortKey>("run_index");
  const [sortAscending, setSortAscending] = useState(true);
  const [exportBusy, setExportBusy] = useState(false);
  const [exportMessage, setExportMessage] = useState<string | null>(null);
  const [reportAvailable, setReportAvailable] = useState<boolean | null>(null);
  const exportRequestRef = useRef<string | null>(null);
  const reportCapabilityRequestRef = useRef<string | null>(null);
  const connected = state.engine.status === "connected";
  const runs = result?.runs ?? [];
  const selectedRun = runs.find(run => run.id === selectedResultRunId) ?? null;

  useEffect(() => {
    if (!connected) {
      setReportAvailable(null);
      reportCapabilityRequestRef.current = null;
      return;
    }
    let active = true;
    let unlisten: (() => void) | null = null;
    void subscribeAdapter((message: AdapterMessage) => {
      if (!active) return;
      if (message.type === "report_capability" && message.request_id === reportCapabilityRequestRef.current) {
        reportCapabilityRequestRef.current = null;
        setReportAvailable(message.payload.available === true);
        return;
      }
      if (message.request_id !== exportRequestRef.current) return;
      if (message.type === "result_exported" || message.type === "report_exported") {
        exportRequestRef.current = null;
        setExportBusy(false);
        setExportMessage(message.type === "report_exported"
          ? `ZIP report exported: ${String(message.payload.file_name ?? "file")}`
          : `${String(message.payload.format ?? "File").toUpperCase()} exported: ${String(message.payload.file_name ?? "file")}`);
      } else if (message.type === "error") {
        exportRequestRef.current = null;
        setExportBusy(false);
        setExportMessage(String(message.payload.message ?? "Export failed."));
      }
    }).then(stop => {
      if (active) {
        unlisten = stop;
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
      if (active) setExportMessage(reason instanceof Error ? reason.message : "Could not subscribe to export events.");
    });
    return () => { active = false; unlisten?.(); };
  }, [connected]);

  const exportTabular = async (format: "csv" | "xlsx") => {
    if (!connected || exportBusy || !result) return;
    const label = isHistorical ? state.historicalResult!.archive.name : result.experiment.algorithms.join("_") || "experiment";
    const safeName = label.replace(/[<>:"\\/|?*]/g, "-").trim().slice(0, 100) || "experiment";
    try {
      const destination = await saveDialog({
        title: `Export ${format.toUpperCase()}`,
        defaultPath: `${safeName}.${format}`,
        filters: [{ name: format.toUpperCase(), extensions: [format] }],
      });
      if (!destination) return;
      const requestId = crypto.randomUUID();
      exportRequestRef.current = requestId;
      setExportBusy(true);
      setExportMessage(null);
      await sendAdapterMessage("export_result", {
        ...(isHistorical ? { archive_id: state.historicalResult!.archive.id } : {}),
        format,
        path: destination,
        // Tauri's native save dialog returns a path only after the user accepts replacement.
        overwrite_confirmed: true,
      }, requestId);
    } catch (reason) {
      exportRequestRef.current = null;
      setExportBusy(false);
      setExportMessage(reason instanceof Error ? reason.message : "Could not start export.");
    }
  };

  const exportReport = async () => {
    if (!connected || exportBusy || !result || reportAvailable !== true) return;
    const label = isHistorical ? state.historicalResult!.archive.name : result.experiment.algorithms.join("_") || "experiment";
    const safeName = label.replace(/[<>:"\\/|?*]/g, "-").trim().slice(0, 100) || "experiment";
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
      setExportMessage(null);
      await sendAdapterMessage("export_report", {
        ...(isHistorical ? { archive_id: state.historicalResult!.archive.id } : {}),
        path: destination,
        overwrite_confirmed: true,
      }, requestId);
    } catch (reason) {
      exportRequestRef.current = null;
      setExportBusy(false);
      setExportMessage(reason instanceof Error ? reason.message : "Could not start ZIP report export.");
    }
  };

  const counts = useMemo(() => {
    const initial: Record<StatusGroup, number> = {
      Success: 0, Partial: 0, Failed: 0, Cancelled: 0, NotStarted: 0, Other: 0,
    };
    for (const run of runs) initial[classifyStatus(run.status)] += 1;
    const requested = result?.experiment.requested_run_count ?? runs.length;
    const notStarted = Math.max(0, requested - runs.length);
    initial.NotStarted += notStarted;
    return { ...initial, requested, recorded: runs.length };
  }, [runs, result?.experiment.requested_run_count]);

  const totals = useMemo(() => {
    const valid = (value: number) => Number.isFinite(value) && value >= 0;
    const nfeValues = runs.map(run => run.nfe).filter(valid);
    const simulationValues = runs.map(run => run.simulations).filter(valid);
    return {
      nfe: nfeValues.length ? nfeValues.reduce((sum, value) => sum + value, 0) : null,
      simulations: simulationValues.length ? simulationValues.reduce((sum, value) => sum + value, 0) : null,
    };
  }, [runs]);

  const parsedFilter = useMemo(() => parseResultFilter(filter), [filter]);
  const suggestions = useMemo(() => resultFilterSuggestions(filter, runs), [filter, runs]);
  const visibleRuns = useMemo(() => {
    const filtered = runs.filter(run => !filter.trim() || matchesResultFilter(run, parsedFilter));
    const compare = (a: OptimizationRunResult, b: OptimizationRunResult) => {
      const left = a[sortKey];
      const right = b[sortKey];
      if (left === null || left === undefined) return right === null || right === undefined ? 0 : 1;
      if (right === null || right === undefined) return -1;
      if (typeof left === "number" && typeof right === "number") return left - right;
      return String(left).localeCompare(String(right), undefined, { numeric: true, sensitivity: "base" });
    };
    return filtered.sort((a, b) => (sortAscending ? 1 : -1) * compare(a, b));
  }, [runs, filter, parsedFilter, sortKey, sortAscending]);

  const applySuggestion = (insert: string) => {
    const prefix = filter.slice(0, filter.lastIndexOf(" ") + 1);
    setFilter(prefix + insert + (insert.endsWith(":") ? "" : " "));
    setSuggestionsOpen(true);
    setActiveSuggestion(0);
    filterInput.current?.focus();
  };
  const changeSort = (key: SortKey) => {
    if (sortKey === key) setSortAscending(value => !value);
    else { setSortKey(key); setSortAscending(true); }
  };
  const sortMark = (key: SortKey) => sortKey === key ? (sortAscending ? " ↑" : " ↓") : "";

  if (!result) {
    const legacy = state.optimization.summary;
    return <section className="results-panel">
      <header className="results-header">
        <div><div className="eyebrow">M8 · RESULTS</div><h2>Results &amp; Analysis</h2><p>Experiment overview and per-run inspection.</p></div>
        <span className="results-state">{isHistorical ? "Historical · read-only" : state.optimization.status}</span>
      </header>
      {legacy ? <div className="results-empty">
        <strong>Legacy result received</strong>
        <p>This result was produced by the M7 compatibility path. The summary is available, but this run did not include the M8 experiment DTO and cannot populate the run explorer.</p>
        <p>Best algorithm: {legacy.best_algorithm ?? "—"} · Best run: {legacy.best_run_index ?? "—"} · Cost: {displayNumber(legacy.best_cost)}</p>
      </div> : <div className="results-empty">
        <strong>{state.optimization.status === "running" || state.optimization.status === "accepted" || state.optimization.status === "cancelling" ? "Optimization in progress" : "No experiment results yet"}</strong>
        <p>{state.optimization.error ?? "Run an optimization from Optimization Workspace. Completed experiment results will appear here."}</p>
      </div>}
    </section>;
  }

  return <section className="results-panel">
    <header className="results-header">
      <div><div className="eyebrow">M8 · RESULTS</div><h2>Results &amp; Analysis</h2>
        <p title={result.experiment.id}>{result.experiment.algorithms.join(", ") || "Experiment"} · {new Date(result.experiment.timestamp).toLocaleString()}</p>
      </div>
      <div className="results-header-actions">
        <span className="results-state">{isHistorical ? "Historical · read-only" : state.optimization.status}</span>
        <button type="button" onClick={() => void exportTabular("csv")} disabled={!connected || exportBusy}>
          {exportBusy ? "Exporting…" : "Export CSV"}
        </button>
        <button type="button" onClick={() => void exportTabular("xlsx")} disabled={!connected || exportBusy}>
          Export XLSX
        </button>
        <button type="button" onClick={() => void exportReport()} disabled={!connected || exportBusy || reportAvailable !== true}>
          {exportBusy ? "Exporting…" : "Export ZIP report"}
        </button>
      </div>
    </header>
    {reportAvailable === false && <p className="results-export-message" role="status">ZIP reports require the optional Matplotlib dependency. Install with: <code>pip install wds-optimizer[report]</code>.</p>}
    {exportMessage && <p className="results-export-message" role="status">{exportMessage}</p>}

    {isHistorical && <section className="results-history-banner">
      <div><strong>HISTORICAL EXPERIMENT · READ ONLY</strong>
        <span>{state.historicalResult!.archive.name} · {state.historicalResult!.archive.network_name} · {formatDateForHistory(state.historicalResult!.archive.created_at)}</span>
        <small>{state.historicalResult!.networkMatches === true
          ? "The currently loaded INP fingerprint matches this archive. Historical rows remain read-only and do not change network selection."
          : state.historicalResult!.networkMatches === false
            ? "The currently loaded INP fingerprint differs from this archive. Historical engineering data is isolated from the current network and map."
            : "Network compatibility is not currently verified (no matching loaded fingerprint or the network changed after opening). Historical rows remain read-only."}</small>
      </div>
      <button type="button" onClick={() => dispatch({ type: "history/result-closed" })}>Return to live results</button>
    </section>}
    <section className="results-overview">
      <div className="results-best">
        <span className="results-kicker">EXPERIMENT BEST</span>
        <strong>{displayNumber(result.best_run.cost)}</strong>
        <span>{result.best_run.algorithm} · Run {result.best_run.run_index}</span>
        <div className="results-flags">
          <span className={result.best_run.feasible ? "is-good" : "is-warning"}>Feasibility: {result.best_run.feasible ? "Feasible" : "Infeasible"}</span>
          <span className={result.best_run.hydraulics_converged ? "is-good" : "is-warning"}>Hydraulics: {result.best_run.hydraulics_converged ? "Converged" : "Not converged"}</span>
        </div>
      </div>
      <div className="results-meta">
        <div><span>Experiment elapsed</span><strong>{displayNumber(result.experiment.elapsed_seconds)} s</strong></div>
        <div><span>Requested runs</span><strong>{counts.requested}</strong></div>
        <div><span>Evaluations (sum)</span><strong>{displayNumber(totals.nfe, 0)}</strong></div>
        <div><span>Hydraulic simulations (sum)</span><strong>{displayNumber(totals.simulations, 0)}</strong></div>
      </div>
    </section>

    <section className="results-counts" aria-label="Run outcome counts">
      <StatusCount label="Success" value={counts.Success}/>
      <StatusCount label="Partial" value={counts.Partial}/>
      <StatusCount label="Failed" value={counts.Failed}/>
      <StatusCount label="Cancelled" value={counts.Cancelled}/>
      <StatusCount label="Not started" value={counts.NotStarted}/>
      {counts.Other > 0 && <StatusCount label="Unclassified" value={counts.Other}/>}
    </section>

    <section className="results-runs">
      <div className="results-section-heading"><div><h3>Run explorer</h3><span>{counts.recorded} recorded of {counts.requested} requested</span></div>
        <div className="results-filter">
          <input ref={filterInput} aria-label="Filter runs" role="combobox" aria-autocomplete="list"
            aria-expanded={suggestionsOpen && suggestions.length > 0} aria-controls="results-filter-suggestions"
            value={filter} onFocus={() => setSuggestionsOpen(true)}
            onChange={event => { setFilter(event.target.value); setSuggestionsOpen(true); setActiveSuggestion(0); }}
            onBlur={() => window.setTimeout(() => setSuggestionsOpen(false), 120)}
            onKeyDown={event => {
              if (event.key === "ArrowDown" && suggestions.length) { event.preventDefault(); setSuggestionsOpen(true); setActiveSuggestion(index => (index + 1) % suggestions.length); }
              else if (event.key === "ArrowUp" && suggestions.length) { event.preventDefault(); setActiveSuggestion(index => (index - 1 + suggestions.length) % suggestions.length); }
              else if (event.key === "Enter" && suggestionsOpen && suggestions[activeSuggestion]) { event.preventDefault(); applySuggestion(suggestions[activeSuggestion].insert); }
              else if (event.key === "Escape") setSuggestionsOpen(false);
            }}
            placeholder="Filter: run:5,6 algorithm:GA,DE status:Failed…"/>
          {filter && <button type="button" className="results-filter-clear" onClick={() => { setFilter(""); filterInput.current?.focus(); }} aria-label="Clear filter">×</button>}
          {suggestionsOpen && suggestions.length > 0 && <div className="results-filter-suggestions" id="results-filter-suggestions" role="listbox">
            {suggestions.map((item, index) => <button type="button" role="option" aria-selected={index === activeSuggestion}
              className={index === activeSuggestion ? "active" : ""} key={item.label + item.insert}
              onMouseDown={event => event.preventDefault()} onClick={() => applySuggestion(item.insert)}>
              <strong>{item.label}</strong><span>{item.detail}</span>
            </button>)}
          </div>}
        </div>
      </div>
      {parsedFilter.error && <p className="results-filter-error" role="alert">{parsedFilter.error}</p>}
      <p className="results-filter-help">Comma-separated values mean OR within a field; separate fields mean AND. Example: <code>algorithm:GA,DE status:Success,Partial run:5,6</code>.</p>
      <div className="results-filter-count" role="status">{visibleRuns.length} of {runs.length} runs match</div>
      <div className="results-table-wrap">
        <table className="results-table">
          <thead><tr>
            {([
              ["algorithm", "Algorithm"], ["run_index", "Run"], ["seed", "Seed"], ["status", "Status"],
              ["feasible", "Feasible"], ["cost", "Cost"], ["elapsed_seconds", "Time (s)"],
              ["nfe", "NFE"], ["simulations", "Sims"],
            ] as Array<[SortKey, string]>).map(([key, label]) =>
              <th key={key}><button type="button" onClick={() => changeSort(key)}>{label}{sortMark(key)}</button></th>
            )}
          <th>Error</th></tr></thead>
          <tbody>
            {visibleRuns.map(run => <tr key={run.id} className={run.id === selectedResultRunId ? "selected" : ""}>
              <td><button className="results-run-select" type="button" onClick={() => dispatch(isHistorical
                ? { type: "history/result-run-selected", runId: run.id }
                : { type: "optimization/result-run-selected", runId: run.id })}>{run.algorithm}</button></td>
              <td>{run.run_index}</td><td>{run.seed}</td>
              <td><span className={"results-status status-" + classifyStatus(run.status).toLowerCase()}>{statusLabel(run)}</span></td>
              <td>{run.feasible === null ? "—" : run.feasible ? "Yes" : "No"}</td>
              <td>{displayNumber(run.cost)}</td><td>{displayNumber(run.elapsed_seconds)}</td>
              <td>{displayNumber(run.nfe, 0)}</td><td>{displayNumber(run.simulations, 0)}</td><td className="results-error-cell" title={run.error || ""}>{run.error ? run.error : "—"}</td>
            </tr>)}
            {visibleRuns.length === 0 && <tr><td colSpan={10} className="results-no-rows">No runs match this filter.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>

    <section className="results-selected">
      <div className="results-section-heading"><div><h3>Selected run</h3><span>{selectedRun ? selectedRun.id : "No usable run selected"}</span></div>
        {selectedRun && selectedRun.id === result.best_run.id && <span className="results-best-tag">Experiment best</span>}
        {selectedRun && selectedRun.id !== result.best_run.id && <span className="results-alternate-tag">Alternate run</span>}
      </div>
      {selectedRun ? <>
        <div className="results-selected-grid">
          <div><span>Status</span><strong>{statusLabel(selectedRun)}</strong></div>
          <div><span>Cost</span><strong>{displayNumber(selectedRun.cost)}</strong></div>
          <div><span>Feasibility</span><strong>{selectedRun.feasible === null ? "Unavailable" : selectedRun.feasible ? "Feasible" : "Infeasible"}</strong></div>
          <div><span>Elapsed</span><strong>{displayNumber(selectedRun.elapsed_seconds)} s</strong></div>
          <div><span>NFE</span><strong>{displayNumber(selectedRun.nfe, 0)}</strong></div>
          <div><span>Hydraulic simulations</span><strong>{displayNumber(selectedRun.simulations, 0)}</strong></div>
          <div><span>NFE to best</span><strong>{displayNumber(selectedRun.nfe_to_best, 0)}</strong></div>
          <div><span>Design data</span><strong>{selectedRun.design.status === "available" ? `${selectedRun.design.pipes.length} pipes` : "Unavailable"}</strong></div>
          <div><span>Convergence</span><strong>{selectedRun.convergence.status === "available" ? `${selectedRun.convergence.values.length} samples` : selectedRun.convergence.status === "empty" ? "Empty" : "Unavailable"}</strong></div>
        </div>
        {selectedRun.error && <p className="results-run-error">{selectedRun.error}</p>}
        {selectedRun.id !== result.best_run.id && <p className="results-note">Hydraulic pressure/velocity arrays and the map payload belong to the experiment-best run ({result.best_run.algorithm}, run {result.best_run.run_index}), not this alternate run. They are intentionally not attributed to the selected run.</p>}
      </> : <p className="results-note">No run record is available for selection. The experiment may have ended before any run produced a record.</p>}
    </section>

    <ConvergenceAnalysis key={isHistorical
      ? "history:" + state.historicalResult!.archive.id
      : "live:" + result.experiment.timestamp}
      selectedRun={selectedRun} runs={runs}/>
    <EngineeringResultsPanel selectedRun={selectedRun} bestRunId={result.best_run.id} readOnly={isHistorical}/>
  </section>;
}
