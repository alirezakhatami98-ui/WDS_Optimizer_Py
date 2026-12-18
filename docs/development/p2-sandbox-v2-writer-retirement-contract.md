# P3.2 — V2 Writer Retirement and Lifecycle Boundary Contract

**Status:** Design contract established; no source/API behavior changed.
**Baseline:** `work/p2-windows-sandbox` at `78c7f512eb820a0d58f4a90777534d3a8b0a6a96`.
**Active Service schema:** v2.
**Scope:** Define the API and lifecycle boundary required before a separate test-only v2→v3 migration can be implemented.

> This contract authorizes no migration, default-initializer change, production Service cutover, native cleanup, Worker activation, or arbitrary user-code execution.

## 1. Decision

Treat the existing `SQLiteServiceStateStore` as a schema-v2 implementation with legacy semantics. Do not silently turn it into a schema-v3 store, redirect its v2 writer methods, or reinterpret its record DTOs.

The v3 action store and v3 lifecycle controller remain separate production-schema adapters until a separately reviewed migration and Service-boundary integration exist. A future Service composition layer must dispatch by verified schema version and expose an unambiguous API for the selected schema. It must not infer the schema from the presence of a table or partially initialized objects.

The tracked in-repository audit found no internal production-source call sites of `begin_resource_operation` or `advance_resource_operation` outside their definitions. These methods remain public methods on an exported class at the submodule path, and external/downstream or dynamic callers are unknown. Therefore this contract defines a controlled version boundary, not a claim that the methods have no consumers.

## 2. Store ownership and API rules

| Boundary | Allowed responsibility | Prohibited behavior |
|---|---|---|
| `SQLiteServiceStateStore` on schema v2 | Preserve current v2 initialization, Run/idempotency behavior, v2 resource-operation writes, v2 lifecycle predicates, and historical compatibility tests. | Open schema v3 as though it were v2; write to the v3 archive; reinterpret legacy phases as v3 action phases or sequences. |
| `SQLiteProductionActionV3Store` on a verified full-Service v3 database | Persist v3 action intents and CAS phase transitions; read typed v3 action/resource records and separately typed archive/quarantine records. | Expose v2 mutation semantics or write to `legacy_resource_operations_v2`. |
| `SQLiteProductionV3RunLifecycleController` | Atomically enforce v3 journal/resource-closure and unresolved-quarantine predicates for RELEASED and FAILED-cleanup completion. | Treat a valid SQLite journal as authenticated proof of native OS state. |
| Future versioned Service composition boundary | Verify and select exactly one supported schema implementation; route each request to the matching typed API. | Mix v2 and v3 record families, fall back silently, or perform migrate-on-open before explicit authorization. |

### 2.1 V2 writer retirement

The two v2 mutators are:

- `begin_resource_operation`
- `advance_resource_operation`

Rules:

1. Keep their existing behavior unchanged while the active database is schema v2. Historical v2 behavioral tests and v1→v2 migration tests remain valid.
2. Do not redirect either method to v3 `create_intent` or `transition_phase`. Their arguments, identities, retry semantics, phase model, and sequence guarantees are not equivalent.
3. Do not allow either method to target `legacy_resource_operations_v2`. The archive is immutable; only migration code may populate it, inside the migration transaction.
4. Once a database is schema v3, the v2 store initializer must reject it with a schema-version error. It must not instantiate a partially compatible v2 object.
5. The future v3 Service boundary must not expose the two v2 mutators. If a compatibility façade must retain their names temporarily, each call must fail explicitly with a stable schema/API error before opening a write transaction. It must never emulate v3 behavior.
6. Do not remove the v2 methods from the historical v2 implementation in this preparatory slice. Any later removal/deprecation decision must account for the exported submodule class and unknown external consumers.

### 2.2 Read compatibility and DTO separation

- V2 records remain `ResourceOperationRecord` values and are interpreted only by legacy v2 recovery/planning code.
- Archived rows remain `LegacyResourceOperationRecord` values. Their v2 phase, timestamps, attempt count, correlation ID, and operation ID do not create v3 causal order or resource sequence.
- V3 actions are represented only by the v3 typed action-attempt/endpoint/phase-event DTOs.
- Archive reads must use explicitly legacy-named methods. V3 action reads must use v3-named methods.
- Generic compatibility wrappers `list_resource_operations` and `list_recovery_candidates` must not return mixed record families. At the v3 boundary they must either be absent or fail explicitly; internal consumers must use the typed APIs.
- Keep the existing v2 read methods and wrappers unchanged until the cutover plan and compatibility policy are approved. Do not add deprecation warnings in this design-only step.

## 3. Lifecycle boundary

The current v2 `transition_run(... target_state=RELEASED)` and `mark_failed_cleanup_complete` methods still enforce `resource_operations` phase semantics through `_require_legacy_resource_operations_released`. This remains correct only for schema v2.

For a v3 Service boundary:

### 3.1 RELEASED

A Run may transition from `CLEANUP_PENDING` to `RELEASED` only when all of the following are true in one `BEGIN IMMEDIATE` transaction and one verified database snapshot:

1. The full production schema and complete v3 semantic journal verifier pass.
2. There are no unresolved v3 action attempts.
3. Every materialized resource incarnation has an exact registered, confirmed closure action.
4. There are no unresolved legacy-quarantine records for the Run.
5. The Run state and expected state version match; the Run update and transition-journal insert commit atomically.

The archived v2 phase `RELEASED_CONFIRMED` is not a substitute for any v3 closure action. A reconciled legacy quarantine disposition is distinct from an unresolved one and must be read from its typed ledger.

### 3.2 FAILED cleanup completion

A FAILED Run may clear `recovery_required` only when the same v3 journal, resource-closure, and unresolved-quarantine checks pass under a write reservation. The Run remains `FAILED`; cleanup completion must not rewrite its execution outcome to `RELEASED`. The update must be conditional on the expected FAILED/recovery-pending state and must be atomic.

### 3.3 Authority limit

`JOURNAL_COMPLETE` means only that the persisted v3 journal and modeled resource-incarnation closure satisfy their checked invariants. It does not authenticate evidence providers, prove that a Windows process/Job/pipe/ACL is actually closed, or authorize native cleanup. Native-state authority remains a separate security gate.

The isolated v3 lifecycle controller already implements the above database-level guard shape on the full-Service v3 fixture, including same-transaction verification and Run mutation. It is not yet wired into the active Service boundary.

## 4. Consumer routing requirements

Before cutover, every production consumer must be assigned to exactly one of these categories:

1. **V2-only historical path:** remains bound to `SQLiteServiceStateStore` and v2 DTOs; it cannot be used with a v3 database.
2. **V3 production path:** uses the full-Service v3 store, typed v3 recovery/startup review, and v3 lifecycle controller.
3. **Versioned dispatcher:** performs read-only schema/version verification first, then invokes one of the above; it never merges records or mutates schema as a side effect of inspection.

The existing `service_recovery.py`, `service_recovery_review.py`, and `service_recovery_evidence.py` remain legacy-v2 consumers. The aggregate `service_action_v3_startup_review.py` is a separate read-only v3 report, not a replacement for the active orchestrator. Any router/startup integration must preserve the separate record families, snapshot consistency, and fail-closed behavior.

## 5. Acceptance tests required before migration implementation is considered complete

### API and schema boundary
- A v2 store opens a valid v2 database and preserves all current v2 behavior.
- A v2 store rejects a v3 database before exposing a writable object.
- A v3 store rejects v2, reduced-harness, mixed, partial, or semantically invalid databases.
- No v3 Service object exposes a working v2 writer; if compatibility names exist, calls fail before any write.
- No application API can INSERT, UPDATE, or DELETE archived v2 rows after migration; database triggers reject UPDATE/DELETE.

### Lifecycle
- RELEASED and FAILED-cleanup paths are blocked independently by unresolved v3 attempts, each unclosed resource type, and unresolved legacy quarantine.
- Exact confirmed closure actions pass; wrong resource identity/type, wrong endpoint role, NO_EFFECT closure, and unrelated confirmed actions do not pass.
- A terminal RELEASED Run with unresolved legacy quarantine remains a recovery candidate and cannot be treated as clear merely because `recovery_required=0`.
- Stale state versions, repeated transitions, invalid Run states, and transaction failures leave Run state and transition journal unchanged.
- Concurrent writers cannot enter between lifecycle assessment and terminalization.

### Preservation and rollback
- Fresh-v2 and v1→v2 source databases preserve all Service tables, rows, IDs, values, constraints, indexes, Run state/version, idempotency records, transition-journal entries, and Service identity.
- Every archived operation receives exactly one correctly bound quarantine row; no archived operation becomes a v3 action or resource sequence.
- Injected failure at every migration boundary reopens as a fully valid v2 database with no partial v3 objects.
- Commit ambiguity is classified only by reopening and running the complete v2 or v3 verifier; mixed/unverifiable state blocks all mutation.

### Compatibility
- Preserve historical v2 test coverage separately from v3 migration tests.
- Inventory external compatibility and decide whether a major-version boundary, deprecation window, or explicit unsupported-internal-API policy applies before removing exported methods.
- No external-consumer absence claim may be based solely on tracked repository searches.

## 6. Implementation order and current disposition

1. **Completed in this slice:** establish this writer-retirement/lifecycle contract; no source API behavior changes.
2. Run focused target-Windows tests for the existing v3 lifecycle guard and the v2 store's schema-version rejection boundary.
3. Close any discovered lifecycle/API boundary gaps with isolated tests; preserve v2 compatibility tests.
4. Integrate the v3 startup assessment and lifecycle controller behind an explicit versioned Service composition boundary, without changing default initialization.
5. Only then implement a separate test-only v2→v3 migration entry point with preservation, rollback, corruption, concurrency, and uncertain-commit tests.
6. Conduct independent review before any production initializer/cutover change.

**Current decision:** migration implementation remains gated. The active database/default initializer remains v2; the v3 production-schema fixture/adapters remain isolated; no Service activation, native action, Worker execution, or user-code execution is authorized.
