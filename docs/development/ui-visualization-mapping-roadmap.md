# WDS Optimizer UI, Visualization, and Mapping Roadmap

**Status:** Map hardening, fixed-pipe hover, viewport behavior, and Streamlit dependency floor are verified locally. Automated checks passed (32 network-map tests; 47 UI regression tests), and manual browser verification of initial fit, zoom, pan, and reset succeeded. Selection Slice A passed local automated tests (46 map; 48 UI regression) and the user has now confirmed pipe selection works. The user considers the current selection affordance functional but not yet visually polished; refinement is tracked in Slice C. Slice B read-only inspector is implemented and awaits local test/browser verification.  
**Work branch:** `feature/ui-map`  
**Base branch:** `feature/sensitivity-analysis`  
**Baseline observed during planning:** local HEAD `500f8be` (15 December 2026).  
**Scope:** UI architecture, visualization, network mapping, and user experience. This document does not authorize changes to hydraulic, optimization, or sandbox execution semantics.

## 1. Objectives

Deliver a professional, responsive, understandable, and interactive user interface for WDS Optimizer while preserving the correctness and stability of its computational core.

The UI must:
- Present only data that exists, has passed validation, and is meaningful for the selected model/run/time step.
- Preserve units, time indices, node/link identity, missing-data states, and provenance when displaying results.
- Keep long-running work responsive and communicate progress, cancellation, errors, and completion accurately.
- Remain usable offline for its core workflows. Online map tiles or external services must never be mandatory.
- Consume stable application/service contracts rather than reaching into implementation details of hydraulic solvers or sandbox internals.

## 2. Current architecture baseline

The repository currently uses **Streamlit** as its optional GUI framework and **Plotly** for interactive visualizations. The GUI dependencies are separated from the headless API/CLI dependencies in `pyproject.toml`. Matplotlib is also present for static/reporting-oriented output.

Relevant existing modules observed on `feature/sensitivity-analysis`:
- `src/wds_optimizer/app/streamlit_app.py` — large, predominantly monolithic Streamlit application (approximately 4,230 lines in the inspected revision).
- `src/wds_optimizer/app/state.py` — Streamlit session-state defaults and access helpers.
- `src/wds_optimizer/app/jobs.py` — job execution/progress/state coordination.
- `src/wds_optimizer/app/uploads.py` — upload handling and input parsing/validation.
- `src/wds_optimizer/app/compare.py` — comparison-related UI/application support.
- `src/wds_optimizer/app/network_map.py` — Plotly network schematic based on WNTR model coordinates.
- `src/wds_optimizer/reporting/figures.py`, `report.py`, and sensitivity reporting modules — reporting/figure generation boundaries.

The current network visualization is a **schematic XY plot** using coordinates present in the water-network model. WNTR coordinates must not be presumed to be longitude/latitude. A geographic basemap is only valid when the input coordinate reference system (CRS), coordinate units, and transformation are known.

The current UI's single large entry-point module is a maintainability concern, but it is not a reason to replace Streamlit. Existing modules provide useful seams for incremental extraction.

## 3. Architectural decisions

### 3.1 Retain Streamlit and Plotly for this development track

Do not initiate a framework rewrite at this stage. Continue with Streamlit and Plotly, improving modularity and interaction incrementally. Retain Matplotlib where it already serves static reporting needs; avoid introducing a second interactive chart stack without a demonstrated requirement.

### 3.2 Establish a UI-facing application boundary

Introduce or formalize a small application/service layer between Streamlit and computational modules. UI pages should call explicit use-case functions and consume validated result/view models. They should not:
- Invoke solver internals ad hoc from rendering code.
- Import private sandbox implementation modules.
- Execute user-supplied algorithm code in the Streamlit process.
- Reimplement hydraulic or optimization calculations for display.

The application boundary should expose stable operations and typed/validated data structures for loading a model, starting/monitoring jobs, retrieving results, comparing runs, and preparing visualization data.

### 3.3 Treat evolving subsystems as integration boundaries

Sensitivity Analysis and the user-algorithm Sandbox are active workstreams and are not assumed complete by this UI roadmap.

- Integrate Sensitivity Analysis through its published/stable result contracts. Until then, keep UI integration isolated behind adapters and capability checks.
- Integrate user algorithms only through the supported orchestration/service boundary. The UI may present metadata, explicit consent state, run lifecycle, logs, and returned results; it must not host or execute untrusted code.
- Do not make either workstream a prerequisite for improving the existing simulation, optimization, and network-view experience.

### 3.4 Visualization data integrity

Define visualization view models/adapters that explicitly represent:
- Entity identity (node/link IDs and types).
- Result variable, unit, and semantic meaning.
- Time index/timestamp and selected scenario/run.
- Valid, unavailable, missing, and invalid values as distinct states.
- Source/provenance (model input, simulation result, optimization result, or derived display-only aggregation).

No fabricated values, silent unit conversions, guessed CRS, or implicit interpolation are permitted. Any aggregation or transformation must be named and documented.

### 3.5 Offline-first mapping

Provide two distinct mapping tiers:

1. **Core schematic network view (offline):** use model XY coordinates, with clear indication that coordinates are model-space unless CRS metadata proves otherwise. Support pan/zoom, fit-to-network, legends, node/link selection, inspection, and valid hydraulic result overlays.
2. **Optional geospatial view:** only when a recognized CRS and valid geographic transformation are available. Prefer local/offline basemap assets or user-provided layers. Online tiles may be an optional enhancement, never a hard dependency.

## 4. Target UI structure

Refactor gradually toward cohesive modules, preserving the current app entry point as a thin composition/navigation layer. A possible target layout (names are provisional):

```text
src/wds_optimizer/app/
  streamlit_app.py          # entry point and page composition
  state.py                  # session state and UI state boundaries
  jobs.py                   # job lifecycle/progress adapters
  uploads.py                # upload and validation workflows
  compare.py                # run comparison workflows
  network_map.py            # schematic/geospatial rendering adapters
  services/                 # UI-facing use cases and application facade
  views/                    # validated visualization view models/adapters
  pages/
    network.py
    simulation.py
    optimization.py
    results.py
    comparison.py
    sensitivity.py          # only against stable sensitivity contracts
    algorithms.py           # only against stable sandbox/service contracts
  components/
    charts.py
    status.py
    inspectors.py
    controls.py
```

Do not create all these modules mechanically. Extract only when a clear responsibility and test boundary exist; keep changes reviewable and behavior-preserving.

## 5. Staged implementation plan

### Phase 0 — Baseline and design (current phase)
- [x] Inspect current GUI framework, dependency configuration, main UI entry point, state/jobs/uploads, and network-map modules.
- [x] Record branch strategy and architecture constraints.
- [x] Inventory existing UI tests and representative WNTR fixtures.
- [ ] Capture baseline smoke-test commands and current behavior for major workflows.
- [x] Complete a read-only technical audit of the network-map rendering path and record prioritized findings.
- [ ] Agree on the first implementation slice before broad refactoring.

**Exit criteria:** documented current-state inventory, agreed module boundaries, and reproducible baseline checks.

### Phase 1 — UI shell and modularization
- Establish consistent page/navigation structure and reusable layout conventions.
- Extract one cohesive UI section at a time from `streamlit_app.py`.
- Preserve existing user-visible behavior unless a specific change is separately reviewed.
- Keep session-state keys and job lifecycle behavior stable during extraction.

**Exit criteria:** no regression in upload, model configuration, simulation/optimization launch, results, comparison, and reporting workflows; extracted modules have focused tests where practical.

### Phase 2 — Network schematic and inspection
- [x] Validate schematic XY coordinates; omit affected nodes/links safely and report actionable diagnostics.
- [x] Validate hydraulic pressure, velocity, and diameter vector lengths against snapshot element-name lists before building overlays.
- [x] Verify the map-hardening tests and existing UI regression suite locally (26 map tests; 45 UI regression tests passed).
- [x] Harden coordinate availability/validation and handle missing coordinates explicitly.
- [x] Preserve fixed-pipe velocity/diameter values in hover while retaining fixed styling and adding a fixed-pipe legend entry.
- [x] Verify fixed-pipe hover tests locally (28 map tests; 45 UI regression tests passed).
- [x] Calculate padded initial viewport ranges from valid model-space coordinates, including degenerate and partial-coordinate cases.
- [x] Wire scroll zoom and an explicit viewport reset control into the network-map Streamlit render call.
- [x] Verify viewport-range unit tests and UI regression suite locally (32 map tests; 47 UI regression tests passed).
- [x] Manually verify browser initial fit, scroll zoom, pan, and reset behavior.
- [x] Raise the Streamlit minimum to 1.35 in the `gui`, `dev`, and `all` optional dependency sets.
- [x] Document the node/link selection and element-inspector design in `docs/development/network-map-selection-inspector-design.md`.
- [x] Implement Slice A: normalized node/link identity metadata, dedicated pipe midpoint targets, and validated Streamlit point-selection event handling.
- [x] Verify Slice A automated tests locally (46 network-map tests; 48 UI regression tests).
- [ ] Re-verify browser selection for junctions, reservoirs/tanks, and pipes after enlarging and increasing visibility of pipe midpoint hit targets.
- Implement the read-only inspector as a separate Slice B.
- Add result overlays only for compatible, validated variables and selected time indices.
- Clearly distinguish model-space schematic coordinates from geographic coordinates.

**Exit criteria:** deterministic plots for representative networks; tests for missing/partial coordinates, node/link identity, selection, and overlay data alignment.

### Phase 3 — Hydraulic results dashboard
- Add focused views for pressure, flow, velocity, headloss, tank state, and pump/link status where the result contract provides them.
- Add time-series exploration with explicit run, scenario, element, variable, and unit selection.
- Handle unavailable values and incompatible result sets without misleading plots.
- Use Plotly for interactive charts and retain accessible tabular values.

**Exit criteria:** each chart is traceable to a real result field and unit; tests cover empty, partial, and complete result sets.

### Phase 4 — Optimization results
- Present objective history/convergence only when actual iteration history exists.
- Display best solution, constraints, feasibility, and comparison information from actual optimizer outputs.
- Avoid implying convergence or feasibility when the solver did not report it.

**Exit criteria:** dashboards reflect solver-reported outputs and distinguish success, infeasibility, interruption, and failure.

### Phase 5 — Sensitivity Analysis integration
- Integrate after stable public result contracts are available.
- Provide parameter/response selection, OAT rankings, response plots, and stability/uncertainty context where supported.
- Keep sensitivity-specific UI adapters separate from generic simulation views.

**Exit criteria:** UI consumes supported sensitivity outputs without importing internal calculation modules or duplicating calculations.

### Phase 6 — User algorithm workflow integration
- Integrate only through stable sandbox/service contracts.
- Present algorithm metadata, trust/consent status, run submission, lifecycle, logs, and returned results.
- Make isolation and failure states understandable to users.
- Never execute user-provided code in the UI process.

**Exit criteria:** all execution remains behind the sandbox service boundary and UI behavior is covered by contract-level tests.

### Phase 7 — Optional GIS and hardening
- Add CRS-aware geospatial rendering and local/user-provided layers where justified.
- Keep offline schematic mapping fully functional without internet.
- Profile large networks and long time-series; add caching only with correct cache keys and invalidation.
- Review accessibility, keyboard navigation, responsive layouts, packaging, and usability.

**Exit criteria:** optional GIS degrades gracefully when CRS/layers are absent; performance and UI smoke checks are documented.

## 6. Testing and quality gates

Use the repository's existing pytest setup and add UI-focused tests in proportion to the feature:
- Unit tests for view-model construction, unit metadata, coordinate handling, and result-to-visualization alignment.
- Tests for missing/partial/invalid values and incompatible result selections.
- Streamlit AppTest or component-level tests where supported by the installed Streamlit version.
- Smoke tests using representative real WNTR network fixtures.
- Regression checks for upload, simulation, optimization, comparison, and reporting workflows.
- Performance checks for large networks and time-series before adding complex rendering behavior.

Every implementation slice must state:
1. Files changed and responsibility of each change.
2. User-visible behavior added or changed.
3. Tests run and exact results.
4. Known limitations and remaining work.

Core hydraulic/optimization calculations must remain unchanged unless a separate, explicit scientific-workstream task requires a change.

## 7. Git workflow

- Work only on `feature/ui-map` for this track.
- Initial base is `feature/sensitivity-analysis` at the agreed baseline revision.
- Do not commit UI work to `feature/sensitivity-analysis`, `main`, or the local-only `feature/gui-streamlit` branch.
- Keep commits small and reviewable; avoid unrelated formatting or refactoring.
- Bring later changes from the base/workstream branches in through deliberate, tested updates; do not blindly merge active branches.
- Final integration into `main` requires a reviewed Pull Request and an explicit integration plan, because the base branch currently contains work not yet represented on `main`.

## 8. Immediate next actions

1. Pull and verify the Slice B inspector model, UI integration, and focused regression tests.
2. Manually inspect a junction, reservoir, tank, and pipe; verify run-derived values, explicit unavailable states, clear selection, and selecting the same element again.
3. Switch display mode and selected run to confirm the semantic selection remains correct and values refresh without a hydraulic rerun.
4. After Slice B is accepted, refine selection affordance and viewport persistence in Slice C.
5. Keep GIS/CRS work outside this schematic-map sequence.

**Current implementation status:** coordinate validation, result-vector alignment, fixed-pipe hover, viewport ranges, chart zoom/reset configuration, and the Streamlit 1.35+ optional-dependency floor are locally verified. Latest local results: 32 network-map tests passed; 47 UI regression tests passed; `git diff --check` clean; installed Streamlit 1.66.1; manual browser verification of initial fit, zoom, pan, and reset succeeded. Selection Slice A automated tests passed locally (46 map; 48 UI regression), and the user confirmed that pipes are now selectable. The read-only inspector (Slice B) has been implemented in a pure view-model module and integrated below the map; local automated and browser verification are pending. Its selected-run values reuse the current run's already aligned display-unit mappings and do not invoke hydraulics. Hydraulic and optimization calculations remain unchanged.
