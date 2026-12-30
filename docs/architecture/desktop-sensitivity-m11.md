# M11 — Sensitivity & Advanced Analysis (Desktop)

**Status:** M11.1–M11.4 complete; M11.5 in progress (M11.5.4 execution diagnostics implemented; local validation pending)  
**Branch:** `feature/tauri-python-m11-sensitivity-analysis`  
**Baseline:** `298d72f7388208eaa792ebcc45eee7266ff36b81`  
**Scope:** Desktop migration of the existing algorithm-parameter sensitivity workflow. This is an engineering milestone, not a release milestone.

## 1. Purpose and scope boundary

M11 transfers the existing Batch Sweep / Sensitivity Analysis workflow into the Tauri desktop application. The target is functional parity with the current Streamlit workflow, with improved desktop interaction, execution lifecycle, result inspection, and persistence.

The existing project contains three scientifically distinct analysis areas. They must not be conflated:

1. **Algorithm-parameter sensitivity:** sweeps optimizer configuration values and compares optimization outcomes. This is the current `wds_optimizer.sensitivity` workflow and is the primary M11 migration target.
2. **Hydraulic-model sensitivity:** perturbs physical network inputs and evaluates hydraulic responses for a fixed design. This exists separately under `wds_optimizer.hydraulics.sensitivity`.
3. **Optimal-design sensitivity:** studies how physical scenario changes affect fixed-design performance and re-optimized designs. This exists separately under `wds_optimizer.experiments.optimal_design_sensitivity` and has its own experimental protocol.

M11 must not rename an algorithm-parameter sweep as a hydraulic sensitivity study, or imply that a Batch Sweep computes global sensitivity indices. The OAT hydraulic and optimal-design workstreams remain distinct. Any future integration of those capabilities requires a separately reviewed scope and result model.

## 2. Repository audit

The audit was performed against the M10.5 baseline commit above.

### 2.1 Existing Python algorithm-sensitivity implementation

| Area | Current implementation | M11 direction |
|---|---|---|
| Parameter catalogue | `sensitivity/config.py` | Reuse as the source of parameter metadata and defaults |
| Single-parameter sweep | `sensitivity/runner.py` | Preserve public behavior; use as existing lower-level operation |
| Multi-parameter plan and batch | `sensitivity/batch.py` | Reuse `PlanRow`, `validate_plan`, `run_batch_sweep` |
| Reports | `reporting/sensitivity.py` | Reuse Markdown and CSV report generation |
| Underlying optimizer execution | `experiments/runner.py` | Keep algorithm execution and run semantics in Python |
| Background job in Streamlit | `app/jobs.py` | Do not reuse the Streamlit-specific job object as the desktop execution service |

The parameter catalogue is built dynamically from `ALGORITHM_REGISTRY`. It includes global settings (NS, MaxGen, number of runs, seed, constraint policy, and constraint thresholds) plus parameters declared by registered algorithms. Algorithm-specific parameters are namespaced as `ALGORITHM.parameter`; legacy parameter names are normalized for compatibility. Plugin-provided parameter metadata and `sensitivity_defaults` are supported by the catalogue.

The runner clones the base algorithm configuration and deep-copies the constraints for each sweep point. Constraint values entered in display units are converted to SI before execution. Algorithm-specific plugin values are routed through `AlgorithmConfig.extra` where appropriate.

The batch runner is a sequential orchestration layer over `run_experiment`: each enabled plan row/value pair becomes a point, and each point executes the selected algorithm for the configured number of runs. It reports point-level status, best/mean/std feasible score, feasibility percentage, elapsed time, and an advisory recommendation.

### 2.2 Existing Streamlit workflow

The existing UI exposes a Sensitivity Analysis dialog from the sidebar after an input network is loaded.

The dialog supports:

- selecting one or more algorithms;
- filtering the parameter catalogue to global parameters and parameters belonging to the selected algorithms;
- setting runs per point (1–50);
- editing a multi-row Plan;
- enabling/disabling rows;
- selecting a parameter and its candidate values;
- adding and deleting rows;
- resetting the plan to defaults;
- validation of values and parameter ownership;
- a rough run-count estimate before execution.

A parameter may appear only once in the plan. Changing a parameter resets its values to that parameter's declared defaults. Choice and Boolean parameters are presented using their declared options; numeric values are parsed and checked against declared bounds.

The run is started as a background job. Progress includes point-level and parameter-level completion, and the user can request cooperative cancellation. Completed points are retained when a batch is cancelled. Finalization stores the batch in the current Streamlit session, creates one History entry per point with a shared sweep-group identifier, and exposes the results in the Sensitivity report tab.

The report view supports selecting a completed batch, showing run metadata and point results, displaying recommendations/annotations, and exporting Markdown and CSV reports. The Python report module is the authoritative report formatting source.

### 2.3 Existing desktop baseline

The Tauri application already has:

- Dockview-based workspace and persistent panel layout;
- Python sidecar IPC protocol v1 over JSONL;
- a Python adapter with request dispatch, progress/result events, and cancellation for optimization;
- typed frontend request names in `desktop/src/services/pythonBridge.ts`;
- shared React application state in `desktop/src/state/AppState.tsx`;
- Optimization Workspace, Results & Analysis, History, Algorithm Manager, Network Explorer, and network map panels.

At the M10.5 baseline, there are no sensitivity-specific adapter request types or sensitivity-specific frontend panels/state models. The existing IPC event allowlist also has no sensitivity batch lifecycle events. Sensitivity must therefore be introduced as an explicit adapter workflow rather than hidden inside the ordinary `run_optimization` request.

### 2.4 Existing tests and evidence

The repository has focused tests for:

- dynamic sensitivity parameter catalogues and parsing;
- single-sweep parameter application and isolation;
- batch plan validation and execution;
- report generation and sensitivity pipeline behavior.

These tests protect the Python engine. M11 must add desktop-adapter protocol tests and frontend tests without weakening or replacing existing Python tests.

The repository also contains separate hydraulic-sensitivity and optimal-design-sensitivity suites. They are not substitutes for algorithm-sensitivity UI/IPC tests.

## 3. M11 architecture decisions

### 3.1 Python remains the scientific and orchestration authority

React is responsible for plan editing, display, user interaction, and rendering. Rust remains the thin Tauri shell. Python owns:

- authoritative parameter catalogue construction;
- parameter and plan validation;
- configuration cloning and parameter application;
- batch execution and optimizer invocation;
- point status and statistical aggregation;
- recommendation and report generation.

Do not reimplement optimizer configuration mutation, statistical summaries, or sensitivity calculations in TypeScript or Rust.

### 3.2 Add a dedicated sensitivity job lifecycle

Do not overload the existing optimization request with batch semantics. Introduce a dedicated sensitivity batch start/cancel lifecycle, with explicit request and event types.

The adapter should enforce one active computational job at a time unless a future concurrency design explicitly proves that simultaneous optimization and sensitivity execution are safe. A sensitivity batch must not mutate the loaded network, the active optimization workspace, or the base configuration.

The adapter should:
- validate the complete request before starting work;
- construct typed `PlanRow` instances from validated JSON;
- snapshot the current network and optimization inputs needed by the batch;
- run `run_batch_sweep` in a controlled background execution context;
- stream progress and point-completion events;
- support cooperative cancellation;
- return a structured final result, including partial results when cancelled;
- report failures without losing already completed points.

Do not pass arbitrary Python objects over IPC. Use versioned JSON-compatible request and event payloads. Large result payloads may require a separate bounded retrieval/export path rather than a single unbounded IPC message.

### 3.3 Request and event contract

The final schema is to be frozen during M11.2. The minimum logical contract is:

**Start request**
- loaded network/session identity or a validated reference to the current problem;
- selected algorithm IDs;
- enabled plan rows: stable row ID, canonical parameter key, owning algorithm, typed values;
- runs per point;
- experiment seed;
- optional user-facing batch name.

**Progress event**
- batch/job ID;
- phase;
- completed and total point counts;
- current row/parameter and current value when available;
- algorithm and run-level progress fields when available;
- elapsed time and cancellation state.

**Point result**
- row ID, canonical parameter, algorithm, tested value;
- point status and bounded error information;
- best/mean/std feasible score, feasibility percentage, elapsed time;
- enough experiment metadata to create or retrieve the corresponding History record.

**Final result**
- batch ID and batch status;
- all completed point results;
- cancelled flag;
- points completed / total;
- total elapsed time;
- recommendations and report/export capability.

Event payloads must be validated on both sides. Unknown protocol versions, malformed values, invalid row IDs, and inconsistent counts must fail safely.

### 3.4 Plan identity and validation

The frontend should preserve stable row IDs while the user edits the plan. The Python side must treat the submitted plan as untrusted input and call the existing `validate_plan` after constructing typed rows.

Validation must include:
- at least one enabled row;
- selected algorithm exists;
- parameter exists in the current dynamic catalogue;
- algorithm ownership matches the parameter;
- values are non-empty and type-correct;
- numeric values satisfy declared bounds;
- choice/Boolean values are declared;
- global settings are handled consistently;
- duplicate parameter rows are rejected (matching current UI behavior).

The adapter must not trust a frontend-provided display label or metadata as authoritative.

### 3.5 Cancellation and partial results

Cancellation is cooperative and must not corrupt the current point. A request to cancel should stop at the next safe cancellation check in the existing experiment runner. Completed points remain available; the current point may return partial/Cancelled semantics according to the existing runner result.

The desktop UI must distinguish:
- queued/not started;
- running;
- completed successfully;
- completed with all runs infeasible;
- failed point;
- partially completed/cancelled batch.

Do not present an infeasible optimization result as an execution failure. Do not silently drop failed or not-started points from denominators or status summaries.

### 3.6 Persistence and History

The batch should be a first-class persistent desktop artifact, not transient React state. It should integrate with the existing desktop persistence/history architecture only after a stable batch result schema is defined.

Preserve the existing conceptual relationship: each point may produce a History entry, and all entries from one batch share a stable group/batch identifier. Reopening the application must not lose a completed batch or its point-to-history associations.

Avoid storing the full nested `ExperimentResult` in every IPC event. Store the durable result once and use IDs/references for later retrieval.

### 3.7 Reporting

Reuse `batch_report_markdown` and `batch_report_csv` from `reporting/sensitivity.py`. Do not create a second report implementation in React.

M11 reporting should expose:
- batch metadata and input identity;
- selected algorithms, plan rows, values, runs per point, and seed;
- per-point status, best/mean/std score, feasibility percentage, and elapsed time;
- recommendation and its reason;
- warnings, failures, cancellation, and incomplete-point information.

Existing recommendation logic is heuristic (lowest mean among successful feasible points, flat-line threshold, and variance annotations). It must be labelled advisory, not a formal statistical significance test or a global sensitivity index. The current report's statistical annotations must not be upgraded to inferential claims without a separately reviewed statistical design.

### 3.8 Security and local-first behavior

Sensitivity execution uses the same local Python engine and trusted algorithm execution rules as the existing optimizer. Custom algorithms must continue to be executed through the established Worker sandbox integration; no new Host-side source import or execution path may be introduced.

No cloud service, telemetry, automatic package installation, or network dependency is required. Batch artifacts remain local.

## 4. Proposed milestone breakdown

### M11.1 — Architecture & Repository Audit
**Status: Complete**

- [x] Inspect existing Python sensitivity catalogue, single-sweep and batch runners.
- [x] Inspect Streamlit Plan editor, validation, execution, cancellation, History integration, and report workflow.
- [x] Inspect desktop IPC, state, panels, and existing persistence boundaries.
- [x] Separate algorithm-parameter sensitivity from hydraulic and optimal-design sensitivity.
- [x] Record architecture and compatibility decisions.

### M11.2 — Plan Model & IPC Contract
**Status: In progress — catalogue and plan-preflight contract implemented; execution lifecycle remains M11.4.**

- [x] Define versioned JSON catalogue and plan-validation request/response contracts.
- [x] Add Python adapter request dispatch for catalogue retrieval and plan preflight.
- [x] Add dynamic parameter-catalogue retrieval from the active Python algorithm registry.
- [x] Validate row identity, selected algorithms, parameter ownership, exact value types, bounds, choices, duplicates, run count, seed, and stale catalogue revisions.
- [x] Return point count and estimated optimizer-run count without starting scientific work.
- [ ] Add the dedicated sensitivity execution/cancellation job state with M11.4; no batch execution is exposed by M11.2.
- [x] Add protocol decoder, adapter dispatch, stale-catalogue, malformed-plan, and busy-state tests.
- No batch execution or cancellation is exposed by M11.2.

**M11.2 contract details:** request types are `list_sensitivity_parameters` and `validate_sensitivity_plan`. Both use the existing IPC envelope protocol v1; the sensitivity payload itself carries `contract_version: 1`. Catalogue responses include a SHA-256 `catalogue_revision`, canonical parameter keys, type/bounds/choices/defaults, active algorithm IDs, and explicit input limits. Validation requests must echo the catalogue revision, so a registry change between catalogue retrieval and preflight fails closed. The preflight response includes enabled row count, total point count, and estimated optimizer-run count. It does not launch a batch or mutate the active optimization configuration.

### M11.3 — Sensitivity Plan UI
**Status: Complete — automated tests, production build, and manual Windows Tauri acceptance passed.**

- [x] Add a dedicated Sensitivity Plan Dockview panel and include it in default and restored workspaces.
- [x] Retrieve the live parameter catalogue through `list_sensitivity_parameters`.
- [x] Select algorithms from the Python registry catalogue; custom algorithms are selectable only when Algorithm Manager confirms the current trusted SHA-256 revision.
- [x] Add, enable/disable, edit, and remove stable-ID plan rows.
- [x] Parse integer, float, Boolean, and declared-choice values into typed JSON values.
- [x] Assign an algorithm to each row. Algorithm-owned parameters bind to their owner; global parameters expose an explicit selected-algorithm control.
- [x] Configure runs per point and experiment seed.
- [x] Submit preflight through `validate_sensitivity_plan` and display Python's authoritative enabled-row, point, and optimizer-run counts.
- [x] Keep the panel preflight-only: no batch execution or optimization starts in M11.3.
- [x] Add Node tests for typed parsing and validation-payload construction.
- [x] Run `npm run test:sensitivity` (4 passed) and `npm run test:results` (24 passed).
- [x] Run `npm run build` (`tsc -b` and Vite production build succeeded; Vite reported only the existing large-chunk advisory).
- [x] Complete manual Windows acceptance in `npm run tauri dev`; user confirmed the panel workflow passed.

**M11.3 implementation notes:** the panel uses the existing IPC envelope protocol and `result`/`error` events; no new event type is required. The catalogue request is sent only after the adapter event subscription is established. Global parameters have an explicit per-row algorithm selector because the existing `PlanRow` model always identifies one algorithm, even when the parameter itself is global. Algorithm-specific parameters bind to their catalogue owner. The UI prevents deselecting an algorithm while a plan row still references it. Candidate values are comma-separated in the editor and converted to exact JSON types before Python preflight. Python remains authoritative for duplicate detection, parameter ownership, bounds, choices, and stale catalogue revision checks.

### M11.4 — Batch Execution & Progress
**Status: Complete — Python regression tests, frontend tests/build, GitHub CI, and manual Windows Tauri acceptance passed.**
- [x] Correct batch status classification so execution failures/cancellation are not mislabeled as all-infeasible.
- [x] Preserve every planned point, including explicit NotStarted values after cancellation.
- [x] Add dedicated `start_sensitivity_batch` and `cancel_sensitivity_batch` requests using the shared computational-job lock.
- [x] Connect the lifecycle state machine to the real Python batch runner, including monotonic point progress.
- [x] Stream generation progress and point-completion summaries without serializing nested ExperimentResult objects.
- [x] Recheck the loaded network digest before and after the batch; build a fresh isolated problem and base config for the batch.
- [x] Add React start/cancel controls, a live point-results table, and shared busy-state locking with Optimization Workspace.
- [x] Add tests for status classification, cancellation retention, adapter busy/cancel behavior, flat result payloads, and config/problem isolation.
- [x] Verify Python regression tests and desktop production build on the developer workstation.
- [x] Complete manual Windows Tauri acceptance; user confirmed all manual tests passed.

### M11.5 — Results, History & Persistence
**Status: In progress — M11.5.1 archive store and M11.5.2 terminal persistence implemented; M11.5.3 History integration implemented, local validation pending.**

- [ ] Define a versioned, JSON-safe durable batch record and stable batch ID.
- [ ] Integrate per-point records with History and stable batch grouping.
- [ ] Restore batch records and point associations after app restart.
- [ ] Reopen a batch and inspect all point results.
- [ ] Preserve failed, infeasible, cancelled, and not-started statuses.


### M11.5.2 — Terminal batch persistence

The adapter now connects the batch worker to
`SensitivityBatchArchiveStore`. Each terminal outcome receives an opaque
UUID batch ID and opaque UUID point IDs. The batch manifest records the
validated catalogue revision, selected algorithms, typed plan rows, run count,
seed, and non-path optimization settings. Input provenance is captured as
SHA-256 fingerprints for the INP, diameter, and cost files; only the network
basename is retained as display metadata.

The adapter materializes one point row for every submitted plan value. Points
without a completed runner summary remain `NotStarted`; partial/cancelled
runs preserve summaries observed before cancellation or failure. Batch header
and all points are committed in one SQLite transaction before the terminal
`sensitivity_completed` event is emitted. A persistence failure is reported
separately in `history_archive` and does not rewrite a successful scientific
execution outcome as an optimizer failure.

The implementation is covered by
`tests/test_desktop_sensitivity_persistence.py`. Local regression and
Windows packaged-app verification are pending. History list/open/rename/delete
operations and the batch detail view remain the next M11.5 slice.


### M11.5.3 — History integration

History now merges optimization archives and sensitivity batches into one
chronologically ordered metadata list while retaining an explicit item
`kind`. Batch detail retrieval returns a bounded first page of point summaries;
a separate `list_sensitivity_batch_points` request retrieves subsequent pages.
The UI renders batch plan rows and point-level status/score/feasibility
summaries without presenting them as full optimization snapshots.

Rename and delete dispatch by item kind. Deleting a sensitivity batch removes
only its batch and point rows; it does not cascade into any referenced
optimization archive. The existing optimization History detail, Results
Analysis restoration, tabular export, portable snapshot, and reproducibility
report paths remain optimization-only.

The adapter IPC tests cover merged batch listing, batch detail retrieval,
point pagination, and batch-scoped rename/delete. A failed runner batch remains
`failed` in the job lifecycle and durable archive; partial point failures remain
visible at point level. Merged History reads are bounded to the first 500
combined entries per query; search/status filters can narrow larger histories.
Local Python tests, frontend tests/build, and manual restart acceptance are pending.

### M11.5.4 — GA execution diagnostics

The GA API v2 result now reports the effective parameter values received by
the algorithm (ga_pc, ga_pm, selection, tournament size, population,
generation count, and variable/diameter counts). The run seed is recorded
separately for every run. It also reports operator activity without changing random draws or optimization decisions:

- crossover pair opportunities and executed crossover events;
- mutation gene trials, selected loci, effective mutations after elite
  preservation, and selected loci whose allele actually changed;
- completed generations.

The batch runner aggregates these counters across the runs in each point.
The live Point results table and persistent History detail expose the
effective parameters and observed rates. Point diagnostics are stored as
bounded JSON in the sensitivity point archive. Database schema 3 → 4 adds
the diagnostics column with an empty-object default, preserving existing
History records.

The crossover observed rate is events divided by eligible pair opportunities.
Mutation selected rate is selected loci divided by all Bernoulli trials;
applied rate excludes mutations subsequently overwritten by elite
preservation. These are execution counters, not statistical sensitivity
indices. For a one-variable network, crossover opportunities are zero by
algorithm design. Non-GA algorithms currently return no operator-specific
diagnostics.

The Parameter and Algorithm columns are now separate in both live results
and History, avoiding ambiguous concatenated labels. Local regression,
frontend build, and Windows Tauri acceptance remain pending.

### M11.6 — Reports & Export
- Reuse Python Markdown and CSV report generators.
- Export through the existing desktop local-file export patterns.
- Verify report content, filenames, units, and incomplete-run disclosure.

### M11.7 — Integration & Stabilization
- Full Python, adapter, and frontend regression suites.
- Manual Windows acceptance with Hanoi and Two-loop.
- Built-in and trusted custom algorithm sweeps.
- Cancellation, partial failure, restart persistence, and report export.
- No public-release or distribution work is implied.

## 5. M11.1 acceptance

M11.1 is accepted when:
- the existing algorithm-sensitivity workflow and its boundaries are documented;
- the desktop integration point and IPC lifecycle are defined;
- existing Python behavior is identified for reuse;
- persistence, History, cancellation, and report requirements are explicit;
- implementation can proceed without changing the existing optimizer's scientific behavior or public API contracts.

## 6. Open implementation questions

These are intentionally deferred to M11.2/M11.3 and must be resolved before code is written:

1. **Batch persistence format:** whether the desktop archive stores a normalized batch manifest plus point records, or a versioned serialized representation of the existing result model. Prefer explicit JSON-safe records and stable references over Python pickle.
2. **Progress granularity:** how much per-generation progress to forward while preserving responsive UI and bounded IPC traffic. Coalesce progress events; never coalesce away point-completion or terminal events.
3. **Batch size guard:** choose and document a maximum planned point count and a warning threshold based on actual runtime/memory measurements. Do not arbitrarily copy a Streamlit display estimate as a hard execution limit.
4. **Custom algorithm availability:** define how the dynamic catalogue reports trusted/available algorithms and how it refreshes if the Algorithm Manager changes.
5. **History semantics:** decide whether point History entries are materialized at point completion or batch finalization, while ensuring a cancelled batch retains all completed points.

## 7. Explicit non-goals

M11 does not:
- merge algorithm, hydraulic, and optimal-design sensitivity into one ambiguous feature;
- introduce Morris, Sobol, Monte Carlo uncertainty attribution, or new global sensitivity mathematics;
- alter the scientific behavior of GA, PSO, DE, SADE, or custom algorithms;
- change the public optimization API without a separate compatibility review;
- execute custom algorithm source in the desktop Host;
- add cloud execution, telemetry, online dependencies, or automatic package installation;
- perform signing, public release, or distribution work.

## 8. Audit conclusion

The repository already has a usable Python algorithm-parameter sensitivity engine and a functioning Streamlit workflow. The principal M11 work is therefore desktop orchestration and product integration: a dedicated IPC lifecycle, plan editor, progress/cancellation, durable batch results, History grouping, and report export.

The strongest implementation path is to preserve the existing Python catalogue, validation, batch runner, and report generators, while adding a desktop-specific adapter boundary and React presentation. This minimizes scientific regression risk and avoids duplicating the sensitivity logic across languages.

### M11.2 backend job-state contract

The backend now also defines a thread-safe, execution-independent lifecycle
state machine in `desktop_sensitivity_job.py`. It is a contract foundation,
not an active job manager: it does not create threads, call
`run_batch_sweep`, or expose start/cancel IPC requests.

The versioned state snapshot contains:
- `state_version`, `job_id`, and `status`;
- `points_done` and `total_points`;
- `cancel_requested`;
- a bounded error string for failed jobs.

Allowed transitions are:
- `accepted → running`;
- `accepted → cancelled` when cancellation arrives before worker start;
- `running → cancelling → cancelled` for cooperative cancellation;
- `running → completed`;
- any non-terminal state may transition to `failed`.

Terminal states (`completed`, `cancelled`, `failed`) cannot be reopened or
transitioned again. Point counts are validated against the declared total,
and a cancelled/failed batch can retain the number of completed points. The cancellation flag records that a request was made and remains true in the terminal snapshot.
M11.4 will connect this state machine to the actual batch worker and IPC
events; it must not create a second independent cancellation mechanism.


### M11.3 frontend test command

Run `npm run test:sensitivity` from the `desktop` directory to exercise typed value parsing and versioned preflight payload construction.


### M11.4 execution IPC details

The execution request reuses the version-1 sensitivity plan contract and adds a
separate `optimization` input snapshot (input paths, display-unit constraints,
population/generation settings, fixed pipe IDs, constraint policy, and
selected algorithm parameter values). Python revalidates the plan before
accepting the job. The loaded INP path and SHA-256 digest must still match the
active network; the batch builds an isolated problem and a fresh base
AlgorithmConfig rather than mutating the Optimization Workspace state.

The request ID is also the sensitivity job ID. Dedicated cancellation targets
that ID and transitions the shared lifecycle through its cooperative
cancellation state. Point events carry scalar summaries only. The terminal
event contains a flat list of point summaries, including NotStarted entries;
nested ExperimentResult objects are never serialized through IPC. The
frontend shares the active-compute lock state with Optimization Workspace.


### M11.4 acceptance record

M11.4 was verified on the developer workstation after commit
`5dd59b51dae5d95b0618b4266370871ce39d0445`:

- Python tests: 136 passed across batch, job lifecycle, sensitivity protocol,
  and adapter protocol suites.
- Frontend sensitivity tests: 4 passed.
- Frontend results regression tests: 24 passed.
- TypeScript project build and Vite production build succeeded. Vite emitted
  only the existing advisory about the large CodeEditor and main application
  chunks; there were no build errors.
- Manual Windows Tauri acceptance: user confirmed all tests passed.
- GitHub Actions for the commit: lint and tests workflows both completed with
  success.

### M11.5 persistence and History audit

The existing desktop archive is an optimization-specific persistence model:

- SQLite stores immutable optimization snapshots in the `experiments` table,
  with indexed metadata for bounded History listing.
- Archive envelope schema version 1 and database schema version 2 validate
  optimization fields such as algorithms, requested/completed run counts,
  best run, feasibility, input fingerprints, and the Python experiment
  snapshot.
- History listing returns metadata only; a selected archive snapshot is read
  separately. Rename/delete operations are archive-ID based.
- The History UI and `HistoricalResultView` currently model an optimization
  result and its selected run. They are not yet a batch-sensitivity result
  model.
- M11.4 sensitivity state is currently live application state; it is not yet a
  durable batch artifact and does not survive process restart.

**Architecture constraint for M11.5:** do not force a sensitivity batch into
the existing optimization snapshot shape. A batch has a different identity
and lifecycle: plan/catalogue revision, multiple parameter-value points,
point statuses (including NotStarted), aggregate summaries, and references
from points to their originating optimization experiments where available.
The implementation must define a separate versioned sensitivity-batch record
and stable point identities, while keeping the existing optimization archive
schema and restoration behavior backward-compatible. History should expose a
clear batch-to-point relationship without duplicating full nested
ExperimentResult snapshots in every point record.

M11.5 must settle whether batch manifests and point summaries are stored in
dedicated SQLite tables or as a versioned JSON document with indexed metadata.
Whichever representation is selected, writes must be transactional, IDs
stable, reads bounded, and malformed/unsupported records must fail closed.


### M11.5.1 — Durable batch archive contract

The first M11.5 implementation slice establishes the persistence model before
History UI integration.

#### M11.5.1 implementation status

The first persistence slice is implemented in
`persistence/desktop_sensitivity_archive.py`:

- database schema migration 2 → 3 creates dedicated batch and point tables;
- version-1 batch envelopes and point summaries are validated before writes;
- manifest and aggregate payload sizes are bounded, JSON is strict, and
  non-finite summary values use the existing tagged-number convention;
- batch header and all point rows are inserted in one SQLite transaction;
- metadata listing and point retrieval are paginated; rename/delete are scoped
  to the batch ID;
- optional optimization archive references are accepted only when the target
  archive exists, and deleting a batch does not delete that archive.

Automated tests have been added for migration compatibility, round-tripping,
tagged non-finite metrics, duplicate IDs/indices, malformed values, bounded
queries, atomic rollback, and deletion isolation. Local execution of these
tests and the existing archive regression suite remains pending.

#### Record model

Use dedicated SQLite tables; do not extend the optimization-specific
`experiments` row shape or store a sensitivity batch as a fake optimization
snapshot:

- `sensitivity_batches`: one immutable batch header per completed/terminal
  batch. Stores stable batch ID, display name, creation timestamp, terminal
  status, network name, point counts, run count, elapsed time, input
  fingerprints, and a versioned JSON manifest.
- `sensitivity_batch_points`: one row per planned point, keyed by stable
  point ID and unique (batch ID, point index). Stores row ID, canonical
  parameter, algorithm, typed value JSON, point status, score/feasibility
  summaries, elapsed time, error text, and optional optimization archive ID.
  The optional archive reference is null unless a real optimization archive
  exists; M11.5 must not fabricate one.

The manifest captures the authoritative submitted plan and execution context:
selected algorithms, catalogue revision, plan rows and typed values, run
count, seed, base optimization settings, network path/name metadata, and
input SHA-256 fingerprints. Secrets and arbitrary Python objects are excluded.
The manifest and every point payload must be strict bounded JSON; non-finite
numbers use the existing tagged numeric encoding rather than non-standard JSON.

#### Lifecycle and statuses

Persist the final terminal record atomically after the batch execution reaches
a terminal state. A crash before the transaction commits leaves no misleading
completed record. The final batch status is `completed`, `cancelled`, or
`failed`; each point preserves the runner's exact status:
`Success`, `Partial`, `AllInfeasible`, `Failed`, `Cancelled`, or
`NotStarted`. A failed batch may still contain completed point results.
Infeasibility is a scientific outcome, not a persistence or execution error.

#### Compatibility and query behavior

- Increment the archive database schema from 2 to 3 using a transactional,
  additive migration. Existing `experiments` rows and schema-v1 optimization
  archive envelopes remain unchanged.
- Batch envelope schema starts at version 1 and is independently validated.
- Batch insertion of header and all planned points is one SQLite transaction;
  duplicate IDs, duplicate point indices, malformed references, unsupported
  versions, oversized JSON, and invalid numeric values fail closed.
- History queries remain bounded and return metadata only. Opening a batch
  fetches its manifest and paginated point summaries separately.
- Renaming/deleting a batch must operate on its batch ID. Deleting a batch
  does not delete any referenced optimization archive.
- Batch and point IDs are opaque stable identifiers; never derive them from
  parameter names or values.

#### Explicit non-goals

M11.5 does not persist full per-point `ExperimentResult` snapshots because
the current batch runner exposes summaries, not independent durable
optimization snapshots. It does not duplicate optimization snapshots,
change the optimizer runner, or add cross-record cascade deletion. A future
requirement for reopening full hydraulic run details must add an explicit
per-point snapshot contract and size budget.


### M11.5.5 — Shared algorithm parameter mapping

A shared `set_algorithm_parameter` function now applies registry metadata to
both representations consumed by API v2: the typed AlgorithmConfig family
field declared by `maps_to`, and `extra[short_id][param_key]`. This avoids
stale UI values in `extra` masking newer values assigned by a sensitivity
sweep or another configuration path.

The Streamlit parameter builder and sensitivity runner both delegate to this
shared function. Plugin parameters without a `maps_to` field continue to be
stored only in their namespaced `extra` mapping. No algorithm implementation,
random-number sequence, evaluation, or scientific operator logic is changed.

Automated coverage includes every registered parameter for GA, PSO, DE, and
SADE at the API-v2 configuration boundary, plus real batch-to-experiment-to-
API-v2 execution coverage for one mapped parameter per built-in algorithm.
The existing real GA operator-diagnostics integration test remains the
strongest end-to-end behavioural check for crossover and mutation.

**Acceptance still requires local execution** of the focused Streamlit,
sensitivity, and API-v2 regression suites, followed by manual checks of the
four built-in algorithms in the Streamlit and Desktop workflows.
