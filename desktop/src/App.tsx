import { useCallback, useRef, useState } from "react";
import { DockviewReact, type DockviewApi, type DockviewReadyEvent, type IDockviewPanelProps } from "dockview-react";
import "dockview-react/dist/styles/dockview.css";

const STORAGE_KEY = "wds.desktop.workspace.v1";
const VERSION = 1;

function ProjectPanel(_props: IDockviewPanelProps) {
  return <section className="panel-content"><div className="eyebrow">PROJECT</div><h2>Water network project</h2><p className="muted">Project navigation will connect to existing Python services in a later milestone.</p><div className="tree-item active">▦ &nbsp; Current project</div><div className="tree-item">◇ &nbsp; Network model</div><div className="tree-item">⌁ &nbsp; Optimization runs</div></section>;
}
function WorkspacePanel(_props: IDockviewPanelProps) {
  return <section className="panel-content welcome"><div className="eyebrow">WORKSPACE</div><div className="mark">WDS</div><h1>WDS Optimizer</h1><p className="muted">Desktop application proof of concept</p><div className="status"><i/>Desktop shell is running</div><p className="hint">Drag tabs to rearrange panels. Drop a tab on an edge to split the workspace. Your layout is saved automatically on this device.</p></section>;
}
function InspectorPanel(_props: IDockviewPanelProps) {
  return <section className="panel-content"><div className="eyebrow">INSPECTOR</div><h2>Properties</h2><p className="muted">Select a project item or map element to inspect its properties.</p><div className="empty">◎<span>No selection</span></div></section>;
}
const components = { project: ProjectPanel, workspace: WorkspacePanel, inspector: InspectorPanel };

function addDefaultPanels(api: DockviewApi) {
  api.addPanel({ id:"project-explorer", component:"project", title:"Project", minimumWidth:190, initialWidth:230 });
  api.addPanel({ id:"main-workspace", component:"workspace", title:"Workspace", position:{ referencePanel:"project-explorer", direction:"right" }, minimumWidth:420 });
  api.addPanel({ id:"inspector", component:"inspector", title:"Inspector", position:{ referencePanel:"main-workspace", direction:"right" }, minimumWidth:220, initialWidth:270 });
}
function loadLayout(): {version:number; layout: ReturnType<DockviewApi["toJSON"]>} | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (typeof value !== "object" || value === null || !("version" in value) || value.version !== VERSION || !("layout" in value) || typeof value.layout !== "object" || value.layout === null) return null;
    return value as {version:number; layout: ReturnType<DockviewApi["toJSON"]>};
  } catch { return null; }
}
export default function App() {
  const apiRef = useRef<DockviewApi | null>(null);
  const [saveStatus, setSaveStatus] = useState("Initializing workspace");
  const save = useCallback((api: DockviewApi) => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({version:VERSION, layout:api.toJSON()}));
      setSaveStatus("Layout saved locally");
    } catch { setSaveStatus("Layout could not be saved"); }
  }, []);
  const onReady = useCallback((event: DockviewReadyEvent) => {
    const api = event.api;
    apiRef.current = api;
    const saved = loadLayout();
    let restored = false;
    if (saved) {
      try { api.fromJSON(saved.layout); restored = api.panels.length > 0; }
      catch { localStorage.removeItem(STORAGE_KEY); }
    }
    if (!restored) addDefaultPanels(api);
    api.onDidLayoutChange(() => save(api));
    save(api);
  }, [save]);
  const reset = useCallback(() => {
    const api = apiRef.current;
    if (!api) return;
    api.clear();
    addDefaultPanels(api);
    save(api);
  }, [save]);
  return <main className="shell">
    <header className="titlebar"><div className="brand"><div className="brand-mark">W</div><div><b>WDS Optimizer</b><small>DESKTOP PROTOTYPE</small></div></div><div className="title-center">Engineering workspace</div><div className="actions"><span>{saveStatus}</span><button onClick={reset}>Reset layout</button></div></header>
    <div className="dock-frame"><DockviewReact className="dockview-theme-abyss" components={components} dndStrategy="pointer" onReady={onReady}/></div>
    <footer className="statusbar"><span>WDS OPTIMIZER</span><span>PoC · M1</span><span className="local"><i/>Local workspace</span></footer>
  </main>;
}