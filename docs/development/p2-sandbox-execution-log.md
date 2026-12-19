# WDS Optimizer Sandbox - Execution Log and Evidence Index

**Created:** 2026-12-19
**Branch:** work/p2-windows-sandbox

> This file is the concise index of significant implementation and verification milestones. It is not a second roadmap. Current phase status is maintained in p2-sandbox-master-plan.md; current package details are in p2-sandbox-workstream-status.md. The complete former combined plan, including its detailed historical entries, is preserved unchanged in p2-sandbox-master-plan-legacy-archive-2026-12-19.md.

## 1. Recent P4.2 Native Endpoint milestones

| Area | Commit / checkpoint | User-reported evidence | Scope boundary |
|---|---|---|---|
| Protocol V2 handshake | 95ffb4c | Handshake 18 passed; v1 regression 63 passed. | Pure-Python handshake; no native client authentication. |
| Native pipe owner model | d11ab0e | Owner model 13 passed; combined 36 passed. | Mock state/ownership model. |
| Injected Win32 pipe adapter | Stage 2B | Adapter 19 passed; combined regression 94 passed. | Injected API tests; not kernel enforcement. |
| Local Named Pipe vertical slice | 822e524 | Native 1 passed in 0.48s. | Local pipe exchange/cancel/cleanup only. |
| Independent fail-stop probe | a3658f7 | Native 1 passed in 0.96s. | Disposable process/supervisor probe. |
| No-inheritance process creation | ff67ab4 and follow-ups | Native 16 passed in 2.36s. | Disposable child and Job Object probe. |
| Runtime identity / DACL read-back | 0019343, 2ebf9e9 | Native DACL tests 2 passed in 0.23s; current-process token identity probe 1 passed in 0.23s. | Current-process identity and test endpoint DACL; not connected-client authentication. |
| Endpoint launch/connection/stream | Commits recorded in legacy archive | Focused coordinator regressions passed; exact-child connection, echo, control, disconnect, and child-exit probes passed. | Fixed disposable child; no production protocol or authentication. |
| Endpoint lifecycle quarantine | 0ca1801 | Mock regression 101 passed, 4 skipped in 1.68s. | Fail-stop quarantine after uncertain event CloseHandle; no retry. |
| Native endpoint connection probe | 0ca1801 | Native 8 passed in 0.67s. | Exact-child PID binding, test-only control flow, malformed correlation, disconnect and child-exit cases. |
| Orchestrator design, split implementation, boundary hardening, and Native probe | 2e98f47, 65cd209, 8760890, 6cd82e6, 918a91a, e8ae58d, 712c210, a45b47c, cac9b06, dbb738c, cce3624, a61d65b | At `cac9b06`, six focused modules: 91 passed in 1.62s. At `a61d65b`, adapter/Stream Mock regression: 48 passed in 1.75s; full opt-in Windows Native probe: 9 passed in 1.17s. | Pure transition model is separate from runtime façade; exact endpoint capability identity and launch cleanup disposition are enforced. Native evidence is limited to fixed disposable child and test-only control frames; no client authentication or production endpoint. |

## 2. Other active workstream evidence

### P1 - Trusted Worker runtime and transport
The previous combined plan records the runtime/bootstrap, anonymous-pipe transport, protocol, Host Evaluator RPC, cancellation, Supervisor, dispatcher, watchdog, and resource-ownership slices. P1 remains open because the packaged-runtime matrix and end-to-end integration/verification conditions have not all been closed. See the archived plan and the component contracts linked from the master plan.

### P2/P3 - Durable state, V3, and migration
- The v3 consumer audit records a tracked-file lexical inventory and public import/export review. It found no internal production-source call site of the two v2 resource-operation writers outside their definitions; external/downstream and dynamic callers remain unknown.
- The migration-readiness contract records the archive/quarantine model, v3 read/recovery/evidence adapters, schema-version dispatch, and startup assessment work.
- The user-reported evidence recorded there includes v2 compatibility/recovery and v3 production-store/dispatcher regression runs.
- The active database remains v2. The separate test-only migration entry point, complete preservation/fault matrix, and controlled cutover remain open.

## 3. Current P4.2 checkpoint

At source baseline `a61d65b262ad4b082a8e61c91287dc73a27186e7`:
- Orchestrator has a pure-Python transition model and a separate owner-thread runtime composition façade.
- User-reported Orchestrator regression at `cac9b06`: six focused modules, 91 passed in 1.62s.
- User-reported adapter/Stream Mock regression at `a61d65b`: 48 passed in 1.75s.
- User-reported opt-in Windows Native connection-probe matrix at `a61d65b`: **9 passed in 1.17s** (Windows, CPython 3.12.10, pytest 9.2.0). All direct-coordinator and composed-Orchestrator cases passed, including malformed correlation, peer disconnect with live child, and child exit before READY.
- The earlier terminal-pipe-error ambiguity was corrected: terminal Win32 pipe errors are distinct from genuinely pending/uncertain I/O; quarantine remains mandatory when completion or cleanup cannot be established.
- P4.2 fixed-child prototype matrix is accepted at this bounded scope. Stage 2D and broader P4 security work remain open. No authentication, authorization, production endpoint, Service, Worker activation, arbitrary user-code execution, or hard storage quota is established.

## 4. Historical record preservation

The former p2-sandbox-master-plan.md had grown into a combined roadmap, architecture contract, live dashboard, and long chronological implementation log. It has been moved byte-for-byte to:

p2-sandbox-master-plan-legacy-archive-2026-12-19.md

No historical entry or test result was intentionally removed. The archive is for traceability only; do not append new status dashboards to it or treat its older "next action" statements as current.

## 5. Recording a new milestone

For each material change, record:
1. Date and commit SHA.
2. Workstream and bounded scope.
3. Exact user-run command or CI job.
4. OS/build, Python/runtime, and relevant configuration.
5. Passed, failed, and skipped counts.
6. What the evidence proves and, equally importantly, what it does not prove.
7. New blockers or changed next action.

Keep this log chronological and factual. Do not copy the full roadmap or repeat component contracts here.


## 5. P3 verification and writer/lifecycle boundary checkpoint

- At source baseline `78c7f512eb820a0d58f4a90777534d3a8b0a6a96`, user ran `py_compile` for the v3 startup-review source and both focused test modules successfully.
- User-reported `test_algorithm_api_sandbox_service_action_v3_startup_review.py` plus `test_algorithm_api_sandbox_service_action_v3_migration_rename_contract.py`: **8 passed in 1.46s** (Windows, Python 3.12.10, pytest 9.2.0).
- This confirms the focused aggregate startup-review and SQLite table-rename feasibility tests only; it is not a complete migration or full preservation/fault-matrix result.
- Established the design-only V2 Writer Retirement and Lifecycle Boundary contract in `p2-sandbox-v2-writer-retirement-contract.md`. No source/API behavior, active initializer, or database was changed.
- Next P3 gate: run the v3 lifecycle-guard suite and explicit v2-store rejection tests against schema v3, then design the versioned Service composition boundary. Migration remains gated.


## 6. P3 versioned read-only Router and lifecycle-composition tests

- At `e61a053`, the user reported **74 passed in 4.77s** across the focused Router, Run status, startup assessment/readiness, Store dispatch, v3 startup review, and v3 lifecycle-guard regression. The three initial versioned-router composition tests were then run separately: **3 passed in 0.66s**.
- `e61a053` adds `open_versioned_read_only_router()`: it composes the existing schema-specific Store selection with the existing read-only status reader and Router. It does not expose state-changing operations, perform v2→v3 migration, or activate a Service.
- `70bc296` added the initial v2/v3 API-separation, exact v3 Controller/Store/Verifier binding, and selected-controller RELEASED transition tests. At `a6bc2d7`, three additional selected-controller rejection tests cover stale Run version, unresolved action attempt, and materialized unclosed resource.
- The user subsequently ran the combined six-module versioned-composition/lifecycle/schema/dispatch/router/status regression at `a6bc2d7`: **67 passed in 4.99s**. The selected-controller rejection tests also assert no Run/journal mutation.
- Scope boundary: this is in-process read-only Router composition plus direct testing of the isolated v3 lifecycle controller. It is not a production Service, native endpoint, authenticated lifecycle authority, or migration/cutover. Active schema/default initialization remains v2.


## 7. P3 selected lifecycle composition and API audit checkpoint

- Source baseline: `a6bc2d7717e7a193295d9a098e26afb10b500a2b` (`work/p2-windows-sandbox`).
- The user pulled the branch and confirmed clean/synced status. `git fsck --full` completed all object, commit-graph, multi-pack-index, and offset checks without a corruption/error report; it listed dangling blobs and tags only. No garbage collection or manual pack cleanup was performed.
- The user ran the focused six-module P3 regression command covering versioned Router composition, v3 lifecycle guard, v3 production schema, Store dispatch, request router, and Run status: **67 passed in 4.99s** (Windows, Python 3.12.10, pytest 9.2.0).
- The three new selected-controller tests exercise stale Run version rejection, unresolved action-attempt blocking, and materialized unclosed-resource blocking. Each checks that rejected terminalization leaves Run state/version and transition journal unchanged.
- The source audit confirms that v2 recovery orchestration remains v2-specific; v3 startup review separately handles v3 attempts, archived-v2 operations, and legacy quarantine; and the versioned Router is still read-only. The selected v3 lifecycle controller is directly tested but is not yet called by an active Service state-changing route.
- The internal tracked-source inventory has no known production call sites of the two v2 resource-operation writers outside their definitions. External/downstream and dynamic/reflection-based callers remain unknown. Generic reader wrappers are documented as deprecated aliases but emit no warning; `LegacyResourceOperationRecord` is not in `service_state_store.__all__`.
- Next P3 gate: explicit external API compatibility/deprecation decision and production-Service lifecycle integration contract. Migration remains separate, test-only, and not wired into initialization.


## 8. P3 transactional rename and preservation evidence — 2026-12-19

- At `ff432bf`, the user ran the expanded rename contract: **5 passed in 0.80s**.
- The user then ran the rename, full-Service production schema, production store, and v3 store regression: **50 passed in 3.84s**.
- The expanded fixture includes multiple Runs, multiple legacy operations and phases, retained idempotency/journal rows, exact non-archive Service-table snapshots, archive index signatures, rollback/reopen, SQLite `sqlite_sequence`, and trigger behavior.
- These results establish the tested SQLite rename/preservation behavior only. They do not execute the v2→v3 migration, verify quarantine insertion, exercise migration fault injection/commit ambiguity, or authorize cutover.
- Section 24 of the migration-readiness document now defines the source-to-target preservation matrix and semantic non-mappings. It explicitly requires the v3 action/resource/endpoint/prerequisite tables to start empty; archived v2 operations remain legacy records and receive separate unresolved quarantine rows.
- A concrete schema-contract mismatch remains for the archive index name: v2 `idx_resource_ops_run` is retained under that name by SQLite rename, while the fresh v3 fixture currently declares `idx_legacy_resource_ops_run`. Resolve and test this before writing migration code.
- Next: close that object-contract decision, then implement only a separate disposable-database migration test harness and its preservation/fault matrix. Do not change the active initializer or migrate user data.


## 9. Archive lookup index naming decision — 2026-12-19

- Resolved the v2/v3 index-name mismatch: migration will transactionally drop the renamed v2 index object `idx_resource_ops_run` and create v3 canonical `idx_legacy_resource_ops_run` on the same `(run_id, phase)` columns.
- The replacement must retain non-unique, non-partial ordinary-index semantics and equivalent SQL behavior. The migration rollback must restore the original v2 table and index name.
- Added a test-only DDL contract case for index replacement and extended the rollback test to include the index replacement operations.
- This remains a test contract, not production migration code; active schema and default initializer remain v2.


### 2026-12-19 — P3 disposable migration harness, first slice

- Added \`service_action_v3_migration_test_harness.py\`, constrained to SQLite files under the OS temporary directory.
- Added fresh-v2 and v1→v2 migration fixture coverage for full Service-row preservation, archive/quarantine one-to-one mapping, empty v3-only tables, and full production schema verification.
- Added rollback failpoints after archive rename, v3 table creation, quarantine insertion, and pre-COMMIT.
- Added post-COMMIT acknowledgement-loss classification through read-only reopen.
- Scope remains test-only; active Service initializer/schema v2 unchanged.
- User test evidence pending.


### 2026-12-19 — P3 disposable migration harness verification

- Source baseline `84c87503d8d9b9269956f0f9c8c1daf525698d2c`.
- User-reported focused harness + rename-contract tests: **14 passed in 2.26s**.
- User-reported five-module migration/schema/store regression: **59 passed in 4.15s**.
- Added deterministic COMMIT-boundary exception probes: before durable COMMIT (must reopen as unchanged v2) and after durable COMMIT (must reopen and verify complete v3).
- Boundary injections are not storage-engine COMMIT failures. Mixed/corrupt-state classification, actual storage-layer fault testing, and independent review remain open.
- Active Service database/default initializer remain v2; no production migration or cutover.


### 2026-12-19 — P3 mixed/corrupt classification test matrix added

- Added read-only classifier cases for valid v2/v3, unsupported marker, missing required tables, v2/v3 marker mismatch, unexpected schema object, and malformed SQLite input.
- Added an ambiguous-COMMIT probe proving that incomplete post-COMMIT schema evidence raises the indeterminate outcome.
- New Windows test execution pending. These are schema-verifier/classifier tests, not storage-engine COMMIT fault simulation.


### 2026-12-19 — P3 migration preservation edge cases

- Added all-six-phase archive preservation and a non-default transition-journal sequence high-water assertion.
- Added empty-archive/empty-quarantine migration coverage.
- Added post-migration INSERT/UPDATE/DELETE rejection checks for the immutable legacy archive.
- Windows verification pending; these remain disposable-fixture tests, not production migration evidence.


### 2026-12-19 — P3 retained Service object preservation assertion

- Extended the migration harness test to compare the complete retained-Service contract snapshot before and after migration: DDL, rows, index metadata/SQL, foreign keys, triggers, and `sqlite_sequence`.
- This closes a test-coverage gap between the standalone rename-contract module and the end-to-end disposable migration harness.
- Windows verification pending; no active database migration or cutover.


### 2026-12-19 — P3 pre-commit rollback classification hardening

- A pre-commit MigrationHarnessError now closes the connection and verifies the durable database read-only before reporting an ordinary validation failure.
- Only a fully verified v2 database is accepted as safely rolled back; any other classification becomes MigrationHarnessIndeterminate.
- Added a focused forced-indeterminate classifier test. Windows execution pending.


### 2026-12-19 — P3 SQLite engine-generated COMMIT busy probe

- Added a controlled reader-lock case that causes SQLite itself to reject the migration COMMIT with SQLITE_BUSY in rollback-journal mode.
- The test requires read-only reopen to verify the complete original v2 schema and exact pre-migration table snapshots.
- This adds real SQLite transaction-conflict evidence; storage-device/VFS/fsync/power-loss fault injection remains untested. Windows execution pending.


### 2026-12-19 — Strict SQLITE_BUSY outcome assertion

- The reader-lock COMMIT probe now validates SQLite's actual error code, not merely the existence of an exception.
- Unexpected success and unrelated SQLite errors are fail-closed as indeterminate; only SQLITE_BUSY proceeds to the unchanged-v2 reopen assertion.


### 2026-12-19 — P3 pre-COMMIT DDL-boundary rollback matrix expanded

- Added explicit disposable failpoints after archive-index replacement, v3 table creation, v3 index creation, quarantine insertion, v3 trigger creation, schema-version marker update, full schema verification, and immediately before COMMIT; the earlier archive-rename boundary remains.
- The rollback test now checks the original v2 archive index name is restored and no v3-only tables remain after every pre-COMMIT failure.
- User verification pending. These are deterministic transaction-boundary injections; they do not simulate storage-device, VFS, fsync, or power-loss faults.


### 2026-12-19 — P3 BEGIN IMMEDIATE writer-contention probe

- Added a disposable-only competing-writer probe: a second SQLite connection holds the write reservation while the migration attempts BEGIN IMMEDIATE with zero busy timeout.
- The harness requires the engine-generated error code to be SQLITE_BUSY, releases the competing writer, and verifies through read-only reopen that the source remains valid v2 with its original rows and schema.
- User verification pending. This tests writer-lock contention before migration mutation; it is not storage-device/VFS/fsync/power-loss fault injection.

### 2026-12-19 — P3 invalid-source rejection matrix

- Added three corrupted disposable v2 fixtures: unknown resource-operation phase, semantically mismatched kind/resource type despite SQL-valid enum values, and a broken resource-operation foreign key.
- Each test requires fail-closed indeterminate classification before any v3 DDL, with exact source rows/DDL and v2 table identity unchanged.
- User Windows execution pending. This tests source validation, not repair, production migration, or cutover.

### 2026-12-19 — P3 retained Service constraint behavior matrix

- Added fresh-v2 and v1→v2 disposable migration cases that verify retained idempotency uniqueness, foreign-key enforcement, Service metadata CHECK, idempotency-key primary-key enforcement, and transition-journal AUTOINCREMENT behavior after migration.
- The test attempts invalid writes and requires SQLite integrity errors, then performs a valid journal append above a pre-migration sequence high-water mark.
- User Windows execution pending. This complements structural DDL snapshots; it is not production durability or cutover evidence.


### 2026-12-19 — P3 terminal Run preservation case

- Added a terminal FAILED Run with a registered failure code, journal chain, idempotency binding, and ambiguous legacy resource operation to the disposable migration harness tests.
- The test requires exact preservation of retained Run/idempotency/journal data, exact archive preservation, and an independent unresolved quarantine row despite terminal Run state.
- Existing fixtures cover nonterminal REQUESTED and PROVISIONING Runs. Windows verification pending; no production migration or cutover.


### 2026-12-19 — Migration output / lifecycle reviewer integration test

- Connected the disposable terminal-Run migration test to the production v3 lifecycle read model.
- The migrated FAILED Run must remain FAILED and report `LEGACY_QUARANTINE_PRESENT`; unresolved legacy operation IDs are surfaced and journal completion is denied.
- This is a read-only disposable-fixture integration test. Windows verification pending; no production Service integration or cutover.


- `4090828` — user-reported Windows regression: migration harness + rename + v3 lifecycle **95 passed in 12.00s**. Added read-only end-to-end assertion that a migrated terminal Run remains blocked by its unresolved quarantine row.
- Follow-up source review identified a quarantine reconciliation audit gap: `RECONCILED` suppresses the lifecycle blocker but has no persisted actor/time/rationale/evidence audit or supported Store command. See Section 25.8 of the migration-readiness review. This is a design gate, not a production change.


- `441517a` — user-reported Windows regression after reconciliation audit-gap documentation: six-module suite **95 passed in 7.88s**. Source review then defined the next design target: append-only event-derived reconciliation, actor provenance, resource-specific evidence, revision CAS, revocation, and fail-closed lifecycle consumption. See migration-readiness Section 25.9.


### 2026-12-19 — P3 quarantine reconciliation event-ledger design

- Source baseline: `67a0ae8550f8f17947478c1ef281c1685b74ceb8`.
- Reviewed the full-Service v3 schema fixture, production Store adapter, semantic verifier, and lifecycle reviewer.
- Specified an append-only per-operation event chain with monotonic revision, prior-event binding, authenticated-principal and authorization-decision references, bounded rationale, resource-specific content-addressed evidence bundle, and canonical decision digest.
- Effective quarantine state is event-derived; the legacy disposition column remains immutable at `UNRESOLVED`. `REOPENED` is a new event and restores the blocker.
- Defined `BEGIN IMMEDIATE` revision CAS, exact retry idempotency, conflicting retry rejection, append-only database triggers, same-snapshot lifecycle consumption, and fail-closed behavior for missing/invalid actor or evidence verification.
- Detailed design: `p2-sandbox-quarantine-reconciliation-design.md`.
- Scope: documentation only. No source code, schema, database, Service route, authentication/evidence provider, migration, or native operation changed. Active database remains v2.


### 2026-12-19 — P3 independent design review: obligation-scoped reconciliation

- Identified a semantic gap in the operation-scoped event chain: independent historical and native-resource uncertainties could not be represented safely by one effective state.
- Revised the design to use a deterministic immutable obligation registry and one append-only revision chain per obligation.
- Required lifecycle to evaluate all gating obligations in one SQLite snapshot; a historical-only clarification cannot clear current-state or cleanup blockers.
- Updated migration-readiness and workstream records. Documentation only; active DB remains v2 and no implementation or migration occurred.


### 2026-12-19 — P3 obligation policy v1 resource mapping

- Inspected the exact v2 archive resource-type CHECK contract, legacy operation-kind mapping, v3 ResourceType/action registry, legacy evidence review, and lifecycle consumer.
- Defined a versioned policy keyed by exact quarantine reason and archived resource type; kind/resource mismatch is a migration-preflight failure, while legacy phase/result/attempt/timestamp/correlation values cannot reduce required obligations.
- Defined resource-specific obligations and evidence-class identifiers for Worker, Job Object, IPC, AppContainer Profile, Workspace, Storage Policy, and Service Identity.
- Identified `APPCONTAINER_SID` as schema-permitted but absent from the current legacy kind mapping; it must not be coerced to Profile and blocks migration preflight until a separately reviewed mapping exists.
- Confirmed the existing legacy evidence adapter reports `ACCEPTED_UNVERIFIED`, and the v3 action registry contains only five resource types. No existing evidence provider can satisfy reconciliation.
- Updated the detailed design, migration-readiness review, and workstream log. Documentation only; active DB remains v2 and no implementation or migration occurred.


### 2026-12-19 — P3 policy v1 coverage and consumer-boundary audit

- Audited the twelve-member legacy operation-kind enum, seven-type mapping function, six phase values, and v2 schema-permitted resource-type values.
- Added the 72-case operation-kind × phase coverage requirement and fail-closed negative mapping/source-preservation cases.
- Confirmed unresolved quarantine takes precedence over the legacy pending-phase filter; the old evidence adapter skips released rows and only returns `ACCEPTED_UNVERIFIED`.
- Identified current v3 lifecycle's mutable-disposition predicate as an integration blocker; future lifecycle must derive all required obligation states and verified evidence in its existing pinned read snapshot.
- Documentation only; no implementation, active DB change, migration, Service activation, or Worker execution.


### 2026-12-19 — P3 evidence verification contract v1

- Defined the distinction between evidence integrity, provider provenance, provider authorization, and truth of the native proposition.
- Specified canonical signed evidence envelope, exact obligation binding, protected provider capabilities/trust anchors, one-use challenge, sequence/epoch, freshness, revocation, and immutable content-addressed storage.
- Defined resource-specific semantic verification requirements and closed fail-closed verifier outcomes.
- Confirmed current legacy/v3 evidence models remain untrusted shape/binding validators; no authenticated provider exists.
- Added adversarial test and implementation-gate matrix. No source/schema/database/provider/Service/migration changes.


### 2026-12-19 — P3 disposable obligation/event schema implementation

- Extended the isolated full-Service v3 schema fixture with policy-v1 obligation rows and obligation-scoped reconciliation event chains.
- Added exact composite foreign-key bindings, immutable obligation/quarantine seed triggers, append-only event triggers, and SQLite revision/predecessor/alternation guards.
- Extended the disposable migration harness to materialize policy-v1 obligations for every archived operation before installing immutability triggers; unsupported resource mappings abort and preserve valid v2.
- Added schema, event-chain, immutability, materialization, and unsupported-source rollback tests; added an after_obligations rollback failpoint.
- Updated pre-ledger tests so RECONCILED is no longer written into the immutable quarantine seed. Existing lifecycle remains fail-closed and has not been integrated with event-derived state.
- Scope remains isolated fixture/harness only. No active DB, Service ingress, Worker, native resource, actor authentication, evidence provider, or production migration was changed.


- Hardened the event-chain insert trigger against INSERT OR REPLACE identity collisions and tightened bounded non-empty actor/authorization/rationale fields.


### 2026-12-19 — P3 pure quarantine event-chain validator

- Added a pure, platform-neutral validator for a single obligation-scoped append-only event chain.
- Enforced exact obligation/operation/Run binding, contiguous revisions, exact predecessor, RECONCILED/REOPENED alternation, bounded audit references, canonical UTC timestamp form, evidence-class allowlist, evidence-field semantics, and canonical SHA-256 decision digest.
- Kept the output explicitly non-authoritative: a recorded RECONCILED event is not evidence acceptance or lifecycle clearance. Actor authentication, authorization, provider trust, evidence storage/verification, revocation, and native truth remain separate gates.
- Added adversarial unit tests. Windows execution pending. No Store/Lifecycle integration, active DB change, migration, Service ingress, Worker, or native operation.


### 2026-12-19 — P3 verifier integration for quarantine event chains
- Integrated the pure obligation-chain validator into schema-v3 semantic verification using the existing caller-owned SQLite read transaction.
- Added explicit issues for malformed chains and events lacking an immutable obligation.
- Lifecycle's existing verifier-first snapshot flow now includes event-chain reads within that same snapshot; no quarantine disposition or lifecycle authority is changed.
- Added focused verifier integration tests. Local Windows execution pending.


### 2026-12-19 — P3 exact obligation-set verification
- Integrated deterministic policy-v1 obligation reconstruction into the schema-v3 semantic verifier.
- Added checks for complete exact obligation coverage, duplicate logical identities, orphan rows, and field-level policy drift.
- Added adversarial verifier tests for missing, extra, and mutated obligations. Local Windows execution pending.

### 2026-12-19 — P3 lifecycle fail-closed regression for structural reconciliation events

- Reviewed lifecycle and recovery-candidate consumers after policy-v1 obligation coverage integration.
- Added a disposable regression case with valid event-chain digests for every obligation but deliberately untrusted actor/authorization references and unverified evidence references.
- Verified that structural semantic verification does not clear the immutable quarantine seed, lifecycle remains `LEGACY_QUARANTINE_PRESENT`, and the Run remains a recovery candidate.
- User Windows evidence: focused tests **33 passed**; full v3 sandbox test set **320 passed**.
- Updated the consumer-boundary record: current lifecycle and recovery-candidate queries both remain fail-closed on the immutable seed. Any future event-derived resolution must update both consumers against one verified effective-state model.
- No authenticated actor ingress, provider registry/trust anchor, evidence store/verifier, Store event-write API, active DB migration, Service activation, Worker execution, or native resource action was added.

### 2026-12-19 — P3 isolated evidence-envelope verifier contract

- Added a pure immutable evidence envelope bound to the exact Service/Run/operation/obligation/policy/resource/evidence-class scope, provider metadata, challenge, sequence/epoch, collection interval, expiry, proposition, payload digest, and signature algorithm identifier.
- Added canonical UTF-8 JSON payload validation, duplicate-key rejection, 1 MiB bound, exact object reference/digest checks, and class-specific freshness/collection-duration checks.
- Added explicit provider backend gate states and closed structured outcomes. Missing backend and unavailable trust dependencies fail closed; only an explicit all-gates-accepted backend assessment can return ACCEPTED.
- Added deterministic fake-backend tests only. The fake is not production trust and is not connected to Lifecycle, event writes, actor authorization, Service ingress, evidence storage, migration, or active DB.
- No native provider, production crypto profile, trust root, challenge/revocation service, or resource-semantic verifier was implemented.
- Local Windows test execution pending.


### P3 evidence verifier backend-result type hardening

- Rejected non-Boolean values for the backend `signature_valid` field, including integers `0` and `1` that compare equal to Python Booleans.
- Added adversarial tests for integer and string substitutes. No backend trust, provider authentication, Lifecycle integration, or production authority was added.


### P3 evidence backend signature input correction

- Corrected the Backend protocol/invocation to pass `EvidenceBundle.signature`; previously the backend could not verify the detached signature because it was not supplied.
- Added a regression test for exact signature delivery. No cryptographic verification or production trust was added.


### 2026-12-19 — P3 evidence signature cryptographic profile frozen

- Selected ECDSA P-256 with SHA-256 through Windows CNG as the only v1 signature profile; specified domain-separated canonical signing bytes, 64-byte fixed-width P1363 signature, canonical unpadded Base64url encoding, and low-S requirement.
- Defined exact public-key encoding and thumbprint, closed provider/key registry scope, out-of-band trust provisioning, protected-storage prerequisite, monotonic key rotation, and terminal revocation semantics.
- Reviewed Microsoft CNG documentation for ECDSA P-256, ECC public-key blob layout, key import, and signature verification.
- No crypto dependency, key material, CNG implementation, trust registry, Service identity, provider ingress, or Lifecycle integration was added. Known-answer vectors and native Windows interoperability are mandatory next gates; no quarantine can be cleared.


### 2026-12-19 — P3 pure evidence signature-profile encoding

- Added a platform-neutral module implementing exact domain-separated signing bytes, SHA-256 digest preparation, strict unpadded Base64url/P1363 decoding, P-256 scalar-range and low-S checks, SEC1 point validation, CNG public-key blob conversion, and public-key thumbprints.
- Added deterministic known-answer tests for the signing message/digest and P-256 generator-to-CNG blob conversion, plus malformed/high-S/off-curve rejection cases.
- No signature verifier, provider registry, private key, crypto dependency, Service identity, native CNG call, or Lifecycle/event-write integration was added. Windows CNG known-answer interoperability remains a release gate for this evidence path.


### 2026-12-19 — P3 Windows CNG signature adapter implementation

- Added an injected CNG API protocol and a Windows-only ctypes implementation for ECDSA P-256 public-key import, signature verification, and handle cleanup.
- Added a fixed RFC 6979 known-answer vector using test-only private scalar 1, with only the public key and signature represented in the production-independent test module.
- Added fake-API tests for success, invalid signature, unexpected NTSTATUS, import failure, cleanup failures, and pre-native validation. Added an opt-in native Windows interoperability test.
- No production private key, provider trust registry, authenticated Service ingress, evidence proposition verifier, Lifecycle integration, or quarantine clearance was added. Native probe execution is pending.


### 2026-12-19 — P4 Service identity and provider trust provisioning design

- User-run CNG native known-answer/negative signature probe: **1 passed in 0.28s**. Focused CNG/profile tests: **17 passed, 1 skipped**. Full 24-file v3 sandbox suite: **374 passed, 1 skipped in 21.00s**.
- Reviewed the trust boundary required before the evidence backend can accept any provider key. The current repository has no SCM Service, no restricted-service-token inspection, no protected trust registry, no private-key provisioning, and no authenticated Host ingress.
- Added a proposed identity/provisioning design selecting LocalService plus a dedicated restricted service SID for feasibility testing, a protected Program Files Service image, a read-only ProgramData trust registry, explicit elevated provisioning, and fixed product-owned provider code.
- No code, SCM configuration, machine ACL, registry, key material, active DB, migration, native resource, Service activation, or Worker behavior changed.
- Next: independent review, then a pure registry parser/validator and injected protected-store contract that cannot return trusted keys without an explicit protected-store attestation. Native identity/ACL tests remain mandatory before production trust.


### P4 — Pure provider registry validation slice

- Added `service_action_v3_legacy_quarantine_registry.py` and its dedicated tests.
- The parser accepts only canonical UTF-8 JSON, exact closed root/record schemas, bounded records, sorted unique allowlists, canonical timestamps, exact externally supplied revision/policy, and fresh snapshots.
- Validates public P-256 points and thumbprints using the frozen profile helper; prohibits duplicate provider/key/policy identities and public-key material reuse.
- Candidate selection checks exact provider/build/service/evidence/resource/capability binding and full collection interval. Revoked keys never match; retired keys can only be historical candidates when explicitly permitted.
- All matches are explicitly untrusted candidates. No disk I/O, protected-store reader, native identity/ACL operation, CNG invocation, provider authentication, or Lifecycle wiring was added.
- The tests use only the P-256 generator public point as a public fixture; no private key or production trust anchor is stored.


### P4 — Registry validator test-fixture correction

- Reordered independent structural checks so canonical record ordering is reported before duplicate public-key material when both are present.
- Corrected the expiry test's `now_utc` so its collection end is not also future-dated; it now isolates the key-validity boundary.
- No acceptance policy or trust state changed. Retest pending.

### P4 — Injected protected provider-registry read contract

- Added a pure reader protocol and strict immutable attestation contract. It binds one registry byte snapshot to Service identity/restricted SID claims, SYSTEM ownership, a fixed DACL policy identifier, ACL and parent-chain readback claims, write-denial claims, reparse/hard-link/file-identity checks, read-only open, and an independent revision-anchor claim.
- The reader revalidates the registry's exact revision/policy and content digest before returning a candidate.
- Missing reader/read failure maps to UNAVAILABLE; malformed or failed gates map to REJECTED. No result can be trusted: the only positive status is CANDIDATE_ONLY.
- This is not a native attestation verifier. There is no Windows reader, SCM Service, protected anchor, ACL setup, or production trust path. Native identity/ACL and anchor tests remain mandatory.


### Protected-store contract — Service SID syntax hardening

The injected reader contract now requires a canonical Windows service SID shape (`S-1-5-80-` plus exactly five unsigned 32-bit subauthorities, without leading-zero aliases). Both the expected running identity and the native attestation are checked before identity comparison. This prevents a generic token string or malformed SID from being treated as the Service identity. Tests cover malformed shape, leading zeros, wrong SID authority, and subauthority overflow.


### P4 — Protected Registry contract hardening

- Corrected the malformed-reader-response fixture to use a valid canonical Service SID so malformed response shape is actually tested.
- Changed file identity from a truncated pair of integers to the full `FILE_ID_INFO` identity: 64-bit volume serial and 128-bit file ID.
- Added an independent revision-anchor registry digest and require it to equal SHA-256 of the exact bytes returned by the reader. Revision and policy equality alone are not sufficient content binding.
- Documented native-reader constraints: same-handle bounded read, owner/DACL retrieval from handles, restricted token inspection, parent-component/reparse validation, hard-link and file identity checks, and anchor provenance.
- No native reader, SCM Service, ACL change, machine registry, protected anchor, or privileged operation was implemented or executed.


### P4 — bounded protected-file handle reader

- Added a low-level adapter for an already-open synchronous Windows file handle.
- Added strict metadata and content checks: disk type, full FILE_ID_INFO identity, FILE_STANDARD_INFO, FILE_ATTRIBUTE_TAG_INFO, one hard link, no directory/reparse/delete-pending state, bounded exact read, EOF check, and stable before/after metadata.
- The adapter does not open paths, set ACLs, inspect tokens, authenticate the revision anchor, or produce trust. Handle open/share-mode guarantees remain a caller precondition and must be implemented by a separately reviewed fixed-path opener.
- No native test was run; native verification is reserved for a disposable VM.


### 2026-12-19 — P4 handle-relative protected registry path walk

- Added a platform-neutral component walker rooted at a borrowed trusted directory handle; every child component is opened relative to the previously opened directory handle, never as a concatenated absolute path.
- Added canonical component validation, same-volume and unique-directory identity checks, reparse/directory/delete-pending rejection, bounded final-file snapshot integration, and explicit child-handle ownership.
- Added reverse-order cleanup and fail-stop quarantine for uncertain close failures, plus Mock tests for malformed paths, reparse parents, volume changes, ancestor aliases, open failures, and cleanup failures.
- This is a traversal coordinator contract only. No native relative-open adapter, root-path bootstrap, owner/DACL/token verifier, revision-anchor source, trust decision, Service installation, or machine ACL change was added.

### 2026-12-20 — P4 NtCreateFile relative-open profile correction

- Reviewed Microsoft's user-mode/WDK NtCreateFile documentation and related Microsoft Q&A clarification.
- Removed the undocumented FILE_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT and FILE_NON_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT assumptions from the proposed contract. The candidate profile omits both type-enforcement flags and classifies the opened handle from metadata.
- Added exact read-only access/share/create constants and tests; directory handles must have exactly one link.
- Documented that the public contract does not guarantee an atomic object/effect boundary against concurrent parent reparse conversion. Protected parent ACLs are a mandatory precondition; FILE_SHARE_READ alone is not proof.
- No native NtCreateFile implementation or probe was added. Native qualification remains limited to disposable VM and target matrix.


### 2026-12-20 — P4 generic handle security-descriptor reader

- Generalized the injected security-descriptor reader to query either kernel objects or filesystem objects using the correct GetSecurityInfo object type.
- Preserved the Named Pipe wrapper and added a file/directory-handle wrapper using SE_FILE_OBJECT; unknown and Boolean object types fail before native calls.
- Added Mock tests for file-object type selection and descriptor cleanup on parser failure.
- This does not yet define the protected path ACL policy, prove restricted-token effective access, inspect the parent chain, or implement NtCreateFile. No native probe or ACL mutation was performed.


### 2026-12-20 — P4 exact filesystem-object DACL verifier

- Added a pure file-system object verifier for non-defaulted owner, protected/non-defaulted DACL, supported revisions, exact ACE count/order/SID/mask, basic allow ACEs only, and zero ACE flags.
- Added negative coverage for defaulted owner/DACL, unprotected/absent DACL, unsupported ACL revision, wrong owner, reordered/extra-privilege ACE, inheritance flags, and non-basic ACE types.
- Expected identities and masks are caller-supplied; test values are not approved production ACLs. This is not an effective-access check under the future restricted Service token and does not attest the parent chain.


### 2026-12-20 — P4 role-separated protected-path ACL policy contract

- Defined complete path-chain coverage from a trusted volume-root bootstrap through every ancestor, Service data directory, trust-registry directory, and registry file.
- Separated ACL profiles by path role; deliberately did not invent production trustee lists or copy sample test masks into a deployment policy.
- Distinguished exact raw DACL comparison from effective-access proof under the actual restricted Service token, including restricted SIDs, privileges, parent DELETE_CHILD/replacement rights, and pre-existing conflicting handles.
- Separated elevated provisioning from read-only Service runtime verification; ACL drift must fail closed and must never be auto-repaired by the Service.
- Added six exit gates before native NtCreateFile implementation. Documentation only: no code, native probe, Service, ACL mutation, ProgramData change, trust provisioning, or production trust.


### 2026-12-20 — P4 fixed trust-registry logical path and bootstrap resolution

- Froze the proposed logical registry path identifier and component-role mapping using Common AppData, WDSOptimizer, Service, Trust, and provider-registry.v1.json.
- Specified Windows Known Folder resolution as a locator only; no environment expansion or Host/Worker-supplied path is authoritative.
- Defined strict local-volume path grammar and component-by-component retained-handle validation; unsupported namespace or filesystem behavior fails closed.
- Left exact production DACLs and revision-anchor location unresolved. Documentation only; no native open, ACL mutation, Service, or trust activation.


### 2026-12-20 — P4 TPM-backed trust-registry rollback-anchor design

- Reviewed TCG TPM 2.0 NV counter semantics and Microsoft TPM Base Services command submission, command blocking, and TPM lifecycle documentation.
- Selected a TPM 2.0 NV counter plus a TPM-bound device identity key and a separately signed registry package as the sole local anti-rollback feasibility candidate.
- Rejected same-domain files/Registry/SQLite/DPAPI and TPM key-only designs as monotonic revision roots.
- Specified exact-generation matching, update ordering, crash/uncertain-increment recovery, fail-closed behavior, and explicit re-enrollment after TPM clear/replacement/key loss.
- Documented TBS as a low-level TPM command transport; exact NV public area/authorization, hierarchy, command availability, restricted Service token access, and hardware qualification remain open.
- Documentation only. No TBS call, TPM command, NV index, key, registry, provisioning, ACL mutation, Service activation, or machine state change. P3/Stage 3 remains blocked; disk quota unresolved.


### 2026-12-20 — P4 read-only TPM/TBS availability probe

- Added an injected, fail-closed coordinator and a Windows ctypes adapter for TPM device-version metadata and TPM 2.0 TBS context create/close.
- The opt-in native probe submits no TPM command and does not enumerate/read/write NV or mutate TPM state.
- Avoids interpreting the disputed `TPM_DEVICE_INFO.structVersion` field and reserved metadata; only the documented TPM version field is used.
- Added Mock coverage for TPM 1.2/no TPM, TBS failures, malformed metadata, context lifecycle, and cleanup failure.
- Native opt-in: `WDS_RUN_WINDOWS_TBS_READ_ONLY_PROBE=1`. User execution pending. The probe does not establish NV access/capacity, restricted Service identity, or rollback resistance.


### 2026-12-20 — P4 pure TPM2_GetCapability NV-handle wire-format slice

- Added a platform-neutral 22-byte TPM2_GetCapability request encoder for TPM_CAP_HANDLES starting at the TPM_HT_NV_INDEX range, with a bounded maximum result count.
- Added a strict no-session response parser covering response header/size, TPM response code, capability selector, moreData, count/length consistency, NV handle type, strict ordering, and duplicate rejection.
- Distinguishes TPM command failure from malformed TPM wire data. A response with moreData=YES is explicitly incomplete.
- Added adversarial tests for malformed and ambiguous responses. This slice performs no native I/O and submits no TPM command; no NV data or TPM state is read or modified.
- Native TBS submission, restricted-token access, NV public-area inspection, counter reads, and provisioning remain out of scope.
