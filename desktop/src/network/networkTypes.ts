export type NetworkElementKind = "node" | "link";

export type NetworkElementSelection = {
  kind: NetworkElementKind;
  id: string;
};

export type NetworkMeasure = {
  value: number | null;
  unit?: string | null;
  status: string;
  category_count?: number;
};

export type NetworkNode = {
  id: string;
  kind: "junction" | "reservoir" | "tank";
  label: string;
  x: number;
  y: number;
  model: Record<string, unknown>;
  run: Record<string, unknown>;
};

export type NetworkLink = {
  id: string;
  kind: "pipe";
  label: string;
  source: string;
  target: string;
  geometry: number[][];
  model: Record<string, unknown>;
  run: Record<string, unknown>;
};

export type NetworkInventoryNode = {
  id: string;
  kind: "junction" | "reservoir" | "tank";
  label: string;
  coordinates: [number, number] | null;
  model: Record<string, unknown>;
  run: Record<string, unknown>;
};

export type NetworkInventoryLink = {
  id: string;
  kind: "pipe";
  label: string;
  source: string;
  target: string;
  geometry: number[][] | null;
  model: Record<string, unknown>;
  run: Record<string, unknown>;
};

export type NetworkInventory = {
  nodes: NetworkInventoryNode[];
  links: NetworkInventoryLink[];
};

export type NetworkMapPayload = {
  schema_version: number;
  model_revision: string;
  view_revision: string;
  coordinate_space: "model_xy";
  units: Record<string, string>;
  run_label: string | null;
  visualization: Record<string, unknown>;
  diagnostics: unknown[];
  nodes: NetworkNode[];
  links: NetworkLink[];
  inventory: NetworkInventory;
};

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function formatNetworkValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (isRecord(value) && typeof value.status === "string") {
    if (value.status === "available" && typeof value.value === "number") {
      const unit = typeof value.unit === "string" ? ` ${value.unit}` : "";
      return new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(value.value) + unit;
    }
    if (value.status === "multiple_categories") {
      const count = typeof value.category_count === "number" ? value.category_count : 0;
      return count ? `${count} demand categories` : "Multiple categories";
    }
    if (value.status === "invalid") return "Invalid value";
    return "Not available";
  }
  if (typeof value === "number") {
    return Number.isFinite(value)
      ? new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(value)
      : "Invalid number";
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

export function findNetworkElement(
  payload: NetworkMapPayload | null,
  selection: NetworkElementSelection | null,
): NetworkInventoryNode | NetworkInventoryLink | null {
  if (!payload || !selection) return null;
  return selection.kind === "node"
    ? payload.inventory.nodes.find(item => item.id === selection.id) ?? null
    : payload.inventory.links.find(item => item.id === selection.id) ?? null;
}

export function networkElementTitle(
  element: NetworkInventoryNode | NetworkInventoryLink,
): string {
  if (element.kind === "pipe") return `Pipe · ${element.label}`;
  const labels = { junction: "Junction", reservoir: "Reservoir", tank: "Tank" };
  return `${labels[element.kind]} · ${element.label}`;
}
