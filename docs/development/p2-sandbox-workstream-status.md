# WDS Optimizer Sandbox - Workstream Status

**Last reconciled:** 2026-12-20
**Source baseline:** a6bc2d7717e7a193295d9a098e26afb10b500a2b
**Branch:** work/p2-windows-sandbox

> This file is the operational detail behind the P0-P6 roadmap. It records current work, remaining tasks, dependencies, and evidence boundaries. The master plan remains the single source for the top-level phase map.

## Summary

| Workstream | Status | Immediate focus |
|---|---|---|
| P0 - Architecture/governance | Baseline established; ongoing | Maintain contracts and evidence discipline. |
| P1 - Trusted Worker runtime/transport | Implemented in slices; integration gaps | Close remaining Windows verification and end-to-end coordinator conditions. |
| P2 - Durable Service state/recovery | V2 foundation; V3 isolated model | Complete P3 migration and production integration only behind explicit gates. |
| P3 - V2-to-V3 migration/cutover | **ACTIVE - INCOMPLETE** | Test-only migration entry point, preservation, rollback, uncertain commit, cutover review. |
| P4.1 - Service identity/trust provisioning | **ACTIVE FEASIBILITY WORK; NOT TRUSTED/PROVISIONED** | Validate fixed public-only P-256 trial fixtures and command sequence on a disposable software TPM/emulator; protected ACL and Service identity gates remain open. |
| P4.2 - Native Endpoint | **FIXED-CHILD PROTOTYPE MATRIX COMPLETE; AUTHENTICATION OPEN** | Preserve prototype boundary; next distinct task is connected-client authentication/session binding. |
| P4.3-P4.5 - Remaining native controls | **BLOCKED / NOT VERIFIED** | AppContainer/Job, hard storage limits, authenticated evidence/recovery, production ACLs. |
| P5 - End-to-end integration | Not complete | Wait for prerequisite P1/P2/P4 evidence and gates. |
| P6 - Release qualification | Not started | Independent review and platform/adversarial matrix. |

## P1 - Trusted Worker runtime and transport

**Status:** Implemented in slices; P1 exit condition not met.

### Implemented foundations
- Curated Worker runtime builder/manifest and trusted bootstrap foundations.
- Controlled import-path and runtime self-check foundations; NumPy closure tested on the reported Windows CPython 3.12 environment.
- Two-direction anonymous-pipe transport and explicit inherited-handle launch path for the trusted prototype.
- Run-scoped preamble/handshake, bounded framing, closed schemas, sequencing, correlation, replay and state validation.
- Host-owned Evaluator adapter and Worker Remote Evaluator façade.
- Real Windows subprocess RPC self-check using repository-owned trusted test code.
- Cooperative cancellation reception and Host/Worker RPC cancellation path in focused tests.
- Pure Supervisor model, injected RunSupervisor, dispatcher, watchdog, and resource ownership/recovery slices.

### Remaining
- Complete and maintain the supported CPython/Windows packaged-runtime matrix.
- Finalize transport caps from representative payload measurements; current limits remain provisional.
- Complete target-Windows verification for resource-bundle, pipe-cleanup, ResourceFactory, and recovery-owner changes where the historical log records pending verification.
- Resolve remaining watchdog/reader failure and integration conditions.
- Do not wire a production-quality coordinator until independent security gates are available.

### Exit condition
A reproducible trusted-code end-to-end subprocess prototype with one authoritative Supervisor-owned lifecycle, confirmed process exit, correct Host Evaluator ownership, no in-process fallback, and unchanged legacy public route.

## P2 - Durable Service state and recovery

**Status:** V2 foundation exists; V3 model and adapters are isolated; production migration/cutover is not complete.

### Implemented foundations
- Durable v2 SQLite state-store and recovery foundations.
- Separate schema-v3 action-intent/lifecycle model and production-schema harness.
- Atomic v3 action-intent transaction, CAS phase transition, semantic journal verifier, and read-only recovery/evidence review slices.
- Version-specific schema inspection/dispatch and read-only request/startup assessment components are tracked under P3.

### Remaining
- Keep the active database/default initializer on v2 until a separately reviewed migration is complete.
- Do not infer native resource state from persisted records or read-only evidence DTOs.
- Complete migration and consumer cutover under P3.
- Production Service startup, authenticated native evidence, and actual native cleanup remain gated.

## P3 - V2-to-V3 migration and consumer cutover

**Status:** ACTIVE - INCOMPLETE.

### P3.1 - Consumer inventory and read-path separation
**Status:** Internal inventory complete; external compatibility decision open.
- Tracked-file lexical inventory and public import/export review found no internal production-source call site of the two v2 resource-operation writers outside their definitions. External/downstream and dynamic/reflection-based use remain unknown.
- External/downstream callers, untracked local integrations, and dynamic/reflection-based use remain unknown compatibility limits.
- Immutable v2 archive and separate legacy-quarantine model defined.
- Read-only archive, legacy recovery, typed-evidence review, and aggregate startup-report adapters implemented in slices.
- Version-specific schema inspection/dispatch, Run status readers, startup readiness classifier/assessment, and GetServiceStatus assessment wiring implemented in slices.
- Historical evidence includes target-Windows focused test runs; see the migration-readiness and consumer-audit contracts.

### P3.2 - Writer and lifecycle boundary
**Status:** PARTIAL.
- Design-only V2 Writer Retirement and lifecycle boundary contract established in `p2-sandbox-v2-writer-retirement-contract.md`; no source/API behavior changed.
- The v3 lifecycle controller already guards RELEASED and FAILED-cleanup completion on the isolated full-Service v3 fixture; it is not wired into the active Service.
- User-reported startup-review + transactional-rename feasibility tests: **8 passed in 1.46s** (2026-12-19).
- Typed read-only v2/v3 dispatcher and startup assessment slices have target-Windows evidence.
- Remaining:
  - Prevent all active post-cutover writes to the v2 resource-operation journal.
  - Move lifecycle predicates to v3 action attempts, resource incarnations, and legacy quarantine.
  - Verify RELEASED/FAILED cleanup invariants for every resource and unresolved legacy case.
  - Add Service-boundary concurrency, idempotency, crash-after-commit, uncertain-commit, and retry tests.
  - Decide external compatibility/deprecation policy for submodule-exported v2 store methods.
  - Added read-only versioned Router composition in `service_request_router.py`; the factory selects the existing v2 or full-Service v3 stack and exposes only GetRunStatus/GetServiceStatus.
  - User-reported tests: v2 Store + v3 lifecycle guard + v3 production schema: **67 passed in 4.45s**; Store dispatcher: **12 passed in 1.14s**; router/startup/readiness/dispatch/lifecycle regression: **74 passed in 4.77s**; initial versioned Router composition: **3 passed in 0.66s**.
  - At `a6bc2d7`, user-reported focused composition/lifecycle/schema/dispatch/router/status regression: **67 passed in 4.99s** (Windows, Python 3.12.10, pytest 9.2.0). The selected v3 Controller tests include a real guarded RELEASED transition plus stale-version, unresolved-action, and unclosed-resource rejection paths.
  - Source review confirms that the selected v3 Controller is bound to the exact selected Store/Verifier/database, but the read-only Router does not invoke it; state-changing operations remain rejected and active Service lifecycle integration is incomplete.
  - Remaining: decide whether the submodule-level `SQLiteServiceStateStore` API is supported externally and define a release/deprecation policy; complete production-Service lifecycle integration and concurrency/crash/uncertain-commit/retry tests.
  - GetServiceStatus remains read-only. No state-changing request is exposed by the Router, and this composition is not an active Service/transport integration.

### P3.3 - Migration implementation
**Status:** NOT COMPLETE.
- Versioned-composition lifecycle tests have passed at `a6bc2d7`. Migration remains gated on the external API compatibility decision, production-Service lifecycle integration, and explicit migration preservation/fault contracts.
- A transactional SQLite rename feasibility test exists, including commit/reopen and rollback/reopen paths.
- Remaining:
  - Implement a separate test-only v2-to-v3 migration entry point; do not wire it into default initialization.
  - Preserve every v2 row, ID, field, index/constraint, Run, idempotency record, transition journal entry, and Service instance identity.
  - Migrate legacy operations only into immutable archive and explicit quarantine; do not invent v3 action attempts or resource sequences.
  - Expand rollback injection across archive-index replacement, v3 table/index/trigger DDL, quarantine, schema marker, full schema verification, and pre-COMMIT; verify the reopened database is exactly v2 and the original index is restored.
  - Engine-generated `SQLITE_BUSY` is now covered at both `BEGIN IMMEDIATE` (competing writer reservation) and COMMIT (concurrent reader lock); read-only reopen must prove unchanged v2. Foreign-key/duplicate-ID/unknown-value fixtures and independent review remain open.
  - Do not describe synthetic acknowledgement loss or the SQLITE_BUSY lock conflict as disk/VFS/fsync/power-loss fault injection.
  - Verify the result with the full-Service schema contract and semantic verifier.

### P3.4 - Controlled cutover
**Status:** NOT STARTED.
- Independent review of migration code, consumer inventory, and rollback evidence.
- Explicit schema/version gate in Service initialization only after P3.1-P3.3 pass.
- Retire or hard-disable v2 write APIs at the active Service boundary.
- Full Service/recovery/lifecycle regression and documented backup/rollback/compatibility policy.

### P3 exit condition
Atomic, reversible migration; preservation and auditability of all legacy records; every consumer version-aware; no new v2 journal writes after cutover; verified lifecycle and recovery semantics.

## P4.2 - Native Endpoint work package

**Status:** FIXED-CHILD PROTOTYPE MATRIX COMPLETE; AUTHENTICATION/AUTHORIZATION GATES OPEN.
**Current subtask:** preserve the prototype evidence and exclusions. Connected-client token inspection, session binding, impersonation/revert, and authorization are separate unfinished P4 security work; do not infer them from PEER_VERIFIED.

### Verified at stated prototype scope
- Stage 2A owner state model and Stage 2B injected Win32 adapter have focused Mock evidence.
- Stage 2C local Named Pipe vertical slice: user-reported 1 passed in 0.48s.
- Stage 2D-1 independent-process fail-stop probe: 1 passed in 0.96s.
- Stage 2D-2 lifecycle matrix: 21 passed in 2.20s.
- No-inheritance native process-creation probe: 16 passed in 2.36s.
- Native SDDL conversion and effective DACL read-back probes passed at their narrow fixture scope.
- Current-process token identity reader and runtime-identity DACL read-back have narrow Native evidence; they do not authenticate a connected client.
- Native endpoint exact-child connection, byte-stream echo, correlated control exchange, malformed-correlation rejection, peer disconnect, and child-exit-before-READY probes passed at their stated test scope.
- At `cac9b06`, six focused Orchestrator/state/lifecycle/Launch/Connection/Stream modules: **91 passed in 1.62s** (user-reported).
- At `a61d65b`, adapter/Stream Mock regression: **48 passed in 1.75s** (user-reported).
- At `a61d65b`, complete opt-in Windows Native connection-probe matrix: **9 passed in 1.17s** on Windows / CPython 3.12.10 / pytest 9.2.0 (user-reported). This includes both direct-coordinator and composed-Orchestrator valid control flow, malformed correlation rejection, peer disconnect while child remains alive, and child exit before READY.
- The disconnect fix distinguishes terminal `GetOverlappedResult` pipe errors (109/232/233) from genuinely pending/uncertain I/O. Uncertain cancellation/drain or event-close state remains fail-stop and quarantined; no quarantine bypass or retry was introduced.

### Current design boundary
- Orchestrator composes existing Launch, Connection, Stream, and Lifecycle components; it is not another Win32 adapter.
- Launch remains sole owner of long-lived Job, pipe, process, and primary-thread handles.
- Connection returns the exact-child PID-bound peer capability; only that capability may authorize Stream calls.
- PEER_VERIFIED means process binding at the time of check only. It is not authentication, authorization, or session readiness.
- Safe lower-level cleanup may proceed through the existing prepared-endpoint close contract.
- Lifecycle quarantine is authoritative. Quarantined endpoints must not be ordinarily closed or reused.
- Probe-only READY/STOP/STOPPED frames remain test-only and are not a production protocol.

### Completion and remaining work
1. The composed Orchestrator valid-control-flow case and all four existing Native behavior cases passed together in the full opt-in matrix: **9 passed in 1.17s** at `a61d65b`.
2. The adapter/Stream regression passed: **48 passed in 1.75s** at `a61d65b`.
3. P4.2 fixed-child prototype-matrix acceptance is complete at the stated scope.
4. Connected-client token inspection, impersonation/revert, session binding, authorization, and production protocol remain unimplemented/unverified. These are not part of the completed prototype matrix.
5. P3 migration remains independently active; do not change the default database initializer or enable migration-on-open.

### Explicit exclusions
- No connected-client token inspection, impersonation, RevertToSelf, or AccessCheck.
- No production authentication/authorization or production application protocol.
- No Service activation, production Worker activation, or arbitrary user-code execution.
- No hard disk quota implementation or claim.

### P4.2 historical substage labels
The labels Stage 2A, 2B, 2C, 2D-1, 2D-2, and 2D-3 are retained only to identify existing contracts and test evidence. They are subordinate historical checkpoints inside this work package, not project-wide roadmap phases. Stage 2D remains open.

## P4.1 - Service identity and protected trust provisioning feasibility

**Status:** ACTIVE DESIGN/FEASIBILITY; NO TRUSTED STORE OR SERVICE IDENTITY EXISTS.

- Fixed logical provider-registry path and ancestor-role model are documented. Exact production owner/ACE/mask policy, effective-access proof under the restricted Service token, root-handle provenance, and native relative-open implementation remain open.
- Pure provider-registry validation and injected protected-store contracts are candidate-only. No candidate is trusted; no native protected-store attestation producer or SCM Service exists.
- TPM 2.0 NV counter remains a feasibility candidate for anti-rollback. The user's native read-only discovery/public-area probes observed five pre-existing indices; none is approved for adoption or mutation.
- Separate Service-read and Provisioner-increment PolicyCommandCode + PolicySigned branches combined by PolicyOR are a reference-policy candidate. Pure digest/cpHashA/aHash helpers and deterministic tests are implemented; the user reported **41 passed** at commit `be02144`.
- Latest documentation specifies a trial-session digest cross-check only on a disposable VM. Two deterministic public-only P-256 test templates, their exact 88-byte TPMT_PUBLIC encodings, and expected SHA-256 Names are now frozen in Section 15.2.2. No native policy-session implementation exists; no TPM command/session has been run for this stage, and no NV contents or persistent TPM state have been changed.
- Immediate next step: independently validate both public areas/Names and the complete StartAuthSession → LoadExternal → PolicyCommandCode → PolicySigned → PolicyGetDigest → PolicyOR sequence against a disposable software TPM/emulator. Only after that passes should the TBS context lifecycle, response parser, and cleanup implementation receive a separate review. No Windows TBS trial implementation is authorized yet.
- This work does not establish Service identity, key custody, CNG key ACLs, provider trust, NV authorization, or production rollback resistance.

## P4 - Remaining native security work

**Status:** BLOCKING / NOT VERIFIED outside the narrow P4.2 prototype evidence.

- Protected Service identity, service SID/account, executable/dependency integrity, and private data ACLs.
- Genuine Host/client authentication, user/logon-session binding, connected-client token inspection/impersonation, guaranteed revert, and authorization.
- Actual Worker AppContainer identity/token before user-source import.
- Job Object assignment while suspended, applied limits/read-back, child/breakaway behavior, timeout, and termination.
- Production handle inheritance and denial of unrelated Host/Service handles.
- Effective ACLs for runtime, workspace, TEMP/TMP, LOCALAPPDATA, and every Worker-writable location.
- Hard per-run and aggregate storage limits covering every Worker-writable location.
- Authenticated resource-specific native evidence provider inside a protected Service boundary.
- Restart/recovery for Worker, Job, IPC, AppContainer profile, and Workspace.
- Adversarial evidence under intended standard-user and supported Windows configurations.

**Hard storage quota is an independent release blocker.** Job Object accounting, monitoring, cleanup, or a disk-full handler does not establish a hard quota.

## P5 - End-to-end controlled integration

**Status:** NOT COMPLETE.
- Compose only after P1/P2/P4 prerequisites are independently satisfied.
- Keep the public legacy optimization route unchanged until an explicit, reviewed cutover.
- Require a dedicated trusted-test entry point, authoritative Host Evaluator, result re-evaluation, bounded IPC, confirmed process exit, and no in-process fallback.
- No production wiring or arbitrary user-source execution in the current work package.

## P6 - Release qualification

**Status:** NOT STARTED.
- Independent security review and residual-risk acceptance.
- Supported Windows edition/build and standard-user matrix.
- Adversarial tests for identity, IPC, filesystem, process, storage, recovery, and cleanup boundaries.
- Packaged-runtime and dependency/DLL closure evidence.
- Performance, UX, operational recovery, and release documentation.
- Explicit release decision; no inferred readiness.

## Evidence interpretation

| Evidence type | Establishes | Does not establish by itself |
|---|---|---|
| Unit/Mock | Pure logic, state transitions, deterministic failure handling, injected API behavior. | Windows kernel enforcement or production security. |
| Real subprocess | Process boundary, IPC behavior, crashes, EOF, and tested lifecycle behavior. | Token identity, AppContainer, ACL, or Job enforcement. |
| Native Windows probe | Exact Win32 behavior exercised on the stated host/build and fixture. | General support across untested systems or production deployment. |
| Production evidence | The integrated control under the intended identity, package, configuration, and supported OS matrix. | Untested adversarial cases or unreviewed residual risk. |

A test result must always be recorded with commit, exact command, OS/build, runtime, pass/skip/fail counts, and scope. Never promote a Mock result into a Native or production claim.


## P3 source/API audit reconciliation — 2026-12-19

- The v2 Store's generic reader wrappers are documented as deprecated and delegate only to explicit legacy readers; no runtime deprecation warning is currently emitted.
- `LegacyResourceOperationRecord` is an explicit alias used by internal legacy consumers but is not included in `service_state_store.__all__`. The Store class itself and `ResourceOperationRecord` remain exported from that submodule.
- The sandbox package initializer calls the package internal and not plugin-facing. This does not rule out downstream direct imports of submodules.
- The v3 aggregate startup reviewer separates v3 attempts, archived v2 operations, and legacy quarantine in one read snapshot; evidence providers run after snapshot closure. Its results do not authorize native actions.
- The typed v3 selection exposes its lifecycle controller, but the read-only Router rejects state-changing operations and does not invoke that controller. Active Service lifecycle integration remains a P3.2/P3.4 gate.
- User verification at `a6bc2d7`: **67 passed in 4.99s** across the focused versioned-composition and lifecycle regression set.


## P3.3 — Migration preservation matrix checkpoint (2026-12-19)

**User-verified source baseline:** `ff432bf` on Windows / CPython 3.12.10 / pytest 9.2.0.

- Expanded rename-contract module: **5 passed in 0.80s**.
- Regression across rename contract, production schema, production store, and v3 store: **50 passed in 3.84s**.
- The tests cover multi-Run legacy records, retained Service-table data/DDL/index/FK metadata, archive index signatures, rollback/reopen, SQLite sequence state, and trigger behavior within the fixture.
- The design-only preservation matrix is Section 24 of `p2-sandbox-schema-v2-to-v3-migration-readiness.md`. It distinguishes exact-preservation tables, the renamed immutable archive, one-to-one quarantine rows, and v3-only action/resource tables that must begin empty.
- Explicit non-mappings prohibit turning legacy operations/phases into v3 action attempts, sequences, prerequisites, or native-state proof.
- **Archive-index decision closed:** within the migration transaction, drop the renamed v2 index object and create `idx_legacy_resource_ops_run` on the same ordered `(run_id, phase)` columns. Verify flags/columns/SQL semantics and prove rollback restores `idx_resource_ops_run`. Focused DDL-sequence tests now cover this decision; migration remains unimplemented.

**Next:** build the disposable migration harness and execute the preservation/rollback/commit-ambiguity matrix. Active schema/default initialization remains v2; no migration is implemented or authorized.


### P3.3.1 — Archive lookup index contract decision

The canonical v3 archive index is `idx_legacy_resource_ops_run`. A migration must replace the v2 `idx_resource_ops_run` within the same transaction after table rename, preserving non-unique/non-partial ordinary index semantics and ordered columns `(run_id, phase)`. The focused contract test exercises replacement and rollback; it is not migration execution.


### P3 — disposable v2→v3 migration harness (first slice)

- Added an isolated test-only harness that refuses database paths outside the OS temporary directory.
- Verifies schema-v2 under \`BEGIN IMMEDIATE\`, preserves all existing Service tables, archives the v2 operation table, rebuilds its canonical lookup index, and creates one unresolved quarantine row per archived operation.
- Adds only the v3-only tables/indexes/triggers from the authoritative full-Service v3 schema fixture; it does not copy fixture rows or replace the v2 Service tables.
- Verifies full v3 schema and integrity before commit; pre-commit failpoints must restore an unchanged valid v2 database.
- Includes a post-commit acknowledgement-loss/read-only-reopen classification probe.
- **Not production migration readiness:** active initializer/database remains v2; v2 writers/readers remain; no Service cutover or native operation.
- Awaiting user-run focused and regression tests. Real COMMIT error injection, mixed-state corruption, and independent review remain open.


### P3.3.2 — COMMIT-boundary classification probes

- Added disposable-harness injections immediately before and immediately after SQLite's COMMIT call.
- Expected classification: pre-durable exception → unchanged v2 / `MigrationHarnessNotCommitted`; post-durable acknowledgement exception → complete v3 / read-only verifier.
- This is deterministic boundary testing, not a simulated SQLite storage-engine failure. Mixed/corrupt state and actual storage-layer COMMIT faults remain open.
- User verification at `84c8750`: focused migration harness + rename contract **14 passed in 2.26s**; five-module schema/store regression **59 passed in 4.15s**.


### P3.3.3 — mixed/corrupt schema classification

- Classifier test matrix accepts only fully verified v2 or v3 schemas.
- Unsupported version markers, missing required tables, marker/schema disagreement, unexpected schema objects, and malformed SQLite files must classify as `indeterminate`.
- An ambiguous-COMMIT probe with a deliberately damaged disposable v3 fixture must raise `MigrationHarnessIndeterminate`.
- User verification at `bdfcb32`: focused tests **16 passed in 1.51s**; five-module regression **61 passed in 5.18s**. New classification tests are pending Windows execution.
- Active schema/initializer remain v2; this remains a test-only harness.


### P3.3.4 — Migration preservation edge cases added

- Added disposable-harness coverage for all six v2 resource-operation phases, including exact preservation of the non-default `transition_journal` AUTOINCREMENT high-water mark.
- Added the zero-legacy-operation case: archive and quarantine both remain empty while the full v3 schema verifies.
- Exercised all three archive immutability triggers (INSERT, UPDATE, DELETE) after migration.
- These tests are newly committed and require Windows execution. The active database and initializer remain v2; actual storage-engine COMMIT fault injection and independent review remain open.


### P3.3.5 — Retained Service schema-object preservation

- The disposable migration test now reuses the established retained-table contract snapshot before and after migration.
- It compares exact DDL, rows, index metadata/SQL, foreign keys, table triggers, and complete `sqlite_sequence` contents for `runs`, `idempotency`, `transition_journal`, and `store_metadata`.
- Windows execution is pending. Active database and initializer remain v2; this remains a disposable test harness.


### P3.3.6 — Pre-commit rollback outcome classification

- Hardened the disposable harness so a pre-commit migration validation error is not treated as proof of successful rollback.
- After closing the connection, the harness reopens read-only and accepts the ordinary failure path only when the complete v2 schema verifier succeeds; any other state is indeterminate.
- Added a test that forces the classifier to return indeterminate after a pre-commit failure and requires fail-closed escalation.
- Windows execution is pending. This is harness-level outcome classification, not a real SQLite rollback/storage-engine fault simulation.


### P3.3.7 — SQLite engine-generated COMMIT busy probe

- Added a disposable test that holds a real SQLite reader SHARED lock while the migration writer attempts COMMIT in rollback-journal mode.
- The writer uses busy_timeout=0; SQLite must return SQLITE_BUSY. After releasing the reader and closing the writer, read-only reopen must verify unchanged schema v2 and the original rows/DDL.
- This is real SQLite transaction-conflict behavior, not a synthetic COMMIT exception. It does not simulate disk I/O, fsync, power-loss, or VFS failures. Windows test execution pending.


### P3.3.8 — Strict SQLITE_BUSY outcome assertion

- Tightened the real reader-lock probe to accept only `sqlite3.OperationalError` with `sqlite_errorcode == sqlite3.SQLITE_BUSY`.
- Any other error or an unexpectedly successful COMMIT is classified as indeterminate rather than being mistaken for a verified rollback.
- The expected SQLITE_BUSY path still requires a read-only reopen that verifies complete schema v2.

### P3 disposable migration harness — adversarial source validation

- Added disposable fixtures for an unknown legacy operation phase, a SQL-valid but semantically mismatched operation kind/resource type, and a broken foreign-key reference.
- Each case must fail closed as indeterminate before v3 DDL, with the original v2 table identity, schema marker, rows, and DDL unchanged.
- These cases validate the existing v2 source verifier; they do not repair malformed data or authorize production migration.

### P3 disposable migration harness — retained constraint behavior

- Added fresh-v2 and v1→v2 cases that attempt invalid retained-table writes after migration: duplicate idempotency Run binding, orphan idempotency/transition-journal foreign keys, invalid Service metadata singleton and duplicate idempotency key.
- Added a behavioral AUTOINCREMENT assertion proving a transition-journal high-water mark of 91 advances to 92 after migration.
- The tests complement exact DDL/snapshot comparison; user Windows execution pending. No production migration or cutover.


### P3 disposable migration harness — terminal Run preservation

- Added a terminal `FAILED` Run fixture with registered failure code, exact state/version journal, idempotency binding, and an ambiguous legacy operation.
- The migration test compares the retained Run, idempotency, and journal records exactly; verifies the archived operation is unchanged; and requires its independent unresolved quarantine row.
- Existing fixture Runs cover nonterminal `REQUESTED` and `PROVISIONING` states. This closes the terminal/nonterminal state coverage gap without changing the production Store or initializer.
- Windows execution pending; disposable test only, no migration cutover.


### P3 migration-to-lifecycle boundary test

- Extended the terminal FAILED Run migration case to assess the actual migrated database with `SQLiteProductionV3LifecycleReviewer`, `SQLiteProductionActionV3Store`, and `SQLiteProductionActionV3Verifier`.
- Requires the migration-created unresolved quarantine row to block lifecycle completion and require operator review while preserving the FAILED Run state.
- This is a read-only integration test over a disposable migrated fixture; no lifecycle mutation, production Service wiring, or cutover.
- Windows verification pending.


### P3.3.9 — Quarantine reconciliation audit gap

Code review at `4090828` found that lifecycle treats `RECONCILED` as non-blocking, while the current quarantine schema records no decision actor, reconciliation time, rationale, evidence reference, or append-only decision history, and the Store exposes no supported reconciliation operation. Existing `RECONCILED` fixtures test filtering only. A production reconciliation contract and audit trail are now an explicit gate before lifecycle integration/cutover; no manual disposition edits are authorized.


### P3.3.10 — Reconciliation contract design target

The next design slice is a separate append-only, event-derived reconciliation ledger bound to `(operation_id, run_id)`, with authenticated actor provenance, decision reason/time, typed evidence reference/digest, revision-based CAS, revocation by a new event, and same-snapshot lifecycle consumption. A per-resource evidence matrix and adversarial test matrix are recorded in Section 25.9 of the migration-readiness review. No implementation or production authority is implied.


### P3 — Quarantine reconciliation event-ledger design (2026-12-19)

- Reviewed the current full-Service v3 schema, production Store adapter, semantic verifier, and lifecycle reviewer at source baseline `67a0ae8550f8f17947478c1ef281c1685b74ceb8`.
- Defined a separate append-only, revisioned event chain for legacy quarantine decisions. The mutable `disposition` column is demoted to immutable migration seed data; effective state is derived from verified events.
- Defined the event schema, actor/authorization provenance boundary, resource-scoped evidence-bundle contract, CAS/idempotency behavior, revocation semantics, lifecycle snapshot integration, and adversarial test matrix in `p2-sandbox-quarantine-reconciliation-design.md`.
- Status: design only. The schema-v3 prototype is not deployed; the active Service database remains v2. No source code, database, startup path, native resource, or Service behavior changed.
- Next: independent design review of the event-chain and evidence-verifier contracts, then isolated disposable-schema tests only. Do not implement an operator workflow or production migration as part of this design step.


### P3 — Independent review: obligation-scoped reconciliation (2026-12-19)

- Review finding: one event chain per legacy operation could not safely distinguish historical interpretation from current resource identity/state and cleanup obligations.
- Revised the design to materialize a complete, immutable, versioned obligation set per quarantine item and maintain an independent revision chain per obligation.
- Lifecycle clears a quarantine item only when all policy-required obligations are independently reconciled with valid resource-appropriate evidence; informational obligations cannot override required blockers.
- Added obligation coverage, partial-resolution, cross-obligation chain, and policy-mapping adversarial tests to the design contract.
- Documentation only; no source code, schema, database, Service route, or runtime behavior changed.


### P3 — Obligation policy v1 resource mapping review (2026-12-19)

- Inspected the actual v2 archive schema, legacy kind/resource mapping, v3 ResourceType registry, legacy evidence review adapter, and lifecycle matrix.
- Defined the v1 policy key as exact policy version + quarantine reason + archived resource type; legacy kind is a consistency gate only.
- Mapped the seven currently registered legacy kind/resource pairs to resource-specific required obligations; identified schema-permitted `APPCONTAINER_SID` as unmapped and therefore a migration-preflight blocker rather than an alias for AppContainer Profile.
- Kept `STORAGE_POLICY` and `SERVICE_IDENTITY` outside the five-member v3 action ResourceType registry. Storage enforcement and Service identity authorization remain distinct evidence domains.
- Existing legacy evidence remains `ACCEPTED_UNVERIFIED`; no current provider can satisfy a required reconciliation obligation.
- Documentation only; no implementation, schema, active DB, migration, native operation, or Service behavior changed.


### P3 — Policy v1 independent coverage and consumer-boundary review (2026-12-19)

- Verified all twelve current legacy operation kinds and their seven mapped resource types against the source enum and mapping function.
- Required 72-case kind × six-phase disposable coverage; obligation sets remain invariant across phase, including `RELEASED_CONFIRMED`.
- Confirmed `APPCONTAINER_SID`, unknown kinds, kind/resource mismatch, and invalid policy/resource bindings must fail migration preflight with the source database unchanged at v2.
- Reviewed consumer boundaries: unresolved quarantine currently precedes the legacy pending-phase filter; legacy evidence skips released rows and remains `ACCEPTED_UNVERIFIED`. The v3 quarantine seed is now immutable at `UNRESOLVED`; lifecycle and recovery-candidate queries conservatively keep every seed blocking pending authenticated event/evidence integration.
- Recorded the target integration requirement: event-derived per-obligation state and evidence verification must be added to the same pinned lifecycle snapshot. Current disposition-only lifecycle logic is not implementation-compatible with the design.
- Documentation/source review only; no source code, schema, database, migration, native operation, Service activation, or Worker execution changed.


### P3 — Evidence verification contract v1 (2026-12-19)

- Specified separate evidence gates for integrity, provenance, provider authorization, freshness/replay/revocation, and resource-specific proposition semantics.
- Defined a canonical signed evidence envelope bound to the exact obligation, archive resource, Service/Run, provider capability, one-use challenge, sequence/epoch, collection interval, and payload digest.
- Required protected provider/trust registries and runtime identity/integrity checks; code signing, PID/path, signatures, or SHA-256 alone do not prove native truth.
- Defined closed verifier results; only current `ACCEPTED` can satisfy a required obligation. All unavailable, stale, untrusted, incomplete, rejected, or conflicting states remain blocking.
- Audited current RecoveryEvidence/V3RecoveryEvidence: shape/binding/freshness only, no provider authentication; v3 authority remains `UNVERIFIED`.
- Recorded resource-specific semantic criteria and adversarial test matrix. Storage enforcement and Service Identity remain blocked.
- Documentation only; no provider, trust root, Service ingress, source code, schema, active DB, migration, native operation, or Worker execution changed.


### P3 — Disposable quarantine obligation/event schema (2026-12-19)

- Added legacy_quarantine_obligations with deterministic Policy-v1 identity, exact operation/Run/resource binding, required evidence-class allowlist, and immutable migration-seeded rows.
- Added legacy_quarantine_reconciliation_events with composite obligation/predecessor foreign keys, monotonic per-obligation revisions, exact predecessor checks, alternating RECONCILED/REOPENED events, and append-only triggers.
- Constrained quarantine disposition to immutable UNRESOLVED migration seed; lifecycle still treats it as blocking until event-derived verification is integrated.
- Extended disposable v2→v3 migration harness to materialize the exact policy obligation set and fail closed on unsupported source mappings; added rollback failpoint after materialization.
- Expanded exact v3 schema verification for tables, indexes, CHECK fragments, composite FKs, and trigger inventory.
- This remains disposable schema/harness work only. No Store write API, actor/provider authentication, evidence verifier, lifecycle integration, active DB migration, Service activation, or Worker execution.
- Next: run focused Windows/Python tests, then implement the pure event-chain validator and deterministic Store-facing contracts before lifecycle integration.


- Hardened event insertion against SQLite INSERT OR REPLACE identity collisions; actor, authorization, and rationale references reject blank/whitespace-only values.


### P3 quarantine event-chain validator — initial pure slice

- Added a platform-neutral validator for exact obligation binding, revision/predecessor continuity, alternating event kinds, bounded audit fields, canonical UTC timestamps, evidence-class allowlists, and canonical decision digests.
- The result is explicitly only an event-chain state candidate; it does not authenticate actors, authorize decisions, verify evidence provenance/freshness/revocation, or establish native resource truth.
- Lifecycle and Store behavior remain fail-closed; no event can yet clear a quarantine seed.
- Focused Windows test execution pending. No active database, Service ingress, migration activation, Worker, or native operation changed.


### P3 obligation-chain verifier integration
- The schema-v3 semantic verifier now validates every persisted obligation event chain using the caller-owned read transaction; orphan events and malformed chains become explicit verification issues.
- Lifecycle calls this verifier inside its pinned SQLite snapshot, so the structural chain assessment shares the same snapshot as Run, quarantine, action, and resource reads.
- No chain result clears quarantine. Actor/authz authentication, evidence-provider trust and semantic verification, and exact policy-obligation-set coverage remain outstanding.


### P3 exact quarantine obligation coverage
- Schema-v3 semantic verification rebuilds policy-v1 obligations for each archived operation and checks the exact deterministic ID set and all persisted policy fields.
- Missing, unexpected, duplicate logical, orphaned, and mismatched obligations become verification issues; no automatic repair or inferred evidence is performed.
- Coverage verification shares the existing caller-owned read-only SQLite snapshot. It does not authenticate actors/providers or resolve quarantine.

### P3 lifecycle fail-closed regression — structural events are not authority

- Added a regression fixture with a complete Policy-v1 obligation set and a structurally valid `RECONCILED` event chain for every obligation, but untrusted actor/authorization references and unverified evidence objects.
- Confirmed the semantic verifier accepts the structure while lifecycle remains `LEGACY_QUARANTINE_PRESENT`; the Run remains a recovery candidate.
- Confirmed current lifecycle and recovery-candidate behavior both conservatively honor the immutable `UNRESOLVED` quarantine seed. Future event-derived resolution must update both consumers atomically at the semantic level and use the same verified effective state.
- User Windows evidence: focused tests **33 passed**; complete v3 sandbox test set **320 passed**.
- This is fail-closed regression evidence only. Actor authentication, authorization, trusted provider provenance, evidence-object verification, freshness/revocation, resource-specific native truth, and event write API remain unimplemented.
- Next: define and implement a non-production, pure evidence-verification contract with explicit unavailable/untrusted states and deterministic test providers; do not connect it to lifecycle authority or production trust until platform trust and independent review are complete.

### P3 evidence-envelope verifier — isolated contract slice

- Added an immutable exact-scope evidence envelope and canonical JSON payload validation (duplicate keys, non-canonical bytes, invalid UTF-8, and payloads over 1 MiB fail closed).
- Bound evidence to the exact Service/Run/operation/obligation/policy/resource/evidence-class tuple and the event's expected immutable object reference and digest.
- Added class-specific freshness/collection-duration checks and explicit backend gates for signature, provider trust, capability authorization, challenge/replay, revocation, and resource proposition.
- Added closed result states ACCEPTED, REJECTED, INCOMPLETE, STALE, UNTRUSTED_PROVIDER, CONFLICT, and UNAVAILABLE. Without an injected backend the result is always UNAVAILABLE.
- The deterministic fake backend is test-only. No production cryptographic profile, trust registry, challenge service, evidence store, provider, event-write API, actor authorization, Lifecycle integration, migration, or active DB behavior exists. No quarantine can be cleared by this slice.
- Windows tests pending. Storage Policy and Service Identity remain blocked.


- Evidence verifier contract follow-up: backend signature validity is now strictly typed as Boolean-or-unavailable; integer/string substitutes are rejected. This remains a pure contract, not production trust.


- Evidence backend interface now receives the exact detached bundle signature alongside canonical signed bytes; signature verification remains unimplemented pending a reviewed cryptographic profile and trusted provider implementation.


### P3 evidence cryptographic profile decision

- Selected a single Windows-native verification profile: ECDSA P-256 / SHA-256 through CNG, with a domain-separated canonical envelope message, fixed-width 64-byte P1363 `r || s`, canonical unpadded Base64url transport, and low-S enforcement.
- Specified exact public-key encoding, thumbprint, closed provider/key registry fields, out-of-band trust provisioning, scoped capabilities, monotonic rotation/revocation, and fail-closed registry behavior.
- No crypto dependency or private key was added. CNG adapter, protected registry, Service identity/ACL, provider ingress, and native interoperability tests remain unimplemented. Profile implementation must pass known-answer vectors and a native Windows CNG probe before acceptance.
- The profile is not wired to Lifecycle or event writes; fake backend remains test-only and no quarantine can be cleared.


### P3 evidence cryptographic profile — pure encoding implementation

- Implemented the profile's deterministic byte framing, SHA-256 digest preparation, canonical Base64url transport parsing, P-256 P1363 scalar/low-S validation, SEC1 public-point checks, and CNG public-blob conversion.
- Added platform-neutral known-answer and adversarial unit tests. No crypto dependency or private key was introduced.
- Signature verification, trusted provider/key registry, protected trust storage, Service identity, native CNG interoperability, and lifecycle integration remain unimplemented. This slice cannot satisfy or clear a quarantine obligation.


### P3 evidence CNG adapter — implementation status

- Added a public-key-only Windows CNG adapter and injected low-level API contract. The adapter opens the ECDSA P-256 provider, imports the SEC1 public key as a CNG ECC public blob, verifies the profile's SHA-256 digest/P1363 signature, and independently attempts both native handle cleanup operations.
- Added deterministic fake-API tests plus an opt-in Windows known-answer probe using a fixed test-only public key/signature pair.
- The adapter does not establish trust in the key/provider, does not authenticate or authorize evidence, and is not called by the evidence backend or Lifecycle. Native Windows interoperability and protected trust-registry work remain outstanding.


### P4 — Service identity and provider trust provisioning design

- After the Windows CNG signature adapter passed its native known-answer/negative probe, reviewed the evidence backend, cryptographic profile, existing token reader, native endpoint prototype, and accepted Service contract.
- Identified the missing prerequisite: the public-key registry cannot be trusted until the consuming Service identity, executable/install ACL, registry owner/DACL, update authority, and provider ingress are defined.
- Added `p2-sandbox-service-identity-trust-provisioning-design.md` as a proposed design: LocalService plus a dedicated restricted service SID; own-process SCM Service; protected Program Files image; read-only ProgramData trust registry; explicit elevated provisioning; fixed built-in provider modules; no arbitrary provider loading.
- This is not native evidence. The current token reader does not inspect restricted SIDs/privileges, no SCM Service exists, no protected registry or CNG private key exists, and Host client authentication remains open.
- Next: independently review the identity/provisioning design, then implement only a pure registry parser/validator with no default trusted keys and an injected protected-store interface that remains unavailable in production until native ACL/identity gates pass.
- User-reported Windows evidence at `77ac615`: CNG native known-answer and altered-message rejection probe **1 passed in 0.28s**; focused CNG/profile tests **17 passed, 1 skipped**; full 24-file v3 sandbox suite **374 passed, 1 skipped in 21.00s**. These results validate only the stated cryptographic adapter/profile and current Python suite, not Service trust or production security.


### P4 — Pure provider registry validation slice

- Added a platform-neutral canonical JSON parser and semantic validator for the version-1 provider registry. It has no filesystem access and embeds no trusted keys.
- Requires an externally supplied expected registry revision and trust-policy version; validates canonical encoding, duplicate keys, exact fields, freshness, closed signature profile, P-256 point/thumbprint, unique provider-key identities, unique key material, exact allowlists, and key activation/retirement/revocation intervals.
- Candidate matching binds exact provider, key, build, service instance, evidence class, resource type, capability, and complete collection interval. Revoked keys are rejected; retired keys are only historical candidates when explicitly permitted and the collection interval is wholly within their validity window.
- Every result remains `CANDIDATE_ONLY`; `ProviderKeyCandidate.trusted` is always false. No protected-store attestation, native ACL, provider authentication, signature verification, evidence backend, Lifecycle, or reconciliation integration exists.
- User tests required: new registry test module plus crypto-profile/CNG/evidence regressions, followed by the full v3 sandbox test set.


- Initial registry validator test run: 2 failures / 92 passes / 1 skipped. Corrected validation-error precedence for unsorted records and corrected the time fixture so the key-expiry assertion isolates the intended condition. Retest pending.

### P4 — Injected protected-registry read contract

- Added `service_action_v3_legacy_quarantine_protected_store.py` with an injected reader protocol and immutable attestation/result types.
- The contract checks exact Service SID binding, restricted identity, SYSTEM owner, closed DACL policy identifier, ACL/parent-chain readback claims, write-denial claims, no reparse points, one hard link, stable file identity, read-only access, separately sourced revision anchor, exact registry digest/revision/policy, and the existing registry semantic validator.
- Reader absence/failure is UNAVAILABLE; malformed or negative attestations are REJECTED. Even a complete attestation returns only CANDIDATE_ONLY and `trusted=False`.
- There is no native filesystem/Win32 reader, authenticated attestation producer, SCM Service, protected revision anchor, ACL provisioning, evidence-backend wiring, or Lifecycle integration. Unit fakes do not establish native security.
- User Windows test evidence pending.


### Protected-store contract — Service SID syntax hardening

The injected reader contract now requires a canonical Windows service SID shape (`S-1-5-80-` plus exactly five unsigned 32-bit subauthorities, without leading-zero aliases). Both the expected running identity and the native attestation are checked before identity comparison. This prevents a generic token string or malformed SID from being treated as the Service identity. Tests cover malformed shape, leading zeros, wrong SID authority, and subauthority overflow.


### Protected Registry read-contract hardening

- Corrected the malformed-reader-response test so a valid canonical Service SID reaches the reader-response validation path.
- File identity now preserves the complete Windows `FILE_ID_INFO` identity: 64-bit volume serial plus 128-bit file ID.
- The independently protected revision anchor now binds the exact registry SHA-256 as well as revision and trust-policy version; the Python candidate contract rejects a mismatch between anchor digest and bytes returned.
- These are contract-level checks only. All attestations remain untrusted claims, every successful result remains CANDIDATE_ONLY, and no native reader or protected anchor exists.
- Native implementation must use same-handle bounded reads, OS owner/DACL readback, actual restricted-token inspection, protected parent traversal, and independently verified anchor provenance. Native tests belong in a disposable VM, not the user's workstation.


### Native protected-file handle reader — first bounded slice

Added `service_win32_protected_file_api.py`, a thin ctypes adapter plus a platform-neutral bounded snapshot coordinator for an already-open file handle. It checks disk-file type, full volume/file identity, standard and attribute/tag metadata, rejects directory/reparse/delete-pending/multi-hard-link files, reads exact bounded content, verifies EOF, and compares metadata before/after the read. It does not open paths or establish trust. Owner/DACL, token, parent-chain, fixed-path opening, share-mode proof, and protected anchor remain separate unimplemented gates. No native probe has been run on the user's workstation.


### P4 — handle-relative protected registry path walk

- Added a pure traversal coordinator that validates canonical single-component names and opens each directory/file relative to the previously retained handle.
- Required native adapter semantics are explicit: one component per relative open, no-follow reparse handling, read-only desired access, FILE_SHARE_READ only, and no object creation.
- Validates every directory handle's type, directory/reparse/delete-pending metadata, 128-bit file identity, and same-volume binding; final file uses the bounded snapshot reader.
- Child handles remain pinned as a set; cleanup is reverse-order and uncertain close failures quarantine handles without retry.
- Mock tests only. No native NtCreateFile implementation, root-path bootstrap, owner/DACL/token checks, revision anchor, trust, Service installation, or machine ACL change.

### P4 — NtCreateFile relative-open contract correction

- Corrected the proposed native flags after reviewing Microsoft's published NtCreateFile compatibility documentation: do not combine FILE_DIRECTORY_FILE with FILE_OPEN_REPARSE_POINT; omit both type-enforcement flags and classify the returned handle from metadata.
- Frozen the candidate read-only profile: FILE_OPEN, FILE_OPEN_REPARSE_POINT, FILE_SYNCHRONOUS_IO_NONALERT, OBJ_CASE_INSENSITIVE, FILE_SHARE_READ, and only the required read/traverse/attribute/synchronize access masks.
- Recorded the remaining parent-directory race boundary: a retained RootDirectory does not have a published universal object-or-refusal guarantee against concurrent parent reparse conversion. Protected parent ACLs are mandatory; share mode alone is insufficient.
- Pure policy constants and Mock tests only. No NtCreateFile native call, root bootstrap, ACL/token verification, Service, or native probe.


### P4 — Generic handle security-descriptor read primitive

- Extended the existing injected GetSecurityInfo reader to support both SE_KERNEL_OBJECT (preserving the Named Pipe path) and SE_FILE_OBJECT for already-open filesystem file/directory handles.
- Added explicit object-type validation and retained the same bounded descriptor/ACL parsing and LocalFree cleanup behavior.
- This is a read primitive only: it does not define or accept the protected-directory ACL policy, inspect effective access under the restricted Service token, open paths, or attest parent-chain protection. No Native probe or machine ACL operation was performed.
- Next: define role-specific ancestor/registry-directory/file ACL policies and verify them against handle snapshots before adding the native relative opener.


### P4 — Exact filesystem-object DACL policy verifier

- Added a pure verifier for already-read file/directory security-descriptor snapshots. It requires a non-defaulted owner, exact expected owner SID, present/non-defaulted/protected DACL, supported descriptor/ACL revisions, and an exact ordered ACE allow-list.
- Only basic ACCESS_ALLOWED_ACE entries with zero inheritance/audit flags are accepted. Any deny, audit, object, callback, mandatory-label, unknown, inherited, extra, reordered, or mask-mismatched ACE fails closed.
- Trustee SIDs and masks are supplied explicitly by the caller; the verifier has no default trust policy. The sample test masks are test vectors only and are not a production ACL profile.
- This establishes a strict comparison primitive, not the final ancestor/registry-directory/registry-file policy. Role-specific owner and masks, Service-token effective access, parent-chain provenance, and installer provisioning remain unresolved. No native ACL changes or NtCreateFile probe.


### P4 — Complete protected-path ACL policy design gate

- The filesystem DACL parser/verifier is a structural comparison primitive only; it has no embedded production trustee list or access masks.
- Added a role-separated policy contract covering volume/bootstrap ancestors, shared platform-data ancestors, product data ancestors, Service data directory, trust-registry directory, and registry file.
- Required complete fixed local-volume chain validation, retained handles, full file identities, non-reparse/single-link metadata, separate policy identifiers, and exact ACE profiles per role.
- Explicitly separated raw DACL comparison from effective-access proof under the actual restricted Service token. Parent DELETE_CHILD/replacement rights and pre-existing conflicting handles are independent threats.
- Provisioning is reserved for a separately reviewed elevated installer; Service runtime is read-only and must never repair ACL drift.
- No production trustee/mask policy, AccessCheck implementation, native relative opener, Service installation, ACL mutation, or trust decision was added. The next gate is independent review of the fixed installation path and exact per-role policy before native NtCreateFile work.


### P4 — Fixed trust-registry logical path and bootstrap resolution

- Recorded the existing logical registry path: Common AppData / WDSOptimizer / Service / Trust / provider-registry.v1.json.
- Defined WDS_SANDBOX_PROVIDER_REGISTRY_V1 as the immutable logical path identifier and mapped each component to its ancestor/directory/file ACL role.
- Environment-variable expansion and caller-provided paths are not trusted inputs. Service must resolve Common AppData through the Windows Known Folder mechanism; that result is only a bootstrap locator, not trust evidence.
- Added strict local-volume path grammar, component-by-component retained-handle walk, same-volume and metadata/security-descriptor checks, and fail-closed handling for unsupported namespaces/filesystems.
- Did not choose production owners, ACEs, masks, inheritance, or revision-anchor location. No code, native open, ACL mutation, Service, or trust activation.


### P4 — TPM-backed trust-registry revision anchor design

- Selected a TPM 2.0 NV counter, paired with a TPM-bound device identity key and a separately signed registry package, as the only local anti-rollback feasibility candidate.
- Rejected adjacent files, same-machine Registry values, SQLite rows, DPAPI blobs, and a TPM key alone as independent monotonic revision roots.
- Defined exact-generation acceptance, crash-safe update ordering, fail-closed handling for both mismatch directions, indeterminate TPM increment results, and explicit re-enrollment after TPM clear/replacement/key loss.
- Reviewed Microsoft TBS command submission and TCG NV counter semantics. TBS is a command transport, not a high-level NV API; exact command authorization, availability, and restricted-token behavior remain unqualified.
- Design only: no TBS/TPM command, NV index, key, registry, provisioning, ACL mutation, Service, or machine state change. Protected-store trust remains unavailable/candidate-only. Stage 3 is not ready.


### P4 — Read-only TPM/TBS availability probe (first native boundary)

- Added an injected coordinator and thin Windows ctypes adapter for `Tbsi_GetDeviceInfo`, TPM 2.0 `Tbsi_Context_Create`, and `Tbsip_Context_Close`.
- Native probe is opt-in via `WDS_RUN_WINDOWS_TBS_READ_ONLY_PROBE=1`; it submits no TPM command and performs no NV operation or TPM state mutation.
- Success is intentionally named `TBS_TPM20_CONTEXT_AVAILABLE`; it proves only reported TPM 2.0 metadata and successful context lifecycle for the current process identity.
- No NV enumeration/capacity/read permission, counter existence, command submission, restricted Service identity, provisioning, or anti-rollback guarantee is established.
- TBS API completion deadline is undocumented; do not call from app startup or latency-sensitive paths. Native user run pending.


## P4 — TPM read-only NV-handle discovery

**Status:** Wire-format implementation slice added; native TBS command submission not yet integrated or qualified.

- TPM2_GetCapability(TPM_CAP_HANDLES, TPM_HT_NV_INDEX, bounded_count) is the only command in scope.
- The pure encoder/parser rejects malformed lengths, unexpected tags/capabilities, TPM error payload ambiguity, invalid NV handle types, duplicate/unsorted handles, and over-bound results.
- moreData=YES is explicitly incomplete; no partial list can be treated as a full inventory.
- No NV public area, NV contents, counter value, authorization, TPM identity, or TPM state is accessed or changed.
- Native TBS submission remains the next isolated step and must remain opt-in. No startup/Service integration.
