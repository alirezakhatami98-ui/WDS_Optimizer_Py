import { useCallback, useRef, useState } from "react";
import { DockviewReact, type DockviewApi, type DockviewReadyEvent, type IDockviewPanelProps } from "dockview-react";
import CodeEditor from "./components/CodeEditor";
import "dockview-react/dist/styles/dockview.css";

const STORAGE_KEY = "wds.desktop.workspace.v1";
const VERSION = 1;

const SAMPLE_PYTHON = `from __future__ import annotations

from typing import Any


def run(problem: Any, config: dict[str, Any]) -> dict[str, Any]:
    """Example user algorithm entry point for the WDS Optimizer."""
    population_size = int(config.get("population_size", 20))
    max_generations = int(config.get("max_generations", 50))

    # Replace this demonstration body with your optimization algorithm.
    best_cost = float("inf")
    for generation in range(max_generations):
        print(f"Generation {generation + 1}/{max_generations}")
        # Evaluate candidate solutions through the supported WDS API.
        best_cost = min(best_cost, float(population_size + generation))

    return {"best_cost": best_cost}
`;

function ProjectPanel(_props: IDockviewPanelProps) {
  return <section className="panel-content"><div className="eyebrow">PROJECT</div><h2>Water network project</h2><p className="muted">Project navigation will connect to existing Python services in a later milestone.</p><div className="tree-item active">▦ &nbsp; Current project</div><div className="tree-item">◇ &nbsp; Network model</div><div className="tree-item">⌁ &nbsp; Optimization runs</div><div className="tree-item">ƒ &nbsp; Algorithms</div></section>;
}

function EditorPanel(_props: IDockviewPanelProps) {
  const [code, setCode] = useState(SAMPLE_PYTHON);
  return <section className="editor-panel">
    <div className="editor-toolbar"><div><span className="eyebrow">PYTHON EDITOR</span><strong>sample_algorithm.py</strong></div><span className="editor-file-state">Demonstration file · not saved</span></div>
    <div className="editor-body"><CodeEditor value={code} onChange={setCode}/></div>
    <div className="editor-footer"><span>Python 3 · UTF-8</span><span>{code.split("\n").length} lines</span><span>Local editor preview</span></div>
  </section>;
}

function InspectorPanel(_props: IDockviewPanelProps) {
  return <section className="panel-content"><div className="eyebrow">INSPECTOR</div><h2>Properties</h2><p className="muted">Select a project item or map element to inspect its properties.</p><div className="empty">◎<span>No selection</span></div></section>;
}

const components = { project: ProjectPanel, editor: EditorPanel, inspector: InspectorPanel };

function addDefaultPanels(api: DockviewApi) {
  api.addPanel({ id:"project-explorer", component:"project", title:"Project", minimumWidth:190, initialWidth:230 });
  api.addPanel({ id:"python-editor", component:"editor", title:"sample_algorithm.py", position:{ referencePanel:"project-explorer", direction:"right" }, minimumWidth:480 });
  api.addPanel({ id:"inspector", component:"inspector", title:"Inspector", position:{ referencePanel:"python-editor", direction:"right" }, minimumWidth:220, initialWidth:270 });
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
    <footer className="statusbar"><span>WDS OPTIMIZER</span><span>PoC · M2</span><span className="local"><i/>Local workspace</span></footer>
  </main>;
}
