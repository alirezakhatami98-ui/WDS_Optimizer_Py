# Desktop Results & Analysis Workspace — M8

**Status:** M8.1–M8.5 implementation and local acceptance completed by the project owner. Automated tests, build, Rust check, and three manual lifecycle/run-selection scenarios passed.
**Base:** `feature/tauri-python-m7-optimization-workspace`
**Implementation branch:** `feature/tauri-python-m8-results-stabilization`

## Objective

Turn the terminal output of the M7 Optimization Workspace into a useful, inspectable Results & Analysis Workspace. M8 covers the results of the current in-memory optimization experiment only. It must not introduce persistent experiment history, snapshot management, report/export workflows, or scientific algorithm changes.

The workspace must let the user understand:
- what the experiment produced across all requested runs;
- which run was selected as the best and why its reported cost/feasibility matter;
- how the best run converged over generations when convergence data exists;
- what pipe diameters were selected and what hydraulic results were produced;
- how the selected result relates to the existing network inventory and map.

## Evidence from the current Python result contract

The existing Python API already produces substantially richer data than M7 currently forwards to the desktop:

- `OptimizationResult` contains `experiment`, `problem_snapshot`, `units`, `best_algo`, `best_run_index`, `best_position_m`, `best_score`, `best_feasible`, `node_pressures_m`, `pipe_velocities_ms`, `hydraulics_converged`, and `elapsed_seconds`.
- Each `RunRecord` contains algorithm, run index, seed, score, position, feasibility, execution time, convergence array, status, error message, NFE, hydraulic simulation count, NFE-to-best, and algorithm-specific diagnostics.
- The API already serializes the full experiment snapshot and offers CSV, Excel, and report ZIP exports. Those export actions remain out of scope for M8 and belong to M9.
- The desktop adapter currently forwards a reduced per-run summary (algorithm, run index, status, feasibility, cost, NFE, simulations, elapsed time, error) plus a best-result map payload. It currently omits per-run seeds, convergence arrays, run positions, best-design table data, and raw hydraulic result series from its terminal IPC result.
- The existing map payload already represents network geometry and result values for pressure, velocity, and diameter. M8 should extend the existing integration rather than create a second map renderer.

Python remains the source of truth. React must not reconstruct optimizer internals, hydraulic calculations, or feasibility rules.

## Architecture invariants

- Python remains authoritative for optimization, best-run selection, hydraulic simulation, units, constraint evaluation, and result normalization.
- The desktop adapter is a bounded transport/serialization layer. It may translate existing API result fields into a versioned desktop result DTO, but it must not recalculate scientific results.
- React owns presentation, filtering, sorting, chart interaction, and selection state.
- Tauri continues to own the native process boundary and IPC transport.
- The result payload is tied to the active network identity and the exact completed request ID. Stale or uncorrelated results must not replace the current result.
- Preserve the existing M7 map update path and M5/M6 state ownership.
- No automatic plugin discovery or changes to algorithm trust/registration.
- All optional or unavailable data must be represented explicitly. Never substitute zero, false, or fabricated samples for missing data.
- Keep the IPC protocol versioning discipline. Add a result-schema version to the optimization terminal payload before expanding it.

## M8.1 — Result contract and normalized data model

**Goal:** Define and test the complete, bounded result contract before building result-heavy UI.

- [x] Add a versioned optimization-result DTO to the desktop adapter (schema v1).
- [x] Forward experiment metadata needed to interpret the result: experiment ID/time where available, selected algorithms, requested run count, experiment seed, population, maximum generations, and constraint policy.
- [x] Forward every run's algorithm, run index, actual per-run seed, status, feasibility, cost, elapsed time, NFE, hydraulic simulation count, NFE-to-best, error message, and convergence series when present.
- [x] Forward each usable run design as pipe-ID keyed rows: pipe ID, selected diameter in the active display unit, fixed/variable status, and unit. Preserve authoritative network pipe ordering.
- [x] Forward best-run hydraulic result series keyed by element identity: junction pressure and pipe velocity with explicit units and availability/convergence status. Non-finite values are explicit null/invalid measurements.
- [x] Forward best-run identity, cost, feasibility, elapsed time, and hydraulic convergence. Preserve the existing map payload once in the terminal envelope (avoid duplicating its potentially large geometry inside the DTO).
- [x] Include explicit availability/status for optional hydraulic arrays, per-run design, and convergence; no synthetic measurements.
- [x] Bound run and element collections, then preflight the complete result frame against the existing 16 MiB IPC limit. Oversized results fail with an actionable diagnostic; scientific arrays are never silently truncated.
- [x] Add adapter tests for schema version, finite-number normalization, missing/partial/failed runs, pipe identity alignment, convergence preservation, and frame-size rejection.
- [x] Add frontend result types and request-correlated reducer state; controller rejects unsupported result schema versions.
- [x] Preserve M7 terminal-result compatibility: a legacy result without the new DTO still completes with its summary/map; unsupported DTO versions fail explicitly.

Acceptance: a real optimization result can cross IPC with all supported run records and result vectors aligned to the active network, and malformed or oversized data fails safely with an actionable diagnostic.

## M8.2 — Experiment overview and run explorer

**Goal:** Make all outcomes of the current experiment inspectable.

- [x] Add a dedicated Results & Analysis Dockview panel and default layout integration (existing saved layouts are preserved and receive the missing panel).
- [x] Add an experiment overview with best algorithm/run, best cost, feasibility, hydraulic convergence, total elapsed time, requested/completed/partial/failed/cancelled/not-started run counts, and evaluation/simulation totals.
- [x] Add a sortable/filterable run table showing algorithm, run number, seed, status, feasibility, cost, elapsed time, NFE, simulations, and error state.
- [x] Add a structured query bar with dynamic field/value autocomplete for `run:`, `algorithm:`, `status:`, `seed:`, and `feasible:`. Comma-separated values are OR within one field; separate clauses are AND. Preserve free-text matching.
- [x] Validate query syntax explicitly and provide keyboard-operable suggestions; filtering remains presentation-only and does not mutate result or run-selection state.
- [x] Distinguish Success, Partial, Failed, Cancelled, NotStarted, and unclassified source statuses. Unknown source values remain explicitly unclassified.
- [x] Allow selecting a run and show its own metrics plus explicit convergence/design availability indicators; clearly distinguish selected run from experiment-best run. Hydraulic arrays/map are explicitly attributed only to the best run. Detailed convergence visualization and engineering tables remain M8.3/M8.4.
- [x] Default selection is the best run; selection is held in central AppState so hiding/reopening the Dockview panel does not reset it.
- [ ] Handle experiments with no usable best run, all failed runs, and partial cancellation without crashing or presenting misleading empty states.
- [x] Result DTO and run explorer support multiple algorithms with a shared run count.
- [x] Verify the desktop can configure and execute multiple selected algorithms with one shared run count and inspect all resulting run records.
- [ ] Results remain in memory for the current application session only; no persistence/history in M8.

Acceptance: user can inspect all run outcomes, select any usable run, and understand the experiment's aggregate and per-run status without leaving the desktop app. The run explorer, structured query bar, and shared-run multi-algorithm configuration are locally validated. The detailed convergence chart and design/hydraulic tables are intentionally deferred to M8.3/M8.4.

## M8.3 — Convergence and performance analysis

**Goal:** Present actual algorithm progress data with correct run context.

- [x] Add an SVG convergence chart for the selected run using its recorded convergence array; no additional charting dependency.
- [x] Label the horizontal axis as recorded sample order (1-based display), not as an assumed evaluation count or universal generation axis.
- [x] Support overlay of up to four additional runs with the same declared sample-index semantics; null/non-finite samples remain gaps and unequal lengths are not padded with estimated values.
- [x] Show best cost, feasibility, NFE, hydraulic simulation count, NFE-to-best, and elapsed time for the selected run.
- [x] Make missing/empty/non-finite convergence explicit; never synthesize or interpolate data.
- [x] Keep terminal convergence history separate from the live progress state.
- [x] Add dependency-free Node.js tests for empty, one-point/isolated, continuous, partial/null, non-finite, no-finite-sample, and differing-length convergence arrays; render markers only for isolated samples so continuous traces remain marker-free.

Acceptance: plotted values are sourced from the Python run records, and the chart does not imply samples that were never recorded.

## M8.4 — Best-design and hydraulic results inspector

**Goal:** Make the selected run's engineering output inspectable and linked to the network.

- [x] Add a pipe design table with pipe ID, selected diameter, unit, and fixed/variable designation.
- [x] Add hydraulic result tables for junction pressure and pipe velocity, with explicit units and missing/non-converged states.
- [x] Show the authoritative hydraulic convergence status prominently; distinguish optimizer feasibility from hydraulic solver convergence.
- [x] Display the constraints and units used for the experiment so the result can be interpreted in context.
- [x] Allow selecting a pipe/junction in a result table and synchronize selection with Network Explorer, Inspector, and map using the existing central selection state. Rows whose IDs are absent from the loaded network remain visible but cannot change network selection.
- [x] Keep map mode/value selection consistent with the currently selected result. Hydraulic map values remain explicitly attributed to the experiment-best run when an alternate run is selected; they are never presented as alternate-run data.
- [x] Preserve source pipe classifications and diameter units in the design table; fixed/variable labels are displayed from the run DTO.
- [x] Add dependency-free tests for result identity alignment, unit preservation, missing/invalid measurements, hydraulic-array run attribution, and selected-run/map attribution.

Acceptance: the selected run's design and hydraulic data are traceable to exact network element IDs, and map/table selections remain synchronized.

## M8.5 — Integration and stabilization

**Lifecycle hardening implemented in this branch:**
- A network load/clear transition immediately invalidates the displayed experiment result and selected-run ID; a failed network load therefore cannot leave results visibly attached to the wrong network.
- Engine disconnect/fault cleanup also clears the selected-run ID together with the result and summary.
- Terminal completion is handled by a pure, independently tested transition helper. A completion carrying an older request ID is ignored; a valid completion preserves an explicit alternate-run selection only when that run exists, otherwise it selects the best run only when that row exists.
- If the DTO contains no run row matching its declared best-run identity, the experiment remains inspectable but no phantom run is selected.
- The frontend validates the versioned result DTO structure at the IPC boundary before dispatching it to result panels. Unsupported schemas, malformed run/design/convergence records, duplicate run IDs, invalid hydraulic measurements, and non-finite numeric fields fail the request with a diagnostic instead of reaching React consumers.
- A malformed result is rejected before the optimization map payload is applied, preventing a partially accepted completion from updating only the map.

- [ ] Verify a single-run and multi-run experiment.
- [ ] Verify mixed run outcomes (success, partial, failed, cancelled/not-started) using controlled test fixtures.
- [ ] Verify best-run selection and explicit alternate-run selection.
- [ ] Verify convergence chart for algorithms with available history and graceful behavior where history is unavailable.
- [ ] Verify diameter, pressure, velocity tables and map synchronization on Hanoi and Twoloop networks.
- [ ] Verify no stale results remain after a new run starts, a network is unloaded/replaced, the engine disconnects, or a request fails.
- [ ] Verify results from an older request ID cannot overwrite a newer experiment.
- [x] Run focused Python adapter tests, frontend production build, Rust cargo check, and Windows Tauri manual tests.
- [x] Update architecture documentation and acceptance checklist.

## Explicitly out of scope

- Persistent experiment history, save/load snapshots, database/storage, recent runs, cross-session comparison (M9).
- CSV, Excel, JSON snapshot, PDF/report ZIP export workflows and report management (M9).
- Algorithm import/trust management UI (M10).
- Sensitivity and advanced analysis (M11).
- Scientific algorithm, hydraulic solver, objective, constraint-policy, or best-run selection changes.
- Re-running hydraulics independently in the frontend.
- Multi-experiment orchestration, experiment scheduling, or parallel optimization.
- Full process-tree containment, installer/release hardening, broad performance optimization (M12).

## Validation and release criteria

M8 is complete only when:

1. The desktop result DTO is versioned, bounded, and covered by adapter tests.
2. All run records and convergence data are accurately transported from Python when present.
3. Overview and run explorer correctly represent every terminal run status.
4. Convergence charts use actual recorded values and truthful axis semantics.
5. Best-design and hydraulic inspectors use exact network IDs and explicit units/status.
6. Selecting a result row synchronizes with the existing network workspace/map.
7. Stale results cannot cross request/network boundaries.
8. Python full suite, frontend build, Rust check, and Windows manual acceptance all pass.
9. M7 run configuration and M5/M6 lifecycle/network workflows remain intact.
10. No persistence/export/history or scientific behavior changes are introduced.
