# P2 — Service Durable Run Records and Restart-Recovery Contract

**Status:** SQLite model and read-only Recovery Review/Orchestrator verified on target Windows; native recovery unverified  
**Branch:** `work/p2-windows-sandbox`  
**Parent:** `p2-sandbox-service-contract.md`  
**Related:** `p2-sandbox-service-ipc-contract.md`

> This contract defines the durable control-plane record and conservative restart-recovery rules. It does not create a Windows Service, database in a protected machine location, OS resource, Worker, account, volume, quota, ACL, or native recovery mechanism. A database record is never proof that an operating-system resource exists, is owned by WDS, or is safe to release.

## 1. Purpose and boundary

The current `CreateRunIdempotencyRegistry` and `RunLifecycle` are process-local models. They lose all state when the process exits. A production Service needs durable records so that:

- A repeated `CreateRun` cannot provision a second run after a lost response or Service restart.
- Run state and idempotency ownership are committed atomically.
- Every external resource operation has a durable intent before the side effect and a durable outcome after independent confirmation.
- Restart recovery can identify incomplete work without guessing that a resource is absent or safe to delete.
- The Service never reports `PREPARED` or `RELEASED` based only on a database row.

This is a persistence/recovery contract only. The unresolved same-user Host authentication gate remains independent and blocking.

## 2. Persistence technology and deployment boundary

### 2.1 Candidate

The first implementation candidate is SQLite through Python's standard-library `sqlite3` module. This is a local transactional store, not a network database.

The production database must reside in a Service-private directory whose access control is established and natively verified for the actual Service identity. The repository implementation must accept an explicit database path from its caller; it must not choose a production path, create a privileged directory, alter ACLs, or silently fall back to a user-writable location.

### 2.2 Required database behavior

The production adapter must explicitly configure and verify:

- Foreign-key enforcement.
- A documented journal mode and synchronous durability setting suitable for the supported filesystem.
- Bounded busy timeout and bounded transaction scope.
- Schema versioning and forward-only, reviewed migrations.
- Atomic transactions for run creation, idempotency reservation, state transitions, and resource-operation journal updates.
- Integrity checking at controlled startup/recovery points.
- Fail-closed handling for corruption, unsupported schema versions, I/O errors, disk-full errors, and failed commits.

WAL mode is a candidate, not an unconditional requirement. Its sidecar files, backup/checkpoint behavior, antivirus interactions, and supported filesystem semantics must be evaluated before production selection. A successful SQLite commit is not a substitute for verifying the database directory's security descriptor or storage availability.

No secrets, passwords, access tokens, process HANDLE values, live Python objects, or serialized security descriptors may be persisted.

## 3. Durable record model

The implementation should use normalized tables rather than one opaque JSON blob.

### 3.1 Service metadata

One metadata record contains:

- Schema version.
- Store format/protocol compatibility version.
- Store creation timestamp.
- Last successful integrity-check timestamp, if performed.

The store must reject an unknown newer schema. It must not silently recreate an empty database when an existing store cannot be opened or validated.

### 3.2 Run record

Each run record contains only bounded, validated, Service-owned data:

- Service-generated UUIDv4 `run_id` (primary key).
- Fixed owner/tenant reference issued by the authenticated Service layer; never a caller-selected SID or path.
- Requested profile enum.
- Validated plugin snapshot SHA-256.
- Lifecycle state from the closed protocol enum.
- Optional registered failure code.
- Monotonic state version.
- Created/updated UTC timestamps.
- Prepared-run expiry timestamp, when applicable.
- Recovery classification and recovery-required flag.
- A schema-versioned, allowlisted resource manifest containing stable opaque resource identifiers only.

The resource manifest must not contain live HANDLE values, credentials, tokens, arbitrary paths, arbitrary commands, or caller-supplied resource identifiers. Exact native resource identifiers and ownership markers require a separate native design.

### 3.3 Idempotency record

The idempotency table contains:

- UUIDv4 idempotency key (unique).
- Canonical request digest (SHA-256).
- Associated Service-generated run ID (foreign key).
- Creation timestamp.
- Record schema version.

The idempotency row and initial run row must be inserted in the same transaction. The unique constraint is the final concurrency guard; an in-process lock alone is insufficient.

The key and digest must be retained for at least as long as the corresponding run record or any resource it may own. They may be retired only after the run is durably `RELEASED`, all resource cleanup is independently confirmed, and the documented retry-retention interval has elapsed. The initial implementation should not automatically garbage-collect records.

**Retry semantics:** same key + same digest resolves to the same run ID and current authoritative run record; it must never allocate another run. Same key + different digest is `IDEMPOTENCY_CONFLICT`. A retry must not replay a stale success response if the run has since entered termination, failure, or recovery. The Service constructs the response from the current durable state and the operation schema.

### 3.4 State-transition journal

Every lifecycle transition is recorded in the same transaction as the current run-state update:

- Run ID.
- Previous state and new state.
- Previous and new state version.
- Fixed transition reason/category.
- Timestamp.
- Optional registered failure code.

The journal is append-only through the application API. Updates or deletions of historical transition rows are not exposed by the store interface.

### 3.5 Resource-operation journal (initial schema-v2 draft; superseded)

> Historical baseline only. Its generic release phases and mutable attempt-count description are not normative for schema v3. Use sections 3.6–3.8 for the accepted action-attempt model and v3 requirements.

Every future native side effect must have a durable operation record:

- Service-generated operation ID.
- Run ID.
- Fixed operation kind from a closed internal enum.
- Stable opaque resource key.
- Operation phase: `INTENT_RECORDED`, `APPLIED_UNCONFIRMED`, `CONFIRMED`, `RELEASE_INTENT_RECORDED`, `RELEASED_CONFIRMED`, or `AMBIGUOUS`.
- Bounded attempt count and timestamps.
- Fixed result/error category.

The sequence for an external side effect is:

1. Commit `INTENT_RECORDED`.
2. Perform exactly one bounded native operation.
3. Independently read back/verify the result.
4. Commit `CONFIRMED` and the associated allowlisted resource-manifest update.

If the process crashes between steps 1 and 4, recovery treats the operation as uncertain. It must not repeat a non-idempotent native action blindly. The native adapter must define how it discovers and verifies an already-created resource using Service-owned ownership markers before retrying.

Release follows the same pattern. A resource is not marked released merely because a delete/close API returned success; the native adapter must confirm the required postcondition.


### 3.6 Normative resource-operation semantics (design decision; implementation pending)

The journal represents **one row per native action attempt**, not one row for the entire lifetime of a resource. The fields have distinct meanings:

- `resource_key` identifies one Service-created resource incarnation. It is generated before the first native side effect, is bound to exactly one run and resource type, and is never reused for another incarnation.
- `operation_id` identifies one bounded native action attempt against that resource.
- `kind` identifies the action (for example, `CREATE_WORKSPACE` or `RELEASE_WORKSPACE`).
- `phase` records only the progress and outcome of that one action attempt.
- `correlation_id` may group retries or related actions for diagnostics/idempotency. It does **not** establish causal order and must not substitute for an explicit ordering field.

Multiple operation rows may reference the same `resource_key` only when they refer to the same resource incarnation, in the same run and resource type. This is expected for a create action followed later by release. A resource key may not be reused across runs, types, or a later incarnation. A new incarnation receives a new key.

**The operation phase machine is action-neutral:**

```text
INTENT_RECORDED
  ├── APPLIED_UNCONFIRMED ──> CONFIRMED
  │                         └─> AMBIGUOUS
  ├── NO_EFFECT_CONFIRMED
  └── AMBIGUOUS
```

- `INTENT_RECORDED`: durable intent committed; the native action may or may not have started.
- `APPLIED_UNCONFIRMED`: the action may have taken effect, but its required postcondition has not yet been independently confirmed.
- `CONFIRMED`: the postcondition of this specific action is independently confirmed. For a release/delete/close action, this means the required release postcondition is confirmed; it does not mean that a different operation row was released.
- `NO_EFFECT_CONFIRMED`: authoritative evidence confirms that this action attempt had no effect. This is not equivalent to a generic API failure or timeout.
- `AMBIGUOUS`: the action outcome cannot be established. It is terminal for that attempt; a later reconciliation must be represented by a separate, explicitly authorized record/action and must not rewrite history.

A native API return value alone cannot move an action to `CONFIRMED`. A timeout, process crash, access denial, incomplete enumeration, or uncertain commit cannot be converted to `NO_EFFECT_CONFIRMED`.

**Resource lifecycle is derived from the ordered action history.** For example, a workspace lifecycle is represented by a confirmed `CREATE_WORKSPACE` action followed, when cleanup is authorized, by a separately journaled `RELEASE_WORKSPACE` action. The release action has its own `operation_id` and follows the same action-neutral phase machine. A release action is invalid unless the resource reducer says that the exact resource incarnation is currently present and releasable. A second create against an already-present key, release before confirmed creation, duplicate release, or action against a different run/type is rejected or quarantined.

The store must not infer causal order from timestamps or UUID ordering. The next schema must persist a transactionally assigned per-resource sequence (or an equally strong explicit predecessor relation) and enforce uniqueness of that sequence for each resource key. `correlation_id` is not an ordering mechanism. Cross-resource prerequisites belong to the separately defined dependency graph; a per-resource sequence cannot prove those dependencies.

Each row represents one attempt, so the current mutable `attempt_count` must not be interpreted as the number of phase transitions and should be removed from the v3 operation row. Retries create a new `operation_id` and a new sequence entry; they may share a `correlation_id` with the logical action they retry. In addition to the current operation snapshot, v3 must add an append-only operation-transition journal recording each from/to phase, per-operation version, timestamp, and registered result category in the same transaction as the snapshot update. The journal must be semantically verified on store open for a valid initial intent, legal phase edges, contiguous versions, and a final event matching the current operation row.

The current schema-v2 phase vocabulary and tests still encode a mixed resource-lifecycle/action model (`RELEASE_INTENT_RECORDED` and `RELEASED_CONFIRMED` can currently be applied to a create-kind row). This is a known contract mismatch, not accepted production semantics. A schema-v3 migration must not guess the meaning of legacy rows in those phases. Such rows must be retained and quarantined for explicit reconciliation; migration must fail closed or preserve them in a dedicated immutable legacy/quarantine representation. No automatic favorable classification is permitted.

Before schema-v3 implementation, the closed action registry also requires a semantic audit: inverse actions for `ASSIGN_JOB` and `APPLY_STORAGE_POLICY` are not currently represented, and `RELEASE_IDENTITY` must be clarified against the distinct AppContainer SID and profile postconditions. These kinds must not be treated as fully specified lifecycle pairs until that audit is complete.



### 3.7 Action registry audit — Windows resource actions

The schema-v3 registry must describe native actions, not vague resource-lifecycle labels. The following decisions are normative for the next schema design; they do not authorize native execution.

| Existing kind | Audit result | Required v3 treatment |
|---|---|---|
| `CREATE_WORKSPACE` | Valid action; the production workspace provider is not implemented. | Keep as a WORKSPACE action. |
| `RELEASE_WORKSPACE` | Valid distinct action; its safe preconditions depend on Worker/IPC/profile dependencies and a real workspace owner. | Keep as a distinct WORKSPACE action; reject until dependency prerequisites and release postcondition are specified. |
| `CREATE_PROFILE` | Creates the AppContainer profile and returns its AppContainer SID in an API-allocated buffer. | Keep as an APPCONTAINER_PROFILE action. Bind returned SID value as profile identity evidence, not as a second independently created OS profile resource. |
| `DELETE_PROFILE` | Deletes the per-user/per-app AppContainer profile. | Keep as a distinct APPCONTAINER_PROFILE action; require Worker exit and dependent handles/storage use to be reconciled first. |
| `RELEASE_IDENTITY` | Incorrectly mapped to SERVICE_IDENTITY; no corresponding Service identity release action is implemented. | Retire this kind. Do not map it to SERVICE_IDENTITY or APPCONTAINER_SID. |
| `CREATE_IPC` / `CLOSE_IPC` | Valid actions for the Host-owned anonymous pipe endpoint bundle, but the Worker-inherited copies have a separate process lifetime. | Keep as IPC_ENDPOINT actions; record the endpoint bundle incarnation and require Worker exit/handle reconciliation before final close confirmation. |
| `CREATE_WORKER` | Creates a suspended process and its primary thread; process and thread handles are distinct owned handles. | Keep as WORKER_PROCESS action; define the exact process-created postcondition and partial-create ambiguity. |
| `RESUME_WORKER` | Resumes the primary thread; this is a distinct security boundary crossing after Job assignment and authorization. | Keep as WORKER_PROCESS action; require verified Job membership, SecurityGate authorization, and durable intent before resume. |
| `TERMINATE_WORKER` | Currently hides two different effects: terminate the Job when assigned, or terminate the process directly when not assigned. | Split into `TERMINATE_JOB` and `TERMINATE_PROCESS`; both require independent exit confirmation. Never treat a successful termination request as confirmed exit. |
| `ASSIGN_JOB` | Describes a Worker-to-Job association, not creation or release of the Job Object. Windows does not permit breaking this association after assignment. | Replace with `ASSIGN_WORKER_TO_JOB`, modeled as a two-resource relationship action (Worker subject, Job target). No `UNASSIGN` action exists; membership ends with process lifetime. |
| `APPLY_STORAGE_POLICY` | Too vague and currently unsupported by a verified hard-storage provider. Job CPU/memory limits are not disk quota enforcement. | Keep disabled/unregistered for executable v3 actions until the exact storage boundary, target resource, policy, inverse/release behavior, and native readback are specified. |
| *(missing)* | The current Worker API creates a Job Object and configures it before assigning the Worker, but neither action has a dedicated journal kind. | Add `CREATE_JOB_OBJECT` and `CONFIGURE_JOB_LIMITS` as JOB_OBJECT actions. |
| *(missing)* | Closing the Service's Job HANDLE is distinct from terminating the Job and from the Job object's eventual destruction. | Model handle ownership/close as a separate local ownership event where needed; do not label it as Worker termination or Job release. |

**AppContainer SID semantics:** `CreateAppContainerProfile` returns the profile SID through an API-allocated buffer. `FreeSid` frees that caller-owned buffer; it does not delete the AppContainer profile or represent a separate durable Service identity. `DeleteAppContainerProfile` deletes the profile. The returned SID is profile identity data and may be retained as typed evidence while valid, but the transient pointer/buffer must never be persisted as a durable resource identifier. Consequently, the current `APPCONTAINER_SID` evidence type needs a semantic review: it may represent the SID value as profile identity evidence, not an independently releasable native resource.

**Two-resource relationship records:** `ASSIGN_WORKER_TO_JOB` affects both a Worker and a Job Object. A single `resource_key` cannot prove both endpoints. Schema v3 must either add an explicitly typed related-resource binding (subject key/type plus target key/type) or introduce a first-class relationship resource. Both endpoint keys must belong to the same run and their expected types must be enforced transactionally. A correlation ID is not a substitute for this binding.

**Job membership is irreversible:** after `AssignProcessToJobObject` succeeds, Windows does not permit detaching that process from the Job. The relationship ends when the process exits. Recovery therefore verifies exact Worker incarnation and Job membership; it must not attempt a synthetic unassign or treat closing a Job handle as detachment. Job termination, Worker exit, handle close, and Job object destruction are separate facts.

**Storage policy remains a hard gate:** no `APPLY_STORAGE_POLICY` record may be marked confirmed merely because CPU/memory Job limits were applied or workspace usage was measured. Hard per-run and aggregate storage enforcement remains NOT VERIFIED. The kind remains unavailable to the production action registry until a real quota/storage mechanism and its complete coverage/release contract exist.

The v3 action registry must be closed and capability-specific. Each action definition must declare: subject and optional related resource types; preconditions; native side effect; independently verifiable postcondition; terminal outcomes; dependencies; retry semantics; and whether a compensating action exists. “No inverse” is an explicit valid answer for irreversible actions such as Worker-to-Job assignment.


### 3.8 Detailed Windows action registry and dependency graph

The complete design baseline is now recorded in
`p2-sandbox-native-resource-discovery-contract.md`, sections 4.6 and 9.
Section 4.6 is the closed v3 action catalog: it specifies action endpoints,
preconditions, native side effects, independent postconditions, dependencies,
retry/ambiguity behavior, compensation semantics, and which actions remain
disabled or are local-only ownership cleanup. Section 9 defines the legal
provisioning and cleanup dependency order and identifies the gaps in the
current Windows prototype.

The v3 action catalog includes distinct Workspace creation/ACL/release,
AppContainer profile create/delete, IPC create/close, Job create/configure,
Worker create/assign/resume, and Job/process termination actions. The
Worker-to-Job assignment is a two-resource relationship. Waiting for process
exit, verifying Job membership/emptiness, closing local HANDLEs, and freeing
the transient AppContainer SID buffer are not interchangeable resource
lifecycle actions. Storage policy remains disabled until hard-storage
isolation and its readback/release contract are proven.

This registry and graph are design artifacts only. The current SQLite schema
v2, Windows adapters, and injected providers do not yet implement the v3
invariants. The next code slice is a pure registry/data model and validation
test suite; SQLite migration and any native executor require separate review.
No native cleanup, Service activation, capacity release, or arbitrary Worker
execution is authorized by this documentation.

## 4. Transaction and concurrency invariants

1. Run creation and idempotency-key reservation are one database transaction.
2. The database unique constraint, not only a Python lock, arbitrates concurrent idempotency-key use.
3. State transition checks and state-version increments occur atomically.
4. A transition update must include the expected prior state/version (compare-and-swap semantics); stale writers fail.
5. The transition journal row and current-state update commit together.
6. Resource-operation intent is committed before the external side effect.
7. External OS operations are never performed while holding a long-lived SQLite write transaction.
8. No success response is emitted until the corresponding durable state commit has succeeded.
9. If commit outcome is uncertain due to I/O failure, the Service reopens and reconciles the record before retrying the operation; it does not assume either commit or rollback.
10. Database errors, disk full, corruption, and schema mismatch make mutating operations unavailable. No in-memory-only fallback is permitted.

## 5. Restart-recovery procedure

Recovery is a gated startup phase. The Service must not accept mutating work until it completes or enters an explicit degraded/unavailable state.

### 5.1 Phase A — Open and validate the store

- Open only the configured Service-private database.
- Verify schema version and required pragmas.
- Run the selected integrity checks.
- Enumerate incomplete runs and resource-operation journal entries.
- If the store is missing, corrupt, inaccessible, or from an unsupported version, do not create an empty replacement and begin provisioning. Enter `DEGRADED` or `UNAVAILABLE` and preserve evidence.

### 5.2 Phase B — Classify durable records

The persistence layer may identify records needing recovery, but it cannot determine native process/resource truth by itself.

Every nonterminal run and every operation not in a confirmed terminal phase is classified as `RECOVERY_REQUIRED` until a separate native recovery provider supplies sufficient evidence.

Possible native observations, defined for a future adapter, are:

- `OWNED_ACTIVE`: resource is positively identified as belonging to this run and remains active.
- `OWNED_INACTIVE`: resource is positively identified as belonging to this run and is inactive.
- `ABSENT_CONFIRMED`: the provider can prove the resource is absent.
- `AMBIGUOUS`: ownership or activity cannot be established.
- `STORE_CONFLICT`: durable record and native observation disagree.

The persistence module must not fabricate these observations. Its pure-Python tests may feed synthetic observations to a recovery decision function, but those tests do not establish that Windows can produce trustworthy observations.

### 5.3 Phase C — Conservative decisions

- `OWNED_ACTIVE`: preserve the resource and keep the run unavailable for new allocation. Reattachment or termination is permitted only through a separately approved native recovery contract.
- `OWNED_INACTIVE`: preserve until the native cleanup policy explicitly proves every dependent resource can be released in safe order.
- `ABSENT_CONFIRMED`: update the record only when the observation is authoritative and all dependent resources are separately reconciled.
- `AMBIGUOUS` or `STORE_CONFLICT`: quarantine the run and every dependent resource; do not delete, recycle, or report `RELEASED`.
- Corrupt or unknown records: preserve the database and external resources for diagnosis; no automatic cleanup.

A timeout, missing process handle after restart, PID disappearance, database state, or failure to find a resource by an untrusted name is not proof of safe release.

### 5.4 Phase D — Enable service operations

- Read-only health/status may be exposed only if its output remains truthful and bounded.
- Mutating operations remain disabled while any global integrity/authentication gate is unresolved.
- Capacity is `UNKNOWN` whenever unresolved records may own storage or other bounded resources.
- The Service must not allocate capacity based solely on a count of rows marked terminal.

## 6. State and protocol integration

- `CreateRun` reserves the idempotency key and run ID durably before any provisioning side effect.
- `PREPARED` is committed only after all required resources and native security gates are applied and independently read back.
- `RUNNING` is committed only after the authorized Worker resume and confirmation.
- `TERMINATING` is committed before initiating termination.
- `CLEANUP_PENDING` remains until process-tree exit is positively confirmed and resource release is safe to begin.
- `RELEASED` is committed only after all required cleanup postconditions are confirmed.
- `FAILED` requires a registered failure code and retains any unresolved resource ownership.
- If the current protocol response schema cannot truthfully represent an in-progress/recovery outcome, return a registered error and require a subsequent status query; do not broaden response schemas implicitly.

The existing in-memory `CreateRunIdempotencyRegistry` remains a protocol-test model. It must not be used as the durable Service store.

## 7. Pure-Python implementation scope

The first persistence implementation may provide:

- An explicit-path SQLite store with schema initialization and version checks.
- Transactional run creation + idempotency reservation.
- Canonical request-digest conflict detection.
- Compare-and-swap lifecycle transitions and append-only transition journal.
- Resource-operation intent/confirmation journal with fixed enums.
- Enumeration of incomplete records.
- A pure recovery decision function over injected synthetic observations.
- Deterministic tests for restart, concurrent duplicate keys, conflicting keys, transaction rollback, stale state versions, interrupted resource operations, corruption/schema mismatch, and ambiguous recovery.

It must not:

- Choose or create the production Service data directory.
- Change ACLs or permissions.
- Install or start a Windows Service.
- Create/delete accounts, profiles, directories, volumes, quotas, or Job Objects.
- Open or terminate processes.
- Reattach to a Worker or claim that a process is gone.
- Perform native cleanup or mark real resources released.
- Authenticate the Host or open a Named Pipe.
- Enable Worker resume or arbitrary plugin source execution.

## 8. Required acceptance tests

- Same idempotency key and same digest across a new store instance returns the original run ID without inserting another run.
- Same key with changed digest is rejected, including under concurrent requests.
- A crash/exception before transaction commit leaves neither half of the run/idempotency pair.
- A committed intent with no confirmed outcome is enumerated as recovery-required after reopening the database.
- A confirmed operation remains confirmed after reopening.
- State transitions reject stale expected state/version and illegal edges.
- Run-state update and transition-journal insert are atomic.
- Database corruption, unsupported schema, read-only path, and simulated disk-full/commit failure fail closed.
- Ambiguous or conflicting native observations never produce a release decision.
- No pure-Python test is described as native Windows recovery evidence.

## 9. Explicit unresolved gates

- Same-user Host authentication and native Named Pipe security remain blocking.
- Service identity, protected database directory ACL, installation/upgrade/uninstall, and database backup/restore remain unverified.
- Native resource ownership markers and restart enumeration remain undefined.
- Reattachment/termination of an active Worker after Service restart remains undefined.
- Hard per-run/aggregate quota, complete storage coverage, and all other native security gates remain NOT VERIFIED.

The SQLite store and synthetic recovery decision model are implemented and tested. They are not a production Service persistence layer until the database location, access control, native resource adapter, and restart behavior are independently designed and verified.


## 10. Current pure-Python implementation

The first implementation slice is present:

- `src/wds_optimizer/algorithm_api/sandbox/service_state_store.py`
  provides the explicit-path SQLite store, schema version/integrity checks,
  atomic CreateRun/idempotency reservation, compare-and-swap lifecycle
  transitions, transition history, resource-operation intent/confirmation
  journaling, recovery-candidate enumeration, and a synthetic recovery
  decision function.
- `tests/test_algorithm_api_sandbox_service_state_store.py` covers restart
  persistence, same-key retry/conflict, owner binding, concurrent reservation,
  transaction rollback, stale state versions, resource-operation ordering,
  cleanup preconditions, unsupported/corrupt stores, and conservative
  synthetic recovery decisions.

A run that reaches `FAILED` keeps that terminal execution result. Its
resource cleanup is tracked separately; recovery ownership can be cleared
only after every journaled resource operation is `RELEASED_CONFIRMED`.
This does not rewrite `FAILED` to `RELEASED`.

**Implementation limits:** the module does not choose a production database
location, establish database-directory ACLs, install/start a Service, perform
native resource discovery, inspect/terminate a process, release a Windows
resource, authenticate Host, or enable Worker execution. Synthetic recovery
observations are test inputs, not native evidence.

**Verification status:** code and tests are committed; the user's Windows
test execution is pending.


## 11. Read-only recovery candidate review

The module `sandbox/service_recovery_review.py` provides
`review_recovery_candidates(store, observations_by_run)`. It enumerates
durable candidates, reads each run's resource-operation journal, rejects
observations attributed to unknown run/resource keys, and returns immutable
assessments. Missing evidence and inconsistent recovery flags are
quarantined; active resources are preserved; inactive resources remain
pending separately authorized cleanup.

The review function performs no native observation itself and has no
cleanup/action interface. Its inputs are not evidence unless a future,
separately designed and verified native provider supplies them.

**Verification:** the SQLite state-store suite passed **27 tests in 3.07s**
on the user's Windows 10 Pro environment. The 14-file regression suite passed
**256 tests in 46.91s**. These results predate the new recovery-review module;
its focused and regression tests remain pending.


## 11. Read-only startup orchestration

`src/wds_optimizer/algorithm_api/sandbox/service_recovery.py` adds
`ServiceRecoveryOrchestrator`. It enumerates durable recovery candidates,
requests one injected observation per unique pending resource key, and
delegates the decision to `service_recovery_review.review_recovery_candidates`.

The observation provider is an interface boundary only. No production
provider is supplied. If the provider is missing, throws, or returns an
unregistered value, the resource is treated as ambiguous. The orchestrator
does not mutate the SQLite store or invoke any cleanup operation.

The resulting report keeps capacity `UNKNOWN` and mutating Service operations
blocked even if the recovery journal is clear. The unresolved same-user Host
authentication and native storage/security gates remain independent.

**Verification:** state-store suite: 27 passed in 3.07s; 14-file regression
suite: 256 passed in 46.91s, as reported by the user. The new recovery-review
and startup-orchestrator suites have not yet been run on target Windows.


## 12. Native resource discovery and authenticated observation boundary

The next design boundary is specified in
`p2-sandbox-native-resource-discovery-contract.md`.

The current `ObservationProvider` callable and enum values remain a synthetic
test seam. They are not an authenticated provider and must not be used to
claim that a Windows resource is owned, active, inactive, or absent.

The future provider contract requires immutable, versioned evidence bound to
the exact Service instance, run ID, resource-operation ID, opaque resource
key, and closed resource type. Provider authority must be established by the
Service's controlled construction/execution boundary; a result object cannot
self-assert trust. Missing, stale, incomplete, mismatched, unsupported, or
conflicting evidence is ambiguous or quarantined, never proof of absence.

The contract separately addresses Process/Job, anonymous/named IPC,
AppContainer profile/SID, and Workspace/storage discovery. It also requires
resource dependency ordering and states that point-in-time observations do
not authorize later actions using stale evidence.

**Verification:** the user reported **30 passed** for the focused Recovery
Review/Orchestrator suites and **286 passed in 40.06s** for the 16-file
regression suite. These results validate only the Python and mocked paths
exercised by those tests. No native provider or action executor exists.


## 13. Typed Recovery Evidence model (first implementation slice)

Added `src/wds_optimizer/algorithm_api/sandbox/service_recovery_evidence.py`
and `tests/test_algorithm_api_sandbox_service_recovery_evidence.py`.

The immutable model includes a schema version, closed resource-type enum,
typed native-identity tuple, explicit evidence status, exact operation/run/
resource binding, and timestamp freshness checks. Resource-operation kinds
map through a closed registry to resource categories. Complete evidence
requires a typed native identity and cannot claim AMBIGUOUS or STORE_CONFLICT;
incomplete/conflicting evidence must remain AMBIGUOUS and cannot pass the
durable-binding validator.

Provider authority is intentionally absent from the evidence object. A
caller cannot authenticate itself by setting a field in a dataclass. The
validator checks shape, freshness, and binding only; it does not verify
native identity or provider trust.

**Current limitation:** the orchestrator/review path still consumes the
legacy enum-based synthetic provider. The new model is not yet integrated
with recovery classification. The SQLite schema remains version 1 and does
not yet persist Service instance identity, resource type, or correlation
metadata. No native provider or Windows API was added.

**Verification:** the new tests are committed but have not yet been run by the
user. No test result is claimed for this implementation slice.


## 14. Typed Recovery Evidence integration

The read-only recovery path now has a typed-evidence entry point in
service_recovery_review.py and a preferred evidence_provider mode in
service_recovery.py. The provider is queried once per pending journal
operation; evidence is keyed by operation_id and checked against the exact
durable operation, caller-supplied Service instance ID, resource type, and
freshness window. Missing, stale, incomplete, conflicting, or mismatched
evidence becomes AMBIGUOUS. Operations sharing one resource key must agree.

The legacy enum observation path remains solely for compatibility and
synthetic tests. It is not the preferred evidence contract and is not
authenticated. The typed provider itself is also not authenticated: the
orchestrator only validates its returned data and does not establish the
provider's trust boundary or native truth.

The Service instance ID remains caller-supplied and is not persisted in the
SQLite database. The database schema is still version 1. The next store slice
must define and test durable Service-instance identity and resource-type /
correlation metadata with an atomic schema migration. No Windows native
discovery, cleanup, resource release, capacity calculation, or Worker
activation has been added.

**Verification:** the user reported 34 focused evidence tests passed and
320 tests passed in 43.53s across the 17-file regression suite before this
integration change. Tests for this new integration are pending.


## 15. SQLite schema v2 — durable Service and operation metadata

The state store is now implemented at schema version 2.

### 15.1 Durable Service instance identity

A singleton `store_metadata` row persists one opaque `service_instance_id`
for the lifetime of the database. A new database may receive a caller-supplied
expected ID or a generated UUID. Reopening the database reuses the stored ID;
if a caller supplies a different expected ID, opening fails closed.

The typed `ServiceRecoveryOrchestrator` now defaults to the store's persisted
identity. A conflicting explicit identity is rejected before evidence is
requested. This establishes durable correlation with the database instance,
not cryptographic proof of the Windows Service process or its authority.

### 15.2 Resource type and correlation metadata

Each `resource_operations` row now persists:
- `resource_type`: a closed, constrained category mapped from the registered
  `ResourceOperationKind`.
- `correlation_id`: a bounded opaque identifier. New operations receive a
  generated ID unless the caller supplies one to group related operations.
  Only `None` requests generation; an explicitly supplied empty or malformed
  value is rejected rather than silently replaced.
  For migrated v1 rows, the original `operation_id` is used as the
  correlation ID; no historical relationship is inferred.

Store-open validation checks that the persisted resource type agrees with
the registered operation kind and that metadata identifiers remain valid.

### 15.3 Atomic v1 → v2 migration

The migration runs under `BEGIN IMMEDIATE` and commits the metadata row,
rebuilt resource-operation table, copied legacy rows, recreated index, and
`user_version=2` as one transaction. Unknown legacy operation kinds fail the
new closed resource-type constraint and roll back the entire migration.
New databases are created directly at v2 with the Service metadata row inside
the same initial schema transaction.

### 15.4 Boundaries

The database path remains explicit and its parent directory must already
exist. This change does not establish protected storage ACLs, Service process
authenticity, provider authentication, native resource truth, or cleanup
authority. The Service instance ID is an opaque persisted identifier, not a
secret or authentication credential. Native discovery, mutation, capacity
release, and Worker activation remain outside scope.

**Verification:** target-Windows migration tests and the complete relevant
regression suite are pending.


## 16. Schema-v3 action registry model — implemented independently of v2

The first pure-Python action-registry slice is implemented in
`service_action_registry.py`, with focused tests in
`test_algorithm_api_sandbox_service_action_registry.py`.

The registry is closed and immutable. It defines action identity, primary and
related resource types, explicit prerequisite endpoints, and the principal
preconditions for Worker creation, Worker-to-Job assignment, resume,
termination, and resource release. Action attempts use a dedicated phase
vocabulary:
`INTENT_RECORDED`, `APPLIED_UNCONFIRMED`, `CONFIRMED`,
`NO_EFFECT_CONFIRMED`, and `AMBIGUOUS`.

The new model does not modify the schema-v2 `ResourceOperationKind`,
`ResourceOperationPhase`, SQLite tables, or existing rows. It is not yet a
durable journal schema and does not implement per-resource action sequencing,
migration, native action execution, or native observation.

Confirmation records and gate booleans are explicit caller-supplied facts,
not authenticated evidence. The validator cannot establish their truth.
`APPLY_STORAGE_POLICY` remains disabled; retired v2 names are not accepted
as v3 aliases.

**Verification:** focused tests are committed but target-Windows execution is
pending. Schema-v2 remains the only active store schema.


### 16.1 Action precondition refinement

The pure action model additionally requires product-runtime integrity before
Worker creation and a typed suspended-state readback for the exact Worker
before Job assignment. Job-membership readback is represented as an explicit
Worker/Job endpoint pair rather than an unbound boolean. These values remain
caller-supplied assertions; they are not native evidence or authenticated
authorization.


### 16.2 Per-resource action-attempt sequencing model

The pure module `service_action_sequence.py` models one immutable record per
action attempt. Every affected resource incarnation receives exactly one
positive sequence number for that attempt. Sequence numbers are contiguous
and independent per resource, beginning at 1; a multi-resource action consumes
a sequence on both its primary and related endpoints.

The history validator rejects duplicate operation IDs, missing or duplicate
endpoint sequence assignments, sequence gaps/reversals, invalid phase
transitions, forward/missing/unconfirmed prerequisite references, and later
actions on a resource with an unresolved `APPLIED_UNCONFIRMED` or
`AMBIGUOUS` attempt. A confirmed no-effect attempt does not block a retry.

The supplied history order is treated as append/commit order. Timestamps and
correlation IDs are not used to infer causality. This pure model does not
provide a transactional sequence allocator, durable SQLite tables, or
authenticated native evidence. The v2 schema and its migration path remain
unchanged.


The sequence model additionally requires every attempt to start at
`INTENT_RECORDED`, validates the action's primary/related endpoint types
against the closed registry, and treats an attempt left at
`INTENT_RECORDED` as unresolved for later actions on its affected resources.


### 3.9 Schema-v3 atomic action-attempt persistence design

**Status:** persistence design baseline; implementation and migration remain pending review. This section supersedes earlier schema-v2 resource-operation persistence details for new action attempts. It does not authorize native execution.

#### 3.9.1 Normalized v3 tables

The v3 action journal is normalized so one action may consume a sequence on more than one resource without duplicating or overloading a single resource key.

1. `resource_incarnations`
   - One row per Service-created resource incarnation.
   - Columns: `run_id`, `resource_key`, `resource_type`, `created_by_operation_id`, `created_at_utc`.
   - Primary key: `resource_key`; unique binding: `(run_id, resource_key, resource_type)`.
   - A resource key is opaque, generated by the Service, bound once to one run and one resource type, and never reused for another incarnation.
   - The row is inserted in the same transaction as the first create-action intent. It is not evidence that the OS resource was successfully created.
   - Non-create actions must reference an existing exact incarnation. A create action must not reuse an existing resource key.

2. `action_attempts`
   - One row per native action attempt.
   - Columns: `operation_id` (UUIDv4 primary key), `journal_order` (monotonic committed append order), `run_id`, `kind`, `phase`, `phase_version`, `correlation_id`, `created_at_utc`, `updated_at_utc`, `result_code`.
   - `journal_order` is allocated by SQLite in the same transaction and is the durable append order for validating the complete journal. Timestamps, UUID ordering, and correlation IDs are never used as causal order.
   - The row's phase begins at `INTENT_RECORDED`, version 0. `attempt_count` is removed: a row is one attempt, and a retry is a new operation ID.
   - `operation_id` is generated by the Service before the transaction. Repeating the same persistence request with the same operation ID and byte-for-byte equivalent canonical semantic input returns the already committed record; reusing that ID with different input raises an idempotency conflict. A new native retry always receives a new operation ID.

3. `action_attempt_endpoints`
   - One row for every endpoint affected by an attempt.
   - Columns: `operation_id`, `endpoint_role` (`PRIMARY` or `RELATED`), `endpoint_ordinal`, `run_id`, `resource_key`, `resource_type`, `resource_sequence`.
   - Primary key: `(operation_id, endpoint_role, endpoint_ordinal)`.
   - Unique constraint: `(run_id, resource_key, resource_sequence)`.
   - Foreign key to the exact `resource_incarnations` binding.
   - Exactly one PRIMARY endpoint and exactly the registered number/order/types of RELATED endpoints are required. The closed action registry defines the expected shape.
   - Every affected endpoint consumes exactly one sequence. For `ASSIGN_WORKER_TO_JOB`, both the Worker and Job endpoint rows are inserted atomically, each with its own sequence.

4. `resource_sequence_counters`
   - One row per `(run_id, resource_key)`, containing `last_sequence`.
   - The counter is advanced once for each endpoint consumed by a new action attempt.
   - The counter update and all endpoint rows are committed in the same transaction as the action intent. A failed transaction advances none of the counters.
   - The counter is a transactional allocator, not a substitute for validating the endpoint ledger. Startup integrity verification requires the counter to equal the maximum committed endpoint sequence for that incarnation and requires sequences to be contiguous from 1.

5. `action_attempt_transitions`
   - Append-only event rows with `event_id`, `operation_id`, `from_phase`, `to_phase`, `phase_version`, `timestamp_utc`, and registered `result_code`.
   - Initial event records the transition from no prior phase to `INTENT_RECORDED` at version 0.
   - Each phase update atomically compare-and-swaps the current phase/version, updates the action snapshot, and appends exactly one event with the next contiguous version.
   - Legal edges come only from the closed phase transition table. The final event must match the current action snapshot.

6. `action_attempt_prerequisites`
   - Normalized edges `(operation_id, prerequisite_operation_id)`.
   - Both operations must belong to the same run; the prerequisite must already exist, have a lower `journal_order`, and be `CONFIRMED` in the same transaction that inserts the dependent intent.
   - The table preserves explicit cross-resource dependency evidence. Per-resource sequence numbers alone do not establish cross-resource causality.
   - Self-reference, duplicate edges, future references, and unconfirmed prerequisites are rejected.

All tables are protected by foreign keys and uniqueness constraints. Application-level validation remains mandatory; SQL constraints are the final concurrency and corruption guard, not a replacement for the closed action registry.

#### 3.9.2 Atomic intent transaction

The only supported creation path is one bounded `BEGIN IMMEDIATE` transaction:

1. Validate bounded identifiers, run ownership/state, action kind, exact endpoint shape/types, and canonical request digest.
2. Resolve `operation_id` idempotency. An identical committed request returns the existing record; a conflicting reuse fails closed.
3. Validate each resource incarnation. Create actions may insert their new primary incarnation; all other endpoints must already exist with the exact run/type binding.
4. Validate explicit prerequisite operation IDs against already committed, confirmed operations in the same run. Check registry-declared durable action prerequisites against the same transaction snapshot.
5. For each endpoint in the registry-defined order, increment or create its sequence counter and capture the resulting sequence. Because the transaction holds SQLite's write reservation, concurrent writers cannot allocate the same next value.
6. Insert the `action_attempts` row, all endpoint/sequence rows, prerequisite edges, and initial transition event.
7. Commit once. Return the committed immutable record only after commit succeeds.

Any validation error, uniqueness conflict, disk-full condition, I/O error, or failed commit rolls back the operation row, endpoint rows, prerequisite edges, resource-incarnation insertions, and every counter update together. No native side effect may begin unless this transaction has returned a confirmed committed intent.

For an action affecting multiple resources, no partial sequence reservation is observable: either every endpoint sequence and the intent exist, or none do.

#### 3.9.3 Phase advancement transaction

A phase update uses a separate `BEGIN IMMEDIATE` transaction and requires the caller's expected phase and phase version. It validates the closed transition edge, performs a compare-and-swap on the snapshot, increments the version by exactly one, appends the transition event, and updates the timestamp/result category atomically. A stale writer receives a concurrency error. A failed event insert or commit rolls back the snapshot update.

`CONFIRMED` remains action-specific and requires independent postcondition evidence at the adapter boundary. The database can enforce journal structure and registered state transitions; it cannot authenticate native observations or prove that Windows performed an action.

#### 3.9.4 v2-to-v3 migration and legacy quarantine

Migration is forward-only and runs under one `BEGIN IMMEDIATE` transaction. It must preserve the v2 `resource_operations` rows exactly in an immutable table named `legacy_resource_operations_v2` (or an equivalently isolated, schema-versioned archive), including their original operation IDs, kinds, resource keys/types, correlation IDs, phases, attempt counts, timestamps, and result codes.

The migration must not assign v3 resource sequences from v2 timestamps, UUID ordering, implicit row order, correlation IDs, or attempt counts. The v2 schema has no reliable per-resource causal sequence, does not encode the two endpoints of Worker-to-Job assignment, and mixes action attempts with resource-release phases. Therefore v2 operation rows are not silently copied into the active v3 action journal.

For every run with one or more v2 resource-operation rows:
- Preserve the original rows in the legacy archive.
- Add an explicit quarantine classification identifying the run and each affected legacy operation.
- Keep the run recovery-required; do not infer that a resource is absent, released, or safe to recreate.
- Exclude legacy rows from the v3 active action reducer until a separately reviewed reconciliation creates explicit v3 evidence/action records.
- Never delete or rewrite the legacy rows during automatic migration.

Runs with no v2 resource-operation rows may migrate without action-journal quarantine, subject to all existing v2 schema and journal integrity checks. Migration of metadata, existing run/idempotency/state-transition tables, legacy archive, quarantine markers, v3 tables, and `PRAGMA user_version=3` must commit atomically. Any unknown kind/phase, invalid legacy row, failed copy, or integrity mismatch rolls back the entire migration and leaves the v2 database intact.

The migration must be restart-safe: after a crash before commit, the database remains v2; after commit, it is fully v3. It must never leave a mixed partially migrated schema.

#### 3.9.5 Recovery and semantic integrity checks

On open, v3 verification must check:
- Exactly one initial `INTENT_RECORDED` event per action attempt and a contiguous, legal phase-event chain ending at the snapshot's phase/version.
- Unique operation IDs and journal orders; operation run binding and action kind registration.
- Exact endpoint cardinality, roles, ordinal order, resource types, same-run binding, and one sequence assignment per affected endpoint.
- Unique, contiguous per-incarnation sequences beginning at 1; counter equals the final committed sequence.
- Resource incarnation keys are never rebound to a different run or resource type.
- Prerequisite edges point to earlier, same-run, confirmed operations and contain no cycles.
- Legacy archive rows remain unchanged and every run with legacy action rows remains quarantined until explicitly reconciled.
- Existing run transition journal and metadata integrity checks continue to pass.

Any mismatch fails closed. The read-only recovery planner must treat legacy-quarantined runs and any unresolved v3 action endpoint as unresolved; it must not infer cleanup authorization from the database.

#### 3.9.6 Implementation boundary and required tests

The first implementation slice is persistence-only and platform-neutral. It must not call Windows APIs, create/delete resources, resume a Worker, enable arbitrary plugin execution, or claim native enforcement.

Required tests include:
- v2 empty-store migration and v2 populated-store quarantine migration.
- Atomic rollback at every insertion/update boundary, including failure after allocating the first endpoint sequence of a multi-resource action.
- Two independent store instances contending to allocate sequences for the same resource.
- Concurrent multi-resource attempts sharing one endpoint, with no duplicate or skipped committed sequence.
- Same operation ID + identical request idempotency; same ID + changed request conflict.
- Retry as a new operation ID and next resource sequence.
- Exact two-endpoint Worker/Job persistence and wrong-type/cross-run rejection.
- Phase compare-and-swap, transition event append, stale writer, and rollback on event failure.
- Prerequisite validation and cross-resource dependency preservation.
- Startup semantic audit for gaps, duplicates, counter drift, illegal phase edges, missing initial event, mismatched final snapshot, invalid endpoints, and altered legacy archive.
- Existing state-store, recovery, action-registry, and sequence-model regression suites.

No schema-v3 implementation should begin until this design is reviewed and accepted. The current schema remains v2 and the existing v2 API remains unchanged.
