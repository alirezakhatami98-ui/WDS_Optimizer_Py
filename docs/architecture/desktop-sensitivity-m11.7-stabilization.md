# M11.7 — Sensitivity Integration & Stabilization

## Objective

Validate and stabilize the complete Desktop sensitivity workflow after M11.2–M11.6
integration. M11.7 is an integration and reliability milestone, not a feature
expansion or scientific-algorithm redesign.

## Baseline

- Base commit: `c47c7d7d04fa4f6559a9853fc5a938b8ab62f559`.
- M11.2: versioned plan/catalogue IPC and lifecycle contract.
- M11.3: Sensitivity Plan UI.
- M11.4: dedicated batch execution, progress, and cooperative cancellation.
- M11.5: SQLite persistence, History integration, diagnostics, and shared
  algorithm parameter mapping.
- M11.6: archived Markdown/CSV reporting and native export workflow.

## Invariants

- Python remains authoritative for catalogue metadata, plan validation,
  configuration mapping, execution, aggregation, persistence, and report
  generation. React is presentation/orchestration only; Rust remains a thin
  Tauri shell.
- Sensitivity execution remains a dedicated job type and shares the existing
  computational exclusion mechanism with optimization.
- No concurrent mutation of the loaded network or base optimization config.
- Cancellation is cooperative; completed point results remain durable and
  unstarted points remain explicitly represented.
- Execution failure, cancellation, all-infeasible scientific outcomes, and
  successful completion remain distinct states.
- Algorithm parameter values must reach the actual API v2 execution config,
  including values mirrored into `AlgorithmConfig.extra`. Plugin parameters
  continue through the existing sandbox; no Host-side custom source execution.
- Archive writes remain atomic and versioned. Export reads the archive, includes
  every planned point, and never fabricates missing metrics.
- No changes to scientific objective, evaluator, constraints, random-number
  behavior, or built-in algorithm semantics.
- No cloud dependency, telemetry, automatic package installation, or network
  requirement.

## Work packages

### M11.7.1 — Integration audit

Trace and inspect the complete path:

`catalogue → plan UI → validate → start → progress → cancel/complete →
archive → History → rename/delete → Markdown/CSV export`.

Review:
- IPC request/event names, schemas, versioning, and error behavior.
- Job lifecycle transitions and shared computational busy state.
- Progress ordering, terminal event delivery, stale job handling, and
  cancellation races.
- Archive migration and backward compatibility with existing optimization
  history.
- History pagination, batch point pagination, rename/delete isolation, and
  linked optimization archive integrity.
- Report reconstruction, metadata fidelity, Unicode, CSV typing, atomic save,
  and overwrite confirmation.
- Built-in and sandboxed plugin parameter routing.
- Resource bounds, malformed payload handling, and failure recovery.

Record findings and classify each as blocker, required fix, or accepted
non-blocking limitation. Do not change code before the audit establishes a
reproducible defect or missing acceptance case.

### M11.7.2 — Targeted integration fixes

Resolve only verified defects from M11.7.1. Add regression tests at the layer
where each defect occurs and an end-to-end test where unit-level coverage
cannot prove the behavior. Preserve all M11 invariants.

### M11.7.3 — Regression and compatibility

Run focused Python suites, complete Python test suite, frontend tests, TypeScript
build, Rust checks, and CI. Verify schema migration from supported prior
versions and ensure optimization workflows and archives are unchanged.

### M11.7.4 — Windows acceptance and packaging

Manually validate the complete workflow in Tauri on Windows, including:
- successful batch with multiple algorithms/parameters;
- cancellation during a point and between points;
- all-infeasible and failed/partial outcomes;
- app restart and History persistence;
- rename/delete behavior and linked archive safety;
- Markdown/CSV export, Unicode, overwrite confirmation, and cancelled dialog;
- plugin parameter execution through the sandbox;
- packaged runtime behavior and absence of orphan worker processes.

Packaging checks must use a clean build and must not rely on the developer
virtual environment being present beside the installed application.

## Exit criteria

- Every blocker and required fix from the integration audit is resolved with
  regression coverage.
- Full Python test suite, frontend tests/build, Rust checks, and GitHub CI pass.
- Existing optimization workflows and archive compatibility are verified.
- User-confirmed Windows Tauri acceptance passes for the complete sensitivity
  lifecycle, not only isolated panels.
- Packaged installation passes the agreed runtime and lifecycle checks.
- Documentation records exact commands, results, commit SHA, and any accepted
  non-blocking limitations.

## Non-goals

No new sensitivity methods, statistical inference, hydraulic/optimal-design
sensitivity integration, algorithm tuning, parallel batch execution, cloud
features, or public release/signing work. Any such work requires a separate
scope and review.
