# P2 — Schema v2→v3 Migration Readiness Review

**Status:** Design review; no migration implementation or schema cutover
**Branch:** `work/p2-windows-sandbox`
**Baseline:** Active Service database remains schema v2
**Inputs:** `p2-sandbox-schema-v3-persistence-design-review.md`, `p2-sandbox-schema-v3-legacy-consumer-audit.md`

> This review is platform-neutral. It authorizes no Windows API calls, native cleanup, Service activation, Worker resume, or arbitrary plugin execution.

## 1. Review outcome

The isolated v3 schema, action-intent transaction, CAS phase API, and read-only semantic verifier now exist and have passed their reported focused/regression suites. They are useful prototypes, but the current isolated v3 schema is **not yet a valid migration target for a production v2 Service database**.

The principal gap is that the isolated schema's `runs` table contains only `run_id`, `state`, and `recovery_required`. The active v2 Service schema has a richer `runs` table and also owns `idempotency`, `transition_journal`, and `store_metadata`. A migration must preserve those tables and all their semantics. It must not replace the real Service database with the reduced standalone test schema.

No code in this review changes `SQLiteServiceStateStore`, its active schema, or database files.

## 2. Source schema inventory

The active v2 database contains:

- `runs`: run ownership, requested profile, plugin snapshot digest, state/failure, state version, creation/update/expiry timestamps, and recovery ownership.
- `idempotency`: request digest, owner binding, unique run binding, and creation timestamp.
- `transition_journal`: append-only-by-convention run state history with state/version edges, reason, timestamp, and failure code.
- `resource_operations`: the legacy resource-operation journal, including operation/run/kind/resource/correlation/phase/attempt/timestamp/result fields.
- `store_metadata`: singleton Service instance identity and creation timestamp.
- Indexes supporting recovery and resource-operation lookup.

The v2 initializer supports fresh v2 creation and v1→v2 migration. A v1 database is first migrated to a fully verified v2 database. The proposed v2→v3 step should then run as a separate atomic migration. If it fails, the database remains a valid v2 database and can be reopened/retried; this is safer and easier to reason about than attempting one monolithic v1→v3 transaction.

## 3. Required v3 preservation contract

A production v3 database must retain, without semantic loss:

1. Every `runs` column and its existing constraints.
2. Every `idempotency` row and uniqueness/foreign-key relationship.
3. Every `transition_journal` row in its existing order and with exact values.
4. The singleton `store_metadata.service_instance_id` and its timestamp.
5. Every v2 `resource_operations` row, byte-for-byte at the SQLite value level, as immutable legacy history.

The migration must not regenerate Service identity, rewrite Run state/version, normalize timestamps, alter idempotency keys/digests, rewrite the Run transition journal, or change `recovery_required` to represent legacy quarantine.

The isolated v3 harness is deliberately reduced and fresh-database-only. It must remain a test harness; production v3 DDL must be derived from the active v2 schema plus the normalized v3 tables, not copied wholesale from the harness.

## 4. Legacy operation archive strategy

Prefer an in-transaction table rename over a row-by-row copy, subject to migration tests confirming SQLite behavior for the supported runtime:

1. Validate the complete v2 schema and semantic journal before making changes.
2. Execute `ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2` inside the migration transaction.
3. Preserve the existing operation rows, column values, CHECK constraints, foreign key to `runs`, and existing index through the rename.
4. Create `legacy_operation_quarantine` with one row per archived operation, all initially `UNRESOLVED` and reason `UNSEQUENCED_V2_HISTORY`.
5. Add database triggers that reject UPDATE and DELETE against the archive.
6. Verify one-to-one archive/quarantine coverage and exact run binding before commit.

This avoids a lossy copy and keeps the original v2 operation table definition. If rename semantics, index naming, or schema compatibility cannot be established on the supported SQLite versions, use an explicit column-for-column copy with a pre/post exact-value comparison instead. Do not silently fall back.

No archived operation becomes a v3 action attempt. V2 timestamps, UUIDs, correlation IDs, and attempt counts do not establish causal ordering or per-resource sequences.

## 5. Production v3 table integration

Add the normalized v3 tables to the existing full Service schema:

- `action_attempts`
- `resource_incarnations`
- `resource_sequence_counters`
- `action_attempt_endpoints`
- `action_attempt_transitions`
- `action_attempt_prerequisites`
- `legacy_operation_quarantine`

All Run foreign keys must reference the preserved full `runs` table. Preserve `idempotency`, `transition_journal`, and `store_metadata` as active Service tables. Retain the existing Run state/version and idempotency behavior.

The v3 schema verifier must validate the full production table/column/constraint/index/trigger contract, not merely check that a subset of table names exists. It must reject:
- a v3 marker with missing v2 Service tables;
- a reduced or incompatible `runs` table;
- missing archive immutability or transition append-only triggers;
- missing required indexes, foreign keys, uniqueness constraints, or quarantine bindings;
- unexpected active `resource_operations` table after cutover;
- mixed or partially migrated schema state.

The standalone `SQLiteActionV3Store` and `SQLiteActionV3Verifier` should be adapted to this production schema only after the migration and full schema contract are defined. The verifier's semantic checks remain valuable, but the migration path needs a verifier that can inspect the complete production schema.

## 6. Atomic v2→v3 transaction

The proposed migration sequence is:

1. Open the existing Service database with foreign keys enabled and the configured durability/busy-timeout settings.
2. Acquire `BEGIN IMMEDIATE`.
3. Re-read `PRAGMA user_version` under the write reservation. Continue only if it is exactly 2.
4. Verify the v2 schema, Service metadata, Run transition journals, operation rows, foreign keys, and SQLite quick check using the same transaction snapshot.
5. Rename the v2 `resource_operations` table to `legacy_resource_operations_v2` (or use the explicitly tested copy strategy).
6. Create the v3 normalized tables, quarantine table, indexes, foreign keys, and immutability/append-only triggers. Keep the complete existing Service tables intact.
7. Insert one unresolved quarantine record per legacy operation. Do not change any Run row or transition-journal row.
8. Verify exact legacy row preservation, one-to-one quarantine coverage, complete production schema, all v3 semantic invariants, foreign keys, and quick check before setting the version marker.
9. Set `PRAGMA user_version=3` as the final schema mutation in the transaction.
10. Commit once.
11. Close and reopen the database through the v3 production initializer/verifier before allowing any mutating API.

Any failure before commit rolls back the rename, DDL, quarantine rows, and version marker together. The database must remain a valid v2 database.

### 6.1 Commit ambiguity

If COMMIT reports an error, do not infer rollback. Close the connection and reopen read-only:

- If `user_version=3` and the complete production v3 verifier passes, treat migration as committed.
- If `user_version=2` and the complete v2 verifier passes, report migration as not committed and permit an explicit retry.
- Any other version/schema combination is indeterminate: fail closed and block mutation pending operator review.

Never run a second migration attempt against a database whose commit outcome has not been classified.

## 7. Recovery and lifecycle cutover requirements

The lifecycle predicate adapter `_require_legacy_resource_operations_released` is now isolated, but it remains the active v2 rule. At cutover:

- `transition_run(... target_state=RELEASED)` must require the v3 action/resource lifecycle policy and must reject unresolved legacy quarantine.
- `mark_failed_cleanup_complete` must apply the corresponding v3 completion policy and reject unresolved legacy quarantine.
- Neither operation may infer completion from archived v2 timestamps or treat an archived operation as a sequenced v3 action.
- Legacy archive inspection and v3 action inspection must use distinct result types and query APIs.
- Recovery candidates must distinguish v3 unresolved attempts from unresolved legacy quarantine; a single legacy-only candidate query is insufficient.

The current `service_recovery_review.py`, `service_recovery.py`, and `service_recovery_evidence.py` are explicitly bound to `LegacyResourceOperationRecord`. They cannot be treated as v3 recovery consumers merely because their names are generic. A separate v3 recovery assessment/evidence contract is required before production cutover.

## 8. Mutating API retirement and read compatibility

The active v2 store still exposes mutating methods:

- `begin_resource_operation`
- `advance_resource_operation`

They must not remain callable against the immutable v3 archive. At cutover they must either be removed from the production store API or fail explicitly with a schema/API error. They must never write through to the archive or emulate v3 sequence semantics.

The legacy read methods currently query the active v2 table name `resource_operations`. Their v3 implementation must query `legacy_resource_operations_v2` and preserve their explicitly legacy return type. Compatibility wrappers `list_resource_operations` and `list_recovery_candidates` should be deprecated and then removed or made unambiguously legacy-only; they must not return mixed v2/v3 records.

New v3 queries should return typed action-attempt, endpoint, and phase-event DTOs. Do not reuse `ResourceOperationRecord` for v3 attempts.

## 9. Required migration test matrix

### Preservation
- Empty v2 database migrates and preserves all required Service tables.
- Populated v2 database preserves every Run, idempotency, transition-journal, metadata, and operation value exactly.
- Service instance identity is unchanged.
- Released Runs remain RELEASED and retain their original `recovery_required` value.
- All archived operations receive exactly one unresolved quarantine row with matching operation/run IDs.
- The archive rejects UPDATE and DELETE after migration.

### Atomic rollback
Inject failure after each boundary: archive rename/copy, each v3 table group, quarantine insertion, trigger/index creation, semantic verification, and immediately before COMMIT. Every failed attempt must reopen as a valid v2 database with no partial v3 objects and unchanged rows.

### Commit ambiguity and reopen
- Simulated commit-success/exception is recognized as committed only after full v3 verification.
- Simulated commit-failure is recognized as v2 only after full v2 verification.
- Mixed, malformed, or unverifiable outcomes block mutation.
- A successful v3 migration survives close/reopen and full verification.

### Consumer cutover
- No production code writes to the archive.
- Legacy readers return only archived v2 records.
- V3 readers return only v3 typed records.
- Run release and failed cleanup reject unresolved quarantine.
- V3 recovery review reports v3 attempts and legacy quarantine separately.
- New intents are blocked for Runs with unresolved legacy quarantine.

## 10. Decision and next implementation order

**Decision:** migration implementation is not yet ready to begin. The isolated v3 harness is insufficient as the production schema target because it does not preserve the complete Service database contract.

Proceed in this order:

1. Define a production v3 schema contract that retains the complete v2 Service tables and constraints.
2. Add full schema verification and v3 query/result DTOs.
3. Refactor recovery and lifecycle consumers to support distinct v3 attempts and legacy quarantine.
4. Disable/retire v2 mutating operation APIs at the v3 boundary.
5. Implement migration behind a separate test-only entry point; do not change default initialization yet.
6. Complete preservation, rollback, corruption, and uncertain-commit tests.
7. Only after independent review, wire migration into Service initialization and enable schema v3.

Until all steps are complete, `SQLiteServiceStateStore` must continue to create/read schema v2, and the isolated v3 harness must remain isolated.


## 11. Full-Service production schema contract fixture — implementation status

**Updated 2026-12-15.** A separate full-Service schema-v3 contract fixture has been added:

- `src/wds_optimizer/algorithm_api/sandbox/service_action_v3_production_schema.py`
- `tests/test_algorithm_api_sandbox_service_action_v3_production_schema.py`

Unlike the reduced action-v3 harness, this fixture defines the full Service table inventory:

- complete v2 `runs`, `idempotency`, `transition_journal`, and `store_metadata`;
- the full legacy resource-operation columns under the immutable archive name;
- the quarantine ledger with a composite operation/run foreign-key binding;
- normalized v3 action, resource-incarnation, endpoint, phase-event, and prerequisite tables.

It also defines the Service recovery indexes, v3 query indexes, append-only transition guards, and legacy archive insert/update/delete guards. The verifier checks the complete table inventory and column order, required indexes and triggers, SQLite integrity, and foreign-key consistency.

**Boundary:** this is a fresh-database schema fixture for contract development and tests. It refuses to initialize an existing non-empty database, is not imported by `SQLiteServiceStateStore`, does not migrate a v2 database, and does not change the active Service schema version. The legacy archive is already named as it must appear after migration; a future migration must still prove that renaming the real v2 table preserves its complete schema and data.

The fixture is an implementation baseline, not yet final migration authorization. Before using it as a migration target, add exact foreign-key/constraint contract verification and test it against a real v2 database produced by both the fresh-v2 initializer and the v1→v2 migration path. No default initializer change or cutover is included.


## 12. Exact production schema contract verification — implementation status

**Updated 2026-12-15.** The full-Service v3 fixture has been tightened after reviewing the actual v2 initializer and v1→v2 migration DDL:

- The archived `legacy_resource_operations_v2` table now retains the exact v2 table definition. The composite `(operation_id, run_id)` parent key needed by the quarantine foreign key is supplied by a separate unique index; it is not injected as a new table-level constraint into the archived v2 table.
- The verifier checks the complete expected foreign-key graph, including the composite operation/run quarantine binding, resource-incarnation binding, endpoint-to-attempt/resource binding, and both prerequisite references.
- Named index contracts are checked for exact table, column order, and uniqueness, including the composite archive key.
- Required CHECK-constraint fragments and the deferred resource-creator foreign key are checked.
- The tests compare the preserved v2 table SQL definitions and legacy-operation index signatures against a real `SQLiteServiceStateStore` database created through the fresh-v2 path and through a constructed v1→v2 migration path.
- Adversarial tests alter the quarantine foreign-key shape and remove an action-prerequisite CHECK constraint; the verifier must reject both.

The fixture remains isolated and fresh-database-only. These checks do not implement or execute v2→v3 migration, and they do not activate schema v3. User-run test results are still required before proceeding to migration simulation.


## 13. Production action-store and verifier adapters — implementation status

**Implemented as a separate production-schema adapter on 2026-12-15; active Service schema remains v2.**

- Added `service_action_v3_production_store.py`.
- `SQLiteProductionActionV3Store` reuses the already-tested atomic action-intent and CAS phase APIs, but refuses to open a database unless the complete Full-Service schema-v3 contract verifier succeeds. This prevents accidentally treating the reduced isolated harness as a production database.
- `SQLiteProductionActionV3Verifier` invokes the exact production schema contract check inside the same read-only SQLite transaction used by the semantic journal verifier. Schema and semantic checks therefore inspect one consistent database snapshot.
- Added integration tests that create a full-Service v3 fixture, persist a real `CREATE_WORKSPACE` intent through the production adapter, and verify the resulting action journal. Adversarial tests remove a required production index and confirm that both adapters reject the database.

**Boundary:** these adapters require an already-created full-Service schema-v3 database. They do not migrate schema v2, change `SQLiteServiceStateStore`, add production recovery/lifecycle DTOs, retire v2 writers, or authorize native operations. The active schema marker and default initializer remain v2. User-run focused and regression test results are required before proceeding.


## 14. Separate v3 action and legacy-quarantine query APIs — implementation status

**Implemented on 2026-12-15; active Service schema remains v2.**

- Added read-only `list_action_attempts(run_id)`, returning v3 `PersistedActionIntent` records in durable `journal_order`.
- Added `list_unresolved_action_attempts(run_id)`. It treats `CONFIRMED` and `NO_EFFECT_CONFIRMED` as resolved attempt outcomes; `INTENT_RECORDED`, `APPLIED_UNCONFIRMED`, and `AMBIGUOUS` remain unresolved.
- Added a distinct immutable `LegacyQuarantineRecord` DTO and `list_legacy_quarantine(run_id, unresolved_only=False)`. Quarantine rows are never converted into v3 action attempts or merged into their chronology.
- Each query uses a read transaction and returns a stable snapshot. Legacy quarantine disposition is represented by a closed enum.
- Tests cover v3 attempt enumeration, unresolved-phase filtering after a persisted `NO_EFFECT_CONFIRMED` outcome, and separate retrieval of unresolved legacy quarantine.

**Boundary:** this step introduces the read-model seam only. It does not yet enumerate Run recovery candidates across v3 attempts and legacy quarantine, adapt typed evidence to v3 action/resource identity, alter v2 lifecycle predicates, reconcile quarantine, or activate schema v3. No migration or native operation is performed.


## 15. Read-only v3 recovery assessment — implementation status

**Implemented as an isolated production-schema read model on 2026-12-15; active Service schema remains v2.**

Added `service_action_v3_recovery.py` with `SQLiteProductionV3RecoveryReviewer` and immutable `V3RecoveryAssessment` results.

- The reviewer requires a production-schema store and verifier targeting the same database file, and rejects unknown Run IDs.
- It runs the full production schema and semantic journal verifier before classifying a Run. Any database-wide verification issue fails closed as `JOURNAL_INVALID`.
- It reports unresolved v3 action attempts and unresolved v2 legacy quarantine in separate typed collections. It never merges their records or infers causal ordering between them.
- Status values distinguish invalid journal, legacy quarantine present, v3 action attempts requiring review, and no unresolved journal records.
- `NO_UNRESOLVED_RECORDS` is deliberately a journal classification only. It is not proof of native resource state, cleanup completion, safe release, or permission to resume/terminate a Worker.
- The reviewer performs read-only database access only. It does not update Run state, quarantine disposition, action phases, or native resources.

**Snapshot consistency update (2026-12-15):** the prior separate-transaction limitation has been addressed in the isolated reviewer path. `SQLiteActionV3Verifier.verify_connection()` now verifies through a caller-owned active transaction without committing or rolling it back. The production store exposes connection-scoped read methods for unresolved v3 attempts and legacy quarantine. `SQLiteProductionV3RecoveryReviewer.assess_run()` opens one read-only connection, pins one SQLite snapshot with the Run lookup, then reads Service identity, verifies the complete journal, and loads both record families within that same transaction. The reviewer owns rollback and connection close. A WAL-mode concurrency test injects a writer commit after verification and proves that the current assessment remains on its original snapshot while a subsequent assessment sees the new action. This resolves cross-query snapshot mixing in this read model; it does not authenticate native evidence or change the isolated/production-schema boundary. No v2→v3 migration, Service integration, lifecycle predicate change, or native operation is included.

## 16. V3 recovery evidence adapter — implementation status

**Implemented as a separate pure validation boundary on 2026-12-15; not integrated with native observation or mutation.**

Added:

- `service_action_v3_evidence.py` with immutable `V3RecoveryEvidence` and `V3NativeIdentityEvidence` DTOs.
- Exact binding validation against one `PersistedActionIntent` and one of its `PersistedActionEndpoint` records.
- Binding covers Service instance, Run, operation, action kind, endpoint role/ordinal, resource key/type, and persisted per-incarnation sequence.
- UTC freshness/future-skew checks, bounded tokens/attributes, closed enums, and conservative completeness rules.
- Explicit `V3EvidenceAuthority.UNVERIFIED`; successful validation never authenticates the provider.
- Adversarial tests for every binding dimension, endpoint membership, cross-attempt evidence, freshness, schema version, sequence validity, and incomplete/conflicting evidence.

**Boundary:** this is a pure adapter over caller-supplied persisted DTOs. It does not read the database, obtain evidence, alter action phases, reconcile quarantine, mutate Run state, or authorize native cleanup/termination/resume. The legacy v2 evidence module and APIs remain unchanged. Provider authentication and native observation truth remain unresolved. The v3 reviewer’s separate-transaction snapshot limitation also remains open.


## 17. Single-snapshot recovery assessment — implementation status

**Implemented in the isolated production-schema reviewer on 2026-12-15; user test verification pending.**

- Added a caller-transaction verifier API. It requires an active SQLite transaction and never commits or rolls it back; the existing standalone `verify()` method delegates through this API.
- Added connection-scoped store readers for unresolved v3 action attempts and unresolved legacy quarantine. They consume the caller's connection and do not open nested connections or transactions.
- The reviewer now opens one read-only connection and uses one transaction for Run existence, singleton Service instance identity, full production-schema/semantic verification, v3 attempt classification, and legacy quarantine classification.
- The assessment includes the exact `service_instance_id` observed in that same snapshot for subsequent evidence binding.
- Added a WAL-mode concurrent-writer test: an action committed after verifier execution must not appear in the in-flight assessment, but must appear in the next assessment.

**Boundary:** this remains a read-only reporting layer. The pure v3 evidence review adapter now consumes the immutable assessment and a caller-supplied provider seam after the SQLite snapshot has closed. Evidence authority remains `UNVERIFIED`; no journal, Run, quarantine, or native resource mutation is possible. The active Service schema remains v2, and no migration or Worker execution is authorized.


## 18. V3 recovery candidate enumeration — implementation status

**Implemented in the isolated/full-Service v3 store adapter on 2026-12-15; user test verification pending.**

- Added immutable `V3RunRecoveryCandidate` and `list_recovery_candidates()`.
- A Run is selected if its `recovery_required` flag is set, it has any v3 action attempt outside `CONFIRMED` / `NO_EFFECT_CONFIRMED`, or it has an unresolved legacy quarantine record.
- The legacy-quarantine predicate is independent of RunState and deliberately includes a terminal `RELEASED` Run without setting `recovery_required=1`; this preserves the existing Run invariant.
- The query is read-only, deterministic, and returns Run identity/state/recovery flag only. It does not merge legacy rows into v3 action history, mutate RunState, reconcile quarantine, or assess native state.
- Adversarial tests ensure that an unresolved v3 action and an unresolved legacy quarantine still surface for review even if the Run flag is clear.

**Boundary:** this is candidate enumeration, not a lifecycle completion predicate or recovery authorization. A candidate must still pass the full journal verifier and per-Run reviewer. The active Service schema remains v2; v3 production adapters still require a separately created full-Service v3 fixture. No migration, Service cutover, native operation, or Worker execution is authorized.


## 19. Immutable v2 archive read adapter — implementation status

**Implemented on 2026-12-16; user verification pending.**

- `SQLiteProductionActionV3Store.list_legacy_resource_operations(run_id)` now reads only from `legacy_resource_operations_v2`.
- The method returns the explicitly legacy `LegacyResourceOperationRecord` DTO and preserves the v2 operation fields; it does not convert archive rows into v3 action attempts or assign v3 sequence numbers.
- Reads use a bounded Run identifier, an explicit read transaction, deterministic legacy ordering, and rollback/close ownership.
- The production-store test now checks the DTO type, operation identity, resource identity, phase, and empty results for an unknown Run.
- The archive remains guarded by its database-level INSERT/UPDATE/DELETE triggers. The reader adds no write path.

**Boundary:** this is a read-compatibility seam for the eventual v3 store, not a cutover. The active v2 `SQLiteServiceStateStore` still owns its existing legacy readers and mutating `begin_resource_operation` / `advance_resource_operation` APIs. Those v2 writers must be retired or explicitly rejected at the v3 boundary before migration can be enabled. Existing legacy recovery/evidence orchestration remains v2-store-bound; the separate v3 reviewer/evidence adapter remains read-only and does not authenticate native observations. No migration entry point, default initializer change, Service activation, or native operation is introduced by this step.


## 20. Archived v2 recovery read adapter — implementation status

**Implementation added on 2026-12-16; local verification pending.**

Added `service_action_v3_legacy_recovery.py` with the pure classifier
`classify_archived_legacy_recovery()` and the read-only
`review_v3_archived_legacy_recovery()` entry point.

- The reviewer enumerates v3 Run recovery candidates, reads only
  `legacy_resource_operations_v2` for archived v2 operations, and reads
  `legacy_operation_quarantine` as a separate typed record family.
- Candidate enumeration, archive rows, and quarantine rows are read through
  connection-scoped APIs inside one SQLite read snapshot. The reviewer owns
  rollback and connection close.
- Archived v2 rows remain `LegacyResourceOperationRecord` values. They are
  never converted into `PersistedActionIntent`, never assigned v3 resource
  sequences, and cannot satisfy v3 action prerequisites or resource closure.
- Unresolved quarantine has priority and produces a conservative
  `QUARANTINE` assessment, including for a terminal RELEASED Run whose
  `recovery_required` flag remains false.
- Pending archived operations are classified using the existing conservative
  recovery planner and caller-supplied observations. Missing observations fail
  closed as `QUARANTINE`.
- A candidate selected solely because of an unresolved v3 action attempt can
  return `NO_LEGACY_WORK` with no legacy decision. Its v3 attempt is deliberately
  left to `SQLiteProductionV3RecoveryReviewer`; this adapter does not report
  the overall Run as clear.
- The new tests cover v3-only candidate separation, unresolved and reconciled
  quarantine, pending archive observations, missing evidence, invalid
  observation keys, snapshot-scoped query requirements, and read-only behavior.

**Boundary:** this is a separate legacy read model, not a replacement for the
existing v2 `ServiceRecoveryOrchestrator` and not yet a production startup
integration. The legacy typed-evidence consumer remains to be adapted. The
active `SQLiteServiceStateStore` schema and writer APIs remain v2; no migration,
quarantine reconciliation, lifecycle mutation, native operation, Service
activation, or Worker execution is included. User-run tests are required before
marking this slice verified.


## 21. Archived v2 typed-evidence review adapter — implementation status

**Implementation added on 2026-12-17; local Windows verification pending.**

Added `service_action_v3_legacy_evidence_review.py` with
`review_archived_legacy_evidence()` and immutable result DTOs.

- The adapter accepts only `LegacyResourceOperationRecord` values and uses
  the existing v2 `RecoveryEvidence` binding validator. It does not accept
  v3 action-attempt records or translate archive rows into v3 sequences.
- It reviews only archived operations whose legacy phase is not
  `RELEASED_CONFIRMED`; completed archive rows do not trigger provider calls.
- Each provider result is checked against the exact Service instance, Run,
  operation ID, resource key, resource type, and freshness window.
- Missing providers/results, provider exceptions, multiple results, stale or
  mismatched evidence, and malformed evidence receive non-favorable statuses.
- A structurally valid legacy evidence result is labelled
  `ACCEPTED_UNVERIFIED`. Provider authenticity and native-state truth remain
  unproven; no cleanup, termination, release, or Worker-resume action is
  exposed.
- The adapter is pure with respect to the database. Callers must supply the
  archived operation tuple obtained from the same immutable database snapshot
  used for legacy recovery classification; provider calls occur after the
  snapshot is closed.

**Boundary:** this is an evidence-review seam, not an integration into the
legacy `ServiceRecoveryOrchestrator` or startup. The active v2 store, v2
writer APIs, and default initializer remain unchanged. No migration,
quarantine reconciliation, Service activation, native operation, or arbitrary
Worker execution is included. User-run Windows tests are required before
marking this slice verified.


## 22. V2 writer-retirement and lifecycle boundary contract — design status

**Established on 2026-12-19; no source/API behavior changed.** The detailed contract is in `p2-sandbox-v2-writer-retirement-contract.md`.

- `SQLiteServiceStateStore` remains a schema-v2 implementation. Its two v2 writers retain their historical behavior only on v2; they are not redirected to v3 APIs or the immutable archive.
- A future v3 Service boundary must expose typed v3 action APIs and the v3 lifecycle controller, with explicit schema dispatch. The v2 initializer must reject schema v3 before exposing a writable object.
- RELEASED and FAILED-cleanup terminalization must use the v3 semantic journal, exact resource closure, and unresolved legacy-quarantine checks in one write transaction. Archived v2 phases never satisfy v3 closure.
- The v3 lifecycle guard is implemented on the isolated full-Service fixture but is not wired into the active Service. Journal completeness is not native-state proof.
- Versioned read-only Router composition is now implemented through `open_versioned_read_only_router()`; it selects the existing v2 or full-Service v3 stack and exposes only GetRunStatus/GetServiceStatus.
- User-reported tests at `e61a053`: 74 passed in 4.77s across Router/startup/readiness/dispatch/lifecycle suites; the three initial composition tests passed separately (3 passed in 0.66s).
- At `a6bc2d7`, the user-reported six-module versioned-composition/lifecycle/schema/dispatch/router/status regression completed with **67 passed in 4.99s**. It includes v2/v3 API separation, exact v3 Controller/Store/Verifier binding, a guarded RELEASED transition, and selected-controller rejection of stale Run version, unresolved action attempt, and materialized unclosed resource.
- Next: complete target-Windows execution and adversarial lifecycle coverage through the selected v3 Controller; then review remaining consumer/API compatibility before migration design. Migration remains gated.

No migration, initializer change, writer removal, deprecation warning, Service activation, or native operation is included.


## 23. Versioned composition and legacy-consumer review — 2026-12-19

At source baseline `a6bc2d7717e7a193295d9a098e26afb10b500a2b`, the current boundary is:

1. The schema dispatcher selects a v2 Store or the full-Service v3 Store/Verifier/LifecycleController only after read-only schema inspection and version-specific validation. No v2→v3 migration or cross-version fallback occurs.
2. The read-only Router exposes GetRunStatus and GetServiceStatus. State-changing operations are rejected. The selected v3 LifecycleController is not invoked by this Router; it is available through the typed v3 selection and is directly exercised by focused composition tests.
3. V2 startup assessment remains bound to `ServiceRecoveryOrchestrator`, the v2 Store, legacy operation records, and the legacy planner. V3 startup assessment uses the aggregate v3 reviewer, which keeps v3 action attempts, archived v2 rows, and legacy quarantine separate and captures database-derived inputs from one read snapshot.
4. Internal source inventory found no production call site of `begin_resource_operation` or `advance_resource_operation` outside their definitions. The writers remain methods on the exported submodule Store class; external/downstream use cannot be inferred from this repository.
5. The compatibility reader wrappers are documented as deprecated aliases to legacy readers, but do not currently emit warnings. `LegacyResourceOperationRecord` is explicitly importable but is not included in `service_state_store.__all__`.

User-reported Windows verification at `a6bc2d7`: the focused versioned-composition/lifecycle/schema/dispatch/router/status set completed with **67 passed in 4.99s**. New selected-controller rejection cases cover stale Run version, unresolved action attempt, and materialized unclosed resource, with assertions that rejected transitions do not mutate Run state or the transition journal.

**Next gate:** settle the supported external submodule API and deprecation/versioning policy, then complete the production-Service lifecycle integration contract and migration preservation/fault matrix. Keep schema v2 active; do not implement or wire migration in this checkpoint.


## 24. Explicit v2-to-v3 preservation and semantic mapping matrix — design checkpoint

**Reviewed against source baseline `ff432bfcab94530fa304e1fd30fa4649b9576b3e` on 2026-12-19.** The user has now run the transactional rename contract after the multi-Run fixture and SQLite sequence/trigger coverage were added: the rename module passed **5 tests**, and the rename/production-schema/production-store/v3-store regression passed **50 tests**. This is bounded evidence for SQLite rename behavior and fixture preservation; it is not an executed v2-to-v3 migration.

### 24.1 Preservation classes

| V2 source | V3 destination / treatment | Required invariant | Migration rule |
|---|---|---|---|
| `runs` | Same `runs` table | Preserve every column, row, primary key, state, failure code, version, timestamps, expiry, owner/profile/digest, and recovery flag exactly. | No row rewrite, state normalization, synthesized journal event, or recovery-flag reinterpretation. |
| `idempotency` | Same `idempotency` table | Preserve key, request digest, owner binding, Run binding, uniqueness, FK, and timestamp exactly. | No key regeneration, digest recomputation, or rebinding. |
| `transition_journal` | Same `transition_journal` table | Preserve every event and its ordering/IDs, state/version edges, reason, failure code, timestamp, FK, and AUTOINCREMENT high-water mark. | No journal reconstruction or sequence reset. New v3 lifecycle transitions append through the v3 lifecycle controller only after cutover. |
| `store_metadata` | Same `store_metadata` table | Preserve singleton row, Service instance ID, creation timestamp, uniqueness and CHECK constraint. | Never generate a replacement Service identity during v2→v3 migration. |
| `resource_operations` | Rename to `legacy_resource_operations_v2` | Preserve all columns and SQLite values, operation IDs, Run bindings, resource types, correlation IDs, phases, attempts, timestamps, result codes, FK and existing index semantics. | Rename in the migration transaction; do not copy, reinterpret, reorder, or update rows. |
| Each archived operation | One `legacy_operation_quarantine` row | Exactly one row per (operation_id, run_id), reason `UNSEQUENCED_V2_HISTORY`, initial disposition `UNRESOLVED`, timestamp captured by the migration. | Quarantine is a separate disposition ledger; it is not an action attempt and does not change the archived operation. |
| No v2 equivalent | `action_attempts`, `action_attempt_transitions`, `action_attempt_prerequisites` | No fabricated v3 history. | Start empty. Only post-cutover v3 API calls may create these records. |
| No v2 equivalent | `resource_incarnations`, `resource_sequence_counters`, `action_attempt_endpoints` | No resource identity or sequence may be inferred from legacy operation IDs, timestamps, correlation IDs, kinds, or phases. | Start empty. Establish these only through verified v3 action/resource workflows after cutover. |

### 24.2 Semantic non-mappings

The legacy `kind`, `phase`, `attempt_count`, `resource_key`, `correlation_id`, and `result_code` fields are historical v2 facts, not a sufficient causal record for v3. In particular:

- A v2 operation is never copied into `action_attempts`, even when its phase looks completed.
- A v2 `RELEASED_CONFIRMED` phase does not create a v3 `CONFIRMED` transition or prove current native resource state.
- A pending/ambiguous v2 phase is not assigned a v3 resource sequence or prerequisite edge.
- A legacy quarantine disposition of `RECONCILED` is an explicit later operator decision; it does not rewrite archive rows or manufacture v3 action evidence.
- A v2 Run's state and `recovery_required` flag are preserved exactly. Quarantine is independently consulted by v3 recovery/lifecycle policy, including for terminal Runs.

The existing v1→v2 migration is a distinct historical conversion: it maps recognized v1 operation kinds to v2 resource types and may assign `UNREGISTERED` for unknown kinds. The v2→v3 step must preserve the already-materialized v2 values; it must not repeat or extend that conversion.

### 24.3 SQLite object and sequence treatment

The completed rename tests now cover multiple Runs and operations, the non-archive Service tables, the archived operation table's index signature/ordered columns/normalized SQL, foreign-key checks, commit/reopen behavior, rollback, SQLite `sqlite_sequence`, and trigger behavior in the fixture.

Before a migration implementation is authorized, the production migration contract must resolve these remaining object-level details explicitly:

1. **Decision: rebuild the archive lookup index under the v3 canonical name.** The v2 index `idx_resource_ops_run` is non-unique on `(run_id, phase)`. SQLite table rename updates its table reference but does not rename the index object. Inside the same `BEGIN IMMEDIATE` migration transaction, rename the table, drop `idx_resource_ops_run`, and create `idx_legacy_resource_ops_run ON legacy_resource_operations_v2(run_id, phase)`. Verify non-unique/ordinary/non-partial flags, ordered columns, and equivalent SQL semantics before commit. This intentionally changes only the internal index object name while preserving its lookup semantics; the production v3 verifier remains authoritative for the canonical v3 inventory. Rollback must restore the original v2 table and index name. A focused test now exercises this exact DDL sequence and its rollback.
2. Preserve the existing `transition_journal` AUTOINCREMENT sequence state; new v3 AUTOINCREMENT tables start their own independent sequences. Never copy a v2 journal high-water mark into a v3 action journal.
3. Preserve all existing triggers, if any, on source tables; add archive immutability and v3 append-only triggers as new objects. Verify exact trigger inventory and SQL before/after, including failure rollback.
4. Verify table SQL, column order, CHECK/UNIQUE/PK constraints, FK graph, index names and definitions, trigger SQL, `sqlite_sequence`, all rows, and `PRAGMA foreign_key_check` before commit and after close/reopen.
5. The rename feasibility fixture's custom trigger coverage proves SQLite behavior for that fixture only. It does not establish that production v2 databases contain those triggers or that the migration's trigger installation is atomic.

### 24.4 Required migration tests derived from the matrix

- Run the same matrix against v2 databases produced by both fresh-v2 initialization and v1→v2 migration.
- Include empty and populated databases, multiple Runs, multiple operations per Run, terminal and nonterminal Run states, all legacy operation phases, and non-default AUTOINCREMENT high-water marks.
- Assert exact preservation of the four retained Service tables and exact archive row values; assert one-to-one quarantine coverage with no extra/missing rows.
- Assert the v3 action/resource/endpoint/prerequisite tables are empty immediately after migration.
- Assert all legacy archive mutations fail after commit, while reads remain typed as legacy records.
- Inject failures after archive rename, archive-index replacement, v3 table creation, v3 index creation, quarantine insertion, v3 trigger creation, schema-version marker update, full schema verification, and immediately before COMMIT; every pre-commit failure must reopen as valid unchanged v2, including restoration of the original archive index name.
- Exercise `BEGIN IMMEDIATE` writer contention and COMMIT reader-lock contention with engine-generated `SQLITE_BUSY`; after releasing the competing connection, read-only reopen must prove the source remains unchanged v2.
- Exercise commit ambiguity by reopening read-only and classifying only a fully verified v3 database as committed or a fully verified v2 database as not committed. Mixed/unknown states remain blocked.
- Reopen a committed v3 database through the production schema verifier, production Store, verifier, lifecycle controller, and startup review before any mutation is exposed.

**Gate:** this matrix is design-only. The active database and default initializer remain v2. No migration entry point, source/runtime change, writer retirement, Service activation, or cutover is authorized by the rename tests. The archive index naming decision is closed; the next implementation step is to build a separate disposable migration harness and translate this matrix into executable preservation and fault-injection tests, not to migrate the user's active database.


### 24.5 Archive lookup index naming decision

The v3 schema's canonical index name is `idx_legacy_resource_ops_run`. The migration transaction must therefore perform the following sequence atomically:

1. `ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2`.
2. `DROP INDEX idx_resource_ops_run`.
3. `CREATE INDEX idx_legacy_resource_ops_run ON legacy_resource_operations_v2(run_id, phase)`.
4. Verify the replacement is non-unique, non-partial, ordinary-origin, and has the same ordered key columns and equivalent SQL semantics as the v2 index.
5. Continue with quarantine and v3 schema installation; commit only after the complete preservation and production-verifier checks pass.

This is an intentional index-object rename by transactional replacement, not a claim that SQLite renames index objects. The source v2 database remains fully recoverable on any pre-commit failure: rollback must restore both the original table name and `idx_resource_ops_run`. The focused rename-contract tests exercise the index replacement and rollback DDL sequence only; they do not constitute a migration implementation.


## 25. Disposable migration harness — first executable slice

**Implemented as a test-only simulation on 2026-12-19; active Service schema remains v2.**

Added \`service_action_v3_migration_test_harness.py\`. Its explicit entry point accepts only an existing SQLite file located beneath the operating-system temporary directory. It is not imported by \`SQLiteServiceStateStore\` or any Service startup path.

The harness:

1. Opens the disposable source with \`BEGIN IMMEDIATE\` and re-reads \`user_version=2\` under the write reservation.
2. Runs the existing v2 schema and semantic journal verifier against that transaction snapshot.
3. Reads v3-only DDL from a newly created \`SQLiteProductionActionSchemaV3\` contract fixture. It does not copy fixture data or replace the full v2 Service tables.
4. Renames \`resource_operations\` to \`legacy_resource_operations_v2\`, intentionally replaces the legacy lookup index with the canonical v3 index name, and adds the v3-only tables, indexes, and triggers.
5. Creates exactly one \`UNRESOLVED / UNSEQUENCED_V2_HISTORY\` quarantine record for each archived operation, preserving the operation/run composite binding.
6. Verifies the full production schema-v3 contract, foreign keys, integrity, exact archive rows, and empty v3 action/resource tables before commit.
7. Classifies an injected post-commit acknowledgement-loss probe by closing and reopening read-only; only a complete v3 verifier result is accepted as committed.

Pre-commit failpoints cover archive rename, archive-index replacement, v3 table creation, v3 index creation, quarantine insertion, v3 trigger creation, schema-version marker update, full schema verification, and immediately before commit. The tests require each failure to reopen as an unchanged valid v2 database, including the original archive index name and absence of v3-only objects. The harness is still a disposable test utility: it is not a production migration API, does not alter the default initializer, does not retire v2 writers/readers, and does not authorize cutover or native operations.

**Next validation gate:** user-run focused migration-harness tests, followed by preservation/rollback regression. SQLite reader-lock SQLITE_BUSY and read-only v2/v3/indeterminate classification are now covered; actual storage-device/VFS/fsync/power-loss COMMIT fault injection and independent review remain open. The post-commit acknowledgement-loss tests are not a substitute for every storage-engine failure mode.


### P3 — controlled COMMIT-boundary fault injection

- Added two deterministic test-only COMMIT-boundary injections to the disposable harness:
  - exception before calling SQLite COMMIT: closing/reopening must classify the unchanged source as valid v2 and raise `MigrationHarnessNotCommitted`;
  - exception after SQLite COMMIT returns: read-only reopen must classify the complete target as valid v3 and report an observed acknowledgement error.
- These tests exercise both sides of the COMMIT acknowledgement boundary, but **do not simulate a SQLite storage-engine or filesystem failure during COMMIT**.
- The existing `after_commit` case remains a separate post-commit acknowledgement-loss probe.
- Active database, initializer, v2 writers/readers, and Service composition remain unchanged. Mixed/corrupt-state classification and real storage-engine failure testing remain open.


### P3 — mixed/corrupt schema classification tests

- Added classifier tests for complete v2 and complete v3 acceptance, plus indeterminate outcomes for:
  - unsupported schema marker;
  - v2 marker with a required v2 table missing;
  - v3 marker with a required v3 table missing;
  - v3 physical schema with a v2 marker;
  - unexpected extra schema object;
  - malformed SQLite file.
- Added an end-to-end ambiguous-COMMIT probe that deliberately damages only its disposable post-COMMIT fixture, then requires read-only reopen classification to raise `MigrationHarnessIndeterminate`.
- This proves the harness does not report an incomplete v3 schema as committed. It does not simulate actual storage-engine COMMIT failure or authorize migration of an active database.


### 25.1 — Expanded disposable-harness preservation cases

The next harness test increment adds cases derived directly from Section 24:

- All six legacy operation phases are present in one disposable source and must survive unchanged in the archive; quarantine cardinality must match all six rows.
- A non-default `transition_journal` AUTOINCREMENT high-water mark must survive v2→v3 unchanged.
- An empty legacy operation table must migrate to an empty immutable archive and an empty quarantine ledger; zero rows is a valid one-to-one mapping.
- The committed archive's INSERT, UPDATE, and DELETE triggers are exercised against the migrated database and must reject all three mutation classes.

These additions expand fixture-level evidence only. They do not prove every retained table's full schema-object inventory, simulate a storage-engine COMMIT fault, or authorize active-database migration.


### 25.2 — Full retained-Service object preservation assertion

The disposable migration harness now captures and compares the existing rename-contract snapshot for the retained v2 Service tables before and after the v2→v3 transaction. The snapshot includes:

- exact table DDL and all retained rows;
- index names, uniqueness/origin/partial flags, ordered index metadata, and SQL;
- foreign-key metadata;
- triggers attached to each retained table;
- the complete `sqlite_sequence` contents.

This is stronger than comparing table rows alone. It remains fixture-level evidence using the current SQLite runtime; it does not establish compatibility across every supported SQLite build or replace the production migration verifier.


### 25.3 — Rollback acknowledgement classification

A migration validation exception is not, by itself, evidence that rollback succeeded. The disposable harness now closes the transaction connection and performs a read-only reopen after a pre-commit MigrationHarnessError. It reports the original validation failure only when the complete v2 verifier accepts the durable database; any v3, mixed, malformed, or otherwise unknown outcome is elevated to MigrationHarnessIndeterminate. This closes an error-reporting gap in the test harness; it does not simulate a storage-engine rollback failure.


### 25.4 — SQLite engine-generated COMMIT busy outcome

The disposable harness now includes a controlled rollback-journal concurrency case. A second connection begins a read transaction and reads the schema catalog, retaining a SHARED lock while the migration connection attempts COMMIT. With the writer busy timeout set to zero, SQLite itself must reject the COMMIT with SQLITE_BUSY because the reader prevents acquisition of the required EXCLUSIVE lock. The harness requires the raised `sqlite3.OperationalError.sqlite_errorcode` to equal `SQLITE_BUSY`; any other exception or an unexpectedly successful COMMIT is indeterminate. It then closes the reader, closes the writer connection (rolling back the still-active transaction), and classifies the durable file through read-only reopen. Only a fully verified v2 database is accepted as not committed.

This is genuine SQLite transaction-conflict behavior at the COMMIT boundary, unlike the prior synthetic exception failpoints. It does not simulate storage-device errors, fsync failure, power loss, VFS I/O faults, or an ambiguous durable-write outcome. Those remain separate fault-injection/review questions.

### 25.5 — Reject semantically invalid v2 source fixtures before migration DDL

The disposable harness test matrix now includes deliberately corrupted v2 sources with:
- an unknown legacy resource-operation phase;
- a SQL-valid but semantically mismatched `kind` / `resource_type` pair;
- a broken resource-operation foreign-key reference created only in the fixture builder with foreign-key enforcement disabled.

For each case, the harness must reject the source before applying v3 DDL. Since the input is already invalid, the expected result is `MigrationHarnessIndeterminate`, not a claim that the file is a valid recoverable v2 database. The test verifies that the v2 schema marker and original table identity remain, no archive/quarantine tables appear, and the exact pre-call rows/DDL remain unchanged.

This is adversarial source-validation coverage against the existing v2 semantic verifier. It does not repair malformed databases, authorize migration, or expand the production migration scope.

### 25.6 — Retained Service constraint enforcement after migration

The disposable migration matrix now verifies not only that retained Service table DDL and metadata compare equal, but that their important constraints remain operational after migration and reopen. The new test runs against both fresh-v2 and v1→v2 source fixtures and checks:
- the unique Run binding on `idempotency.run_id`;
- foreign-key rejection for orphan idempotency and transition-journal rows with foreign-key enforcement enabled;
- the `store_metadata.singleton_id = 1` CHECK, plus the idempotency-key primary key;
- continued `transition_journal` AUTOINCREMENT behavior above a non-default pre-migration high-water mark.

This is disposable SQLite constraint/sequence evidence. It does not validate production durability settings, storage-engine crash behavior, Service integration, or migration cutover.


### 25.7 — Terminal Run preservation and independent quarantine

The disposable matrix now includes a terminal `FAILED` Run with a registered failure code, a two-entry state/version journal, an idempotency binding, and an `AMBIGUOUS` legacy resource operation. After migration, the test compares the exact retained Run/idempotency/journal values and archived operation row, then verifies that the operation receives its own `UNRESOLVED / UNSEQUENCED_V2_HISTORY` quarantine record. The existing fixtures retain nonterminal `REQUESTED` and `PROVISIONING` Runs, so the matrix exercises both terminal and nonterminal Run states.

This confirms that terminal execution state and recovery ownership are preserved rather than normalized, and that terminal status does not suppress legacy quarantine. It remains disposable-fixture evidence; it does not authorize a lifecycle cutover or infer native resource state.


### 25.8 — Migration output consumed by the v3 lifecycle reviewer

The terminal-Run migration test now passes the migrated database directly to `SQLiteProductionV3LifecycleReviewer` using the production v3 Store and Verifier adapters. The reviewer must observe the preserved `FAILED` Run and independently classify its migration-created unresolved quarantine row as `LEGACY_QUARANTINE_PRESENT`, with operator review required and `journal_complete=False`. This joins migration output to the existing lifecycle read model without introducing a write path or treating archived operations as v3 actions.


### 25.8 — Quarantine reconciliation audit boundary

The current v3 quarantine model has two dispositions: `UNRESOLVED` and `RECONCILED`. The lifecycle classifier treats only `UNRESOLVED` rows as blockers. The schema currently stores the original quarantine creation timestamp, but does not persist a reconciliation timestamp, actor identity, decision rationale, evidence reference, or append-only reconciliation event. The current Store exposes read methods but no supported reconciliation command or authorization boundary.

Therefore, changing a row's disposition to `RECONCILED` is presently a data-state change, not an auditable reconciliation procedure. It must not be performed manually against an active database or treated as proof that the legacy native resource was safely closed. The existing test fixtures that seed `RECONCILED` rows validate read-model filtering only; they do not establish an approved operator workflow.

Before any production lifecycle integration or cutover, design and test a separate reconciliation contract that:

1. Binds the decision to the exact archived `(operation_id, run_id)` and its quarantine record.
2. Requires a non-empty bounded operator identity, decision timestamp, reason, and references to independently reviewed evidence; the evidence must not be inferred from legacy phase/result fields.
3. Persists an append-only audit event and prevents silent overwrite or deletion of prior decisions.
4. Uses a compare-and-set transition from `UNRESOLVED` to `RECONCILED`; retries are idempotent and conflicting decisions fail closed.
5. Defines what evidence is sufficient for each legacy resource type and explicitly distinguishes journal reconciliation from authenticated proof of native OS state.
6. Ensures the lifecycle reviewer consumes the audited decision from the same read snapshot and continues to block missing, malformed, or unverifiable reconciliation records.

Until that contract is implemented and independently reviewed, `RECONCILED` remains a prototype disposition used only in isolated fixtures. This finding does not change the active v2 database, authorize manual quarantine edits, or close the P3/P4 release gates.


### 25.9 — Reconciliation decision and evidence contract

This section defines the next design target only. It adds no schema, Store method, migration behavior, operator command, or authorization capability.

#### A. Source of truth and audit model

- The migrated quarantine row and archived v2 operation remain immutable historical facts. The archive is never rewritten to make a reconciliation decision appear as though it were part of the original execution.
- A future reconciliation decision must be represented by a separate append-only event ledger, bound by the exact composite `(operation_id, run_id)`. The event must include a stable decision ID, decision kind, authenticated actor reference, UTC decision time, bounded rationale, evidence class, evidence reference/digest, and the expected quarantine revision.
- The preferred model is event-derived disposition: absence of a valid accepted reconciliation event means `UNRESOLVED`; a fully validated accepted event may project `RECONCILED`. Do not trust a mutable disposition column as the sole authority.
- Event insertion and any materialized projection update must occur in one `BEGIN IMMEDIATE` transaction. Compare-and-set must require the expected current revision and reject stale, duplicate-conflicting, cross-Run, or already superseded decisions. Exact retries with the same decision ID and identical semantic digest may return the original result.
- Events must be append-only at both Store API and database-trigger layers. A later `REOPENED`/revocation decision, if supported, is a new separately authorized event; it never deletes or edits the earlier decision. Lifecycle must treat a revoked, malformed, missing, ambiguous, or unverifiable decision as unresolved.
- Database audit data alone does not authenticate the actor. A future Service ingress must bind the actor to an authenticated principal and enforce an explicit permission boundary. Direct SQL access or test fixture mutation is not an operator workflow.

#### B. Evidence classes and limits

A reconciliation decision must state which question it answers: (1) historical journal interpretation, (2) present native resource existence/identity, or (3) verified cleanup/absence. These are not interchangeable. An operator rationale or a v2 terminal phase can explain history but cannot prove present native state.

| Legacy resource type | Minimum independent review target | Insufficient by itself |
|---|---|---|
| `WORKER_PROCESS` | Exact process identity and creation epoch, plus a live retained-handle observation or a trustworthy post-restart OS observation appropriate to the decision; any cleanup claim needs verified process exit. | PID alone, process name, v2 phase, or stale log line. |
| `JOB_OBJECT` | Exact Job identity and verified membership/termination state for all associated processes; handle ownership and KILL_ON_JOB_CLOSE claims require direct evidence. | Job name, PID list alone, or assumption that parent exit closed the Job. |
| `IPC_ENDPOINT` | Exact endpoint identity, effective security descriptor, peer identity where applicable, and observed connection/disconnection state. | Pipe name, nonce/correlation ID, or successful local pipe creation alone. |
| `APPCONTAINER_PROFILE` / `APPCONTAINER_SID` | Exact profile/SID identity and direct OS readback of existence, ownership, and relevant security policy; deletion requires post-operation absence verification. | Display name, SID string copied from a log, or profile-create phase. |
| `WORKSPACE` | Exact canonical workspace identity and verified filesystem state, including outstanding handles/reparse-point considerations relevant to the operation. | Path string, directory listing alone, or a successful delete request. |
| `STORAGE_POLICY` | Independently verified volume/quota/scratch policy and effective enforcement state. The existing T8 disk-quota gate remains open until actual enforcement is demonstrated. | Job Object memory limits, accounting counters, configuration intent, or a policy label. |
| `SERVICE_IDENTITY` | Exact security principal identity and effective token/ACL policy readback, with the relevant access decision verified. | Account name, SID text alone, or assumed inherited permissions. |

These are review targets, not claims that current code can collect this evidence. Resource-specific native observation adapters, authenticated evidence provenance, freshness/expiry rules, and failure semantics remain to be designed. If an operation cannot obtain sufficient evidence, its quarantine remains unresolved.

#### C. Lifecycle consumption

- The lifecycle reviewer must load archive binding, reconciliation events, current revision, and v3 journal state from one SQLite snapshot.
- It must independently verify event structure, actor authorization evidence, decision binding, evidence class/reference integrity, decision ordering, and any revocation/supersession chain.
- Only a valid, non-revoked, resource-appropriate reconciliation decision can remove that exact quarantine record from the unresolved set. A Run is still blocked if any other operation remains unresolved.
- `RECONCILED` means only that the specified legacy uncertainty has been resolved to the explicitly recorded scope. It must not be interpreted as proof that all resources for the Run are closed or that release is safe. The existing v3 action/resource closure policy remains independently mandatory.
- Missing evidence, unsupported resource types, stale observations, identity mismatch, authorization failure, transaction ambiguity, or verifier disagreement fail closed.

#### D. Required adversarial tests before implementation approval

1. Wrong operation/run binding, cross-Run evidence, unknown resource type, empty actor/reason, malformed digest/reference, and stale expected revision are rejected without mutation.
2. Duplicate exact retry is idempotent; same decision ID with different content conflicts.
3. Two concurrent reconcilers cannot both win the same unresolved revision.
4. Event insert, projection update, and commit failures are classified through read-only reopen; ambiguous outcomes block further lifecycle mutation until verified.
5. UPDATE/DELETE of historical events is rejected; revocation is append-only and restores the quarantine blocker.
6. A fabricated event, untrusted actor field, stale evidence, or unsupported evidence class cannot clear quarantine.
7. Multiple quarantined operations on one Run are independent; reconciling one does not unblock the others.
8. Lifecycle reads quarantine and decisions from one snapshot under concurrent writer activity.
9. Every resource type has positive and negative evidence fixtures; absence of a supported evidence provider leaves the result unresolved.
10. Reconciliation never manufactures v3 action attempts, resource sequences, prerequisite completion, or native cleanup proof.

**Approval boundary:** design review and disposable tests only. No production schema migration, active database edits, native resource cleanup, Service activation, or Worker execution is authorized by this section.


## 25.10 — Quarantine reconciliation ledger: schema and API design

The detailed design is maintained in `p2-sandbox-quarantine-reconciliation-design.md`. This section records its binding decisions.

- The existing `legacy_operation_quarantine.disposition` field is not an authority. In the final pre-activation v3 contract, migrated rows remain immutable with the seed value `UNRESOLVED`; no workflow updates that column to `RECONCILED`.
- Effective disposition is derived from append-only event chains scoped to immutable obligations. `legacy_quarantine_obligations` materializes the complete, immutable, versioned set of gating and informational obligations for each quarantine item. `legacy_quarantine_reconciliation_events` is keyed by decision ID and exact `obligation_id`; each obligation has its own revision chain, prior-event link, event kind, trusted-principal reference, authorization-decision reference, UTC time, bounded rationale, resolution scope, resource type/key, evidence-bundle reference/digest, and canonical decision digest.
- The event chain supports `RECONCILED` and `REOPENED`. A reconciliation can clear only the exact quarantine item and only when its resource-specific evidence bundle supports the declared resolution scope. Reopening is a new authorized event; it restores the blocker without deleting history.
- Revision is derived from the verified chain head. Writers use `BEGIN IMMEDIATE`, compare the caller's expected revision, append revision + 1, and rely on unique constraints plus append-only triggers. Exact decision-ID/digest retries return the original result; same ID with different content conflicts. No mutable projection table is required.
- The Store persists a principal reference supplied by a trusted Service authorization boundary; it does not authenticate a caller. The evidence verifier validates immutable, content-addressed evidence bundles and their provenance/freshness. A free-form actor string, rationale, PID, path, pipe name, or log line is not evidence.
- Lifecycle must load archive row, quarantine row, complete obligation set, every obligation event chain, v3 journal, and resource state in one SQLite read snapshot. A quarantine item clears only when every required obligation is reconciled with valid evidence; informational history cannot clear resource-state or cleanup obligations. Invalid/missing obligation mappings, chains, verifier, unsupported evidence, expired evidence, actor/permission failure, ambiguous commit, or any unresolved sibling quarantine fails closed.
- The event ledger must be incorporated into the final v3 schema fixture, full schema verifier, migration DDL, disposable migration harness, and preservation/fault tests before any production cutover. The existing active database remains v2; do not silently extend an already-created v3 database or auto-upgrade it.
- This is a design contract only. No schema, Store method, migration, operator route, authentication provider, evidence provider, or lifecycle behavior has been implemented or activated.


## 25.11 — Obligation policy v1: exact legacy resource mapping

The normative policy matrix and obligation/evidence-class registries are maintained in Section 12 of `p2-sandbox-quarantine-reconciliation-design.md`.

- Policy selection is `(LEGACY_QUARANTINE_OBLIGATIONS_V1, UNSEQUENCED_V2_HISTORY, exact archived resource_type)`. The legacy operation kind is used only as a strict kind/resource consistency check.
- The v2 archive permits eight resource-type strings; the current legacy kind mapping covers seven. `APPCONTAINER_SID` has no current kind mapping and must fail migration preflight rather than being coerced to `APPCONTAINER_PROFILE`.
- The current v3 action ResourceType registry contains five values. `STORAGE_POLICY` and `SERVICE_IDENTITY` remain separate legacy evidence domains and must not be added as v3 action endpoints by this reconciliation work.
- Each quarantine receives one informational `HISTORICAL_INTERPRETATION` obligation and a resource-specific required set. Transient resources require identity, current-state, and cleanup/absence obligations; `STORAGE_POLICY` requires independently demonstrated `POLICY_EFFECTIVENESS`; `SERVICE_IDENTITY` requires `AUTHORIZATION_EFFECTIVENESS`.
- V2 phase, attempt count, timestamps, result code, and correlation ID never reduce required obligations. `RELEASED_CONFIRMED` is not proof of current absence.
- Existing legacy evidence review remains `ACCEPTED_UNVERIFIED`; no current provider can satisfy a required event-ledger obligation. Storage quota enforcement remains a hard blocker.
- Documentation only. Unknown mappings fail closed; active database remains v2; no source code, schema, migration, native operation, Service activation, or Worker execution changed.


## 25.12 — Policy v1 independent coverage and current-consumer boundary

- Current source has twelve registered `ResourceOperationKind` values mapping to seven resource types. The normative table and exact 72-case kind × six-phase test requirement are in Section 13 of the reconciliation design.
- All six legacy phases produce the same required obligation set for a given resource type. In particular, `RELEASED_CONFIRMED` does not suppress quarantine obligations or prove absence.
- `APPCONTAINER_SID`, unknown kinds, kind/resource mismatches, unsupported policy/reason, and invalid resource bindings fail preflight; the disposable test must prove the source remains valid v2 with no partial changes.
- Existing archived-v2 recovery preserves unresolved-quarantine precedence even though its separate pending list excludes released rows. The legacy evidence adapter skips released rows and is `ACCEPTED_UNVERIFIED`; neither behavior is the new obligation policy.
- Current v3 lifecycle still treats the mutable quarantine disposition as authoritative. It must be replaced by complete obligation-chain derivation in the same pinned SQLite snapshot before this design can be integrated.
- This is a source-review and test-design checkpoint only. No implementation or migration is authorized.


## 25.13 — Evidence verification contract v1

- Reconciliation event authorization, evidence integrity, provider provenance/authority, and proposition semantics are separate gates; a digest or signature alone is not proof of native state.
- Normative envelope binds exact obligation/archive/Run/Service scope, evidence class, provider/build/key, one-use Service challenge, sequence/epoch, collection interval, typed proposition, payload digest, and provider signature.
- Provider trust requires a protected closed capability registry, authenticated local ingress, runtime identity/integrity verification, scoped authorization, freshness, replay prevention, and revocation. Code signing or self-reported process identity alone is insufficient.
- Resource-specific semantic criteria and negative-observation rules are defined for Worker, Job, IPC, AppContainer, Workspace, Storage Policy, and Service Identity.
- Only a fully verified `ACCEPTED` result can satisfy a required obligation. Missing, stale, untrusted, incomplete, unavailable, revoked, or conflicting evidence remains blocking.
- Existing legacy/v3 evidence models validate shape/binding/freshness only; v3 authority is always `UNVERIFIED`. No current provider satisfies this contract.
- Storage enforcement remains a hard blocker; Service Identity remains blocked pending a dedicated provider and authorization review.
- Design-only; no provider, trust root, Service ingress, source implementation, active DB change, or migration is authorized.


## 25.14 — Disposable obligation/event schema implementation checkpoint

- The isolated schema-v3 fixture now contains legacy_quarantine_obligations and legacy_quarantine_reconciliation_events.
- Obligation rows bind exact (operation_id, run_id, obligation_kind) and are deterministic under Policy v1; they are migration-seeded and immutable after the migration transaction.
- Event rows bind exact (obligation_id, operation_id, run_id) and same-obligation predecessor; schema triggers enforce contiguous revisions, exact chain head, and alternating RECONCILED/REOPENED decisions. UPDATE/DELETE are rejected.
- Quarantine disposition is now only the immutable UNRESOLVED migration seed; it cannot be changed to RECONCILED.
- The disposable migration harness materializes obligations before installing immutability triggers and rolls back unsupported kind/resource mappings. No event is generated by migration.
- Exact schema verifier includes new table/column/index/CHECK/FK/trigger inventory. Existing v3 fixture databases without the exact revised schema are rejected; no in-place schema revision is attempted.
- Store APIs, actor authorization, provider/evidence verification, lifecycle integration, and Service ingress remain unimplemented. This does not resolve any quarantine.
- No active DB migration, production Service activation, Worker execution, or native operation occurred.
