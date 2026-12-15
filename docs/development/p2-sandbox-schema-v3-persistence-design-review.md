# P2 — Schema v3 Atomic Persistence Design Review

**Status:** Design baseline implemented as isolated prototypes; production migration/cutover not started  
**Branch:** `work/p2-windows-sandbox`  
**Parent contract:** `p2-sandbox-service-persistence-recovery-contract.md`, section 3.9  
**Related models:** `service_action_registry.py`, `service_action_sequence.py`

> This review refines the existing schema-v3 design baseline. It does not change SQLite, migrate a database, execute Windows actions, authorize native cleanup, or enable arbitrary Worker execution.

## 1. Review outcome

The normalized schema-v3 design in section 3.9 is accepted as the architectural direction:

- one durable row per action attempt;
- one endpoint row and one independently allocated sequence for every affected resource incarnation;
- an append-only phase-transition journal;
- explicit prerequisite edges;
- one bounded `BEGIN IMMEDIATE` transaction for intent, endpoint bindings, sequence allocation, and initial phase event;
- a forward-only v2 migration that preserves legacy rows and never infers causal order from timestamps, UUIDs, correlation IDs, or old attempt counters.

The following refinements are required before implementation.

## 2. Legacy quarantine must be independent of RunState.recovery_required

The v2 Run invariant forbids `recovery_required=1` for a `RELEASED` run. Therefore migration must not set that flag indiscriminately for every run that has legacy resource-operation rows.

Schema v3 must add an explicit legacy quarantine ledger, for example:

### `legacy_operation_quarantine`

- `operation_id` — primary key and foreign key to `legacy_resource_operations_v2`.
- `run_id` — exact owning run.
- `reason_code` — closed migration reason, initially `UNSEQUENCED_V2_HISTORY`.
- `disposition` — initially `UNRESOLVED`; only a separately reviewed reconciliation path may change it.
- `created_at_utc` — migration timestamp.

A run is legacy-quarantined while at least one of its archived operations has an `UNRESOLVED` quarantine record. The quarantine ledger, rather than a rewritten RunState flag, is authoritative for this migration gate.

Migration behavior:

1. Preserve every v2 operation row exactly in `legacy_resource_operations_v2`.
2. Insert one unresolved quarantine record for each preserved operation.
3. Do not rewrite the run state, transition journal, or existing `recovery_required` value merely to represent quarantine.
4. Keep all existing v2 run-state invariants intact, including the `RELEASED` invariant.
5. Reject new action intents and any mutating recovery/cleanup operation for a run with unresolved legacy quarantine.
6. Permit read-only inspection and reporting of quarantined records.
7. Do not infer that a legacy resource is absent, released, safe to recreate, or equivalent to a v3 action attempt.

A separately designed reconciliation workflow may later resolve a quarantine record. Automatic migration must never do so. The archive is immutable through the application API; update/delete attempts should be rejected, with database-level immutability guards where practical.

If a v2 database contains no resource-operation rows, no legacy quarantine rows are created. Migration of the rest of the schema remains atomic.

## 3. Create-action retry semantics

The existing wording that a create action must not reuse an existing resource key is too broad when combined with the accepted phase model, which permits retry after `NO_EFFECT_CONFIRMED`.

A resource key represents one intended resource incarnation, not one action attempt. A create attempt and its retry may therefore refer to the same reserved incarnation only under this rule:

| Previous Create attempt outcome | Retry using same resource key |
|---|---|
| `NO_EFFECT_CONFIRMED` | Allowed, with a new operation ID and the next sequence |
| `INTENT_RECORDED` | Blocked; outcome unresolved |
| `APPLIED_UNCONFIRMED` | Blocked; outcome unresolved |
| `AMBIGUOUS` | Blocked; requires independent reconciliation |
| `CONFIRMED` | Rejected; the incarnation already exists |

Consequences:

- The first Create intent inserts the `resource_incarnations` reservation in the same transaction as its action attempt.
- The reservation is not evidence that the native resource exists.
- A retry after confirmed no-effect reuses the same incarnation key and consumes the next sequence on that key.
- Each retry is a distinct immutable action attempt with a new operation ID.
- A confirmed Create closes the Create-attempt path for that incarnation; later actions must use their own registered kinds and prerequisites.
- An ambiguous Create never permits a new Create against the same key or automatic generation of a replacement key. Reconciliation must first establish whether the original side effect occurred.
- A genuinely new native incarnation always receives a new resource key.

The pure sequence model's generic no-effect retry rule remains valid. The action registry and durable store add this action-specific lifecycle restriction.

## 4. Resource-incarnation and endpoint integrity

Retain the normalized design with these exact integrity rules:

1. `resource_key` is globally unique within the database and permanently bound to one `run_id` and one `resource_type`.
2. `resource_incarnations` is a reservation/identity ledger, not proof of native creation.
3. The first Create attempt records the reservation and its first endpoint sequence atomically.
4. Non-Create actions require an existing exact incarnation and all registry-declared lifecycle prerequisites.
5. `action_attempt_endpoints` contains exactly one PRIMARY endpoint and the registry-defined RELATED endpoints in their declared ordinal order.
6. Every endpoint has exactly one sequence for the attempt.
7. `UNIQUE(run_id, resource_key, resource_sequence)` prevents duplicate sequence use.
8. The counter key is `(run_id, resource_key)`; its stored resource type must agree with the incarnation.
9. Every committed endpoint sequence is contiguous from 1, including attempts ending in `NO_EFFECT_CONFIRMED`. A confirmed no-effect attempt consumes its sequence permanently.
10. A multi-resource action allocates every endpoint sequence or none of them.

For `resource_incarnations.created_by_operation_id`, use a deferred foreign key if needed to accommodate insertion order within the single transaction. It identifies the first reservation/Create attempt; it must not be rewritten by later no-effect retries.

## 5. Atomic intent transaction — implementation order

The persistence API should accept one immutable, fully validated action-intent request containing:

- operation ID;
- run ID;
- closed action kind;
- primary and related endpoint identities in registry order;
- correlation ID;
- explicit prerequisite operation IDs;
- canonical semantic request digest.

The transaction is:

1. Open a connection with foreign keys enabled and begin `BEGIN IMMEDIATE`.
2. Verify the run exists, is eligible for the requested operation, and has no unresolved legacy quarantine.
3. Resolve operation-ID idempotency before allocating any sequence:
   - same ID and identical canonical semantic input: return the already committed attempt and its current persisted phase/endpoint snapshot;
   - same ID and different semantic input: raise an idempotency conflict;
   - new ID: continue.
4. Validate the action kind and exact endpoint cardinality, roles, ordinal order, and resource types against the closed registry.
5. Validate every endpoint's exact run/type binding. Create actions may reserve a new incarnation, or retry an existing incarnation only when the previous Create attempt is `NO_EFFECT_CONFIRMED`. Non-Create actions require the existing incarnation and confirmed lifecycle prerequisites.
6. Validate all explicit prerequisite operation IDs: same run, already committed, lower journal order, and currently `CONFIRMED`. Reject self-reference, duplicates, forward references, and unconfirmed prerequisites.
7. Validate registry-declared prerequisites and any action-specific state constraints using the same transaction snapshot.
8. Allocate one next sequence for each endpoint in deterministic registry order. Update/create each resource counter while the write reservation is held.
9. Insert the action-attempt snapshot at `INTENT_RECORDED`, its endpoint rows, prerequisite edges, and initial phase event.
10. Commit once; return the immutable committed record only after commit succeeds.

All writes—including any new resource-incarnation reservation—must roll back together on any failure. No native side effect may begin before this transaction has returned a confirmed committed intent.

### 5.1 Uncertain commit outcome

If SQLite reports an I/O/commit error whose outcome is uncertain:

- do not assume rollback;
- reopen the database;
- query by operation ID and compare the canonical semantic digest;
- if the exact intent exists, treat it as committed and return its persisted state;
- if it does not exist and the store passes integrity checks, the caller may retry the same operation ID and exact request;
- if the result remains uncertain or integrity checks fail, block mutation and quarantine the run/store.

Never allocate a second operation ID merely to work around an uncertain commit.

## 6. Sequence allocation and concurrency

- `BEGIN IMMEDIATE` serializes SQLite writers across independent store instances.
- Sequence allocation, endpoint insertion, and action-intent insertion share the same transaction.
- Counter update and endpoint ledger uniqueness constraints are both required; neither is sufficient alone.
- Allocate multi-resource endpoint sequences in the action registry's declared order. This makes request canonicalization and tests deterministic.
- A failed transaction consumes no committed sequence. A committed attempt consumes its sequence even if its terminal outcome is `NO_EFFECT_CONFIRMED`.
- Startup verification compares each counter with the endpoint ledger and validates a gap-free sequence from 1.
- The database must not reconstruct sequence from timestamps, row IDs in the legacy table, correlation IDs, or UUID sorting.

## 7. Phase transition persistence

Retain the section 3.9 phase-journal model:

- initial snapshot phase: `INTENT_RECORDED`, version 0;
- initial event: null → `INTENT_RECORDED`, version 0;
- each update uses `BEGIN IMMEDIATE`, expected phase and expected version;
- only closed registry phase edges are accepted;
- snapshot update and append-only event insertion commit together;
- stale phase/version is a concurrency error;
- event/snapshot mismatch, missing event, duplicate version, or illegal edge fails store-open verification.

The database validates journal structure. It does not authenticate native evidence or prove the Windows side effect occurred.

## 8. Required v2-to-v3 migration behavior

The migration must run under one `BEGIN IMMEDIATE` transaction and commit all of the following together:

- immutable copy of v2 `resource_operations` to `legacy_resource_operations_v2`;
- one unresolved `legacy_operation_quarantine` row per archived operation;
- new action-attempt, endpoint, counter, phase-event, prerequisite, and resource-incarnation tables;
- required indexes, foreign keys, uniqueness constraints, and immutability guards;
- updated schema metadata and `PRAGMA user_version=3`.

It must preserve all v2 operation values exactly. It must not create active v3 attempts from v2 rows, because v2 lacks reliable per-resource causal ordering and can conflate action attempts with resource-release phases.

Any invalid legacy row, failed copy, constraint violation, or integrity mismatch rolls back the entire migration and leaves the database at v2. After a successful commit, the database is wholly v3; no mixed-schema state is accepted.

## 9. Required tests before implementation is considered complete

### Intent and sequence transaction
- new database created directly at v3;
- empty v2 database migrates atomically;
- populated v2 database archives and quarantines every operation;
- released v2 run remains `RELEASED` with its existing recovery flag unchanged and is blocked by the independent quarantine ledger;
- rollback after each write boundary;
- rollback after allocating the first endpoint sequence of a multi-resource action;
- two independent store instances contend for one resource without duplicate or skipped committed sequence;
- multi-resource attempts sharing one endpoint remain gap-free;
- exact Worker + Job endpoint persistence and rejection of wrong type/cross-run bindings;
- operation-ID exact replay is idempotent; changed payload conflicts;
- retry after `NO_EFFECT_CONFIRMED` gets a new operation ID and next sequence;
- Create retry after `AMBIGUOUS`, unresolved phases, or `CONFIRMED` is rejected.

### Phase and dependency integrity
- phase compare-and-swap and stale-writer rejection;
- transition-event append and rollback if event insertion fails;
- missing/duplicate initial event, phase gap, illegal edge, and snapshot mismatch rejection;
- prerequisite same-run, confirmed, earlier-order enforcement;
- unresolved legacy quarantine blocks mutation but permits read-only inspection.

### Migration and corruption
- exact preservation of legacy values;
- unknown legacy kind/phase rollback;
- interrupted migration leaves v2 intact;
- post-commit reopen validates complete v3;
- endpoint sequence gaps, duplicates, counter drift, incarnation rebinding, altered archive, invalid endpoint cardinality, and prerequisite corruption all fail closed.

## 10. Explicit implementation boundary

This review authorizes only the next **platform-neutral SQLite persistence implementation**, after the design is accepted.

It does not authorize:
- Windows API calls or native resource discovery;
- process/Job termination, pipe closure, profile/workspace deletion, ACL mutation, quota changes, or capacity release;
- Service installation or activation;
- Worker resume or arbitrary plugin source execution;
- changing the Host/Worker trust boundary;
- claiming any native security gate as verified.

Schema v2 remains the active implementation until a separately reviewed v3 code change and migration test suite are complete.


## 11. Implementation status and production-schema qualification

**Updated 2026-12-15.** The following isolated prototypes have since been implemented:

- canonical immutable action-intent request and digest;
- standalone schema-v3 SQLite harness;
- atomic action-intent persistence with endpoint sequence allocation and idempotent commit recovery;
- CAS phase-transition API with append-only transition events;
- read-only semantic journal verifier, including adversarial corruption tests.

These prototypes do not complete the production v2→v3 migration. In particular, the standalone schema harness has a reduced `runs` table and does not include the full v2 Service `idempotency`, `transition_journal`, or `store_metadata` tables. It must not be used as the production migration target.

The migration-readiness review in `p2-sandbox-schema-v2-to-v3-migration-readiness.md` defines the required preservation, full-schema verification, consumer cutover, rollback, and uncertain-commit gates. The active Service database remains schema v2. No default initializer change, migration, native operation, or Service activation is authorized by the prototype work.
