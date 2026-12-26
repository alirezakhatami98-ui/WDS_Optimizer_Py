export function alignResultRows<T extends { id: string }>(
  rows: readonly T[],
  availableIds: ReadonlySet<string>,
): (T & { selectable: boolean })[];
export function hydraulicsBelongToSelectedRun(
  selectedRunId: string,
  hydraulicRunId: string,
  status: "available" | "unavailable",
): boolean;
export function mapResultAttribution(
  selectedRunId: string | null,
  bestRunId: string,
): "selected-best" | "experiment-best-only";
export function measurementStatusLabel(
  status: "available" | "missing" | "invalid",
  value: number | null,
): "Available" | "Missing" | "Invalid";
