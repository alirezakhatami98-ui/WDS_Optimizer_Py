# Desktop Optimization Workspace — M7

**Status:** M7.1–M7.4 implemented and locally validated by the project owner. M7 is complete. A desktop multi-algorithm selection follow-up is implemented on the M8 branch and awaits local validation.
**Base:** `feature/tauri-python-m6-network-workspace`
**Implementation branch:** `feature/tauri-python-m7-optimization-workspace`

## Objective

Replace the prototype optimization form embedded in the Python Engine panel with a dedicated, complete Optimization Workspace. The desktop application must expose the existing WDS Optimizer problem and algorithm configuration without duplicating scientific logic.

## Architecture invariants

- Python remains authoritative for INP interpretation, input-file validation, unit conversion, problem construction, algorithm configuration, optimization, and result generation.
- React owns form state, presentation, user interaction, and progress display.
- Tauri owns native file selection and the Python process boundary.
- The desktop adapter translates the versioned IPC payload into the existing public Python API. It must not implement or reimplement optimization algorithms.
- Algorithm choices and parameter schemas must come from the active Python registry/metadata, not a hard-coded frontend list.
- Plugin availability follows the existing explicit registration/trust workflow. M7 must not introduce directory scanning, automatic plugin discovery, or silent plugin installation.
- The loaded INP identity and SHA-256 checks remain mandatory. The INP used for optimization must be the same unchanged network currently loaded in the Network Workspace.
- Existing CLI, Streamlit, public API, and scientific behavior remain compatible.

## Current baseline

The current `PythonIntegrationPanel` combines engine connection, network loading, optimization inputs, run/cancel controls, progress, and a minimal result summary. The form currently hard-codes four built-in algorithm options and two hydraulic constraint defaults; it does not expose per-algorithm parameters, run count, fixed pipes, constraint policy, or native file selection. The Python API and algorithm metadata already provide much of the underlying configuration contract.

## M7.1 — Workspace separation and typed configuration

**Implementation status:** Implemented and locally validated by the project owner.

- [x] Add a dedicated Optimization Workspace panel to Dockview.
- [x] Keep engine connection and network load/unload responsibilities in the Python Engine panel.
- [x] Move optimization inputs and run controls out of the engine panel.
- [x] Keep optimization form values in centralized AppState; add reducer-mediated run/cancel commands so the dedicated panel can use the existing adapter controller.
- [x] Verify the existing run path and no regression to connect, load, run, cancel, or disconnect.
- [x] Add clear prerequisites and disabled states when the engine/network is unavailable.

### M7.1 implementation notes

- The optimization panel now owns D.txt/Cost.txt paths, diameter units, algorithm, population, generations, seed, run/cancel controls, progress and best-result presentation.
- The Python Engine panel owns adapter connect/disconnect and INP load/unload only.
- Run requests use the path of the currently loaded network summary rather than a potentially edited INP text field, keeping optimization tied to the loaded network identity.
- Dockview layout version was incremented so pre-M7 saved layouts are migrated to the default layout containing the new panel. Restored layouts missing the new panel receive it automatically.
- The current four-algorithm selector and fixed hydraulic constraints are intentionally transitional; M7.2/M7.3 will replace them with Python-provided metadata and explicit problem settings.

## M7.2 — Algorithm catalog and parameter editor

**Implementation status:** Implemented and locally validated by the project owner.

- [x] Add a bounded catalog request to the desktop IPC protocol and expose validated API v1/v2 metadata from the active Python registry.
- [x] Store catalog status, warnings, and per-algorithm parameter values in centralized AppState.
- [x] Render algorithm choices and typed parameter controls from Python metadata rather than a hard-coded frontend list.
- [x] Forward selected parameter overrides through OptimizationRequest into the existing runner configuration; API v1 plugin defaults are filled without changing API v2 typed-config defaults.
- [x] Verify metadata loading, parameter validation, switching algorithms, and actual parameter effects in a local optimization.

- Expose a bounded, sanitized algorithm catalog from the running Python adapter using the active registry.
- Include algorithm identity, description, category, constraint-policy default, and validated parameter metadata.
- Generate controls from metadata types: integer, float, boolean, string, and choice; enforce declared bounds and choices in the UI while retaining Python-side validation as authoritative.
- Reset algorithm-specific parameter values to metadata defaults when the selected algorithm changes; preserve values when switching away and back within the same workspace session where practical.
- [x] Ensure unknown, malformed, or unsupported metadata is reported safely and cannot break the workspace.
- Do not expose plugin source code or trust internals through the catalog.
- The catalog reflects the algorithms currently registered in the active Python process. A plugin such as `MyRandomSearch` appears only after the existing explicit plugin registration/loading workflow makes it available; it is not a built-in default.

## M7.3 — Optimization problem definition

**Implementation status:** Implemented and locally validated by the project owner.

- [x] Add typed centralized state for run count, four hydraulic constraints, fixed pipe IDs, and constraint policy.
- [x] Derive pressure and velocity constraint units from the loaded network and submit network-unit values for Python-side SI conversion.
- [x] Expose run count and selectable fixed pipes using exact network inventory IDs; translate IDs to API indices in the adapter.
- [x] Initialize the constraint policy from the selected algorithm metadata while allowing an explicit user choice.
- [x] Add native file selection for D.txt and Cost.txt using the Tauri dialog plugin.
- [x] Add focused automated tests for exact fixed-pipe ID resolution and rejection cases.
- [x] Locally verify constraints, runs, fixed pipes, native file selection, and unit conversion.

- Provide native file selection for D.txt and Cost.txt; the INP path remains tied to the active loaded network.
- Expose diameter-file units.
- Expose Pmin, Pmax, Vmin, and Vmax with independent enable toggles, values, and explicit units derived from the loaded network.
- Validate enabled constraint values and pairwise bounds before sending a request; Python remains the final validator.
- Expose run count, seed, population, and maximum generations.
- Desktop multi-algorithm follow-up: select multiple algorithms with one shared run count and common experiment settings; keep algorithm-specific parameters independent.
- Expose fixed-pipe selection using actual pipe identities from the loaded network inventory; translate identities to the API's documented fixed-pipe representation without relying on users to infer zero-/one-based indices.
- Expose the selected algorithm's supported constraint policy, defaulting to its metadata declaration.
- Keep advanced algorithm-specific settings grouped separately from core problem settings.

## M7.4 — Execution monitor and lifecycle stabilization

**Implementation status:** Implemented and locally validated by the project owner. M7.4 and M7 are complete.

- [x] Represent accepted separately from running; cancellation acknowledgements remain distinct from terminal cancellation.
- [x] Release the adapter active-run slot before publishing a terminal result/error, so an immediate subsequent run is not rejected as BUSY.
- [x] Move adapter ownership, IPC subscriptions, request tracking, and run/cancel command handling into a root-level controller outside Dockview; closing the Python Engine panel no longer unmounts the controller.
- [x] Correlate accepted, progress, and terminal optimization actions by request ID in both the IPC controller and AppState reducer.
- [x] Display current algorithm, generation, maximum generations, best cost, feasibility, and evaluation count from progress events; display elapsed time in the terminal best-result summary.
- [x] Keep Run and Cancel controls consistent with the correlated active request ID; terminal events must restore the ability to run again.
- [x] Show actionable validation and runtime errors without losing the form configuration.
- [x] Display the terminal best-run summary returned by the adapter. Detailed per-run outcomes and result analysis are assigned to M8.
- [x] Verify cancellation followed by a new run, repeated runs, failed requests, network changes, disconnect, adapter exit, and closing/reopening the Python Engine Dockview panel during an active run.
- Preserve the existing map update behavior after a successful result.

## Desktop follow-up — Multi-algorithm experiment selection

**Implementation status:** Implemented on `feature/tauri-python-m8-results-analysis`; local build and manual acceptance pending.

- [x] Replace the single-choice desktop algorithm selector with multi-selection from the active Python catalog.
- [x] Retain one shared run count, seed, population, generation count, constraints, and constraint policy for the whole experiment.
- [x] Preserve algorithm-specific parameter values independently and validate every selected algorithm before submission.
- [x] Submit all selected algorithm IDs and their corresponding parameter maps through the existing desktop IPC request.
- [x] Show the expected total run count (selected algorithms × shared runs) and the current algorithm/run index in progress.
- [x] Keep execution sequential; no parallel scheduler or scientific algorithm changes are introduced.
- [ ] Verify a single selected algorithm still behaves exactly as before.
- [ ] Verify three selected algorithms with a shared run count produce exactly three times that many run records.
- [ ] Verify each algorithm retains its own parameter values when switching the parameter editor.
- [ ] Verify run cancellation, partial outcomes, result selection, and best-run/map attribution in a multi-algorithm experiment.

The Python experiment runner already executes the requested algorithms with the same generated seed at each corresponding run index. This provides paired seeds for comparison without changing the scientific runner.

## Explicitly out of scope

- Rewriting or changing GA, PSO, DE, SADE, WNTR, EPANET, objective functions, constraint calculations, or hydraulic simulation.
- Results history, comparison dashboards, convergence-analysis workspace, export/report management (M8/M9).
- Algorithm import/trust management UI (M10).
- Sensitivity analysis (M11).
- Full process-tree containment, installer hardening, or general performance optimization (M12).
- Parallel multi-algorithm experiment orchestration; the desktop submits the existing sequential multi-algorithm experiment contract and does not add parallel execution.

## Validation and acceptance

Each sub-milestone must add focused automated tests. Final M7 acceptance requires:

1. Python test suite passes, including desktop adapter protocol and optimization request tests.
2. Desktop TypeScript/Vite production build passes.
3. Rust `cargo check` passes.
4. Tauri development app launches on Windows.
5. The user can select the active INP, browse D.txt and Cost.txt, configure constraints/units, select one or more algorithms, edit each selected algorithm's parameters independently, configure one shared run count/seed/population/generations/fixed pipes/policy, and start optimization.
6. For N selected algorithms and R runs, the experiment executes exactly N × R runs, using the same generated seed at each run index across algorithms.
7. Invalid form values are caught before submission with actionable messages; the adapter/API independently rejects invalid requests.
8. Progress updates are correlated to the active request; cancellation followed by a new run works and never leaves Run/Cancel stuck disabled.
9. Successful results update the network map and show a coherent best-run/per-run summary.
10. Existing M5 engine lifecycle and M6 Network Workspace behavior remain intact.
11. No changes to scientific outputs or existing CLI/Streamlit workflows are introduced.
