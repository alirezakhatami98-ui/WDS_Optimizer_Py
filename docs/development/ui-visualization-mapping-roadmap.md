# WDS Optimizer UI, Visualization, and Mapping Roadmap

**Status:** Stage 1 payload adapter is verified on Windows. Stage 2 standalone SVG rendering and browser interactions (node/pipe selection, Inspector, pan/zoom, fit/reset) have been manually accepted by the user. Real WNTR-payload validation remains open. Stage 3 preview/pressure/velocity/diameter color encodings, fixed-pipe styling, and legends are implemented and awaiting local browser validation. See `docs/development/network-map-frontend-component-architecture.md`.  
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

### 3.1 Retain Streamlit as the application shell; make the network map an independent component

Retain Streamlit for navigation, forms, job orchestration, run selection, dashboards, and application composition. Plotly remains suitable for ordinary charts and reporting. The network map is a special case: it is a primary engineering workspace requiring frequent, low-latency node/link interaction. Its selection, highlight, viewport, and inspector state must be browser-owned and must not trigger a full Streamlit rerun. A dedicated browser-owned renderer is the approved prototype direction. The first bounded implementation uses native SVG without runtime dependencies; Canvas or Cytoscape.js remain escalation candidates only if measurements justify them. See `docs/development/network-map-frontend-component-architecture.md`.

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
- [x] Agree on the first implementation slice: design a browser-owned map component and a validated Python-to-browser payload contract before implementation.

**Exit criteria:** documented current-state inventory, agreed module boundaries, and reproducible baseline checks.

### Phase 1 — UI shell and modularization
- Establish consistent page/navigation structure and reusable layout conventions.
- Extract one cohesive UI section at a time from `streamlit_app.py`.
- Preserve existing user-visible behavior unless a specific change is separately reviewed.
- Keep session-state keys and job lifecycle behavior stable during extraction.

**Exit criteria:** no regression in upload, model configuration, simulation/optimization launch, results, comparison, and reporting workflows; extracted modules have focused tests where practical.

### Phase 2 — Network schematic and inspection

#### Verified legacy-map foundations retained

- [x] Validate schematic XY coordinates; omit affected nodes/links safely and report actionable diagnostics.
- [x] Validate hydraulic pressure, velocity, and diameter vector lengths against snapshot element-name lists before building overlays.
- [x] Preserve fixed-pipe velocity/diameter values in hover while retaining fixed styling and a fixed-pipe legend entry.
- [x] Calculate padded initial viewport ranges from valid model-space coordinates, including degenerate and partial-coordinate cases.
- [x] Verify scroll zoom, pan, and reset behavior in the browser.
- [x] Keep GUI dependencies optional and headless dependencies Streamlit-free.
- [x] Implement and verify semantic node/link identity and a read-only inspector. These remain domain-contract references for the new component.
- [x] Document the browser-owned map component architecture and prototype stages.

#### New component prototype — next work

- [ ] Measure the existing Plotly map's initial render and click-to-inspector latency.
- [x] Define schema version 1 and implement the pure Python adapter in `app/map_payload.py`.
- [x] Add focused payload contract tests in `tests/test_map_payload.py`.
- [x] Run payload contract tests on Windows: 17 passed.
- [x] Run legacy map/Inspector tests: 65 passed; UI regression tests: 51 passed.
- [x] Add a dependency-free SVG renderer, CSS, and offline demo harness under `app/static/`.
- [x] Run JavaScript syntax validation and manually verify core interaction in the browser on Windows; user acceptance received 16 December 2026.
- [ ] Connect a real Python-generated WNTR payload to the harness and verify geometry, inspector values, and interaction.
- [ ] Compare SVG against the existing Plotly baseline on representative and synthetic networks; evaluate Canvas/Cytoscape.js only if needed.
- [x] Implement pressure, velocity, diameter, fixed-pipe, unit/legend, and missing/invalid-value encodings from schema-v1 payload metadata.\n- [ ] Validate all visual modes and constraint behavior in the Windows browser.
- [ ] Integrate behind a temporary fallback switch; retain Plotly until browser acceptance and performance criteria pass.

**Exit criteria:** node/link selection and inspection are immediate and browser-local; no full-page loading state on ordinary selection; rendering preserves WNTR model-space coordinates and existing hydraulic semantics; tests and manual browser checks pass on Windows.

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

1. Freeze further visual changes to the legacy Plotly selection path; do not add more `st.rerun()` or overlay work.
2. Capture a browser performance baseline for initial render and selection on the current implementation.
3. Implement the versioned Python-to-browser payload adapter and its contract tests.
4. Verify the standalone SVG prototype with a real WNTR payload; integrate it with Streamlit only after browser behavior is accepted.
5. Compare behavior and latency on Hanoi, NYTP, TwoLoop, and deterministic synthetic networks.
6. Keep the Plotly map as a fallback until the prototype meets the acceptance checklist.

**Current implementation status:** The legacy map's coordinate validation, result-vector alignment, fixed-pipe hover, and initial viewport controls were verified in prior local test runs. The prior Plotly selection implementation and inspector were covered by automated tests, but the user reported long white loading states after selection; the `on_select="rerun"` plus explicit `st.rerun()` path is not accepted as the long-term architecture. The browser-owned component design is documented. Stage 1 payload adapter (`app/map_payload.py`, schema v1) and tests are verified on Windows (17 payload tests, 65 map/Inspector tests, 51 UI regression tests). Stage 2 standalone SVG renderer, stylesheet, and offline browser harness are committed; JavaScript syntax and core browser interactions have been verified and accepted by the user. Stage 3 visual encodings are implemented but await local validation. No hydraulic or optimization code has been changed. Hydraulic and optimization calculations remain outside this UI workstream.
