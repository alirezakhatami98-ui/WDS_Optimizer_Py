# Tauri + React Desktop Application — Proof of Concept Plan

**Status:** Approved direction for a time-boxed technical evaluation; not yet approved as the final production GUI architecture.  
**Workstream:** Desktop GUI modernization  
**Initial target:** Windows desktop on the existing development laptop  
**Implementation branch:** `feature/tauri-react-desktop-poc`

## 1. Purpose

This document records what we intend to build, why we intend to build it, the boundaries that must not be crossed, and the evidence required before committing WDS Optimizer to a new desktop GUI.

The purpose is to avoid another broad GUI migration based only on framework comparisons or attractive demonstrations. We will first build a small, runnable proof of concept (PoC), test it on the actual Windows development environment, and make the final framework decision from measured results.

The PoC is an architecture and integration experiment. It is not a rewrite of WDS Optimizer and is not a production-ready application.

## 2. Product goals and constraints

The long-term WDS desktop application is intended to be a professional engineering environment for water-distribution-system modelling and optimization. It should support:

- A polished desktop experience with resizable, dockable, floatable, tabbed, and independently arranged work panels.
- Network visualization and GIS capabilities.
- A capable Python algorithm editor, with Monaco Editor as the initial candidate.
- Algorithm and plugin management.
- Optimization execution, progress monitoring, result inspection, sensitivity analysis, and reporting.
- Optional account and AI integrations, kept separate from the local scientific workflow.
- A secure offline mode for organizations handling sensitive infrastructure data.
- Windows as the first development and validation platform, with cross-platform support evaluated deliberately rather than assumed.

The architecture must minimize recurring vendor fees, avoid dependence on a vendor-controlled commercial GUI licence or subscription, and make normal application operation possible without an internet connection.

## 3. Provisional technology direction

The PoC will evaluate the following stack:

| Area | Candidate | Responsibility |
|---|---|---|
| Desktop shell | Tauri 2 | Native application window, packaging, controlled system integration |
| UI | React + TypeScript | All primary user-interface features and presentation logic |
| Workspace layout | Dockview Community edition | Docking, floating, tabbing, resizing, and layout persistence |
| Code editor | Monaco Editor | Local Python source editing and code presentation |
| Scientific/application backend | Existing Python codebase | Application services, WNTR, EPANET integration, algorithms, optimization, and results |
| Process bridge | Tauri sidecar process + versioned local protocol | Launching and communicating with the Python service |
| Map | Existing WDS SVG renderer | Reuse current network rendering and interaction work |
| GIS extension | To be evaluated later | Geospatial layers and workflows; not required to prove the initial desktop architecture |

This is a candidate stack, not a commitment to use every listed library in the final product. Every dependency must be checked for licence, maintenance, security, packaging, and offline suitability before production adoption.

### 3.1 Why Python remains the scientific language

Python remains the implementation language for:

- WDS scientific and application logic;
- WNTR and the existing EPANET integration;
- built-in optimization algorithms;
- the versioned Algorithm API v2;
- third-party/user-authored Python algorithms;
- sensitivity analysis and result processing;
- the existing plugin Host/Worker execution boundary and sandbox.

Users must be able to write custom algorithms in Python. We will not port the scientific engine, algorithm API, or plugin system to Rust as part of this GUI project.

EPANET's Toolkit is a native C API and the existing WDS integration is Python-oriented through WNTR and related components. The PoC does not require a Rust EPANET binding and must not introduce one. Rust is used only where Tauri requires or benefits from a small desktop/system boundary.

### 3.2 Rust boundary

Rust must remain a thin infrastructure layer. Its responsibilities are limited to what is necessary for the Tauri shell, narrowly scoped commands, process lifecycle, and security-sensitive system integration.

Rust must not become the home of:
- hydraulic calculations;
- optimization algorithms;
- scientific policy;
- plugin algorithm implementations;
- business rules that already belong in Python.

Avoid broad Rust abstractions or a second application backend.

## 4. Architecture principles

1. **Preserve the scientific engine.** GUI work must not change hydraulic calculations, optimization behavior, algorithm implementations, or scientific result semantics.
2. **Preserve existing contracts.** Reuse Algorithm API v2 and the existing plugin execution/sandbox design. Do not create a parallel algorithm API for the desktop GUI.
3. **Process isolation.** The desktop UI and Python scientific service run as separate processes. The UI must not import or embed the scientific Python runtime.
4. **Narrow IPC.** Communication uses a documented, versioned message protocol with explicit message types, payload limits, validation, error handling, and cancellation semantics.
5. **No generic privileged bridge.** Do not expose unrestricted shell execution, arbitrary filesystem access, arbitrary command execution, or a generic Rust function invocation to the React layer.
6. **Offline-first runtime.** UI assets, fonts, editor assets, and required runtime resources are bundled locally. Normal local optimization must not require network access.
7. **Security by layers.** Tauri capabilities are not a complete network-isolation or sandbox guarantee. Enforce offline restrictions at the operating-system/process boundary as well as in application code.
8. **Replaceable presentation.** Python application services communicate through stable contracts and must not depend on React, Tauri, or a specific GUI framework.
9. **Reproducible builds.** Pin dependencies, commit lockfiles, record licences, and document the build toolchain. A production build must not fetch unpinned resources at runtime.
10. **Evidence before migration.** No broad migration begins until the PoC passes the acceptance criteria in this document.

## 5. Intended process model

The initial target process model is:

```text
WDS Desktop (Tauri)
  |
  +-- React + TypeScript UI
  |     +-- Dockable Workspace
  |     +-- Monaco Editor (local assets)
  |     +-- Existing SVG Network Renderer
  |     +-- Inspector / Progress / Results
  |
  +-- Narrow Tauri/Rust boundary
        |
        +-- Versioned local IPC
              |
              +-- Python Application Service (sidecar process)
                    +-- Existing WDS application/core
                    +-- WNTR / EPANET integration
                    +-- Algorithm API v2
                    +-- Plugin Host / Worker / Sandbox
```

The Python service is responsible for coordinating scientific work. Long-running optimization must never block the UI thread. Progress, logs, cancellation, completion, and structured errors must be communicated as explicit protocol messages.

For the PoC, standard input/output may be used for local process communication if it can meet the protocol, buffering, size-limit, and lifecycle requirements. Do not introduce a localhost HTTP server unless testing demonstrates a concrete need.

The development PoC may launch the existing Python environment. A later packaging experiment must evaluate a frozen Python sidecar (for example, PyInstaller) and verify that the same protocol works in a packaged build.

## 6. Proof-of-concept scope

The PoC should be intentionally small but end-to-end. It must prove the riskiest architectural assumptions rather than implement product breadth.

### M1 — Desktop shell and workspace

- Create a minimal Tauri 2 application using React and TypeScript.
- Create a professional main window with a menu/toolbar and a Dockview workspace.
- Demonstrate at least three panels (for example: Project Explorer, Network Map, and Inspector/Output).
- Verify docking, floating, resizing, tabbing, closing/reopening, and layout restoration.
- Keep the implementation focused on Windows first.

### M2 — Existing map and local editor

- Embed the existing WDS SVG network renderer without rewriting its rendering logic.
- Verify that selection and inspector interactions still work inside the Tauri WebView.
- Bundle Monaco Editor locally; it must not load scripts, fonts, workers, or other assets from a remote CDN.
- Demonstrate Python syntax highlighting and basic editing.
- Do not implement a full algorithm IDE, language server, or code execution feature in this milestone.

### M3 — Python sidecar and real scientific execution

- Launch a Python service as a separate child process.
- Define and document the initial versioned IPC message contract.
- Include startup/handshake, request IDs, progress events, structured success/error responses, cancellation, timeout, and shutdown.
- Invoke one existing built-in algorithm through the existing application/API v2 path against a small existing test/benchmark network.
- Display progress and a result summary in React.
- Confirm that the UI remains responsive during execution.
- Confirm that the existing plugin Host/Worker boundary remains responsible for plugin execution; do not bypass the sandbox.

### M4 — Offline runtime and lifecycle validation

- Run the PoC with network access unavailable after installation/build.
- Verify that all UI assets and editor resources are local.
- Verify clean application shutdown and termination of the Python child process and any PoC-owned descendants.
- Test startup failure, Python crash, malformed IPC messages, oversized messages, timeout, cancellation, and forced application close.
- Record WebView2 runtime assumptions and test the intended offline installation approach.
- Produce a dependency and licence inventory for the PoC.

### M5 — Packaging feasibility

- Produce a Windows installer or distributable package for the PoC.
- Test on a clean Windows environment or a clean test account/VM where feasible.
- Determine whether the Python sidecar can be packaged reproducibly and launched without the developer's virtual environment.
- Record installer size, startup behavior, runtime prerequisites, and update/signing implications. Automatic updates are out of scope.

## 7. Explicit non-goals

The PoC will not:

- migrate or replace the current Streamlit application;
- remove the existing Streamlit application;
- modify WNTR/EPANET hydraulic behavior;
- rewrite algorithms or the Algorithm API v2;
- rewrite, weaken, or bypass the plugin sandbox;
- implement the full GIS feature set;
- implement account, authentication, cloud sync, or AI features;
- implement the final secure/incognito mode;
- promise that application cleanup erases every operating-system trace;
- implement automatic updates or a production licensing/account system;
- attempt a cross-platform release before Windows feasibility is established.

The existing application remains available as a reference and fallback during the PoC.

## 8. Security and offline-mode direction

The long-term secure mode is intended for organizations that need to process sensitive water-infrastructure data locally.

The desired operating policy includes:
- no application-initiated network communication;
- AI, account, cloud, telemetry, and synchronization features disabled;
- no sign-in requirement for local optimization;
- local-only project and result handling;
- controlled temporary storage and cleanup;
- termination of all application-owned child processes;
- explicit, auditable state transitions into and out of secure mode.

This is a future security workstream, not a claim that the PoC already provides secure isolation.

A UI toggle or Tauri capability configuration alone is insufficient to guarantee zero network access. The production design must use operating-system controls and test network behavior for the complete process tree, including Python, plugins, and other child processes.

Likewise, deleting application-managed temporary files cannot guarantee removal of all operating-system traces (for example, paging, crash dumps, endpoint-security logs, or storage-device behavior). The product must define a realistic threat model and precise security claims before implementation.

## 9. Licensing, supply-chain, and independence requirements

The project should avoid mandatory annual commercial GUI-framework subscriptions.

Before adopting each dependency for production:
- identify its exact package, version, licence, and transitive dependencies;
- distinguish community and enterprise editions and verify which features are used;
- retain required licence texts and notices;
- review redistribution obligations;
- pin versions and commit lockfiles;
- generate and maintain a Software Bill of Materials (SBOM);
- verify whether the dependency can be installed, built, and run in the intended offline environment;
- avoid runtime downloads, vendor accounts, hosted services, and remote assets for core local workflows.

Initial candidates (Tauri, React, Monaco, Dockview Community, and MapLibre) are not automatically approved merely because their commonly used editions have permissive licences. Exact versions and transitive dependencies must be reviewed.

The PoC should not depend on a commercial Tauri service, hosted backend, vendor account, or paid UI component. Code signing certificates and platform distribution requirements are separate operational considerations and must be evaluated before public release.

## 10. Acceptance criteria and decision gate

The PoC is successful only if all critical criteria below are demonstrated on the target Windows environment:

| Area | Required evidence |
|---|---|
| Workspace | Panels dock, float, resize, tab, close/reopen, and restore layout reliably |
| Map | Existing SVG renderer works with selection and inspector interactions |
| Editor | Monaco works with bundled local assets and no runtime CDN access |
| Python integration | A real existing algorithm executes through the existing Python application/API v2 path |
| UI responsiveness | Long-running optimization does not freeze the React/Tauri interface |
| Protocol | Versioned IPC handles progress, errors, cancellation, timeout, and malformed input safely |
| Process lifecycle | Python sidecar and PoC-owned child processes do not remain orphaned after normal or abnormal shutdown |
| Plugin boundary | Existing plugin sandbox remains intact and is not bypassed |
| Offline runtime | Core PoC starts and completes its local workflow without internet access |
| Packaging | A distributable Windows package works outside the development environment |
| Licensing | Exact direct and transitive dependency licences are inventoried and acceptable |
| Maintainability | Setup, build, run, test, and troubleshooting instructions are documented and reproducible |

**Decision gate:** If any critical criterion fails, stop and resolve the architectural issue or reconsider the stack before expanding scope. Do not start a full GUI migration based on a partially working demo.

A successful PoC authorizes a separate architecture decision record and a staged migration plan. It does not automatically authorize deleting or replacing the existing GUI.

## 11. Proposed work sequence after this document

1. Review and freeze this PoC plan.
2. Inspect the repository's current Python entry points, Algorithm API v2, plugin process lifecycle, and SVG renderer integration points.
3. Create the smallest Tauri + React skeleton in an isolated workstream.
4. Implement and validate the workspace shell.
5. integrate the existing renderer and local Monaco assets.
6. Define the IPC contract and connect the Python sidecar.
7. Run one real optimization and test process lifecycle.
8. Validate offline runtime, packaging, and dependency licences.
9. Review evidence and make an explicit go/no-go decision.
10. Only after a go decision, write the production desktop architecture and migration roadmap.

## 12. Change control

This document is the baseline for the PoC. Any proposal to:
- move scientific logic into Rust or TypeScript;
- replace Algorithm API v2;
- bypass or redesign the plugin sandbox;
- require a hosted service for local optimization;
- add a paid or vendor-account-dependent core dependency;
- expand the PoC into a broad GUI migration;

must be explicitly reviewed and recorded before implementation.

The guiding objective is not to adopt the newest technology. It is to build a maintainable, professional, secure, offline-capable desktop application while preserving the existing scientific investment in WDS Optimizer and minimizing the risk of another migration.
