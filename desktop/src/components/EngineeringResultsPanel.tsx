import { useState } from "react";
import { useAppState, type OptimizationRunResult, type ResultMeasurement } from "../state/AppState";
import type { NetworkMapPayload, NetworkElementSelection } from "../network/networkTypes";
import { alignResultRows, hydraulicsBelongToSelectedRun, measurementStatusLabel } from "./engineeringResults.mjs";

function displayNumber(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: 4 })
    : "—";
}


type EngineeringRow = {
  id: string;
  cells: string[];
  selectable: boolean;
  selection: NetworkElementSelection;
};

function EngineeringTable({ title, headers, rows, activeSelection, onSelect, readOnly = false }: {
  title: string;
  headers: string[];
  rows: EngineeringRow[];
  activeSelection: NetworkElementSelection | null;
  onSelect: (selection: NetworkElementSelection) => void;
  readOnly?: boolean;
}) {
  const [visibleCount, setVisibleCount] = useState(100);
  const visibleRows = rows.slice(0, visibleCount);
  return <section className="engineering-table-section">
    <div className="engineering-table-heading">
      <h4>{title}</h4>
      <span>{rows.length.toLocaleString()} records</span>
    </div>
    {rows.length === 0 ? <p className="engineering-empty">No records were supplied for this result.</p> : <>
      <div className="engineering-table-wrap">
        <table className="engineering-table">
          <thead><tr>{headers.map(header => <th key={header}>{header}</th>)}</tr></thead>
          <tbody>
            {visibleRows.map(row => {
              const selected = activeSelection?.kind === row.selection.kind && activeSelection.id === row.id;
              return <tr key={row.id} className={selected ? "selected" : ""}>
                {row.cells.map((cell, index) => <td key={index}>
                  {index === 0 && row.selectable && !readOnly
                    ? <button type="button" className="engineering-element-select" aria-pressed={selected}
                        onClick={() => onSelect(row.selection)}>{cell}</button>
                    : cell}
                </td>)}
              </tr>;
            })}
          </tbody>
        </table>
      </div>
      {visibleCount < rows.length && <button type="button" className="engineering-show-more"
        onClick={() => setVisibleCount(count => Math.min(rows.length, count + 100))}>
        Show {Math.min(100, rows.length - visibleCount)} more ({(rows.length - visibleCount).toLocaleString()} remaining)
      </button>}
    </>}
  </section>;
}

function unavailableRows(values: readonly ResultMeasurement[], validIds: ReadonlySet<string>, unit: string, kind: "node" | "link"): EngineeringRow[] {
  return alignResultRows(values, validIds).map(item => ({
    id: item.id,
    cells: [item.id, displayNumber(item.value), unit || "—", measurementStatusLabel(item.status, item.value)],
    selectable: item.selectable,
    selection: { kind, id: item.id },
  }));
}

export default function EngineeringResultsPanel({ selectedRun, bestRunId, readOnly = false }: {
  selectedRun: OptimizationRunResult | null;
  bestRunId: string;
  readOnly?: boolean;
}) {
  const { state, dispatch } = useAppState();
  const result = state.historicalResult?.result ?? state.optimization.result;
  const mapPayload = state.network.summary?.mapPayload as unknown as NetworkMapPayload | null;
  const pipeIds = new Set(mapPayload?.inventory.links.map(pipe => pipe.id) ?? state.network.summary?.pipeIds ?? []);
  const junctionIds = new Set(mapPayload?.inventory.nodes.filter(node => node.kind === "junction").map(node => node.id) ?? []);
  const select = (selection: NetworkElementSelection) => {
    if (!readOnly) dispatch({ type: "network/selection-changed", selection });
  };

  if (!result || !selectedRun) return <section className="results-engineering">
    <div className="results-section-heading"><div><h3>Engineering results</h3><span>Design and hydraulic inspection</span></div></div>
    <p className="results-note">Select a recorded run to inspect its engineering output.</p>
  </section>;

  const designRows = selectedRun.design.status === "available"
    ? alignResultRows(selectedRun.design.pipes, pipeIds).map(item => ({
        id: item.id,
        cells: [
          item.id,
          displayNumber(item.value),
          item.unit || "—",
          item.design_status === "fixed" ? "Fixed" : "Variable",
          measurementStatusLabel(item.status, item.value),
        ],
        selectable: item.selectable,
        selection: { kind: "link" as const, id: item.id },
      }))
    : [];

  const hydraulics = result.hydraulics;
  const hydraulicsRunMatches = selectedRun.id === hydraulics.run_id;
  const hydraulicsMatch = hydraulicsBelongToSelectedRun(selectedRun.id, hydraulics.run_id, hydraulics.status);
  const pressureRows = hydraulicsMatch && hydraulics.pressure.status === "available"
    ? unavailableRows(hydraulics.pressure.values, junctionIds, hydraulics.pressure.unit, "node")
    : [];
  const velocityRows = hydraulicsMatch && hydraulics.velocity.status === "available"
    ? unavailableRows(hydraulics.velocity.values, pipeIds, hydraulics.velocity.unit, "link")
    : [];
  const constraints = Object.entries(result.experiment.constraints);

  return <section className="results-engineering">
    <div className="results-section-heading"><div><h3>Engineering results</h3>
      <span>{selectedRun.algorithm} · Run {selectedRun.run_index} · {selectedRun.id}</span></div>
      <span>{selectedRun.id === bestRunId ? "Selected experiment-best run" : "Selected alternate run"}</span>
    </div>

    <section className="engineering-table-section">
      <div className="engineering-table-heading"><h4>Optimization constraints</h4><span>Experiment configuration</span></div>
      <div className="engineering-constraints">
        {constraints.map(([key, item]) => <div key={key}>
          <span>{key.replaceAll("_", " ")}</span>
          <strong>{item.enabled ? displayNumber(item.value) + (item.unit ? " " + item.unit : "") : "Disabled"}</strong>
        </div>)}
        {constraints.length === 0 && <p className="engineering-empty">No constraint metadata was recorded.</p>}
        <div><span>Constraint policy</span><strong>{result.experiment.constraint_policy || "—"}</strong></div>
        <div><span>Design diameter unit</span><strong>{selectedRun.design.pipes[0]?.unit || state.network.summary?.units?.DiameterUnit || "—"}</strong></div>
        <div><span>Pressure unit</span><strong>{hydraulics.pressure.unit || state.network.summary?.units?.PressureUnit || "—"}</strong></div>
        <div><span>Velocity unit</span><strong>{hydraulics.velocity.unit || state.network.summary?.units?.VelocityUnit || "—"}</strong></div>
      </div>
    </section>

    {selectedRun.design.status === "available"
      ? <EngineeringTable title="Pipe design" headers={["Pipe ID", "Selected diameter", "Unit", "Type", "Value status"]}
          rows={designRows} activeSelection={readOnly ? null : state.network.selection} onSelect={select} readOnly={readOnly}/>
      : <p className="engineering-empty">Pipe design data is unavailable for this run.</p>}

    <section className="engineering-hydraulics">
      <div className="engineering-table-heading"><h4>Hydraulic results</h4>
        <span>{hydraulicsRunMatches ? (hydraulics.converged ? "Solver converged" : "Solver did not converge") : "Not available for selected run"}</span>
      </div>
      {!hydraulicsRunMatches ? <p className="results-note">
        Hydraulic pressure and velocity arrays are recorded for the experiment-best run only
        ({result.best_run.algorithm} · Run {result.best_run.run_index}). They are not shown as data for this alternate run.
      </p> : !hydraulicsMatch ? <p className="engineering-empty">Hydraulic arrays are unavailable for this experiment-best run.</p> : <>
        {!hydraulics.converged && <p className="results-note">The hydraulic solver did not converge. Any values shown below retain their source status and must not be interpreted as a converged hydraulic solution.</p>}
        {hydraulics.pressure.status === "available"
          ? <EngineeringTable title={`Junction pressure · ${hydraulics.pressure.unit || "unit unavailable"}`}
              headers={["Junction ID", "Pressure", "Unit", "Value status"]} rows={pressureRows}
              activeSelection={state.network.selection} onSelect={select} readOnly={readOnly}/>
          : <p className="engineering-empty">Junction pressure data is unavailable.</p>}
        {hydraulics.velocity.status === "available"
          ? <EngineeringTable title={`Pipe velocity · ${hydraulics.velocity.unit || "unit unavailable"}`}
              headers={["Pipe ID", "Velocity", "Unit", "Value status"]} rows={velocityRows}
              activeSelection={state.network.selection} onSelect={select} readOnly={readOnly}/>
          : <p className="engineering-empty">Pipe velocity data is unavailable.</p>}
      </>}
    </section>
  </section>;
}
