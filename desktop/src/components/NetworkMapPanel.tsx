import { useEffect, useMemo, useRef, useState } from "react";
import rendererScriptUrl from "../../../src/wds_optimizer/app/static/network_map_renderer.js?url";
import rendererStylesUrl from "../../../src/wds_optimizer/app/static/network_map_renderer.css?url";
import { useAppState } from "../state/AppState";
import { mapResultAttribution } from "./engineeringResults.mjs";
import type { NetworkElementSelection } from "../network/networkTypes";
import "./NetworkMapPanel.css";

type MapMode = "preview" | "pressure" | "velocity" | "diameter";
type MapPayload = {
  schema_version: number; model_revision: string; view_revision: string;
  coordinate_space: "model_xy"; units: Record<string, string>; run_label: string | null;
  visualization: Record<string, unknown>; diagnostics: unknown[];
  nodes: Array<Record<string, unknown>>; links: Array<Record<string, unknown>>;
};
type MapInstance = {
  destroy: () => void;
  setSelection: (kind: "node" | "link", id: string) => boolean;
  focusSelection: (kind: "node" | "link", id: string) => boolean;
  clearSelection: () => void;
};
type RendererApi = {
  mount: (root: Element, payload: MapPayload, options?: { onSelection?: (selection: NetworkElementSelection | null) => void }) => MapInstance;
  validatePayload: (payload: MapPayload) => unknown;
};
declare global { interface Window { WDSNetworkMap?: RendererApi } }

let rendererPromise: Promise<void> | null = null;
let stylesPromise: Promise<void> | null = null;

function loadRenderer(): Promise<void> {
  if (window.WDSNetworkMap) return Promise.resolve();
  if (!rendererPromise) rendererPromise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = rendererScriptUrl; script.async = true;
    script.onload = () => resolve();
    script.onerror = () => { rendererPromise = null; reject(new Error("The local network-map renderer could not be loaded.")); };
    document.head.append(script);
  });
  return rendererPromise;
}

function loadRendererStyles(): Promise<void> {
  if (document.querySelector('link[data-wds-network-map-styles]')) return stylesPromise ?? Promise.resolve();
  if (!stylesPromise) stylesPromise = new Promise((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet"; link.href = rendererStylesUrl; link.dataset.wdsNetworkMapStyles = "true";
    link.onload = () => {
      const overrides = document.createElement("style");
      overrides.dataset.wdsNetworkMapOverrides = "true";
      overrides.textContent = `
        .network-map-host .wds-map{height:100%;display:flex;flex-direction:column;border-color:#293646;border-radius:6px}
        .network-map-host .wds-map__workspace{flex:1;min-height:0;grid-template-columns:minmax(0,1fr)}
        .network-map-host .wds-map__canvas,.network-map-host .wds-map__svg{min-height:0;height:100%}
        .network-map-host .wds-map__inspector{display:none}
        .network-map-host .wds-map__toolbar{gap:10px;padding:9px 12px}
        .network-map-host .wds-map__legend{padding:7px 12px}
        .network-map-host .wds-map__footer{padding:6px 12px}
        @media(max-width:760px){.network-map-host .wds-map__workspace{grid-template-columns:minmax(0,1fr)}.network-map-host .wds-map__inspector{border-left:0;border-top:1px solid #e3e9ef;max-height:180px}}
      `;
      document.head.append(overrides); resolve();
    };
    link.onerror = () => { stylesPromise = null; link.remove(); reject(new Error("The local network-map stylesheet could not be loaded.")); };
    document.head.append(link);
  });
  return stylesPromise;
}

const BASE_PAYLOAD: Omit<MapPayload, "visualization"> = {
  schema_version: 1, model_revision: "desktop-demo-model", view_revision: "desktop-demo-view",
  coordinate_space: "model_xy",
  units: { LengthUnit: "m", DiameterUnit: "mm", PressureUnit: "m", VelocityUnit: "m/s" },
  run_label: "Desktop renderer demonstration", diagnostics: [],
  nodes: [
    { id: "R1", kind: "reservoir", label: "R1", x: 0, y: 0, model: { base_head: { value: 120, unit: "m", status: "available" } }, run: {} },
    { id: "J1", kind: "junction", label: "J1", x: 90, y: 15, model: { elevation: { value: 35, unit: "m", status: "available" }, base_demand: { value: 0.012, unit: "m^3/s", status: "available" } }, run: { pressure: { value: 62.4, unit: "m", status: "available" } } },
    { id: "J2", kind: "junction", label: "J2", x: 180, y: 65, model: { elevation: { value: 38, unit: "m", status: "available" }, base_demand: { value: 0.009, unit: "m^3/s", status: "available" } }, run: { pressure: { value: 58.1, unit: "m", status: "available" } } },
    { id: "T1", kind: "tank", label: "T1", x: 265, y: -5, model: { elevation: { value: 28, unit: "m", status: "available" }, diameter: { value: 30000, unit: "mm", status: "available" } }, run: {} },
  ],
  links: [
    { id: "P1", kind: "pipe", label: "P1", source: "R1", target: "J1", geometry: [[0, 0], [35, 0], [55, 12], [90, 15]], model: { length: { value: 92, unit: "m", status: "available" }, configured_diameter: { value: 200, unit: "mm", status: "available" }, roughness: { value: 120, status: "available" }, minor_loss: { value: 0, status: "available" }, initial_status: "Open", design_status: "variable" }, run: { velocity: { value: 0.8, unit: "m/s", status: "available" }, solution_diameter: { value: 200, unit: "mm", status: "available" } } },
    { id: "P2", kind: "pipe", label: "P2", source: "J1", target: "J2", geometry: [[90, 15], [120, 45], [150, 50], [180, 65]], model: { length: { value: 105, unit: "m", status: "available" }, configured_diameter: { value: 150, unit: "mm", status: "available" }, roughness: { value: 110, status: "available" }, minor_loss: { value: 0, status: "available" }, initial_status: "Open", design_status: "fixed" }, run: { velocity: { value: 1.1, unit: "m/s", status: "available" }, solution_diameter: { value: 150, unit: "mm", status: "available" } } },
    { id: "P3", kind: "pipe", label: "P3", source: "J2", target: "T1", geometry: [[180, 65], [220, 30], [265, -5]], model: { length: { value: 110, unit: "m", status: "available" }, configured_diameter: { value: 250, unit: "mm", status: "available" }, roughness: { value: 120, status: "available" }, minor_loss: { value: 0, status: "available" }, initial_status: "Open", design_status: "variable" }, run: { velocity: { value: 0.6, unit: "m/s", status: "available" }, solution_diameter: { value: 250, unit: "mm", status: "available" } } },
  ],
};

const MODES: Record<MapMode, Record<string, unknown>> = {
  preview: { mode: "preview", variable: null, unit: null, color_scale: null, color_domain: null, constraints: { pmin: null, pmax: null, vmin: null, vmax: null } },
  pressure: { mode: "pressure", variable: "pressure", unit: "m", color_scale: "RdYlGn_r", color_domain: [0, 80], constraints: { pmin: { value: 20, unit: "m" }, pmax: { value: 70, unit: "m" }, vmin: null, vmax: null } },
  velocity: { mode: "velocity", variable: "velocity", unit: "m/s", color_scale: "RdYlGn_r", color_domain: [0, 2], constraints: { pmin: null, pmax: null, vmin: { value: 0.2, unit: "m/s" }, vmax: { value: 1.5, unit: "m/s" } } },
  diameter: { mode: "diameter", variable: "diameter", unit: "mm", color_scale: "Viridis", color_domain: [100, 300], constraints: { pmin: null, pmax: null, vmin: null, vmax: null } },
};
const MODE_LABELS: Array<{ value: MapMode; label: string }> = [
  { value: "preview", label: "Preview" }, { value: "pressure", label: "Pressure" },
  { value: "velocity", label: "Velocity" }, { value: "diameter", label: "Diameter" },
];

function nestedValue(item: Record<string, unknown>, parent: string, key: string): number | null {
  const group = item[parent];
  if (!group || typeof group !== "object") return null;
  const value = (group as Record<string, unknown>)[key];
  if (!value || typeof value !== "object") return null;
  const number = (value as Record<string, unknown>).value;
  return typeof number === "number" && Number.isFinite(number) ? number : null;
}

function valuesFor(payload: MapPayload, mode: MapMode): number[] {
  const values = mode === "pressure"
    ? payload.nodes.map(item => nestedValue(item, "run", "pressure"))
    : mode === "velocity"
      ? payload.links.map(item => nestedValue(item, "run", "velocity"))
      : payload.links.map(item => nestedValue(item, "run", "solution_diameter"));
  return values.filter((value): value is number => value !== null);
}

function modePayload(payload: MapPayload, mode: MapMode): MapPayload {
  if (mode === "preview") {
    return { ...payload, visualization: {
      mode: "preview", variable: null, unit: null, color_scale: null,
      color_domain: null,
      constraints: { pmin: null, pmax: null, vmin: null, vmax: null },
      missing_value_style: "neutral",
    }};
  }

  const values = valuesFor(payload, mode);
  const low = values.length ? values.reduce((minimum, value) => Math.min(minimum, value), Infinity) : 0;
  const high = values.length ? values.reduce((maximum, value) => Math.max(maximum, value), -Infinity) : 1;
  const unit = mode === "pressure" ? payload.units.PressureUnit
    : mode === "velocity" ? payload.units.VelocityUnit : payload.units.DiameterUnit;
  const previous = payload.visualization.constraints;
  const constraints = previous && typeof previous === "object"
    ? previous as Record<string, unknown>
    : { pmin: null, pmax: null, vmin: null, vmax: null };
  let colorScale: string | null = null;
  let colorDomain: number[] | null = null;

  if (mode === "diameter") {
    colorScale = "Viridis";
    colorDomain = [low, high <= low ? low + 1 : high];
  } else {
    const lowerKey = mode === "pressure" ? "pmin" : "vmin";
    const upperKey = mode === "pressure" ? "pmax" : "vmax";
    const lower = constraints[lowerKey] as { value?: number } | null;
    const upper = constraints[upperKey] as { value?: number } | null;
    if (lower && upper && typeof lower.value === "number" && typeof upper.value === "number") {
      colorScale = "RdYlGn_r";
      colorDomain = [0, 1];
    } else if (lower && typeof lower.value === "number") {
      colorScale = "RdYlGn";
      colorDomain = [Math.min(low, lower.value), Math.max(high, lower.value * 2, lower.value + 1)];
    } else if (upper && typeof upper.value === "number") {
      colorScale = "RdYlGn_r";
      colorDomain = [mode === "velocity" ? 0 : Math.min(0, low), Math.max(high, upper.value)];
    } else {
      colorDomain = [low, high <= low ? low + 1 : high];
    }
  }

  return { ...payload, visualization: {
    ...payload.visualization,
    mode,
    variable: mode,
    unit,
    color_scale: colorScale,
    color_domain: colorDomain,
    constraints,
    missing_value_style: "neutral",
  }};
}

export default function NetworkMapPanel() {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const { state, dispatch } = useAppState();
  const [mode, setMode] = useState<MapMode>("preview");
  const [error, setError] = useState<string | null>(null);
  const instanceRef = useRef<MapInstance | null>(null);
  const selected = state.network.selection;
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const serverPayload = (state.network.summary?.mapPayload ?? null) as MapPayload | null;
  const optimizationResult = state.optimization.result;
  const mapAttribution = optimizationResult
    ? mapResultAttribution(state.optimization.selectedResultRunId, optimizationResult.best_run.id)
    : null;

  useEffect(() => {
    setMode("preview");
  }, [state.network.summary?.path]);

  const payload = useMemo<MapPayload>(() => {
    const source = serverPayload ?? { ...BASE_PAYLOAD, visualization: MODES.preview };
    return serverPayload ? modePayload(source, mode) : { ...source, visualization: MODES[mode] };
  }, [serverPayload, mode]);

  useEffect(() => {
    let disposed = false; let instance: MapInstance | null = null;
    const root = rootRef.current;
    if (!root) return;
    setError(null);
    void Promise.all([loadRenderer(), loadRendererStyles()]).then(() => {
      if (disposed || !rootRef.current) return;
      const renderer = window.WDSNetworkMap;
      if (!renderer) throw new Error("The network-map renderer did not expose its API.");
      renderer.validatePayload(payload);
      instance = renderer.mount(root, payload, {
        onSelection: selection => {
          if (serverPayload) dispatch({ type: "network/selection-changed", selection });
        },
      });
      instanceRef.current = instance;
      const currentSelection = selectedRef.current;
      if (currentSelection && instance.setSelection(currentSelection.kind, currentSelection.id)) instance.focusSelection(currentSelection.kind, currentSelection.id);
    }).catch((cause: unknown) => {
      if (!disposed) setError(cause instanceof Error ? cause.message : "The network map could not be initialized.");
    });
    return () => {
      disposed = true;
      if (instanceRef.current === instance) instanceRef.current = null;
      instance?.destroy();
      root.replaceChildren();
    };
  }, [payload, serverPayload, dispatch]);

  useEffect(() => {
    const instance = instanceRef.current;
    if (!instance) return;
    if (selected) {
      // Inventory-only elements have no drawable geometry. Do not leave an
      // unrelated previous map element highlighted when one is selected.
      if (instance.setSelection(selected.kind, selected.id)) instance.focusSelection(selected.kind, selected.id);
      else instance.clearSelection();
    } else instance.clearSelection();
  }, [selected]);

  return <section className="network-map-panel">
    <div className="network-map-modebar">
      <span>{serverPayload ? "LIVE PYTHON DATA" : "DEMONSTRATION DATA"}</span>
      <div role="group" aria-label="Network map visualization mode">
        {MODE_LABELS.map(item => <button key={item.value} type="button" className={mode === item.value ? "active" : ""} aria-pressed={mode === item.value} onClick={() => setMode(item.value)}>{item.label}</button>)}
      </div>
    </div>
    {serverPayload && optimizationResult && <div className="network-map-result-attribution">
      <strong>Map data: experiment best</strong>
      <span>{optimizationResult.best_run.algorithm} · Run {optimizationResult.best_run.run_index}</span>
      {mapAttribution === "experiment-best-only" && <span>{state.optimization.selectedResultRunId ? "Selected run is different; map values remain attributed to the experiment-best run." : "No run is selected; map values remain attributed to the experiment-best run."}</span>}
    </div>}
    <div className="network-map-host" ref={rootRef}/>
    {error && <div className="network-map-error" role="alert">{error}</div>}
  </section>;
}
