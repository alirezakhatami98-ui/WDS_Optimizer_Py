# P2 — Schema v3 Legacy Consumer Audit

**Status:** Implementation prerequisite completed; schema v3 is not implemented or activated  
**Branch:** `work/p2-windows-sandbox`  
**Scope:** Platform-neutral SQLite persistence and recovery call sites  
**Baseline:** Schema v2 remains active

## 1. Purpose

The schema-v3 design archives the v2 `resource_operations` table as immutable `legacy_resource_operations_v2` and creates a normalized action journal. This is not a table-only migration: current lifecycle and recovery code reads and writes the v2 table directly.

This audit records the known in-repository dependencies that must be migrated before schema v3 can become active. It does not change runtime behavior, database schema, or native Windows behavior.

## 2. Direct consumers

### 2.1 `service_state_store.py`

| Location / API | Current dependency | Required v3 treatment |
|---|---|---|
| `_initialize` | Accepts schema versions 0, 1, and 2; verifies the v2 schema | Add version 3 only when the complete v3 schema and all adapters are ready; reject mixed/partial schemas |
| `_create_schema_v2` | Creates `resource_operations` and sets user_version=2 | Preserve as historical v2 creation path only if required for migration tests; new databases should be created directly at v3 after cutover |
| `_migrate_v1_to_v2` | Converts v1 operations to v2 typed rows | Keep as a migration prerequisite for v1 databases, then run v2-to-v3 in the same initialization flow or an explicitly atomic migration chain |
| `_verify_schema` | Requires `resource_operations`, validates kind/type/correlation | Split version-specific verification; v3 must verify archive immutability, quarantine, normalized journal, counters, endpoint bindings, and phase-event consistency |
| `_verify_journal_consistency` | Parses legacy operation kind/phase and validates timestamps/count/result | Validate archived v2 rows as preserved legacy data; validate v3 action snapshots and append-only phase events independently |
| `transition_run(... target_state=RELEASED)` | Blocks release while any v2 operation is not `RELEASED_CONFIRMED` | Replace with v3 action/resource lifecycle checks and unresolved legacy quarantine check; never infer v3 release state from legacy timestamps |
| `mark_failed_cleanup_complete` | Clears recovery ownership after all v2 operations reach `RELEASED_CONFIRMED` | Require v3 lifecycle/recovery policy to establish completion and reject unresolved legacy quarantine; keep FAILED terminal state |
| `begin_resource_operation` | Writes a v2 operation intent with generated operation ID | Retire as a mutating v2 API; route new callers to the atomic v3 action-intent API |
| `advance_resource_operation` | Mutates v2 phase and attempt count | Retire as a mutating v2 API; route to compare-and-swap v3 phase transition API |
| `list_resource_operations` | Reads v2 rows and returns `ResourceOperationRecord` | Replace internal consumers with an explicit read-only legacy archive API and v3 action-attempt query API; do not merge unlike records into a misleading common chronology |
| `list_recovery_candidates` | Selects Runs with pending v2 operation phases | Query v3 unresolved action/recovery state and unresolved legacy quarantine as independent reasons |

### 2.2 Recovery review and orchestration

| File / API | Current dependency | Required v3 treatment |
|---|---|---|
| `service_recovery_review.py` review function | Calls `list_recovery_candidates` and `list_resource_operations`; evaluates pending legacy phases and RELEASED invariants | Report v3 attempts from the v3 journal; separately surface each legacy quarantine record; quarantine is independent of RunState.recovery_required |
| `service_recovery_review.py` typed review path | Repeats legacy operation enumeration for evidence assessment | Define evidence assessment against v3 action/resource identities; legacy rows remain inspectable but cannot be promoted into sequenced v3 attempts |
| `service_recovery.py` typed provider | Provider currently receives `ResourceOperationRecord` | Add a v3-specific evidence contract bound to action attempt and endpoint identities; do not reinterpret a legacy row as a v3 attempt |
| `service_recovery.py` orchestration | Iterates recovery candidates and legacy operation records | Enumerate v3 unresolved actions and legacy quarantine separately; preserve read-only behavior and UNKNOWN capacity state |
| `service_recovery_evidence.py` | `resource_type_for_operation` and evidence validation require `ResourceOperationRecord` | Add v3 endpoint/action evidence binding; retain legacy evidence parsing only for read-only inspection if needed, never as authority to release resources |

## 3. Contract boundaries

1. **Legacy archive is immutable.** Migration copies each v2 row exactly. Application APIs do not update or delete archived rows; database guards should reject mutation where practical.
2. **Quarantine is independent of RunState.** Every archived operation receives an unresolved quarantine record. Do not set `runs.recovery_required=1` for all archived rows, because that violates the existing RELEASED invariant.
3. **No causal reconstruction.** V2 timestamps, UUIDs, correlation IDs, and attempt_count do not establish action ordering or per-resource sequence. No v2 row is automatically converted to a v3 action attempt.
4. **Read-only compatibility only.** Legacy inspection may continue through explicitly named archive APIs. Existing mutating v2 APIs must not silently write to the archive or emulate v3 semantics.
5. **No mutation under quarantine.** New action intents and mutating recovery/cleanup are blocked while a run has unresolved legacy quarantine. Read-only inspection remains available.
6. **No mixed active schema.** The active user_version remains 2 until v3 schema, persistence APIs, recovery adapters, and migration verification are complete.
7. **Native boundary unchanged.** This work must not perform Windows API calls, native cleanup, Service activation, Worker resume, or arbitrary plugin execution.

## 4. Required implementation sequence

1. Introduce explicit read-only legacy archive record/query types and v3 action record/query types; avoid conflating them.
2. Refactor recovery review, orchestration, and evidence interfaces to consume the correct record types while retaining v2 behavior.
3. Replace Run release and failed-cleanup predicates with explicit v3 lifecycle and quarantine-aware checks.
4. Implement atomic v3 intent persistence, per-incarnation sequence allocation, phase events, prerequisites, and integrity verification.
5. Implement atomic v2-to-v3 migration, exact archive preservation, quarantine insertion, and database immutability guards.
6. Cut over initialization so new databases are created at v3 and v1/v2 databases migrate atomically.
7. Run focused migration, concurrency, rollback, recovery, and regression suites before considering v3 active.

## 5. Acceptance criteria

- Existing v2 databases remain readable and unchanged until the v3 migration transaction commits.
- A failed migration leaves `PRAGMA user_version=2` and all v2 tables/data intact.
- A successful migration has `PRAGMA user_version=3`, no active v2 write path, and complete normalized v3 tables.
- Every legacy operation is preserved exactly and independently quarantined.
- RELEASED legacy Runs remain RELEASED and retain their prior recovery flag.
- Legacy quarantine blocks mutation but not inspection.
- Recovery reports distinguish v3 action attempts from unsequenced legacy operations.
- Sequence allocation is atomic across all endpoints and is verified against the endpoint ledger.
- No native action or security gate is claimed as implemented or verified by the persistence work.

## 6. Implementation progress — legacy read boundary

**Completed on 2026-12-15; schema remains v2.**

- Added the explicit `LegacyResourceOperationRecord` name as a source-compatible alias for the current v2 row model.
- Added read-only `list_legacy_resource_operations` and `list_legacy_recovery_candidates` APIs.
- Kept `list_resource_operations` and `list_recovery_candidates` as compatibility wrappers; they continue to expose only v2 data and are not v3 APIs.
- Routed recovery review, recovery orchestration, and typed evidence binding through the explicitly named legacy record/query boundary.
- Added focused tests for equivalence with the compatibility wrappers, read-only behavior, and preservation of `PRAGMA user_version=2`.

This is an API-boundary refactor only. The v2 writer methods, lifecycle predicates, and schema verification still use the v2 journal. No v3 action-attempt persistence or migration is implemented by this step.

## 7. Implementation progress — lifecycle predicate adapter

**Completed on 2026-12-15; schema remains v2.**

- Extracted the duplicated v2 resource_operations release check into the single internal adapter _require_legacy_resource_operations_released.
- Both transition_run(..., target_state=RELEASED) and mark_failed_cleanup_complete(...) now call this adapter inside their existing BEGIN IMMEDIATE transactions.
- Preserved the existing error messages and the v2 rule that every operation must be RELEASED_CONFIRMED before either lifecycle action can complete.
- The adapter is explicitly marked legacy-only. At v3 cutover it must be replaced by separate checks for v3 resource/action lifecycle and unresolved legacy quarantine; it must not treat archived v2 rows as sequenced v3 attempts.

This change isolates the remaining lifecycle dependency; it does not yet implement quarantine records, v3 lifecycle predicates, v3 persistence, or schema migration.

## 8. Implementation progress — canonical action-intent request model

**Completed on 2026-12-15; active database schema remains v2.**

- Added `service_action_persistence.py` with immutable `ActionIntentRequest` and `ActionIntentError`.
- The request validates the closed action registry, exact primary/related endpoint cardinality and resource types, same-run binding, bounded operation/run/correlation tokens, and unique non-self prerequisite IDs.
- The related endpoint tuple preserves registry-defined order; canonical semantic payloads include all request semantics and produce a deterministic SHA-256 digest without timestamps or database row IDs.
- Added focused tests for immutability, deterministic and changed-input digests, token validation, endpoint type/run binding, Worker+Job endpoint shape, prerequisite validation, and disabled action rejection.

This is the pure request-validation boundary only. It does not allocate durable sequences, validate persisted prerequisite phases, inspect legacy quarantine, open SQLite transactions, resolve uncertain commits, or execute native actions. Those remain the next persistence implementation stages.


## 9. Implementation progress — isolated schema-v3 SQLite harness

**Completed on 2026-12-15; active Service database remains schema v2.**

- Added `service_action_v3_schema.py` with an explicit-path `SQLiteActionSchemaV3` initializer for a separate, new test/development database.
- The harness creates the normalized v3 table set: resource incarnations, action attempts, endpoint bindings, per-resource sequence counters, append-only transition rows, prerequisite edges, and the independent legacy archive/quarantine tables.
- Added foreign keys, composite incarnation bindings, per-resource sequence uniqueness, bounded phase-version/sequence checks, and database triggers that reject updates/deletes to the legacy archive.
- Initialization is deliberately non-migrating: it rejects nonzero schema versions and non-empty unversioned databases. It is not imported by or connected to `SQLiteServiceStateStore`.
- Added focused tests for fresh creation/reopen, refusal to overwrite or migrate other schemas, endpoint/incarnation integrity, duplicate sequence rejection, legacy archive immutability, and explicit file-backed path requirements.

This is a schema scaffold only. It does not yet expose an action-intent transaction, allocate sequences, validate prerequisites, enforce quarantine mutation gates, verify complete semantic journal consistency, migrate v2 data, or resolve uncertain commits. The harness must remain isolated until the complete v3 persistence and consumer migration are reviewed.


## 10. Implementation progress — atomic v3 action-intent transaction

**Implemented as an isolated persistence prototype on 2026-12-15; active Service schema remains v2.**

- Added `service_action_v3_store.py` with `SQLiteActionV3Store`, which accepts only an already initialized standalone schema-v3 database.
- `create_intent` uses `BEGIN IMMEDIATE` and commits the action snapshot, initial transition event, explicit prerequisite edges, resource-incarnation reservation (for Create actions), endpoint rows, and all affected resource sequence counters in one transaction.
- Operation-ID idempotency is resolved before sequence allocation. An exact semantic digest returns the persisted intent; a changed digest raises an idempotency conflict.
- New intents require an existing nonterminal Run and are blocked by unresolved legacy quarantine.
- Explicit prerequisite operations must exist, belong to the same Run, and be in `CONFIRMED` phase. Closed-registry prerequisites are additionally checked against action kind, resource type, and exact primary/related/dependency resource identity.
- `ActionIntentRequest` now carries explicit dependency endpoint identities for registry dependency requirements. These identities are included in the canonical semantic payload and digest; they do not receive new action sequence numbers because they are prerequisites, not resources mutated by the current action.
- Resource incarnation keys remain permanently bound to Run and type. A Create retry is accepted only when the previous Create attempt for that incarnation is `NO_EFFECT_CONFIRMED`; every retry has a new operation ID and consumes the next sequence.
- Multi-endpoint allocation is deterministic in registry order. Counter updates and endpoint rows share the transaction; SQLite uniqueness and foreign-key constraints provide a second integrity layer.
- Commit/readback errors enter a reopen-and-inspect path. The store queries by operation ID and semantic digest; if no row can be established, it raises an explicit uncertain-commit error and instructs callers to retry only the exact same request, never a new operation ID.
- Added tests for exact replay, digest conflict, sequence increments, Create retry policy, Worker+Job endpoint ordering, prerequisite checks, quarantine/terminal-Run rejection, rollback after an injected second-endpoint failure, and concurrent writers using two store instances.

**Known prototype boundaries — not yet a production-ready v3 cutover:**

- Phase changes are not yet exposed through a compare-and-swap API; test fixtures currently seed phase outcomes directly. The initial `INTENT_RECORDED` event is persisted atomically.
- Full semantic journal verification (snapshot/event consistency, contiguous sequence/counter reconciliation, and archive/quarantine consistency) is not yet implemented.
- Dependency identity is now explicit in the canonical request, but the action-attempt result DTO does not yet expose a typed dependency snapshot.
- Registry-declared semantic prerequisites are enforced; native readbacks, SecurityGate, runtime integrity, process-tree exit, and other native assertions remain outside this SQLite persistence layer and are not authenticated or established here.
- No v2 migration, schema activation, Service integration, native operation, or arbitrary Worker execution is included.


## 11. Implementation progress — CAS phase-transition API

**Implemented in the isolated schema-v3 harness on 2026-12-15; active Service schema remains v2.**

- Added `SQLiteActionV3Store.transition_phase`, using `BEGIN IMMEDIATE` and an exact compare-and-swap on operation ID, expected phase, and expected phase version.
- Transition legality is taken from the closed `ActionPhase` transition table. Terminal phases cannot be advanced.
- The action snapshot update and append-only transition event are committed in the same SQLite transaction. The database now rejects UPDATE and DELETE against the transition-event ledger.
- An exact retry of an already committed transition is idempotent only when the persisted snapshot and event match the original expected phase/version, target phase, and result code. Stale or semantically different retries raise a phase conflict.
- Commit ambiguity is resolved by reopening the database and matching both the action snapshot and exact event. If the commit cannot be established, the caller is instructed to retry only the identical transition.
- The API persists reported phase outcomes; it does not authenticate native evidence, execute native actions, authorize Worker resume, or establish that a claimed postcondition is true.

**Remaining boundaries:** complete semantic journal verification, transition fault-injection tests, and a production evidence-binding contract remain outstanding. Schema v3 is still isolated; no v2 migration or active schema cutover has occurred.


## 12. Implementation progress — read-only semantic journal verifier

**Implemented as an isolated verifier on 2026-12-15; active Service schema remains v2.**

- Added `service_action_v3_verification.py` with `SQLiteActionV3Verifier`. It opens only an existing schema-v3 database in SQLite read-only mode, enables `query_only`, and performs its checks inside a read transaction.
- The structured report includes table counts, stable issue codes, table/record identity, and a `valid` property. A database/schema that cannot be safely inspected raises an explicit verification error.
- Action validation checks canonical payload digest and snapshot identity, registry endpoint shape and exact payload binding, initial event shape, contiguous phase versions, legal phase edges, and final event/snapshot agreement.
- Resource validation checks exact creator binding to a registered Create action, endpoint-to-incarnation identity, contiguous per-resource endpoint sequences, and exact sequence-counter reconciliation.
- Prerequisite validation checks payload/edge order, existence, same-Run binding, causal journal order, CONFIRMED state, and registry-declared action/resource identity.
- Legacy validation checks one-to-one archive/quarantine coverage, Run/reason binding, valid disposition, and blocks a journal containing v3 actions for a Run that still has unresolved legacy quarantine.
- Added focused tests for a valid journal, snapshot/event disagreement, resource counter mismatch, missing legacy quarantine, and read-only behavior.

- Follow-up adversarial tests now deliberately tamper with the append-only event ledger (after dropping its guard trigger in the test fixture), introduce a resource-sequence gap/counter disagreement, and remove a required registry prerequisite edge. These cases verify that the report identifies semantic corruption rather than only accepting store-generated happy paths.

**Boundaries:** this is a consistency verifier, not an evidence authenticator. It does not repair or mutate records, prove native resource state, validate OS handles/ACLs/Job membership, authorize cleanup or Worker resume, migrate v2, activate schema v3, or integrate with the Service. A successful report means only that the checked SQLite invariants are internally consistent.


## 9. Implementation progress — v3 archived-v2 recovery read model

**Implemented and locally verified on 2026-12-17; active Service schema remains v2.**

- Added `service_action_v3_legacy_recovery.py` with a read-only reviewer over the immutable v2 archive and the independent v3 legacy-quarantine ledger.
- Candidate, archive, and quarantine reads share one SQLite snapshot.
- Archived v2 rows remain `LegacyResourceOperationRecord` values and are never converted into sequenced v3 action attempts.
- Unresolved quarantine is surfaced independently and takes precedence over legacy observation classification.
- Runs selected solely for unresolved v3 action attempts may correctly report no legacy archive work; the v3 action recovery reviewer remains responsible for those attempts.
- Windows verification reported: focused legacy recovery **8 passed in 1.95s**; 11-module production-schema/store/recovery/evidence/lifecycle regression **114 passed in 7.67s**.

## 10. Implementation progress — v3 archived-v2 evidence review adapter

**Implemented and locally verified on 2026-12-17; active Service schema remains v2.**

- Added `service_action_v3_legacy_evidence_review.py`, accepting only archived `LegacyResourceOperationRecord` values.
- Reuses the existing legacy evidence schema and exact binding validator for Service instance, Run, operation, resource key/type, and freshness.
- Reviews only non-`RELEASED_CONFIRMED` archive rows. Missing provider/results, provider exceptions, multiple results, stale or mismatched evidence are classified conservatively.
- Structurally accepted results remain `ACCEPTED_UNVERIFIED`; no provider authentication, native truth, cleanup, termination, release, or Worker-resume authority is implied.
- The adapter is pure and database-independent. The caller must supply archive rows from the same immutable snapshot used for recovery classification and invoke the provider after closing that snapshot.
- Windows verification reported: adapter tests **8 passed in 0.35s**; legacy evidence compatibility + adapter tests **42 passed in 0.37s**; 13-module production-schema/store/recovery/evidence/lifecycle regression **156 passed in 7.98s**; `git diff --check` clean.

**Remaining P3.1 gap:** these two adapters are not yet composed into a single v3 startup-recovery report. The existing `ServiceRecoveryOrchestrator` remains bound to `SQLiteServiceStateStore` and active v2 tables. Do not describe the adapters as a production Service cutover or as a replacement for the active orchestrator.


## 11. Implementation progress — aggregate v3 startup recovery report

**Implemented on 2026-12-17; local Windows verification is pending.**

- Added `service_action_v3_startup_review.py` with a read-only aggregate report for every Run returned by the v3 recovery-candidate query.
- Candidate enumeration, Service-instance identity, semantic journal verification, unresolved v3 action attempts, archived v2 operation DTOs, and legacy quarantine records are captured from one SQLite read snapshot.
- The snapshot is rolled back and its connection closed before either v3 endpoint evidence providers or archived-v2 evidence providers are invoked.
- V3 action attempts and archived-v2 operations remain separate record families in the report. Archived v2 rows are never converted into sequenced v3 attempts.
- Unresolved legacy quarantine takes precedence in the Run classification and suppresses archived-v2 evidence-provider calls. No evidence result can reconcile or override the quarantine ledger.
- An invalid v3 journal suppresses both evidence-provider families. A Run with `recovery_required=1` remains an operator-review candidate even if no unresolved journal rows are found.
- Accepted evidence remains unverified; the report does not authorize cleanup, termination, release, capacity reuse, Worker resume, Service activation, or arbitrary user-code execution.

**Verification status:** aggregate implementation and focused tests are committed; the user has not yet run them on Windows. The earlier 156-test regression result applies to the individual adapters and their dependencies, not this new aggregate layer.

**Remaining P3.1 work:** run the focused startup-review tests and the corrected combined regression suite; then perform the complete direct/indirect audit of v2 `resource_operations` readers, writers, and lifecycle predicates before any writer retirement or migration implementation.


## 12. First-pass source inventory — active v2 journal ownership and consumers

**Completed as a targeted source-code audit on 2026-12-17; repository-wide test and external-caller audit remains open.**

### 12.1 Active v2 table owner

`service_state_store.py` is the sole identified owner of the active schema-v2 `resource_operations` table and its SQLite DDL in the inspected sandbox implementation.

| Concern | Current owner / call path | Classification and cutover requirement |
|---|---|---|
| Create / upgrade | `SQLiteServiceStateStore._initialize`, `_create_schema_v2`, `_migrate_v1_to_v2` | Keep explicit versioned historical paths for migration fixtures; do not silently make the v2 initializer accept v3 until a separate reviewed cutover. |
| Schema / data validation | `_verify_schema`, `_verify_journal_consistency`, `_operation_from_row` | Split v2 active-schema checks from v3 archive/journal checks. Archived rows must be preserved and validated as legacy records, not reinterpreted. |
| V2 writes | `begin_resource_operation`, `advance_resource_operation` | These are the two identified application-level mutation APIs for the v2 operation journal. Retire or make unavailable to new Service code only after call-site and compatibility audit; never redirect them to v3 implicitly. |
| Lifecycle reads | `_require_legacy_resource_operations_released`, called by `transition_run` and `mark_failed_cleanup_complete` | Both terminalization paths still depend on v2 phases inside their write transactions. Replace them with the v3 lifecycle controller plus explicit unresolved-quarantine policy at cutover. |
| Legacy reads | `list_legacy_resource_operations`, `list_legacy_recovery_candidates` | Explicitly named read boundary. Keep only as compatibility/archive inspection after cutover, with the backing table changed to the immutable archive. |
| Compatibility reads | `list_resource_operations`, `list_recovery_candidates` | Deprecated wrappers still delegate to the v2 readers. They are a compatibility risk: identify tests and any downstream callers before removal or behavior change. |
| Pure planner | `plan_restart_recovery` | Consumes `ResourceOperationRecord` values / legacy phase tuples without opening SQLite. It is still v2-shaped and must not be used to classify v3 attempts. Preserve as legacy-only or replace with an explicitly typed v3 planner. |

### 12.2 Recovery and evidence consumers

- `service_recovery_review.py` calls the explicit v2 candidate and operation readers in both the observation-based and typed-evidence review paths. It classifies v2 phases and retains the legacy RELEASED invariant.
- `service_recovery.py` (`ServiceRecoveryOrchestrator`) is still constructed with `SQLiteServiceStateStore`. Both provider modes enumerate v2 candidates and v2 operations. The typed provider receives the legacy operation record shape. The orchestration path performs multiple independent reads; it is not a single-snapshot replacement for the new isolated v3 startup report.
- `service_recovery_evidence.py` validates exact Service/Run/operation/resource/type/freshness binding against the legacy record model. It is not a v3 action/endpoint evidence validator.
- `service_action_v3_production_store.py` reads `legacy_resource_operations_v2` from the isolated full-Service v3 fixture, not the active v2 table. Its archive reader is not a live v2-store adapter.
- `service_action_v3_legacy_recovery.py`, `service_action_v3_legacy_evidence_review.py`, and `service_action_v3_startup_review.py` operate on the isolated v3 archive/quarantine model. They do not redirect or mutate the active v2 store.

### 12.3 Scope and limitations of this audit pass

The targeted inspection covered the v2 store, its recovery/review/evidence modules, the v3 archive/recovery/evidence/startup adapters, lifecycle controller, and the principal sandbox runtime entry modules. A broad scan of non-sandbox application, algorithm, CLI, optimization, reporting, and persistence source paths did not identify a direct import or call of the v2 store APIs in the inspected files.

This is **not yet proof that no consumer exists**. The following remain open before retiring public methods or changing initialization:

1. Scan all repository tests for direct calls to `begin_resource_operation`, `advance_resource_operation`, both compatibility wrappers, and lifecycle methods; classify fixtures versus behavioral consumers.
2. Check documentation, examples, scripts, notebooks, and packaging/public import surfaces for downstream use of the compatibility methods.
3. Confirm whether `ResourceOperationRecord` and `LegacyResourceOperationRecord` are part of any supported public API. The latter is currently a source-level alias, not a distinct DTO class, and is not included in the module's `__all__`.
4. Trace all callers of `transition_run` and `mark_failed_cleanup_complete`, including indirect service adapters, before replacing their v2 lifecycle semantics.
5. Add explicit tests proving no new v2 journal write can occur after the future cutover boundary and that archived v2 rows cannot satisfy v3 closure/prerequisite checks.

**Decision:** do not retire the v2 writers, remove compatibility wrappers, alter the active initializer, or implement/wire migration yet. The next safe slice is the repository-wide test/public-call-site inventory, followed by an explicit writer-retirement contract.


## 13. Focused legacy test-call-site inventory

**Completed for the core v2 state-store and recovery test modules on 2026-12-17; broader repository test scan remains open.**

The following seven test modules were inspected for direct v2 API references:

| Test module | Observed references | Classification |
|---|---|---|
| `test_algorithm_api_sandbox_service_state_store.py` | `begin_resource_operation`, `advance_resource_operation`, compatibility readers, `transition_run`, `mark_failed_cleanup_complete`, `plan_restart_recovery` | Core behavioral contract tests for v2 writes, lifecycle guards, and legacy planner. These tests must remain against the v2 implementation until migration tests explicitly replace or split their fixtures. |
| `test_algorithm_api_sandbox_service_state_store_legacy_reads.py` | Explicit legacy readers, compatibility wrappers, and both record names | Compatibility/equivalence tests. Retain while wrappers are supported; later replace with archive-reader compatibility tests without conflating v2 and v3 DTOs. |
| `test_algorithm_api_sandbox_service_state_store_migration.py` | V2 writer setup and compatibility reads | V1→v2 migration regression. Preserve as historical migration coverage; do not silently repurpose it as v2→v3 migration coverage. |
| `test_algorithm_api_sandbox_service_recovery.py` | V2 operation setup, compatibility reader, and lifecycle APIs | Legacy orchestrator behavior tests. Keep until a separately tested replacement/cutover contract exists. |
| `test_algorithm_api_sandbox_service_recovery_review.py` | V2 operation setup and lifecycle APIs | Legacy read-only review and lifecycle regression. |
| `test_algorithm_api_sandbox_service_recovery_evidence.py` | Legacy `ResourceOperationRecord` binding | Legacy evidence contract tests; do not change their record semantics to v3 action endpoints. |
| `test_algorithm_api_sandbox_service_recovery_typed_integration.py` | V2 operation setup and compatibility reader | Legacy typed-evidence/orchestrator integration tests. |

This inventory distinguishes test fixtures and compatibility assertions from production call sites. It does not prove that no additional test, script, example, notebook, or downstream package imports the public methods. The full test-tree search and public-surface check remain part of P3.1.

**Interim conclusion:** the v2 write and lifecycle APIs remain actively covered by intentional compatibility tests. Do not delete or disable them merely because no non-sandbox application caller was found in the targeted source scan.


## 14. Repository-wide tracked-file consumer and public-surface audit

**Completed as a tracked-file lexical audit on 2026-12-17.** The user ran the corrected v3 regression set, including both the production-store and schema fixture modules: **147 passed in 9.20s**. The previously reported focused v2 compatibility/recovery set remains **136 passed in 7.12s**.

### 14.1 Source call sites

A repository-wide `git grep` over `src` found:

- The active v2 writer implementations are defined only in `service_state_store.py`: `begin_resource_operation` and `advance_resource_operation`.
- No other tracked production-source caller of either v2 writer was found.
- The active v2 lifecycle predicate remains in `SQLiteServiceStateStore`; `transition_run` and `mark_failed_cleanup_complete` are the v2 methods that call it.
- `service_recovery.py` and `service_recovery_review.py` are legacy v2 read/review consumers. `service_recovery_evidence.py` binds legacy operation records.
- V3 legacy recovery/evidence/startup modules read the isolated v3 archive/quarantine model. Their references to legacy records and the legacy planner are intentional archive-review behavior, not writes to the active v2 journal.
- V3 lifecycle methods with similar names belong to `SQLiteProductionV3RunLifecycleController`; they are not calls into the v2 store.

### 14.2 Test call sites and fixtures

The tracked test scan confirms the seven core v2 behavioral/compatibility modules listed in Section 13. It also finds v2-store references in v3 schema-parity and migration-rename tests. Those tests construct or inspect a real v2 source database to verify schema preservation and archive migration behavior; they are migration fixtures, not production consumers.

Other v3 tests seed `legacy_resource_operations_v2` directly to test archive immutability, quarantine, and recovery classification. They do not call the active v2 writers.

**Classification:** no tracked production-source call site of the v2 resource-operation writers was found; direct v2 writer use is concentrated in the v2 behavioral/migration tests and test-fixture setup. Keep those tests until the corresponding historical-v2 and migration contracts have replacement coverage.

### 14.3 Other tracked files

The third `git grep` search over tracked files outside `src` and `tests` found documentation references, but no matching writer call sites in the tracked scripts, notebooks, examples, or root configuration files. Documentation references describe the intended legacy/v3 boundary and are not executable consumers.

This is a lexical audit of tracked files at the current branch revision. It cannot discover untracked local files, downstream repositories, dynamic attribute access, generated code, or callers that construct SQL/API names dynamically. It is not a guarantee about external consumers.

### 14.4 Import and export surface

- `wds_optimizer.__all__` exports the legacy optimization API only; it does not expose the sandbox state store.
- `wds_optimizer.algorithm_api.__init__` and `wds_optimizer.algorithm_api.sandbox.__init__` are empty.
- `service_state_store.__all__` explicitly exports `SQLiteServiceStateStore`, `ResourceOperationRecord`, the v2 operation enums, and `plan_restart_recovery`.
- Consequently, `begin_resource_operation`, `advance_resource_operation`, the compatibility readers, and lifecycle methods are public methods on an exported class at the submodule import path, even though they are not root-package exports.
- `LegacyResourceOperationRecord` is currently a source-level alias and is not included in `service_state_store.__all__`. Internal code imports it directly. `service_recovery.py` still annotates its typed provider with the generic `ResourceOperationRecord` name; make that legacy binding explicit before the v3 cutover, without changing runtime behavior.
- Treat the submodule class and its public methods as a compatibility surface until an explicit deprecation/versioning decision is made. The absence of root-package exports does not justify silently changing their semantics.

### 14.5 Audit conclusion and remaining limits

The tracked in-repository inventory is sufficient to define a conservative writer-retirement contract: there are no identified internal production callers to migrate from the two v2 writers, but the methods remain exposed through an exported class and are used by historical behavioral tests. The v2 lifecycle methods also remain coupled to the v2 journal and must be replaced only as part of a versioned store/service cutover.

Still out of scope: downstream package consumers, untracked local integrations, runtime plugin imports of the internal sandbox submodule, and any reflection/dynamic access. Do not claim external API usage is absent.

**Decision:** proceed with a design-only V2 Writer Retirement contract. Do not modify the active v2 store, remove methods, emit deprecation warnings, change the default initializer, or implement migration in this step.


## 7. Implementation reconciliation — 2026-12-19

Reviewed against source baseline `a6bc2d7717e7a193295d9a098e26afb10b500a2b`:

- The package initializer labels the sandbox package internal and not plugin-facing; `service_state_store.__all__` still exposes `SQLiteServiceStateStore` and `ResourceOperationRecord`. `LegacyResourceOperationRecord` is a direct-import alias, not a member of `__all__`. External direct submodule imports remain an unknown compatibility surface.
- The generic reader wrappers are documented as deprecated and delegate only to explicit v2 legacy readers. No runtime warning is emitted. Their semantics are not version dispatch.
- Internal recovery consumers remain typed to v2: `ServiceRecoveryOrchestrator` and `service_recovery_review` use the v2 Store, legacy records, and `plan_restart_recovery`. The v3 aggregate startup reviewer is a separate adapter and keeps v3 attempts, archived-v2 operations, and legacy-quarantine records distinct.
- The v3 aggregate reviewer captures candidate/action/archive/quarantine data in one read snapshot and invokes supplied evidence providers only after closing the snapshot. Its accepted evidence remains unverified authority and cannot trigger native cleanup.
- Versioned dispatch exposes a v3 lifecycle controller alongside the selected v3 Store and Verifier. The current Router remains deliberately read-only: only GetRunStatus/GetServiceStatus are routed; state-changing operations are rejected. Thus versioned selection and direct controller composition are verified, but production Service lifecycle integration remains incomplete.
- No internal production-source call site of the two v2 writers was identified by the tracked-source audit recorded in this document. This does not cover external/downstream, untracked, dynamically resolved, or reflection-based consumers.

The audit is sufficient to move from internal consumer inventory to an explicit external compatibility decision and migration-contract review. It does not authorize v2 writer removal, deprecation warnings, migration, or cutover.
