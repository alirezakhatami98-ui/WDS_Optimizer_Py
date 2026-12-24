import { useEffect, useMemo, useRef, useState } from "react";
import rendererScriptUrl from "../../../src/wds_optimizer/app/static/network_map_renderer.js?url";
import rendererStylesUrl from "../../../src/wds_optimizer/app/static/network_map_renderer.css?url";
import "./NetworkMapPanel.css";

type MapMode = "preview" | "pressure" | "velocity" | "diameter";
type MapPayload = {
  schema_version: number; model_revision: string; view_revision: string;
  coordinate_space: "model_xy"; units: Record<string, string>; run_label: string;
  visualization: Record<string, unknown>; diagnostics: unknown[];
  nodes: Array<Record<string, unknown>>; links: Array<Record<string, unknown>>;
};
type MapInstance = { destroy: () => void };
type RendererApi = { mount: (root: Element, payload: MapPayload) => MapInstance; validatePayload: (payload: MapPayload) => unknown };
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
        .network-map-host .wds-map__workspace{flex:1;min-height:0;grid-template-columns:minmax(0,1fr) 230px}
        .network-map-host .wds-map__canvas,.network-map-host .wds-map__svg{min-height:0;height:100%}
        .network-map-host .wds-map__inspector{max-height:none;min-width:0;background:#fff}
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

export default function NetworkMapPanel() {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [mode, setMode] = useState<MapMode>("preview");
  const [error, setError] = useState<string | null>(null);
  const payload = useMemo<MapPayload>(() => ({ ...BASE_PAYLOAD, visualization: MODES[mode] }), [mode]);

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
      instance = renderer.mount(root, payload);
    }).catch((cause: unknown) => {
      if (!disposed) setError(cause instanceof Error ? cause.message : "The network map could not be initialized.");
    });
    return () => { disposed = true; instance?.destroy(); root.replaceChildren(); };
  }, [payload]);

  return <section className="network-map-panel">
    <div className="network-map-modebar">
      <span>DEMONSTRATION DATA</span>
      <div role="group" aria-label="Network map visualization mode">
        {MODE_LABELS.map(item => <button key={item.value} type="button" className={mode === item.value ? "active" : ""} aria-pressed={mode === item.value} onClick={() => setMode(item.value)}>{item.label}</button>)}
      </div>
    </div>
    <div className="network-map-host" ref={rootRef}/>
    {error && <div className="network-map-error" role="alert">{error}</div>}
  </section>;
}
