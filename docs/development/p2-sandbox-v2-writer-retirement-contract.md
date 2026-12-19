# Schema-v2 Writer Retirement Contract

**Status:** Design contract; no runtime behavior changed  
**Branch:** `work/p2-windows-sandbox`  
**Date:** 2026-12-17  
**Related documents:**
- `p2-sandbox-master-plan.md`
- `p2-sandbox-schema-v3-legacy-consumer-audit.md`
- `p2-sandbox-schema-v2-to-v3-migration-readiness.md`
- `p2-sandbox-schema-v3-run-lifecycle-completion-contract.md`

## 1. Purpose and scope

This contract defines how the schema-v2 resource-operation write surface will be retired when the Service transitions to schema v3. It does not implement retirement or migration.

The active `SQLiteServiceStateStore` remains a schema-v2 store. Its existing schema, initializer, writer methods, lifecycle behavior, and v1→v2 migration remain unchanged until a separately reviewed cutover.

The v3 store and its production-schema fixture remain isolated. They are not a drop-in replacement for the v2 store and must not be made to accept v2 write calls.

## 2. Inventory covered by this contract

The active v2 operation journal has two application-level mutation methods:

- `SQLiteServiceStateStore.begin_resource_operation(...)`: inserts a v2 operation intent.
- `SQLiteServiceStateStore.advance_resource_operation(...)`: compare-and-swap phase advancement and attempt-count mutation.

The v2 Run lifecycle also has journal-dependent behavior:

- `transition_run(..., target_state=RELEASED)` checks the v2 operation journal before terminalization.
- `mark_failed_cleanup_complete(...)` checks the v2 operation journal before clearing recovery ownership.

Read compatibility surfaces are distinct:

- Explicit legacy readers: `list_legacy_resource_operations` and `list_legacy_recovery_candidates`.
- Ambiguous compatibility wrappers: `list_resource_operations` and `list_recovery_candidates`.
- Legacy pure planner: `plan_restart_recovery`.

The repository-wide tracked-file audit found no internal production-source call sites of the two v2 resource-operation writers outside their definitions. The writers nevertheless remain methods on the exported `SQLiteServiceStateStore` class, and the v2 behavioral/migration tests intentionally use them. Treat them as a submodule-level compatibility surface until an explicit deprecation decision is made.

## 3. Non-negotiable invariants

1. **No implicit redirection.** A call to a v2 writer must never be silently translated into a v3 action attempt. The v2 operation model lacks v3 endpoint roles, resource-incarnation keys, per-resource sequences, prerequisite edges, and phase-event semantics.
2. **No v2 writes after v3 cutover.** Once a database is committed as schema v3, no code path may insert or update the archived `legacy_resource_operations_v2` table.
3. **Archive immutability.** Existing v2 rows, IDs, kinds, resource keys/types, correlation IDs, phases, attempt counts, timestamps, and result codes remain historical facts. They are not rewritten to resemble v3 attempts.
4. **No cross-model inference.** An archived v2 row cannot satisfy a v3 action prerequisite, resource closure, sequence, or lifecycle completion predicate.
5. **Lifecycle safety is preserved.** The v2 `RELEASED` and failed-cleanup guards cannot simply be removed. The v3 lifecycle controller and unresolved-quarantine policy must own the corresponding v3 terminalization decisions before cutover.
6. **Version-specific stores remain explicit.** The v2 store must not partially open a v3 database, and the v3 store must not expose the v2 writer contract.
7. **Historical tests remain meaningful.** V1→v2 migration tests and v2 behavior tests continue to exercise the v2 implementation; they are not silently converted into v3 tests.

## 4. Required cutover behavior

### 4.1 V2 writers

Before cutover, the v2 writers retain their current behavior for schema-v2 databases.

At and after cutover:

- The production Service path uses only v3 action-intent and phase-transition APIs.
- The v3 store exposes no `begin_resource_operation` or `advance_resource_operation` compatibility methods.
- The old v2 store rejects a v3 database through schema/version validation; it must not fall back to creating or mutating a v2 journal.
- If a compatibility entry point remains available to external callers, it must fail explicitly with a version-specific error. It must not write to the archive and must not attempt a lossy v2→v3 translation.
- Whether to retain a separately named, read-only legacy store facade or to remove the old writer methods from the public class is a release/API-versioning decision. It must be recorded before implementation; this contract does not choose a breaking-change schedule.

### 4.2 Run lifecycle methods

The v2 `transition_run` and `mark_failed_cleanup_complete` methods remain valid only for the v2 schema and its journal predicates.

The v3 path uses the v3 lifecycle controller and its atomic transaction guard. It must preserve:
- exact materialized-resource closure requirements;
- confirmed closure (not merely no-effect) for created resources;
- unresolved v3 action-attempt blocking;
- unresolved legacy quarantine blocking;
- atomic assessment and terminalization under one write reservation;
- Run version/CAS and transition-journal consistency.

Do not remove the v2 lifecycle predicate before the v3 lifecycle controller is integrated into the actual Service path.

### 4.3 Readers and planner

- Explicit legacy readers remain read-only and return a legacy DTO.
- The v3 archive reader reads only `legacy_resource_operations_v2`.
- The compatibility wrappers must be deprecated and then either removed or documented as explicitly legacy-only. They must never return a mixed v2/v3 record stream.
- `plan_restart_recovery` remains legacy-only. A v3 planner, if needed, accepts v3 attempt/resource DTOs and has separately specified semantics.

## 5. Public API and compatibility policy

The root `wds_optimizer` package does not export the sandbox store. However, `service_state_store.__all__` exports `SQLiteServiceStateStore` and `ResourceOperationRecord`; its public methods are therefore reachable through the submodule API. The lack of a root-package export is not proof that no downstream consumer exists.

Before any removal or deprecation:
1. Decide whether the submodule API is supported for external callers.
2. Decide the release/version boundary and whether deprecation warnings are required.
3. Decide whether `LegacyResourceOperationRecord` becomes an explicitly exported legacy DTO or remains an internal alias.
4. [x] Update `service_recovery.py` to annotate its typed legacy provider with `LegacyResourceOperationRecord` (commit `3160099`); target-Windows regression verification is pending.
5. Document the replacement v3 API and migration path for any supported external consumer.

No deprecation warning or API removal is introduced by this design document.

## 6. Required implementation sequence

The following order is mandatory; later items must not be pulled forward merely to simplify code.

1. **Complete consumer inventory.** Preserve the tracked-file audit evidence and document the external-consumer limitation.
2. **Clarify legacy typing.** Make legacy record use explicit in internal type annotations and imports; add type/API regression coverage.
3. **Integrate v3 read/recovery/lifecycle path.** The production Service must use one coherent v3 startup report, evidence review, and lifecycle controller. Evidence remains untrusted until the native provider trust boundary is independently established.
4. **Define Service/store version dispatch.** Select the correct schema-specific implementation explicitly. No mixed-schema store and no fallback initializer.
5. **Define external compatibility policy.** Decide deprecation/removal and any compatibility facade before changing exported methods.
6. **Retire v2 writes at the cutover boundary.** Make post-cutover v2 writer calls fail explicitly; enforce archive immutability in SQLite and in the Service API.
7. **Replace v2 lifecycle predicates.** Switch terminalization to the v3 lifecycle guard atomically; retain v2 lifecycle behavior for v2 databases.
8. **Implement v2→v3 migration as a separate reviewed unit.** Preserve all legacy rows, schema evidence, indexes, foreign keys, and quarantine semantics; support rollback on any failure.
9. **Wire migration into Service initialization only after independent review.** No automatic migration before the migration test matrix passes.

## 7. Required test gates

### Before cutover
- Existing v2 state-store, recovery, typed-evidence, and v1→v2 migration tests remain green.
- V2 writer behavior remains unchanged on schema-v2 databases.
- No internal production source caller of the v2 writers is reintroduced without an explicit design review.
- Public import/export behavior is tested and documented.

### At cutover
- V2 writer call against a v3 database fails explicitly and performs no SQL mutation.
- Direct INSERT/UPDATE/DELETE against `legacy_resource_operations_v2` fails under archive immutability guards.
- Migration preserves every v2 row and the original table/index/FK contract.
- Migration rollback restores the complete v2 schema and data.
- Uncertain commit is resolved by reopening and inspecting schema version, archive contents, and migration identity; never assume rollback.
- V3 action sequence, endpoint binding, prerequisite, and lifecycle checks never consume archive rows as v3 actions.
- Both v3 lifecycle terminalization methods reject unresolved v3 attempts and unresolved legacy quarantine.
- Reopening the database through the wrong schema-specific store fails closed.
- Startup recovery and evidence-provider behavior remains read-only and invokes providers only after the SQLite snapshot closes.

### After cutover
- No production code path writes to the v2 archive.
- Legacy archive inspection remains available through explicitly named read-only APIs.
- Historical v2 tests remain isolated to v2 fixtures; v3 tests use v3 fixtures.
- A repository-wide scan for v2 writer names and active `resource_operations` writes is part of release qualification.

## 8. Explicitly out of scope

This contract does not:
- modify `SQLiteServiceStateStore` or its schema-v2 DDL;
- remove or deprecate methods;
- change `__all__` or package exports;
- introduce a schema migration entry point;
- change the default initializer or Service startup;
- activate the production Service;
- add native Windows resource discovery or cleanup;
- establish provider authenticity or Host authentication;
- enable arbitrary user-algorithm execution.

## 9. Acceptance condition

The writer-retirement design is accepted for implementation only when:
- the actual Service call path is v3-only for v3 databases;
- all legacy history remains separately inspectable and immutable;
- all terminalization checks are version-specific and transactionally enforced;
- external API compatibility has an explicit decision;
- the full migration/rollback/uncertain-commit test matrix is specified.

Until then, schema v2 remains active and its writers remain unchanged.


## 10. Review addendum — 2026-12-19

The following implementation facts were checked against source at baseline `78c7f512eb820a0d58f4a90777534d3a8b0a6a96`:

- `SQLiteServiceStateStore._initialize` accepts only schema versions 0, 1, and the active v2 version. A v3 marker is rejected with `ServiceStateStoreSchemaError` before the store exposes its v2 write methods. This is the current schema-version rejection boundary; retain a focused regression test for it.
- `begin_resource_operation` and `advance_resource_operation` remain ordinary v2 mutations on a valid v2 database. Their behavior is intentionally unchanged in this design phase.
- `SQLiteProductionV3RunLifecycleController` performs v3 journal verification, action/resource/quarantine reads, lifecycle classification, Run state mutation, and transition-journal insertion inside one `BEGIN IMMEDIATE` transaction. It rejects unresolved attempts, unclosed resources, unresolved legacy quarantine, stale Run versions, and invalid terminal states.
- The v3 lifecycle guard is an isolated full-Service-schema adapter; it is not wired into the active Service composition or initializer. Its `JOURNAL_COMPLETE` result is persisted-journal consistency, not authenticated native-state evidence.
- The user ran the v3 aggregate startup-review and transactional rename-feasibility modules on Windows: **8 passed in 1.46s**. This does not constitute migration preservation, rollback fault-matrix, or cutover evidence.

**Next verification gate:** run the full v3 lifecycle-guard module and add/run a focused test proving that opening a v3-marked database through `SQLiteServiceStateStore` raises the schema-version error without changing database bytes/schema/data. Keep the existing v2 state-store and recovery suites as compatibility regressions.

No source/API behavior, active initializer, database, or production Service wiring changed in this review.


## 11. Review addendum — 2026-12-19 (versioned composition and API audit)

The following was checked against source at baseline `a6bc2d7717e7a193295d9a098e26afb10b500a2b`:

- `sandbox/__init__.py` explicitly describes the sandbox package as internal and not a plugin-facing API. It exports no Store symbols. This does not establish that downstream code never imports submodules directly.
- `service_state_store.__all__` exports `SQLiteServiceStateStore` and `ResourceOperationRecord`, but does not export the `LegacyResourceOperationRecord` alias. The alias is nevertheless importable by its explicit submodule name and is used by internal legacy-typed consumers. The class's v2 writer and lifecycle methods remain callable public Python methods.
- `list_resource_operations` and `list_recovery_candidates` are explicitly described as deprecated compatibility wrappers and delegate only to the corresponding `list_legacy_*` methods. They do not dispatch to v3 and do not produce mixed record families. No deprecation warning is currently emitted.
- `service_recovery.py`, `service_recovery_review.py`, and the v2 branch of `service_startup_assessment.py` remain explicitly bound to `SQLiteServiceStateStore` and its v2 legacy reader/planner model. The v3 startup reviewer separately reads v3 action attempts, archived v2 rows, and legacy quarantine under one SQLite snapshot; evidence-provider calls occur after that snapshot closes.
- `V3ServiceStoreSelection` exposes the full-Service v3 Store, Verifier, and lifecycle controller for the same selected database. The current `ReadOnlyServiceRequestRouter` uses that selection only for `GetRunStatus` and `GetServiceStatus`; it rejects state-changing operations. The router does not call the lifecycle controller, and this composition is not an active Service/transport integration.
- The v3 lifecycle controller is directly callable through the selected v3 selection and has now been exercised by the composition tests. This proves selected-object binding and the tested lifecycle paths; it does not close the active Service integration gate.
- User-reported target-Windows regression at `a6bc2d7`: **67 passed in 4.99s** across versioned-router composition, v3 lifecycle guard, v3 production schema, Store dispatch, request router, and Run status. The three newly added selected-controller cases cover stale Run version, unresolved action attempt, and materialized unclosed resource. They assert no Run transition or journal mutation on rejection.

**Remaining compatibility decision:** the repository can establish internal call sites and Python export behavior, but cannot establish whether external/downstream projects import `service_state_store.SQLiteServiceStateStore` or call its methods. Decide whether this submodule API is supported and define a release/deprecation policy before removing methods or changing `__all__`. Do not add warnings or break callers as part of this audit-only checkpoint.

No source/API behavior, initializer, database, active Service, or migration behavior changed in this review.
