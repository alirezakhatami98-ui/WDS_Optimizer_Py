/**
 * Preserve every result row and its source order while marking whether its
 * element identity exists in the currently loaded network inventory.
 * @template {{ id: string }} T
 * @param {readonly T[]} rows
 * @param {ReadonlySet<string>} availableIds
 * @returns {(T & { selectable: boolean })[]}
 */
export function alignResultRows(rows, availableIds) {
  return rows.map(row => ({ ...row, selectable: availableIds.has(row.id) }));
}

/**
 * Hydraulic arrays currently belong to the experiment-best run only.
 * Never expose them as selected-run data for an alternate run.
 * @param {string} selectedRunId
 * @param {string} hydraulicRunId
 * @param {"available" | "unavailable"} status
 */
export function hydraulicsBelongToSelectedRun(selectedRunId, hydraulicRunId, status) {
  return status === "available" && selectedRunId === hydraulicRunId;
}

/**
 * Map values are sourced from the experiment-best result payload.
 * @param {string | null} selectedRunId
 * @param {string} bestRunId
 * @returns {"selected-best" | "experiment-best-only"}
 */
export function mapResultAttribution(selectedRunId, bestRunId) {
  return selectedRunId === bestRunId ? "selected-best" : "experiment-best-only";
}
