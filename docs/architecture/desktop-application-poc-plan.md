# Desktop Application Proof of Concept Plan

**Status:** M1 and M2 verified by user; M3 implementation in progress. Editor decision: CodeMirror 6 (replacing the initial Monaco proposal).
**Work branch:** `feature/tauri-python-m3`
**Base branch:** `main`
**Primary target for the prototype:** Windows 10/11
**Decision rule:** Do not migrate the existing application until the prototype passes the acceptance gates in this document.

## 1. Purpose

WDS Optimizer has outgrown the interaction and layout constraints of its current Streamlit interface. The intended product is a professional desktop engineering application for water-distribution-system analysis and optimization. It must support complex workspaces, GIS-oriented visualization, custom Python algorithms, extensibility, and deployment in environments where network access may be restricted or prohibited.

This document records the purpose, proposed architecture, scope, constraints, and acceptance criteria for a small proof of concept (PoC). Its purpose is to test the riskiest architectural assumptions before committing to a full GUI migration.

The PoC is an experiment, not a production rewrite and not yet an irreversible commitment to Tauri.

## 2. Current assets to preserve

The prototype must build on the existing WDS codebase and preserve these boundaries:

- The scientific and hydraulic engine remains in Python.
- WNTR remains the Python-facing water-network modeling layer.
- Existing EPANET integration remains in place.
- The algorithm API v2 contract remains the supported algorithm boundary.
- Built-in algorithms, user-authored Python plugins, and the plugin manager remain Python responsibilities.
- The existing Plugin Host / Worker / Sandbox architecture remains responsible for isolated plugin execution.
- Existing sensitivity-analysis code and validated scientific workflows remain unchanged.
- The current standalone SVG network-map renderer is reused as-is where practical.
- The CLI and Python API remain usable independently of the desktop GUI.
- Streamlit remains available as the existing interface until a replacement has passed its acceptance criteria.

No scientific result, optimization behavior, hydraulic calculation, or plugin trust policy may change merely to accommodate the new GUI.

## 3. Proposed technology direction

The candidate desktop stack is:

| Layer | Candidate technology | Responsibility |
|---|---|---|
| Desktop shell | Tauri 2 | Native application window, packaging, controlled system integration, application lifecycle |
| Frontend | React + TypeScript | Workspace, views, forms, inspectors, dialogs, state and presentation |
| Docking workspace | Dockview (community/open-source package) | Dockable, movable, resizable and tabbed panels; persisted workspace layout |
| Code editor | CodeMirror 6 (`codemirror` + `@codemirror/lang-python`) | Local Python source editing, syntax highlighting and editing commands |
| Existing network map | WDS SVG renderer | Reuse current hydraulic network visualization and interactions |
| GIS extension point | To be evaluated later (e.g. MapLibre GL JS) | Geospatial layers and map workflows; not required to prove the initial architecture |
| Application service | Existing Python package plus a narrow desktop adapter | Project operations, command validation, orchestration and progress/result translation |
| Scientific engine | Existing Python / WNTR / EPANET / NumPy code | Hydraulic evaluation, optimization and analysis |
| Plugin execution | Existing Python Host / Worker / Sandbox | Controlled execution of third-party Python algorithms |

### 3.1 Code editor selection

**Decision: use CodeMirror 6 instead of the initially proposed Monaco Editor.**

The PoC needs a capable local Python source editor, not a browser-hosted or VS-Code-equivalent IDE. CodeMirror 6 provides the required editing foundation through a modular package set, with Python language support available as a separate MIT-licensed package. It is a better fit for this application's focused editing requirements, smaller frontend footprint, and dependency-control goals.

The PoC will initially provide syntax highlighting, line numbers, indentation, folding, search, bracket matching, and basic completion. Project-aware semantic completion and diagnostics are separate future capabilities and should be provided through a Python language-server integration if user workflows justify that complexity.

This decision is not a claim that CodeMirror is intrinsically vulnerability-free. Its exact dependency tree, advisories, licenses, and offline packaging must still be audited and pinned in the lockfile.

### 3.1 Rust boundary

Rust is used only where Tauri requires desktop-shell or system-integration code. It must remain a small adapter layer.

Rust must not become the home of:
- hydraulic calculations;
- optimization algorithms;
- algorithm API v2;
- plugin business logic;
- sensitivity analysis;
- scientific data models that already belong to Python.

This is intentional. WDS users need to write custom algorithms in Python, and the existing scientific ecosystem is Python-based.

### 3.2 EPANET clarification

The EPANET Programmer's Toolkit is a C API/library, not a Rust toolkit. WNTR provides Python integration with EPANET. The PoC must therefore continue to call the existing Python/WNTR path; it must not introduce a Rust EPANET binding or duplicate the hydraulic engine.

References:
- EPANET source and toolkit: https://github.com/USEPA/epanet-engine
- WNTR EPANET toolkit interface: https://usepa.github.io/WNTR/apidoc/wntr.epanet.toolkit.html

## 4. Target architecture and process boundary

The intended high-level flow is:

```text
Tauri desktop shell (small Rust layer)
        |
        v
React + TypeScript frontend
  - Dockview workspace
  - CodeMirror 6 editor (bundled locally)
  - Existing SVG network renderer
  - Results / inspector / project views
        |
        | validated, versioned IPC messages
        v
Python desktop application adapter (separate process)
        |
        +--> existing WDS application services
        |
        +--> existing Python API v2 / optimization engine
        |       |
        |       +--> WNTR / EPANET
        |       +--> built-in algorithms
        |       +--> sensitivity analysis
        |
        +--> existing plugin manager and Host / Worker / Sandbox
```

The Python process is a separate process from the Tauri frontend. The initial prototype should prefer a local child process with a documented, versioned message protocol over introducing a local HTTP server. Standard input/output with framed JSON messages is the preferred first experiment, provided that framing, message size limits, cancellation, stderr handling, and process shutdown are implemented safely.

The protocol must:
- carry a protocol version and request identifier;
- distinguish requests, progress events, results, errors and cancellation;
- validate all incoming message shapes and size limits;
- avoid accepting arbitrary shell commands or arbitrary executable paths from the frontend;
- support long-running optimization without blocking the UI;
- provide deterministic cancellation and shutdown behavior;
- avoid sending network-model contents or other sensitive project data to external services.

The existing plugin Host / Worker / Sandbox remains a separate boundary inside the Python execution architecture. The frontend must never execute plugin code itself.

## 5. Security, offline operation and privacy principles

The product is intended for users who may handle sensitive water-infrastructure information. Security and offline capability must be architectural requirements, not late add-ons.

The PoC must test the foundations below, while recognizing that a prototype cannot certify the security of the final product.

### 5.1 Local-first assets

- React bundles, CSS, fonts, icons, CodeMirror assets and worker scripts must be packaged locally.
- The initial application must not require a CDN, remote font, hosted JavaScript, remote map tile, analytics endpoint or telemetry service to start and operate.
- The prototype must not load remote content in its WebView.
- External links, if any, must not be opened automatically.

### 5.2 Least privilege

- Tauri capabilities must be explicit and minimal.
- Frontend windows must receive only the commands and events they need.
- IPC inputs must be validated on the receiving side.
- The frontend must not receive general-purpose filesystem, process-launch or shell access.
- Python process launch arguments and working directories must be controlled by the desktop adapter.

Tauri capabilities and frontend restrictions are not, by themselves, a complete network-isolation boundary. A future secure/offline mode must also enforce network restrictions for the Python process and its descendants at the operating-system or deployment boundary.

### 5.3 Future Secure Offline Mode

The production design is expected to support a mode in which:
- AI, account, cloud sync, telemetry and online update functionality are disabled;
- no application-managed network egress is permitted;
- all computation takes place locally;
- temporary workspaces and session data are managed according to an explicit retention policy;
- sensitive temporary data is protected, and cleanup is verified;
- process trees are terminated when the application or relevant session closes.

The product must not promise that absolutely no operating-system traces can exist. Page files, crash dumps, endpoint protection, filesystem metadata and storage-device behavior are outside the application's complete control. The defensible goal is no unintended application-managed persistence and enforceable network isolation under a documented threat model.

The PoC must demonstrate local startup and a representative optimization run with network access unavailable. It is not a security certification.

## 6. Licensing and supply-chain independence

A core goal is to avoid a mandatory annual commercial GUI-framework subscription and avoid making the product's ability to build or ship depend on future vendor approval or subscription renewal.

The candidate stack is selected because its principal framework components have permissive/open-source licensing options suitable for commercial applications. This does not eliminate third-party compliance obligations.

Before any public or commercial release:
- record exact versions and licenses for direct and transitive dependencies;
- generate and review a Software Bill of Materials (SBOM);
- retain required notices and license texts;
- verify the licenses and distribution terms of Dockview, CodeMirror, WebView2/WebKitGTK, Rust crates, npm packages, Python packages, native libraries and packaged assets;
- review the WDS project's own licensing and commercial-distribution terms separately;
- avoid paid-only components unless separately approved.

The PoC must not depend on a hosted development service, hosted runtime, vendor account, license server or cloud service to run. Package installation and initial development may require downloads, but dependency versions must be pinned and the build inputs must be cacheable or mirrorable for controlled/offline builds.

## 7. Scope of the PoC

The prototype should be deliberately small but exercise the architecture end-to-end.

### Included

1. A minimal Tauri 2 desktop shell that starts on Windows.
2. A React + TypeScript frontend.
3. A Dockview workspace with at least three panels that can be moved, resized, tabbed and restored after restart.
4. A locally bundled CodeMirror 6 instance that opens and edits a sample Python file without network access.
5. The existing WDS SVG network renderer displayed in a frontend panel, without rewriting its rendering logic.
6. A minimal inspector or results panel.
7. A Python child process started and supervised by the desktop application.
8. A versioned IPC protocol between the frontend/shell and Python adapter.
9. One real, small optimization request routed through the existing Python API v2 path, with progress, completion, error and cancellation behavior represented in the UI.
10. Correct shutdown of the Python child process and its descendants, including the existing worker lifecycle where applicable.
11. A Windows build/package experiment and an offline execution test.

### Explicitly excluded from this PoC

- Full migration of the Streamlit application.
- Rewriting or refactoring the scientific engine.
- Rewriting algorithms or changing their numerical behavior.
- Replacing WNTR or EPANET.
- Porting scientific code or plugins to Rust.
- Full GIS editing, geoprocessing or QGIS integration.
- AI features, account management, authentication, cloud sync or telemetry.
- A production updater.
- A claim of security certification or absolute zero-trace operation.
- Multi-platform release certification. Windows is the first validation target; Linux and macOS remain future targets.

## 8. Milestones

### M0 — Architecture and contracts

- This document is the controlling scope and decision record for the PoC.
- Identify the existing Python entry point and the smallest real API v2 optimization request suitable for integration.
- Define the IPC message schema, lifecycle ownership and error/cancellation semantics before implementing the integration.
- Record dependency and licensing checks.

**Exit condition:** interfaces and acceptance tests are agreed before implementation grows.

### M1 — Desktop shell and workspace

**Status: completed and manually verified by the user on Windows.** The Tauri shell, Dockview panel movement/resizing, layout persistence and restoration, reset behavior, NSIS installation, and offline startup of the shell were all confirmed. This verification does not include the Python engine, which is not yet packaged or integrated.

- Create the Tauri 2 + React + TypeScript application skeleton.
- Add Dockview and a minimal multi-panel workspace.
- Persist and restore layout.
- Bundle all frontend assets locally.

**Exit condition:** the desktop application starts on Windows, workspace interactions work, and no external network access is required for startup.

### M2 — Editor and existing map

**Status: completed and manually verified by the user on Windows.** CodeMirror 6, the existing SVG renderer, four visualization modes, map interactions, Dockview lifecycle, and local asset loading were confirmed. The map used demonstration data at this milestone.

**Implementation direction:**
- Use CodeMirror 6 with the `@codemirror/lang-python` package as locally bundled frontend dependencies. Integrate the editor through a small React lifecycle adapter; no CDN or remote asset loading.
- Load the existing `network_map_renderer.js` and `network_map_renderer.css` from `src/wds_optimizer/app/static/` as local Vite assets. The React adapter must not reimplement SVG drawing, zoom, pan, fit, or map selection. Scope the demo page's body-level CSS so importing the renderer stylesheet cannot restyle the desktop shell.
- Use the existing schema-v1 map payload contract. M2 may use a clearly labelled local demonstration payload to validate rendering; the real WNTR-generated payload is connected in M3 when the Python adapter exists.
- Keep map rendering inside a lazily loaded Dockview panel. Ensure renderer script/style loading is local, mount/unmount is deterministic, and renderer DOM is cleaned up when the panel is destroyed.
- Keep the existing Dockview Inspector panel as a separate workspace surface; map-local inspection remains available in the reused renderer until a typed cross-panel selection event is introduced.
- Verify editor language support, local file/demo editing behavior, map selection/zoom/pan, resizing, panel close/reopen, and offline operation.

**Exit condition:** CodeMirror 6 and the existing SVG renderer work inside the desktop shell using local assets; map modes, selection, zoom, pan, fit, resize and panel lifecycle are verified; no scientific changes or remote resources are introduced.

### M3 — Python sidecar and real optimization

**Implementation in progress.** The initial implementation adds a JSON-lines protocol v1, a Python adapter that delegates to the existing public API, narrow Tauri process commands, a React engine panel, and live WNTR map-payload delivery.

- Launch the Python adapter as a supervised child process, preferring the repository virtual environment during development.
- Use the documented protocol in `docs/architecture/desktop-python-ipc-v1.md` with request IDs, a protocol version, a 16 MiB frame limit, progress/result/error events, and cancellation.
- Load a real INP file through WNTR and build a schema-v1 payload using the existing map-payload builder.
- Submit one real OptimizationRequest through `run_optimization`, preserving API v2, the existing algorithms, and the plugin Host/Worker/Sandbox path.
- Stream progress and return run summaries, the selected best result, and a real WNTR-derived map payload.
- Validate input paths and request shapes; keep protocol output on stdout and diagnostics on stderr.
- Exercise successful execution, invalid input, busy handling, cancellation, and adapter shutdown.

**Exit condition:** a real optimization completes through the desktop UI, the returned map shows real WNTR data, the UI remains responsive, and cancellation/error behavior is verified.

### M4 — Lifecycle, offline run and packaging

- Test normal close, forced close, cancellation and Python/worker process cleanup, including Windows process-tree containment and orphan checks.
- Test startup and optimization with network access unavailable.
- Produce a reproducible Windows prototype package.
- Record package size, startup behavior, known limitations and dependency licenses.

**Exit condition:** the prototype can be packaged and run locally without a hosted service, and process cleanup has been verified.

### M5 — Architecture decision

Review the evidence and decide one of:
- proceed with Tauri + React as the production desktop direction;
- revise the design and repeat a narrowly scoped test;
- reject the stack before full migration.

No full GUI migration begins until this decision is recorded.

## 9. Acceptance criteria

The PoC is successful only if all of the following are demonstrated:

1. **Desktop behavior:** the application runs as a desktop process on the target Windows environment.
2. **Workspace quality:** panels can be docked, floated, resized, tabbed and restored without major interaction defects.
3. **Local editor:** CodeMirror 6 loads and edits a local Python file with the network disconnected.
4. **Map reuse:** the existing SVG map renders and remains interactive inside the new shell.
5. **Scientific integrity:** a real optimization is executed by the existing Python engine and returns a result through the new integration path.
6. **No scientific regression:** no scientific source files or algorithm behavior are changed for the PoC.
7. **Responsiveness:** long-running work does not freeze the frontend.
8. **Cancellation and shutdown:** cancellation and application exit do not leave the supervised Python process or its managed workers running.
9. **Offline behavior:** startup and the representative optimization run succeed without application network access.
10. **Reproducible build:** dependencies are pinned and the Windows package can be rebuilt from documented inputs.
11. **License visibility:** direct dependencies and their licenses are recorded, with unresolved distribution questions explicitly listed.
12. **Scope discipline:** the Streamlit interface and scientific engine remain intact until the architecture decision.

A failed acceptance criterion must be recorded as a blocker or an explicit design change; it must not be silently waived.

## 10. Working method and branch lifecycle

All PoC work is isolated on `feature/tauri-python-m3`, created from the verified `feature/tauri-react-poc` M2 head.

- Keep commits milestone-sized and reviewable.
- Do not mix unrelated sensitivity-analysis, algorithm, plugin or map-renderer changes into this branch.
- Do not merge the PoC branch into `main` until the acceptance criteria and M5 decision are reviewed.
- After approval, merge through a pull request, verify the resulting `main`, then delete the temporary feature branch.
- If the PoC is rejected, retain the decision record and remove the prototype branch after any useful findings have been documented.

The existing application remains usable throughout the experiment.

## 11. Reference documentation

- Tauri v2: https://v2.tauri.app/
- Tauri sidecars: https://v2.tauri.app/develop/sidecar/
- Tauri capabilities: https://v2.tauri.app/security/capabilities/
- React: https://react.dev/
- Dockview: https://dockview.dev/
- CodeMirror 6: https://codemirror.net/
- EPANET engine/toolkit: https://github.com/USEPA/epanet-engine
- WNTR EPANET interface: https://usepa.github.io/WNTR/apidoc/wntr.epanet.toolkit.html

---

**Decision recorded:** Start with a bounded Tauri + React feasibility prototype. Keep all scientific and user-authored algorithm logic in Python. Do not begin a full GUI migration until the prototype passes its acceptance gates.
