import { lazy, Suspense, useCallback, useRef, useState } from "react";
import { DockviewReact, type DockviewApi, type DockviewReadyEvent, type IDockviewPanelProps } from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import { AppStateProvider } from "./state/AppState";
import { PythonEngineController } from "./components/PythonEngineController";

const CodeEditor = lazy(() => import("./components/CodeEditor"));
const NetworkMapPanel = lazy(() => import("./components/NetworkMapPanel"));
const NetworkExplorerPanel = lazy(() => import("./components/NetworkExplorerPanel"));
const NetworkInspectorPanel = lazy(() => import("./components/NetworkInspectorPanel"));
const PythonIntegrationPanel = lazy(() => import("./components/PythonIntegrationPanel"));
const OptimizationWorkspacePanel = lazy(() => import("./components/OptimizationWorkspacePanel"));
const ResultsAnalysisPanel = lazy(() => import("./components/ResultsAnalysisPanel"));
const HistoryPanel = lazy(() => import("./components/HistoryPanel"));
const AlgorithmManagerPanel = lazy(() => import("./components/AlgorithmManagerPanel"));
const SensitivityPlanPanel = lazy(() => import("./components/SensitivityPlanPanel"));
const STORAGE_KEY = "wds.desktop.workspace.v1";
const VERSION = 3;

const SAMPLE_PYTHON = `from math import sqrt


def calculate_example(value: float) -> float:
    """Illustrative Python example; this is not a WDS plugin template."""
    return sqrt(value)
`;

function ProjectPanel(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading Python integration…</div>}><PythonIntegrationPanel/></Suspense>;
}
function OptimizationPanel(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading optimization workspace…</div>}><OptimizationWorkspacePanel/></Suspense>;
}
function ResultsPanel(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading results & analysis…</div>}><ResultsAnalysisPanel/></Suspense>;
}
function History(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading experiment history…</div>}><HistoryPanel/></Suspense>;
}
function AlgorithmManager(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading Algorithm Manager…</div>}><AlgorithmManagerPanel/></Suspense>;
}
function SensitivityPlan(_props: IDockviewPanelProps) { return <Suspense fallback={<div className="panel-loading">Loading sensitivity plan…</div>}><SensitivityPlanPanel/></Suspense>; }
function EditorPanel(_props: IDockviewPanelProps) {
  const [code, setCode] = useState(SAMPLE_PYTHON);
  return <section className="editor-panel">
    <div className="editor-toolbar"><div><span className="eyebrow">PYTHON EDITOR</span><strong>sample_algorithm.py</strong></div><span className="editor-file-state">Demonstration file · not saved</span></div>
    <div className="editor-body"><Suspense fallback={<div className="editor-loading">Loading Python editor…</div>}><CodeEditor value={code} onChange={setCode}/></Suspense></div>
    <div className="editor-footer"><span>Python 3 · UTF-8</span><span>{code.split("\\n").length} lines</span><span>Local editor preview</span></div>
  </section>;
}
function MapPanel(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading network map…</div>}><NetworkMapPanel/></Suspense>;
}
function NetworkExplorer(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading network explorer…</div>}><NetworkExplorerPanel/></Suspense>;
}
function InspectorPanel(_props: IDockviewPanelProps) {
  return <Suspense fallback={<div className="panel-loading">Loading inspector…</div>}><NetworkInspectorPanel/></Suspense>;
}
const components = { project: ProjectPanel, editor: EditorPanel, map: MapPanel, inspector: InspectorPanel, networkExplorer: NetworkExplorer, optimization: OptimizationPanel, results: ResultsPanel, history: History, algorithmManager: AlgorithmManager, sensitivity: SensitivityPlan };
function addDefaultPanels(api: DockviewApi) {
  api.addPanel({ id:"project-explorer", component:"project", title:"Python Engine", minimumWidth:270, initialWidth:330 });
  api.addPanel({ id:"network-explorer", component:"networkExplorer", title:"Network Explorer", position:{ referencePanel:"project-explorer", direction:"below" }, minimumWidth:230, minimumHeight:180 });
  api.addPanel({ id:"python-editor", component:"editor", title:"sample_algorithm.py", position:{ referencePanel:"project-explorer", direction:"right" }, minimumWidth:420 });
  api.addPanel({ id:"network-map", component:"map", title:"Network Map", position:{ referencePanel:"python-editor", direction:"below" }, minimumWidth:420 });
  api.addPanel({ id:"inspector", component:"inspector", title:"Inspector", position:{ referencePanel:"python-editor", direction:"right" }, minimumWidth:220, initialWidth:270 });
  api.addPanel({ id:"optimization-workspace", component:"optimization", title:"Optimization Workspace", position:{ referencePanel:"network-map", direction:"below" }, minimumWidth:420, minimumHeight:240 });
  api.addPanel({ id:"results-analysis", component:"results", title:"Results & Analysis", position:{ referencePanel:"optimization-workspace", direction:"right" }, minimumWidth:460, minimumHeight:260 });
  api.addPanel({ id:"experiment-history", component:"history", title:"Experiment History", position:{ referencePanel:"project-explorer", direction:"right" }, minimumWidth:330, minimumHeight:240 });
  api.addPanel({ id:"algorithm-manager", component:"algorithmManager", title:"Algorithm Manager", position:{ referencePanel:"experiment-history", direction:"below" }, minimumWidth:330, minimumHeight:240 });
  api.addPanel({ id:"sensitivity-plan", component:"sensitivity", title:"Sensitivity Plan", position:{ referencePanel:"optimization-workspace", direction:"below" }, minimumWidth:520, minimumHeight:280 });
}
function loadLayout(): {version:number; layout: ReturnType<DockviewApi["toJSON"]>} | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (typeof value !== "object" || value === null || !("version" in value) || value.version !== VERSION || !("layout" in value) || typeof value.layout !== "object" || value.layout === null) return null;
    return value as {version:number; layout: ReturnType<DockviewApi["toJSON"]>};
  } catch { return null; }
}
function AppWorkspace() {
  const apiRef = useRef<DockviewApi | null>(null);
  const [saveStatus, setSaveStatus] = useState("Initializing workspace");
  const save = useCallback((api: DockviewApi) => {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify({version:VERSION, layout:api.toJSON()})); setSaveStatus("Layout saved locally"); }
    catch { setSaveStatus("Layout could not be saved"); }
  }, []);
  const onReady = useCallback((event: DockviewReadyEvent) => {
    const api = event.api; apiRef.current = api;
    const saved = loadLayout(); let restored = false;
    if (saved) { try { api.fromJSON(saved.layout); restored = api.panels.length > 0; } catch { localStorage.removeItem(STORAGE_KEY); } }
    if (!restored) addDefaultPanels(api);
    if (!api.panels.some(panel => panel.id === "network-explorer")) {
      api.addPanel({ id:"network-explorer", component:"networkExplorer", title:"Network Explorer", position:{ referencePanel:"project-explorer", direction:"below" }, minimumWidth:230, minimumHeight:180 });
    }
    if (!api.panels.some(panel => panel.id === "optimization-workspace")) {
      api.addPanel({ id:"optimization-workspace", component:"optimization", title:"Optimization Workspace", position:{ referencePanel:"network-map", direction:"below" }, minimumWidth:420, minimumHeight:240 });
    }
    if (!api.panels.some(panel => panel.id === "results-analysis")) {
      api.addPanel({ id:"results-analysis", component:"results", title:"Results & Analysis", position:{ referencePanel:"optimization-workspace", direction:"right" }, minimumWidth:460, minimumHeight:260 });
    }
    if (!api.panels.some(panel => panel.id === "experiment-history")) {
      api.addPanel({ id:"experiment-history", component:"history", title:"Experiment History", position:{ referencePanel:"project-explorer", direction:"right" }, minimumWidth:330, minimumHeight:240 });
    }
    if (!api.panels.some(panel => panel.id === "algorithm-manager")) {
      api.addPanel({ id:"algorithm-manager", component:"algorithmManager", title:"Algorithm Manager", position:{ referencePanel:"experiment-history", direction:"below" }, minimumWidth:330, minimumHeight:240 });
    }
    if (!api.panels.some(panel => panel.id === "sensitivity-plan")) {
      api.addPanel({ id:"sensitivity-plan", component:"sensitivity", title:"Sensitivity Plan", position:{ referencePanel:"optimization-workspace", direction:"below" }, minimumWidth:520, minimumHeight:280 });
    }
    api.onDidLayoutChange(() => save(api)); save(api);
  }, [save]);
  const reset = useCallback(() => {
    const api = apiRef.current; if (!api) return;
    api.clear(); addDefaultPanels(api); save(api);
  }, [save]);
  return <main className="shell">
    <header className="titlebar"><div className="brand"><div className="brand-mark">W</div><div><b>WDS Optimizer</b><small>DESKTOP PROTOTYPE</small></div></div><div className="title-center">Engineering workspace</div><div className="actions"><span>{saveStatus}</span><button onClick={reset}>Reset layout</button></div></header>
    <div className="dock-frame"><DockviewReact className="dockview-theme-abyss" components={components} dndStrategy="pointer" onReady={onReady}/></div>
    <footer className="statusbar"><span>WDS OPTIMIZER</span><span>PoC · M3</span><span className="local"><i/>Local workspace</span></footer>
  </main>;
}

export default function App() {
  return <AppStateProvider><PythonEngineController><AppWorkspace /></PythonEngineController></AppStateProvider>;
}
