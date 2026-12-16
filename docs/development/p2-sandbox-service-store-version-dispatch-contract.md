# Service Store Schema-Version Dispatch Contract

**Status:** Initial inspector/dispatcher implemented and target-Windows verified; production Service integration remains unimplemented  
**Branch:** `work/p2-windows-sandbox`  
**Date:** 2026-12-17  
**Related documents:**
- `p2-sandbox-master-plan.md`
- `p2-sandbox-v2-writer-retirement-contract.md`
- `p2-sandbox-schema-v2-to-v3-migration-readiness.md`
- `p2-sandbox-schema-v3-legacy-consumer-audit.md`

## 1. Purpose

Define the schema-version selection boundary that must exist before the production Service can use the isolated schema-v3 recovery and lifecycle implementation.

This contract does not add a dispatcher, change either store, migrate a database, alter default initialization, or activate the production Service. The active database contract remains schema v2.

## 2. Current implementation facts

- `SQLiteServiceStateStore` is the active schema-v2 implementation. Its initializer accepts schema versions 0, 1, and 2; version 0 creates a v2 database and version 1 is migrated to v2. Other versions, including 3, are rejected.
- `SQLiteProductionActionV3Store` and `SQLiteProductionActionV3Verifier` accept only an already-created full-Service schema-v3 database. They do not create or migrate it.
- The full-Service v3 schema contract preserves the v2 Service tables (`runs`, `idempotency`, `transition_journal`, and `store_metadata`) and replaces the active operation journal with the immutable v2 archive plus normalized v3 tables.
- The v3 startup review and lifecycle controller are separate, read-only/guarded components. They are not called by the v2 recovery orchestrator.
- The current `service_ipc.py` defines and validates the control-protocol envelopes and operations. It is not a Service server, database dispatcher, or production request handler. No production Service entrypoint or version-selection module currently composes these persistence components.

These facts mean that the next integration boundary is not a small edit to the v2 store initializer. A versioned Service persistence boundary must be introduced explicitly, then consumed by a real Service request/startup handler in a later stage.

## 3. Schema selection rules

A future Service store opener must inspect the database before constructing either store. Inspection must be read-only and must not create tables, set `user_version`, run migrations, or modify journal mode.

| Observed database state | Permitted selection | Required behavior |
|---|---|---|
| Database path does not exist | V2 only, while v2 remains the default | Preserve current fresh-database behavior; no implicit v3 creation |
| Existing empty SQLite database, `user_version=0`, no user tables | V2 only, while v2 remains the default | Preserve current v2 initialization behavior |
| `user_version=0` with any user table | None | Reject as unversioned/non-empty; do not guess its schema |
| `user_version=1` | V2 only | Use the existing v1→v2 migration path; do not chain into v3 |
| `user_version=2` | V2 only | Open and fully verify `SQLiteServiceStateStore` |
| `user_version=3` | V3 only | Verify the complete full-Service v3 schema, then construct the production v3 store/verifier |
| Any other version or unreadable/corrupt database | None | Fail closed without fallback or initialization |

The version number is a dispatch hint, not proof of schema validity. Each selected store must still perform its full schema and semantic verification. A standalone/reduced v3 test database is not a valid production v3 Service database and must be rejected by the production adapter.

## 4. Typed dispatch contract

The dispatcher must return an explicit versioned result, not a duck-typed store with a blended API. The result should carry:
- the selected schema version;
- the corresponding version-specific store and verifier/recovery services;
- the persisted Service instance identity;
- a closed status describing whether the selected schema was fully verified.

V2 and v3 stores must remain distinct types. Do not add v2 writer aliases to the v3 store, and do not add v3 action methods to the v2 store.

The Service request/startup layer must branch on the explicit schema discriminator and call only the matching version-specific operations. It must not probe for method presence, catch a schema error and retry with the other store, or silently redirect writes.

## 5. Version-specific behavior

### Schema v2

- Existing v2 creation, v1→v2 migration, state transitions, operation writers, legacy recovery review, and legacy evidence binding remain unchanged.
- `begin_resource_operation` and `advance_resource_operation` continue to work only against verified v2 databases.
- V2 lifecycle methods retain their v2 journal predicates.
- The v2 startup recovery report remains the v2 report; it must not claim to include v3 action attempts or v3 quarantine.

### Schema v3

- Only an already-migrated and fully verified full-Service v3 database may be opened.
- Startup recovery uses `review_v3_startup_recovery`, preserving the single-snapshot read model and running evidence providers only after the snapshot closes.
- Terminal Run lifecycle changes use `SQLiteProductionV3RunLifecycleController` and its same-transaction `BEGIN IMMEDIATE` guard.
- Archived v2 rows remain read-only legacy DTOs and unresolved quarantine remains an independent blocker.
- V2 writers and v2 lifecycle predicates are unavailable on this path.
- A clean SQLite journal classification or accepted-but-unverified evidence is not native-state proof and does not authorize cleanup, process termination, Worker resume, resource release, or capacity reuse.

## 6. Initialization and migration policy

Until P3.3 and P3.4 are independently complete:
- New databases continue to initialize as v2.
- Existing v1 databases may continue through the existing v1→v2 path.
- Existing v2 databases remain v2.
- A v3 database may be opened only if it was created by the explicit full-Service v3 schema/migration implementation and passes production verification.
- No automatic v2→v3 migration, migration-on-open, fallback initializer, or schema rewrite is permitted.

When migration is eventually introduced, it must be a separate reviewed operation with explicit source/target identity, rollback and uncertain-commit handling. The dispatcher must not own or implicitly trigger migration.

## 7. External API compatibility

The v2 store is exported from its submodule and may have downstream callers not visible in this repository. This contract therefore makes no breaking API decision:
- keep current v2 public methods and exports unchanged before cutover;
- do not introduce deprecation warnings or remove methods in this stage;
- require a separately recorded compatibility/versioning decision before retiring the exported v2 writer methods;
- preserve explicit legacy read APIs after cutover.

## 8. Required test matrix for the future dispatcher

1. Missing path selects v2 and preserves current fresh-v2 initialization.
2. Empty version-0 database selects v2.
3. Non-empty version-0 database is rejected without schema mutation.
4. Version 1 selects v2 and performs only the existing v1→v2 migration.
5. Version 2 selects v2 and preserves writer/lifecycle/recovery behavior.
6. Version 3 selects the full-Service v3 adapters only after full schema verification.
7. Reduced standalone v3 schema is rejected by production dispatch.
8. Unknown versions, corrupt SQLite files, missing tables, and malformed metadata fail closed.
9. Wrong-store direct construction remains rejected (v2 store on v3; v3 production store on v2).
10. A v2 writer is never exposed by the v3 dispatch result; no fallback or lossy translation occurs.
11. The selected store and startup reviewer share the same resolved database path and Service identity.
12. Dispatch inspection performs no writes and does not change `user_version`, schema objects, or database contents.

## 9. Integration sequence and blockers

1. **This contract:** record the exact schema-selection behavior and API separation.
2. Implement and test a read-only schema inspector plus explicit typed dispatcher. Keep default creation at v2 and do not migrate.
3. Define the external API compatibility policy before any writer removal/deprecation.
4. Implement a Service startup/request handler that consumes the dispatcher and routes startup review and lifecycle calls to the selected version-specific components.
5. Add cross-version tests proving archive rows never satisfy v3 action prerequisites, closure, or lifecycle completion.
6. Only after the migration matrix passes, introduce the separate v2→v3 migration entry point and later explicit cutover.

**Current blocker:** the repository contains protocol definitions and persistence components but no production Service server/entrypoint that can consume a dispatcher. The dispatcher alone must not be described as Service integration or production activation.

## 10. Acceptance condition

The version-dispatch design is accepted when the future implementation selects exactly one fully verified schema-specific store, never mutates during inspection, never falls back across versions, preserves v2 as the default until explicit cutover, and exposes no mixed v2/v3 writer or lifecycle API. Production Service integration remains incomplete until a real Service startup/request handler consumes this boundary.


## 11. Initial dispatcher implementation (2026-12-17)

Implemented on `work/p2-windows-sandbox`:
- `service_store_dispatch.py` adds `inspect_service_database()`, which opens existing files through SQLite read-only URI mode, enables `query_only`, begins a read transaction, and never creates a missing path.
- Version 2 inspection reuses the active v2 store's semantic/schema verifier on the read-only connection.
- Version 3 inspection requires the complete full-Service schema contract and a valid semantic v3 journal; the reduced isolated v3 fixture is not accepted.
- `open_service_store()` dispatches missing/empty/v1/v2 databases only to the existing v2 store path, and full-Service v3 only to the production v3 store/verifier/lifecycle-controller stack.
- V1 is routed only through the existing v1→v2 migration. No v2→v3 migration or migration-on-open exists.
- Cross-version direct construction remains guarded by each store's own schema checks.
- Added focused tests for missing paths, empty version 0, non-empty unversioned files, v1→v2 routing, v2 read-only inspection, full-Service v3 routing, reduced-v3 rejection, identity mismatch, unknown versions, corruption, and wrong-store rejection.

**Verification status:** implementation and test files are committed; target-Windows execution is pending. This is a persistence-selection component only. It is not a production Service server, request handler, authenticated Host boundary, or Service activation.


## 12. Target-Windows verification of the initial dispatcher (2026-12-17)

The user pulled the dispatcher implementation through commit `89e1894` and reported:

- Focused dispatcher suite: **12 passed in 1.10s**.
- Seven-module v2 compatibility/recovery regression: **136 passed in 6.62s**.
- Fifteen-module v3 + dispatcher regression, including production schema/store, startup review, recovery, lifecycle, migration-rename, and dispatcher tests: **159 passed in 9.76s**.

The dispatcher acceptance scope is therefore verified on the user's Windows environment for the tested cases. The results do not establish native Service identity, Host authentication, OS resource enforcement, migration, Service server/request handling, or arbitrary Worker execution.

The next integration design is recorded in `p2-sandbox-service-request-handling-contract.md`. The next code task is cross-version testing that archived v2 records cannot satisfy v3 action prerequisites, resource closure, or lifecycle completion.
