# P2 — WDS Worker Sandbox: Architecture Contract and Completion Roadmap

**Status:** Accepted architecture baseline; implementation is staged and evidence-driven  
**Branch:** `work/p2-windows-sandbox`  
**Purpose:** Single working reference for the accepted Worker architecture, implementation sequence, security requirements, verification evidence, and production release gates.

> **Important:** This document records design decisions and required work. It does not claim that unimplemented controls are present or that any Windows security boundary has been verified. A passing unit test is not proof of native Windows enforcement.


## 0. Live execution dashboard — authoritative project status

**Last updated:** 2026-12-19  
**Active branch:** `work/p2-windows-sandbox`  
**Last reconciled remote HEAD:** `0ca180176cefee5570490fdb48432521304ba0cb`
**P4.2 current position:** Stage 2A/2B Mock evidence, Stage 2C local Native pipe slice, Stage 2D-1/2D-2 lifecycle probes, runtime identity/DACL probes, and disposable endpoint launch/connection/stream/control probes are verified at their stated scopes. The latest focused endpoint regression reports **101 passed, 4 skipped**; the opt-in Windows Native endpoint connection probe reports **8 passed in 0.67s**, covering exact-child PID binding, valid correlated control flow, malformed-correlation rejection, peer disconnect while the child remains alive, and child exit before READY. Endpoint event-close failures now trigger process-lifetime quarantine without retrying `CloseHandle`; the focused Mock tests verify this policy. Stage 2D remains OPEN; no authenticated client session or production endpoint exists.
**Protocol V2:** pure-Python contract and handshake tests passed; no native authenticated endpoint is registered.
**Native Named Pipe:** strict local server creation, runtime-identity effective DACL read-back, exact child PID connection, bounded stream I/O, and correlated control exchange have narrow Native evidence. These do not establish a production listener, client-token authentication, authorization, or remote-client rejection from a second machine.
**Independent fail-stop:** the disposable supervisor probe passed termination, spontaneous-crash observation, and graceful-exit observation. Its inherited-stdin control channel remains test-only and unauthenticated.
**Native authentication / impersonation / RevertToSelf:** NOT ENABLED; no production integration or direct evidence.
**Hard storage quotas:** unresolved release gate.
**Windows Service activation / arbitrary user algorithm execution:** remain disabled and out of scope for the current stage.

### Current evidence (user-reported, Windows CPython 3.12.10)

- Stage 2A owner state model: **13 passed**; combined inspection owner + V2 handshake + owner model: **36 passed**.
- Stage 2B Win32 API adapter: **19 passed in 0.82s**; combined adapter/owner/inspection/V2/Python transport/auth regression: **94 passed in 1.82s**. Mocked adapter evidence only.
- Stage 2C opt-in native local Named Pipe vertical slice: **1 passed in 0.48s**.
- Stage 2D-1 original independent-process fail-stop probe: **1 passed in 0.96s**.
- Stage 2D-2 rerun after assertion correction: **21 passed in 2.20s** across the opt-in supervisor lifecycle probe, native pipe owner model, and inspection-thread owner suites. The three process cases covered supervisor termination, spontaneous-crash observation, and graceful-exit observation.
- Runtime token identity and effective DACL read-back: focused Mock and opt-in Native probes previously reported passing evidence. This verifies the current-process identity/DACL construction and read-back path only; it is not connected-client token authentication.
- Endpoint connection/stream Mock regression at `2253773`: **91 passed, 1 skipped** in 1.42s. After malformed-correlation parameterization at `cc659cb`, the user reported **91 passed, 2 skipped** in 5.11s.
- Opt-in Native exact-child stream echo probe at `b145f24`: **3 passed in 0.83s**. The server-reported peer PID matched the exact CreateProcessW PID and retained process handle; the fixed eight-byte `WDS-PING` payload was transferred and echoed byte-for-byte through overlapped server I/O.
- At `2253773`, the user reported the opt-in Native endpoint probe passing **5 tests in 0.45s**. At `cc659cb`, the user reported **6 passed in 0.46s**, including valid READY/STOP/STOPPED, malformed-correlation rejection while the peer remained alive, and pure frame-validation diagnostics.
- At `0ca1801`, the user reported the focused seven-module Mock regression passing **101 tests with 4 skips in 1.68s** and `py_compile` succeeding.
- At `0ca1801`, the opt-in Windows Native endpoint connection probe passed **8 tests in 0.67s**. It covers fixed control-frame validation, exact-child PID binding, valid correlated control flow, wrong-correlation rejection, peer disconnect while the child remains alive, and child exit before READY.
- The CloseHandle failure correction is intentionally fail-stop: after a failed close attempt, handle state is uncertain, so the coordinator does not retry the close and quarantines the endpoint/resources. This is covered by Mock tests; it is not a native simulation of CloseHandle failure.
- These Native probes use a fixed test child and test-only control frames. They do not inspect/impersonate a connected-client token, run AccessCheck, or activate a Service/Worker.

### P4.2 next action

The disposable endpoint transport/lifecycle probe now has focused Mock and Native evidence for launch, exact-child connection, bounded overlapped stream I/O, correlated READY/STOP/STOPPED control flow, malformed-correlation rejection, peer disconnect, child exit, and fail-stop quarantine policy. The next bounded task is an **Endpoint Orchestrator design and composition review**: inspect the existing launch, connection, stream, frame-validation, and lifecycle APIs together; define one explicit owner-thread state machine and resource-ownership contract; specify cancellation, child-exit, disconnect, and uncertain-cleanup transitions; then add a pure-Python orchestration model and Mock tests before any new Native behavior. Do not duplicate the existing coordinators or introduce client authentication in this slice. The orchestrator must not report a verified session until exact-child PID verification succeeds, must not release OVERLAPPED/event resources before terminal completion, and must quarantine uncertain cleanup without retrying an ambiguous CloseHandle.

After the design and Mock model are reviewed, any Native composition probe must remain opt-in and use only the fixed trusted child. This remains transport-lifecycle evidence, not protocol-v2 adoption or authentication. Do not fold client-token inspection, impersonation, AccessCheck, Service activation, Worker activation, or arbitrary user-code execution into this slice.

The runtime effective-DACL reader uses `GetSecurityInfo` with `SE_KERNEL_OBJECT` on the actual Named Pipe handle, releases the returned descriptor with `LocalFree`, and validates owner, protected/non-defaulted DACL, ACL revision, and exact ordered ACE type/flags/SID/mask set. The Native runtime-identity DACL probe passed on the user's Windows machine. This does not prove the access decision for a connected client or authenticate the client token.

Stage 3 native caller-token inspection remains blocked until the complete Stage 2D gate is independently reviewed.

> **Evidence rule:** a test pass proves only the exact behavior exercised. The Native endpoint probe is direct Windows evidence for one disposable local child/pipe connection; it does not prove application transport, authentication, a production supervisor, Service deployment, or the sandbox security boundary.

> **How to use this document:** This dashboard is the current source of truth for project position, completed work, open work, blockers, and the next action. Sections 1–6 retain the accepted architecture and detailed contracts. Section 7 is the chronological implementation/evidence log; older entries are historical snapshots and may describe a previous next action. When the dashboard and an older log entry differ, use the dashboard and update the log in the next documentation pass.

### 0.1 Overall position

We are **not at production sandbox completion**. The project has substantial trusted-subprocess and durable Service/recovery work, while P3 migration/cutover remains active and P4 native enforcement remains gated. The P4.2 workstream advances policy, adapter, and wrapper seams, but no native transport or production Service boundary is verified.

The active Service database and default initializer are still **schema v2**. The v3 schema/store/verifier/recovery/lifecycle components are isolated implementations and test fixtures. No v2→v3 migration has been wired into Service startup, and no production Service activation or arbitrary user-algorithm execution is enabled.

### 0.2 Phase map

| Phase | Purpose | Current status | Why this phase exists |
|---|---|---|---|
| P0 — Architecture, threat model, and governance | Establish ownership boundaries, threat scope, evidence rules, branch discipline, and release gates | **BASELINE ESTABLISHED; maintained continuously** | Prevents implementation from silently changing the security promise or legacy API behavior |
| P1 — Trusted Worker runtime and transport | Curated runtime, trusted bootstrap, IPC, protocol, Host RPC, Supervisor mechanics | **IMPLEMENTED IN SLICES; substantial focused Windows verification recorded; integration gaps remain** | Proves a separate-process execution foundation using trusted test code, not arbitrary plugins |
| P2 — Durable Service state and recovery foundation | Durable Run state, operation journals, recovery review, conservative ownership/cleanup semantics | **V2 FOUNDATION IMPLEMENTED; V3 REPLACEMENT MODEL ISOLATED** | A Service must survive restart and uncertainty without losing ownership or releasing resources unsafely |
| P3 — V2→V3 migration readiness and consumer cutover | Move all consumers to normalized v3 attempts and separate immutable v2 archive/quarantine before migration | **ACTIVE — IN PROGRESS** | Prevents old v2 readers/writers/lifecycle predicates from corrupting or bypassing the new journal model |
| P4 — Native Windows security enforcement | Protected Service identity, authenticated user/session IPC, AppContainer, Job, ACL, workspace and hard-storage enforcement, native evidence | **BLOCKED / NOT VERIFIED** | Python models and mocks cannot establish Windows kernel-enforced isolation |
| P5 — End-to-end trusted prototype and production integration | Compose the verified runtime, Coordinator, Supervisor, dispatcher, Host Evaluator and result validation behind explicit gates | **NOT COMPLETE; production wiring remains gated** | Converts components into one controlled execution path without changing the existing public in-process runner |
| P6 — Release qualification | Adversarial tests, supported-platform matrix, performance, UX, documentation, residual-risk acceptance | **NOT STARTED AS A RELEASE PHASE** | Arbitrary user code must not be enabled until all applicable gates have evidence |

### 0.3 Detailed phase checklists

Status marks:
- `[x]` Implemented and supported by the evidence stated here.
- `[~]` Partially implemented, or implemented but required verification/integration is still pending.
- `[ ]` Not implemented or not yet demonstrated.
- `[!]` Blocking gate: must remain closed until independently satisfied.

A checked item means only the scope written in that item is complete. It does not imply the entire phase or the production security boundary is complete.

#### P0 — Architecture, threat model, and governance

- [x] Define Host / Worker / Supervisor / trusted Bootstrap ownership boundaries.
- [x] Preserve the public API v2 model and current legacy optimization route.
- [x] Establish the trusted-code prototype boundary; no in-process fallback.
- [x] Establish threat register, evidence vocabulary, and separation of unit, subprocess, and native Windows evidence.
- [x] Establish branch discipline: continue on `work/p2-windows-sandbox`; no automatic merge to `main`.
- [x] Establish explicit approval requirement for destructive, elevated, disk/VHD/quota, ACL, Service-installation, and other privileged experiments.
- [~] Keep the master plan, service contracts, threat checklist, IPC contracts, and migration contracts reconciled as implementation evolves.

**Exit condition:** no unresolved contradiction between master plan and lower-level contracts; all release blockers have explicit verification plans.

#### P1 — Trusted Worker runtime, IPC, RPC, and Supervisor mechanics

**P1.1 Runtime and bootstrap**
- [x] Curated Worker runtime builder/manifest and trusted bootstrap foundations.
- [x] Runtime self-check and controlled import-path foundations.
- [x] NumPy runtime closure tested on the reported Windows CPython 3.12 environment.
- [~] Complete and maintain the supported CPython/Windows packaged-runtime matrix.

**P1.2 IPC and protocol**
- [x] Two-direction anonymous-pipe transport and explicit inherited-handle launch path for the trusted prototype.
- [x] Run-scoped preamble/handshake and strict bounded framing.
- [x] Closed message schemas, sequencing, correlation, replay and state validation.
- [~] Finalize transport caps from representative payload measurements; current limits remain provisional until product approval.
- [~] Expand adversarial transport evidence where required by the detailed IPC contract.

**P1.3 Host Evaluator RPC**
- [x] Host-owned Evaluator adapter and Worker Remote Evaluator façade.
- [x] DTO orientation, ordering, hydraulic dimension and Host-authoritative counter checks.
- [x] Real Windows subprocess RPC self-check using repository-owned trusted test code.
- [x] Cooperative cancellation message reception and Host/Worker RPC cancellation path verified in the recorded focused tests.

**P1.4 Supervisor, dispatcher, and ownership**
- [x] Pure Supervisor lifecycle/outcome state model.
- [x] Injected RunSupervisor, single-reader Host dispatcher, watchdog and cleanup orchestration slices.
- [x] Run-bound one-time resume-authorization boundary implemented and tested; synthetic issuance is not a production security verifier.
- [x] Injected Sandbox Run Coordinator and partial-process/recovery-owner retention mechanisms implemented.
- [~] Complete target-Windows verification for the latest resource-bundle, pipe-cleanup, ResourceFactory and subsequent recovery-owner changes where the chronological log marks tests pending.
- [ ] Resolve remaining watchdog/reader failure and integration conditions before any end-to-end coordinator wiring.
- [ ] Wire a production-quality resource factory and coordinator only after independent security gates are available.

**P1 exit condition:** reproducible trusted-code end-to-end prototype with one authoritative Supervisor-owned lifecycle, confirmed process exit, correct Host Evaluator ownership, no in-process fallback, and unchanged legacy public route. P1 is **not yet fully exited**.

#### P2 — Durable Service state and recovery foundation

**P2.1 Schema-v2 durable foundation**
- [x] Explicit-path SQLite Service state store, durable Run/idempotency state, CAS transitions and append-only transition journal.
- [x] Resource-operation intent/phase journal and conservative recovery planner.
- [x] Read-only recovery review/orchestration and typed legacy recovery evidence foundations.
- [x] Schema-v2 migration and semantic integrity tests recorded in the implementation history.
- [~] Preserve v2 compatibility until every consumer is migrated or explicitly retired.

**P2.2 V3 isolated persistence model**
- [x] Normalized v3 action/resource/endpoint/counter/event/prerequisite schema design and isolated schema builder.
- [x] Atomic v3 intent creation, per-resource sequence allocation, idempotency/conflict semantics and uncertain-commit inspection.
- [x] Compare-and-swap action phase transitions and append-only phase event journal.
- [x] Full-Service v3 fixture and production-schema/store adapters; these remain isolated and do not replace the active v2 initializer.
- [x] Semantic journal verifier, separate v3 attempt and legacy-quarantine query APIs.
- [x] Read-only recovery reviewer using one consistent SQLite snapshot.
- [x] Typed v3 recovery evidence and read-only evidence review; accepted evidence remains UNVERIFIED as to native truth.
- [x] V3 recovery candidate enumeration.
- [x] Resource-incarnation closure rules, lifecycle assessment, and atomic v3 Run lifecycle transaction guards.
- [x] Exact resource-closure mapping and corruption/integrity test coverage.
- [x] Transactional v2 journal archive-rename behavior tested for commit and rollback.
- [x] Read-only typed reader for the immutable `legacy_resource_operations_v2` archive.
- [x] Document the v3 archive-reader boundary in the migration-readiness contract.
- [x] Aggregate v3 recovery, immutable v2 archive classification, and both evidence-review families in a single startup report; Windows verification passed (5 focused tests and the reported 14-module regression).

**Latest verification recorded (2026-12-17):**
- [x] Aggregate startup-review tests — **5 passed in 1.35s**.
- [x] 14-module production-schema/store/recovery/evidence/lifecycle regression — **138 passed in 16.00s**; the production-store test module was omitted and must be included in the next corrected run.
- [x] `git diff --check` — clean.

Earlier adapter-specific verification remains recorded in Sections 7 and 10 of the legacy-consumer audit; it is not repeated here as the latest result.

**Next implementation focus:** The Store fault-injection baseline remains **38 Store tests passed** and **83 Store + Request Router + IPC tests passed** at `9c78e26`; it covers atomic reservation, same-key replay, rollback, post-commit response loss, and a wrapper-injected COMMIT-error path, but not real power loss or storage-device durability faults. The accepted T8.2-A posture authenticates a bounded local Windows user/logon-session client, not the exact Host executable; a hostile same-session process is an accepted caller class only when constrained to its own strictly bounded allocation. The session-auth/source-ingress design incorporates accepted T8.2-C1 constraints: one .py source file, maximum 1 MiB, sequential chunks no larger than 64 KiB, one transfer per Run, Service-computed digest, atomic publication, Worker read-only access, and hard-quota charging of staging/partial/final bytes to that Run. Repository inspection confirms the current Host-side source path reads one UTF-8 .py file, hashes exact bytes, and statically parses metadata; its Host PluginSnapshotStore inherits its parent DACL on Windows and is not a protected Service store. The two-phase Run-reservation/data-pipe handshake proposal is now documented in `p2-sandbox-create-run-progress-handshake-proposal.md`: it proposes a protocol-v2 non-terminal SOURCE_TRANSFER_REQUIRED progress frame, while preserving PREPARED-only CreateRun success. This proposal is NOT ADOPTED; protocol v1 remains unchanged. Next: review the progress-frame proposal against a separate reservation-operation alternative, then freeze the wire and recovery semantics before implementation. Keep `CreateRun` disabled: native transport/session enforcement, protected Service deployment, immutable Service ingress, native resource factory/evidence, hard per-Run and aggregate storage enforcement, and other preparation gates remain unavailable.

#### P3 — V2→V3 migration readiness and consumer cutover (**ACTIVE PHASE**)

**P3.1 Consumer inventory and read-path separation**
- [x] Complete tracked-file lexical inventory across `src`, `tests`, docs, scripts, notebooks, examples, and root configuration; classify v2 writer call sites, v3 migration fixtures, and the submodule export surface in `p2-sandbox-schema-v3-legacy-consumer-audit.md`.
- [~] External/downstream callers, untracked local integrations, and dynamic/reflection-based use cannot be established by repository grep; retain as an explicit compatibility limitation.
- [x] Define migration readiness order and cutover prerequisites in `p2-sandbox-schema-v2-to-v3-migration-readiness.md`.
- [x] Preserve v2 rows in a separate immutable archive and unresolved legacy quarantine in the v3 model.
- [x] Add an explicit v3 archive read adapter returning `LegacyResourceOperationRecord` DTOs.
- [x] Add a separate read-only legacy recovery reviewer over archived v2 DTOs and v3 quarantine; Windows tests verified.
- [x] Add a separate read-only evidence review adapter for archived v2 DTOs, preserving exact legacy evidence binding and conservative ambiguity; Windows tests verified.
- [x] Verify aggregate startup report: candidate enumeration, semantic verification, v3 attempts, archived-v2 operations, and quarantine are captured from one SQLite snapshot; evidence providers run only after the snapshot closes. Unresolved legacy quarantine suppresses archived-v2 evidence collection.
- [x] Complete repository-wide tracked-file consumer inventory and public import/export review; no internal production-source call site of the two v2 writers was found outside their definitions. Historical v2 behavior tests and v2 migration fixtures remain intentional consumers.
- [x] Define the design-only V2 Writer Retirement contract in `p2-sandbox-v2-writer-retirement-contract.md`; no schema behavior or writer semantics changed.
- [x] Make the legacy typed-evidence provider annotation explicit (`LegacyResourceOperationRecord`); seven-module v2 compatibility/recovery regression passed (**136 passed in 6.78s**, 2026-12-17).
- [x] Replace v2-only recovery candidate enumeration in the startup path with the v3 aggregate startup review: v3 Run candidates, archived-v2 operations, legacy quarantine, and unresolved v3 action attempts are reviewed from one SQLite snapshot; legacy evidence providers run only after the snapshot closes.
- [x] Add and target-Windows verify cross-version tests proving archived v2 records cannot satisfy v3 action prerequisites or resource closure (10 lifecycle tests passed in 0.99s).
- [x] Implement the pure read-only request router for GetRunStatus/GetServiceStatus; target-Windows verification passed (10 router tests in 0.49s; lifecycle suite 10 passed in 1.13s).
- [x] Implement explicit v2/v3 Run status readers and v3 full-Service Run projection; target-Windows verification passed (6 focused tests; router + production store/schema regression 31 passed). Missing Runs map to RUN_NOT_FOUND.
- [x] Define the pure fail-closed Service startup readiness classifier and twelve mandatory gates in `service_startup_readiness.py` and its contract; target-Windows verification passed (17 tests).
- [x] Implement `service_startup_assessment.py`: exact v2/v3 Store dispatch to the matching read-only recovery reviewer; unresolved work requires operator review; native/security gates remain UNVERIFIED; capacity remains UNKNOWN.
- [x] Target-Windows verify the startup assessment adapter and its v2/v3 recovery/error cases (5 focused tests; 52-test readiness/recovery/dispatch regression).
- [x] Replace the injected GetServiceStatus provider with a fresh immutable readiness assessment on every request; native gates remain UNVERIFIED and capacity UNKNOWN.
- [x] Target-Windows verify GetServiceStatus router integration and assessment exception handling (12 focused router tests passed).
- [x] Update the legacy Run-status test to the current two-argument router constructor; target-Windows verification passed: 6 focused Run-status tests and 96 combined router/startup/readiness/recovery/store-dispatch/production-schema tests.

**P3.2 Writer and lifecycle boundary**
- [x] Define the version-specific v3 write boundary and v2 writer-retirement invariants in `p2-sandbox-v2-writer-retirement-contract.md` (design only; implementation remains pending).
- [ ] Ensure no active code path can write new resource operations to the v2 journal after cutover.
- [ ] Refactor Run lifecycle predicates to use v3 action attempts, resource incarnations, and legacy quarantine consistently.
- [ ] Verify RELEASED / FAILED cleanup invariants against every materialized resource type and every unresolved legacy case.
- [ ] Add concurrency, idempotency, crash-after-commit, uncertain-commit, and retry tests at the Service boundary.
- [~] Decide the external compatibility/deprecation schedule for the submodule-exported v2 store methods; the contract identifies the surface but does not choose a breaking-change release.
- [x] Define explicit schema-version dispatch rules, fail-closed behavior, and version-specific store/recovery/lifecycle routing in `p2-sandbox-service-store-version-dispatch-contract.md` (design only; no runtime behavior changed).
- [x] Implement and target-Windows verify the read-only schema inspector and discriminated v2/v3 dispatcher in `service_store_dispatch.py` (12 focused tests; v2 136-test and v3/dispatcher 159-test regressions passed). New-database default remains v2; migration-on-open is prohibited.
- [x] Define the Service request-handling and startup-orchestration contract in `p2-sandbox-service-request-handling-contract.md`.
- [x] Implement and target-Windows verify the pure typed read-only request router and version-specific Run status readers.
- [x] Implement and target-Windows verify the pure typed startup readiness classifier and mandatory gate contract (17 tests).
- [x] Implement and target-Windows verify version-specific v2/v3 startup assessment adapters over the existing read-only reviewers (5 focused tests; 52-test readiness/recovery/dispatch regression). Native/security gates intentionally remain UNVERIFIED and capacity UNKNOWN.
- [x] Wire GetServiceStatus to recompute the immutable startup assessment on each request; target-Windows verification is recorded above. Current `service_ipc.py` remains protocol-only and no production Service entrypoint exists yet.

**P3.3 Migration implementation (separate, test-only entry point first)**
- [x] Prove SQLite transactional rename of `resource_operations` to `legacy_resource_operations_v2` on a valid v2 database, including commit/reopen and rollback/reopen paths.
- [ ] Implement a separate test-only v2→v3 migration entry point; do not wire it into default initialization.
- [ ] Migrate v2 records transactionally into immutable archive + explicit quarantine records; do not infer v3 action attempts or invent resource sequences from legacy timestamps/UUIDs/correlation IDs.
- [ ] Verify preservation of every v2 row, ID, field, index/constraint requirement, Run record, idempotency record, transition journal entry, and Service instance identity.
- [ ] Test rollback at every migration boundary and prove the source v2 schema remains fully usable after failure.
- [ ] Test malformed/corrupt/partial v2 databases, foreign-key violations, duplicate IDs, missing metadata, and unknown enum values; fail closed without partial cutover.
- [ ] Test uncertain commit by reopening and inspecting schema version, archive/quarantine cardinality, and semantic digests.
- [ ] Test concurrent readers/writers and migration lock behavior.
- [ ] Verify migrated v3 database with full schema contract and semantic verifier.

**P3.4 Controlled cutover**
- [ ] Independent review of migration code, consumer inventory, and rollback evidence.
- [ ] Only after P3.1–P3.3 pass, wire migration into Service initialization behind an explicit schema/version gate.
- [ ] Retire or hard-disable v2 write APIs at the active Service boundary.
- [ ] Run the complete Service/recovery/lifecycle regression suite against the migrated database.
- [ ] Record the exact migration version, backup/rollback strategy, and compatibility behavior.

**P3 exit condition:** every Service read/write/lifecycle consumer has an explicit v3 or archive/quarantine contract; migration is atomic and reversible; no new v2 journal writes occur after cutover; old records remain preserved and auditable. **Current position: P3.1 tracked-file inventory, legacy typing, v3 read/recovery adapters, and version-specific startup assessment are complete. P3.2 has the writer-retirement, schema-dispatch, and Service request-handling contracts; the typed v2/v3 dispatcher is target-Windows verified (12 focused, 136 v2 regression, 159 v3/dispatcher regression). GetServiceStatus now recomputes the version-specific startup assessment on every request; its router integration awaits target-Windows verification. The reduced v3 harness lacks Run metadata, but the full-Service production v3 schema preserves it; only the production adapter may serve v3 status. The active database remains v2; v2→v3 migration, external API policy, production Service integration, and native trust gates remain open.**

#### P4 — Native Windows security enforcement (**BLOCKING RELEASE GATES**)

- [ ] Define and verify protected Service identity, service SID/account, executable/dependency integrity and private data ACLs.
- [ ] Implement and natively verify the accepted user/logon-session client boundary: explicit local Named Pipe DACL, remote-client rejection, token impersonation/inspection, session binding, guaranteed revert, Worker/AppContainer rejection, and hostile same-session confinement. Do not claim exact Host executable authentication.
- [ ] Verify actual Worker token and AppContainer identity/SID before any user-source import.
- [ ] Verify Job Object assignment while suspended, applied limits by read-back, child/breakaway behavior, timeout and termination.
- [ ] Verify exact handle inheritance and denial of unrelated Host/Service handles.
- [ ] Define and verify restrictive ACLs for runtime, workspace, TEMP/TMP, LOCALAPPDATA and every Worker-writable location.
- [!] Enforce hard per-run **and aggregate** storage limits covering every Worker-writable location; this remains an independent release blocker.
- [ ] Establish authenticated, resource-specific native evidence provider construction inside a protected Service boundary.
- [ ] Verify restart/recovery behavior for Worker, Job, anonymous IPC, AppContainer profile and Workspace; unsupported reconstruction must remain AMBIGUOUS.
- [ ] Run adversarial tests under the intended standard-user and supported Windows configurations.
- [ ] Record exact native evidence (OS build, identity/token, executable build, commands, results); mocked/unit tests do not close these gates.

**P4 exit condition:** each accepted native control has direct Windows evidence under the intended deployment identity and supported OS matrix. Until then, production Worker resume and arbitrary user source execution remain disabled.

#### P5 — End-to-end trusted prototype and controlled integration

- [ ] Complete P1 exit criteria and resolve the remaining Supervisor/Coordinator/ResourceFactory verification gaps.
- [ ] Build one explicit trusted-code run path through Coordinator → Worker owner → Supervisor → Dispatcher → Host RPC → trusted Evaluator.
- [ ] Prove the existing public `run_algorithm()` and legacy optimization route remain unchanged.
- [ ] Prove final Worker result validation and Host-side independent best-candidate re-evaluation.
- [ ] Exercise cancellation, timeout, Worker crash, EOF/broken pipe, setup rollback, partial cleanup, retry and lease retention end to end.
- [ ] Benchmark startup, IPC, serialization, evaluation throughput and representative network/algorithm workloads.
- [ ] Keep the trusted prototype distinct from arbitrary user-plugin execution and do not expose it as a production sandbox.

#### P6 — Production release qualification

- [ ] Complete all applicable P1–P5 exit criteria and threat checklist controls.
- [ ] Approve transport/resource caps and supported runtime/Windows matrix.
- [ ] Complete adversarial and recovery testing, including Service restart and concurrent operations.
- [ ] Complete user-facing consent, status, cancellation, failure and recovery UX.
- [ ] Document residual risks and obtain explicit product acceptance for any out-of-scope threats.
- [!] Keep arbitrary user-plugin execution disabled until hard-storage, Host-authentication, Service identity, ACL, Job/AppContainer and all other applicable release gates are independently verified.

### 0.4 Current work: why this is the next task

We are not implementing migration yet. We are first making the old and new data models coexist safely.

The v3 journal represents action attempts, exact resource incarnations, endpoint roles and per-resource sequences. The v2 journal represents a different operation lifecycle and does not contain enough information to safely reconstruct v3 action attempts or sequence history. Therefore:

1. The original v2 operation rows must be preserved unchanged in an immutable archive.
2. Unresolved legacy rows must remain visible in a separate quarantine ledger.
3. Recovery and lifecycle consumers must read both models without conflating them.
4. Only after all consumers are migrated or retired can v2 writers be disabled and a migration function implemented.
5. Only after migration, rollback, corruption, concurrency and uncertain-commit tests pass can Service initialization be switched.

The archive reader is the first verified read-compatibility step in P3.1. A separate legacy recovery reviewer has now been added: it reads the v2 archive and v3 quarantine in one SQLite snapshot, keeps v3 action attempts in their separate reviewer, and performs no writes. Its local verification is pending. Once verified, the next slice is the legacy typed-evidence adapter, followed by the remaining v2 consumer audit. No Python journal result authenticates native Windows state.

### 0.5 Change control for this living plan

This is a living plan, not a frozen contract. I may add, split, merge, reorder, defer, or remove checklist items when repository inspection, test results, a newly discovered dependency, or a security review justifies it.

For every material plan change, update this dashboard in the same commit as the implementation or design change and record:
- what changed;
- why it changed;
- which dependency, test result, risk, or design finding caused the change;
- whether phase status or the next action changed.

Do not delete completed evidence to make the plan shorter. If an item becomes obsolete, mark it **SUPERSEDED** and state what replaced it. If work is blocked, mark the blocker and its owner/exit condition rather than silently skipping it. Keep detailed test commands/results in the evidence log and summarize only the latest relevant evidence here.


---

## 1. Product objective and security boundary

WDS Optimizer is a Windows desktop engineering application for water-distribution-network optimization. It supports built-in optimization algorithms and is being extended to support user-supplied Python algorithms through Algorithm API v2.

The Worker architecture must let an algorithm interact with the optimization problem through a narrow public API without giving it direct access to trusted Host implementation objects.

The central boundary is:

- **Host owns trusted engineering execution:** WNTR/EPANET integration, hydraulic simulation, the real Evaluator, authoritative evaluation state, application state, GUI, and final result validation.
- **Worker owns algorithm execution:** algorithm lifecycle, algorithm-local state, and calls through a Remote Evaluator façade.
- **Supervisor owns process lifecycle:** Worker launch, IPC endpoints, timeouts, process/Job handles, termination, exit confirmation, and cleanup coordination.
- **Bootstrap is trusted Worker startup code:** it validates startup parameters and runtime prerequisites before any plugin source can be imported.
- **Plugin code is untrusted input at the Host boundary:** it is never imported or executed in the Host process.

The intended data path is:

`User algorithm → Worker → versioned IPC → Host RPC adapter → Host Evaluator → hydraulic backend`

The Worker never receives the real Evaluator, WNTR model, solver/backend objects, GUI objects, Host callbacks, internal caches, or privileged Service handles.

### 1.1 What the first prototype is—and is not

Stage A is a **trusted-code real-subprocess prototype**. It proves package separation, process startup, IPC, RPC, and lifecycle mechanics using repository-authored or otherwise trusted test algorithms.

Stage A is not a security sandbox for arbitrary user code. It must not be exposed as a production plugin execution route and must not silently fall back to in-process execution.

AppContainer, Job Object enforcement, ACLs, hard storage isolation, and any claimed network restriction require separate native evidence before arbitrary user-plugin execution can be enabled.

---

## 2. Accepted architectural decisions

The following decisions are the baseline for implementation. Reopen them only when repository inspection or a concrete test demonstrates a contradiction.

### 2.1 Host and Worker ownership

1. Host constructs the trusted problem using the existing problem-building path.
2. Host creates exactly one real API v2 Evaluator for a run using the existing internal evaluator construction path (`api._build_evaluator()`).
3. Host retains ownership of the Evaluator and its private runtime, hydraulic backend, cache, and counters.
4. Worker receives only serializable public DTOs and a Remote Evaluator façade.
5. The Remote Evaluator implements the API v2 surface over IPC. Its `close()` closes only the local façade; it never closes Host resources.
6. Host closes the real Evaluator only after the Worker has exited or been confirmed terminated and no Host evaluation operation remains active.
7. Host independently validates the Worker result and re-evaluates the reported best candidate through the trusted Evaluator.

### 2.2 API v2 and legacy compatibility

- The public API v2 model behavior remains unchanged.
- The current public optimization route still uses the legacy experiment runner; it must not be silently rerouted as part of the prototype.
- The prototype has a dedicated explicit trusted-test entry point.
- No in-process fallback is permitted.
- Worker imports must not transitively import `wds_optimizer.api`, Streamlit, GUI modules, WNTR, hydraulic backends, or the real Host Evaluator.
- The top-level `wds_optimizer/__init__.py` import behavior must be accounted for. Importing a submodule does not automatically imply an isolated package import.

### 2.3 Runtime

- Use a fixed, product-controlled CPython executable and trusted bootstrap.
- The initial candidate is the selected embeddable CPython runtime, subject to actual compatibility evidence.
- Launch the interpreter with isolated startup settings appropriate to the chosen runtime. Do not assume CPython flags have identical behavior in a frozen executable.
- Use explicit controlled import paths. Do not depend on the current working directory, user site-packages, arbitrary environment paths, or plugin-controlled paths.
- NumPy and every required native extension/DLL must be proven to load from the curated Worker layout.
- Keep Host and Worker packaging/dependency collection separate. Do not collect WNTR, Streamlit, Plotly, or unrelated Host dependencies into the Worker.

### 2.4 IPC and process launch

The eventual Stage A Windows subprocess prototype uses two unidirectional anonymous pipes:

- Host → Worker: Host owns the write endpoint; Worker inherits the read endpoint.
- Worker → Host: Worker inherits the write endpoint; Host owns the read endpoint.

Only the two Worker endpoints may be inherited. The launcher passes exactly those endpoints through an explicit Windows handle-inheritance list. The numeric handle values are passed to the fixed trusted bootstrap as decimal command-line arguments; inheritance alone does not tell the child their values.

Do not use stdout/stderr or environment variables as the IPC transport.

The bootstrap validates the arguments and pipe handles before normal protocol traffic. It rejects missing, malformed, out-of-range, zero, invalid, non-pipe, or identical handle values. Directional handshake tests must fail closed.

The Host sends a fixed 22-byte preamble before normal messages:

- 4 bytes: ASCII `WDSW`
- 2 bytes: unsigned big-endian bootstrap protocol version (initially 1)
- 16 bytes: raw UUIDv4 run ID

The Worker validates the preamble and sends `hello` as its first normal message. The Host verifies the run ID and protocol/build compatibility before initialization.

The preamble correlates a run; it is not authentication. The Worker is not trusted merely because it knows the run ID.

### 2.5 Message envelope and framing

The target envelope is:

- `protocol_version`
- `run_id`
- per-direction `sequence`
- unique `message_id`
- `correlation_id` (nullable where explicitly allowed)
- `type`
- `payload`

Requirements:

- Strict UTF-8 and JSON parsing.
- Four-byte length prefix and a documented maximum frame size.
- Reject duplicate JSON keys, non-finite JSON numbers, unknown fields, invalid types, unsupported versions, wrong direction, invalid sequence, duplicate/replayed IDs, invalid correlation, and illegal message order.
- Every payload has an exact schema; unknown keys are rejected.
- One in-flight evaluation batch per run in the first prototype.
- One serialized writer per direction. Frames must never interleave.
- EOF, broken pipe, or process exit without a valid terminal message is a supervisor-level transport/forced-termination outcome, not a fabricated protocol error.

The current `sandbox/protocol.py` provides bounded length-prefixed JSON framing, duplicate-key rejection, non-finite-number rejection, the run-scoped envelope, the closed A2.2 application message registry, DTO validation, session-wide sequencing/replay/correlation enforcement, and fail-closed state transitions. The developer reported successful Windows verification of the A2.2 focused test groups at commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`; the evidence is recorded in section 7.3.

### 2.6 Evaluator RPC semantics

- Wire candidate arrays are candidate-major. The Host adapter maps them to the existing API v2 population matrix orientation `[NVar, NPopulation]`.
- Preserve candidate order and return exactly one result per accepted candidate on success.
- For `return_hydraulics=false`, Host calls `Evaluator.evaluate_population()`.
- For `return_hydraulics=true`, exactly one candidate is allowed and Host calls `Evaluator.evaluate(candidate, return_hydraulics=True)`.
- The population method does not accept a `return_hydraulics` parameter.
- Validate a complete request before starting evaluation; do not return partial population results.
- The Host Evaluator checks cancellation before a population and between candidates, but cannot interrupt a hydraulic solve already in progress.
- Worker-supplied diagnostics contain only `algorithm_specific`. Host supplies authoritative `nfe`, `n_sim`, and elapsed runtime.
- The Host validates the final result and independently evaluates the best candidate.

### 2.7 Serialization rules

- Public API v2 model semantics must not be silently changed to fit transport constraints.
- `EvaluationResult.feasible` must equal `(violation == 0)`.
- Nonconverged result values must satisfy the exact model invariants, including `+inf` cost, `INVALID_VIOLATION`, and absent hydraulic arrays.
- JSON cannot represent infinity. Encode positive infinity as `null` only in explicitly permitted nonconverged cost and convergence-history cost fields; reconstruct and validate it on the receiving side.
- Do not permit null cost for a converged result or arbitrary nonconverged violation values.
- Transport caps for frame size, candidate count, dimensions, metadata, diagnostics, strings, nesting, and integer magnitude are new Worker transport-profile restrictions. They are not existing `AlgorithmConfig` model guarantees. Select, document, test, and approve them before freezing the protocol.

### 2.8 Static plugin metadata and source lifecycle

- Host reads one immutable source snapshot and hashes the exact original bytes with SHA-256.
- Host statically parses API v2 metadata without importing or executing plugin code.
- Require exactly one direct module-level simple assignment to `ALGORITHM_META`; reject duplicate, nested, dynamic, or non-literal bindings according to the agreed parser rules.
- Use `ast.literal_eval()` on the assignment value, then the API v2 metadata validator.
- Worker independently verifies source size, digest, strict UTF-8 decoding (with only the explicitly accepted BOM behavior), and normalized metadata before import.
- Source is transferred over IPC, never placed on the command line.
- Worker imports source only after the explicit execute transition.
- The existing legacy `plugin_metadata.parse_plugin_metadata()` is an API v1 parser; it is not a substitute for the API v2 extraction path.

### 2.9 Cancellation, terminal arbitration, and cleanup

Host and Worker each use one serialized writer for their outgoing direction.

For each accepted `evaluate_batch`, Host records one outstanding request and commits exactly one correlated `evaluation_result` while the pipe remains usable.

The batch-response reservation and Host cancellation decision share one arbitration lock:

- If response reservation wins, the complete response frame is written first; a later `cancel` follows.
- If cancellation wins before response reservation, Host writes `cancel` and then the one matching `evaluation_result(status="cancelled", results=[])`.
- Worker processes `cancel` and sets its cancellation state, but keeps the corresponding RPC pending until the correlated batch response arrives. A cancelled batch response resolves the RPC; it is not the run's terminal message.
- Once frame writing begins, finish that frame as the same frame. A broken pipe is a transport failure, not a reason to replace the response.
- Worker terminal arbitration is atomic: exactly one of `complete`, `cancelled`, or `failure` may be committed.
- If Worker processes cancellation before terminal commitment, cancellation wins. If terminal commitment wins first, a later cancellation request is recorded as ineffective and must not rewrite the outcome.
- If Worker ignores cancellation, Supervisor enforces the configured grace/deadline, terminates the Job/process, and confirms process exit. Without a received terminal message, report forced termination, not a fabricated `cancelled` or `complete`.

Ownership and cleanup:

- Host owns the real Evaluator.
- Worker owns only its remote façade and inherited pipe endpoints.
- Supervisor owns process/thread/Job handles and Host-side pipe endpoints.
- Host serializes access to its single real Evaluator operation.
- Close the real Evaluator only after Worker exit/confirmed termination and completion of any active Host evaluation.
- Close pipe endpoints and run resources only after their owners have stopped using them.
- Retain the Worker lease until process exit, active Host evaluation completion, handle closure, and run/profile/workspace cleanup are confirmed.
- If cleanup is uncertain, retain the lease and report the sandbox unavailable; do not reuse the run slot.

A hydraulic solve already executing in Host cannot be interrupted by Worker termination. A separate Host-side solve timeout/recovery policy is required before production.

---

## 3. Threat model and protection policy

The existing `p2-threat-protection-checklist.md` remains the detailed threat register. Its status vocabulary is authoritative: PROPOSED, ACCEPTED, IMPLEMENTATION REQUIRED, IMPLEMENTED — NOT VERIFIED, VERIFIED, and OUT OF SCOPE.

Do not mark a threat VERIFIED merely because a related class, Windows API call, or unit test exists. Record the acceptance test, environment, exact command, result, and relevant build/runtime identity.

### 3.1 Threat areas to track

The threat register includes, among others:

- T1: plugin crash or Host unresponsiveness.
- T2: access to trusted Evaluator/Solver/internal objects.
- T3: modification of trusted WDS assets.
- T4: cross-run private data access.
- T5: forged or invalid data sent to Host.
- T6: execution continuing after cancellation/completion.
- T7: CPU/memory exhaustion.
- T8: disk exhaustion and storage impact.
- T9: network access.
- T10: personal-file access.
- T11: excessive child processes/threads.
- T12: incomplete cleanup and orphaned resources.
- T13: IPC/Supervisor identity or trust-boundary spoofing.
- T14: malformed/oversized IPC and resource exhaustion.
- T15: path traversal, links, or reparse-point escape.

The exact accepted scope and required protection for each threat must remain aligned with the detailed checklist. Do not silently convert every proposed threat into a product promise.

### 3.2 Resource controls

- CPU time, memory, process count, and wall-clock controls are to be implemented and verified through the appropriate Windows Job Object mechanisms where accepted.
- A configured limit is not evidence of enforcement. Read back the applied configuration and test actual behavior under the intended Worker token/runtime.
- Thread and handle counts are not automatically hard-bounded by the basic Job limits; document residual exposure and decide whether additional controls are required.
- A Worker process limit of one does not by itself prove that no child process can be created; test the actual Job policy and breakaway behavior.

### 3.3 Filesystem and hard-disk isolation

**Hard per-run and aggregate storage isolation remains an independent production release gate.**

The existing service contract explores a restricted resource-broker design and a dedicated fixed-capacity NTFS volume with per-run identities/quotas as a candidate. It is not a verified solution and must remain subject to native feasibility evidence.

A hard disk limit may not be claimed until all Worker-writable locations are covered, including Workspace, TEMP/TMP, LOCALAPPDATA, working directories, runtime-generated files, and any other writable path.

Soft monitoring, periodic cleanup, or a disk-full recovery handler are not substitutes for a required hard limit.

No disk, VHD, quota, volume, or destructive filesystem experiment is authorized by this roadmap. Such experiments require a separate explicit plan and authorization.

### 3.4 Network policy

Do not claim network denial merely because the product is expected to work offline or because the Worker does not intentionally use networking. If network denial becomes an accepted product requirement, define the threat, enforcement boundary, and native tests before claiming it.

### 3.5 User personal files

The existing threat checklist records a distinction between protecting WDS trusted assets/private runs and promising protection for every personal file belonging to the interactive OS user. Preserve that boundary unless a product decision explicitly changes it.

---

## 4. Staged implementation roadmap

The work is deliberately ordered to avoid building the entire security stack before the basic Worker architecture is useful.

### Stage A — Trusted-code real-subprocess prototype

**Purpose:** prove the separate-process architecture and the API v2 Worker execution path using trusted test code only.

#### A0. Contract and baseline

- Keep this master plan, service contract, threat checklist, and API v2 contracts mutually consistent.
- Inspect the current repository and record baseline tests/branch state before implementation.
- Keep changes on `work/p2-windows-sandbox`; no per-change branch creation and no merge to `main`.

**Acceptance evidence:** documented baseline, clean/understood worktree, no legacy route changes.

#### A1. Worker Runtime and Trusted Bootstrap

- Audit the actual import graph starting at `wds_optimizer/__init__.py` and API v2 modules.
- Create a curated Worker package boundary that avoids Host-only dependencies.
- Implement a fixed trusted bootstrap and explicit controlled import paths.
- Evaluate the embeddable CPython candidate and prove required standard-library imports.
- Prove NumPy import and native DLL closure, or record the precise blocker and smallest viable alternative.
- Keep Host and Worker packaging separate; add a separate Worker spec only if justified.
- Add import-boundary, bootstrap, controlled-path, missing-runtime, and real-subprocess tests.
- Do not implement IPC, plugin import, algorithm execution, or native isolation in this phase.

**Acceptance evidence:** real subprocess starts with the selected interpreter; import audit proves no Host-only modules are loaded; runtime/dependency evidence is recorded.

#### A2. IPC transport and Windows handle launch

- Implement the two anonymous pipes and explicit child-handle inheritance list.
- Pass numeric inherited handle values only to the fixed bootstrap.
- Validate handles and pipe directions.
- Implement the 22-byte run-ID preamble and first-message hello handshake.
- Implement bounded framing and strict UTF-8/JSON parsing.
- Add exact envelope, message schemas, sequence, correlation, direction, and state-machine validation.
- Select and document transport caps as a separate profile.

**Acceptance evidence:** real subprocess bidirectional tests, invalid-handle/handshake tests, framing/schema negative tests, EOF and broken-pipe behavior. These tests prove Stage A mechanics, not AppContainer isolation.

#### A3. Host Evaluator RPC adapter and Worker Remote Evaluator

- Create one Host-owned real Evaluator per run.
- Implement the narrow Host RPC adapter and Worker Remote Evaluator façade.
- Implement candidate-major wire vectors and matrix orientation conversion.
- Implement the single-candidate hydraulics rule.
- Enforce one in-flight batch and exact response correlation.
- Keep Host counters authoritative.

**Acceptance evidence:** real subprocess tests for single and batch evaluations, ordering, orientation, cache/counter behavior, invalid inputs, hydraulics, and evaluator ownership.

#### A4. Static metadata, source snapshot, and plugin lifecycle

- Implement API v2 static AST metadata extraction on the exact source snapshot.
- Hash source bytes and validate digest/size on Worker.
- Compare normalized metadata independently on Host and Worker.
- Import source only after the explicit execute message.
- Map import/entrypoint/runtime failures to deterministic bounded failure codes.
- Do not import source in Host.

**Acceptance evidence:** tests prove dynamic metadata is rejected without execution; source tampering, invalid encoding, digest mismatch, metadata mismatch, missing entrypoint, and import-time failures are contained in Worker.

#### A5. Cancellation, terminal arbitration, and cleanup

- Implement the shared Host batch-response/cancellation arbitration.
- Implement Worker cancellation processing and one terminal arbiter.
- Add bounded cancellation grace/deadline and forced termination.
- Confirm process exit before releasing handles or Worker lease.
- Add Host-side active-evaluation tracking and evaluator close ordering.
- Specify a Host hydraulic-solve timeout/recovery policy before production use.

**Acceptance evidence:** deterministic state/race tests plus real subprocess tests for cancellation at every boundary, ignored cancellation, Worker crash, timeout, pipe failure, cleanup, and no duplicate terminal.

#### A6. End-to-end trusted prototype

- Run one repository-authored test algorithm through the dedicated prototype entry point.
- Use a representative test network and real Host Evaluator.
- Verify Host-side final candidate re-evaluation.
- Verify legacy optimization route remains unchanged.
- Benchmark basic startup, import, serialization, IPC, evaluation throughput, and end-to-end wall time.
- Document limitations and do not expose arbitrary user plugins.

**Acceptance evidence:** reproducible integration command and recorded output; no silent in-process fallback; no claims of native security isolation.

### Stage B — Native Windows isolation and enforcement

**Purpose:** establish actual Windows security enforcement before arbitrary user code is enabled.

#### B1. AppContainer identity and token

- Create/configure the intended AppContainer identity.
- Verify the actual Worker token and AppContainer SID before user source import.
- Verify effective access, not merely requested configuration.
- Fail closed if token creation, assignment, or read-back fails.

#### B2. Job Object enforcement

- Assign the Worker to the Job while suspended and before resuming trusted bootstrap/user source.
- Apply and read back accepted process, memory, CPU/time, and kill-on-close policies.
- Test child-process behavior, breakaway behavior, timeout, termination, and cleanup.
- Confirm process exit after termination.

#### B3. Handle and IPC isolation

- Prove only the intended IPC handles are inherited.
- Verify unrelated Host handles are not exposed.
- Verify the Worker cannot access management/service IPC or privileged handles.
- Test malformed IPC, endpoint closure, and process-exit behavior on the packaged runtime.

#### B4. ACL and filesystem access

- Define protected runtime, workspace, temporary, and product-data locations.
- Verify effective ACL behavior under the actual Worker identity.
- Test denial of Host binaries/configuration, other run data, and protected paths.
- Test standard-user startup and fail-closed behavior.

#### B5. Runtime/package closure

- Run the curated Worker package under the real AppContainer/Job configuration.
- Prove Python, NumPy, native extensions, and required DLLs load without broadening access.
- Test on the supported Windows editions/builds and standard-user configuration.

**Stage B acceptance:** native tests on the intended Windows environment prove the actual token, Job membership/configuration, handle inheritance, ACL behavior, process limits, termination, and package closure. Mocks and generic subprocess tests are not native enforcement evidence.

### Stage C — Production release gates

Do not enable arbitrary user-plugin execution until all applicable gates pass:

1. All accepted threat controls have implementation and evidence.
2. Worker runtime and dependency closure are verified for the supported Windows/Python matrix.
3. All plugin execution entry points go through the Supervisor.
4. A second run is rejected with a deterministic `WORKER_BUSY` outcome if the product policy allows only one active Worker.
5. There is no silent in-process fallback.
6. Host validates every Worker result and re-evaluates the best candidate.
7. Cancellation, timeout, crash, cleanup, and recovery behavior are tested.
8. Transport and resource caps are approved, documented, and benchmarked.
9. Performance is benchmarked on small and large networks and representative GA, PSO, DE, and SADE workloads.
10. Hard per-run and aggregate disk isolation is independently verified if retained as a mandatory product requirement. If it is unproven, arbitrary user-plugin execution remains disabled under that policy.
11. Network restrictions are claimed only if they are an accepted requirement and independently verified.
12. User-facing consent, failure, cancellation, and recovery behavior is complete.
13. Release documentation accurately distinguishes verified controls from residual risks.

---

## 5. Required test and evidence discipline

Every control must have a test or a documented reason why it requires native/manual evidence.

### 5.1 Test layers

| Layer | What it can establish | What it cannot establish alone |
|---|---|---|
| Unit tests | Input validation, schemas, state machines, mapping, deterministic error handling | Windows kernel enforcement |
| Package/import tests | Curated import closure in the tested interpreter | AppContainer/ACL enforcement |
| Real subprocess tests | Process boundary, IPC behavior, crashes, EOF, basic lifecycle | Native security token/Job/ACL guarantees |
| Win32 integration tests | Actual handle inheritance, Job, token, ACL behavior in the tested environment | Universal support across untested Windows configurations |
| Packaged-runtime tests | Dependency/DLL closure and behavior of the shipped Worker | Untested OS editions or configurations |
| Adversarial tests | Specific tested hostile inputs and bypass attempts | Absence of all possible vulnerabilities |

### 5.2 Evidence record

For each security acceptance test, record:

- Threat/control ID.
- Test name and exact command.
- Repository commit SHA.
- Windows edition/build and architecture.
- Python/Worker runtime identity and package build.
- Whether the test was elevated or standard-user.
- Exact result, exit code, and relevant output.
- Any skipped test and why it was skipped.
- Status: IMPLEMENTED — NOT VERIFIED or VERIFIED.

Never mark a native control VERIFIED from a mocked test.

### 5.3 Execution and approval workflow

- Design and code changes may be prepared without asking the user to approve every small architectural decision.
- Before a test that executes code, changes the OS, requires elevation, creates/deletes system resources, modifies ACLs, or performs native experiments, present the exact command, expected effects, risks, and cleanup. Obtain explicit user approval for that test/action.
- Routine repository unit tests may be run in the development environment when available; report exact commands and results.
- Do not run destructive filesystem, VHD, quota, disk, account, service-installation, or privileged experiments without a separate explicit authorization.
- Do not commit, push, merge, or alter the default branch without explicit authorization.
- Keep work on `work/p2-windows-sandbox` unless the user changes that instruction.

---

## 6. Current repository artifacts and their roles

| Artifact | Role |
|---|---|
| `docs/development/p2-sandbox-master-plan.md` | This master architecture contract and implementation roadmap |
| `docs/development/p2-sandbox-service-contract.md` | Restricted privileged resource-broker/service candidate and hard storage-isolation contract |\n| `docs/development/p2-ipc-protocol-contract.md` | Run-scoped IPC preamble, initial handshake, A2.2 message registry, session sequencing/correlation, and state-machine contract |
| `docs/development/p2-threat-protection-checklist.md` | Threat register, protection status vocabulary, and acceptance criteria |
| `src/wds_optimizer/algorithm_api/` | Public API v2 models, metadata, evaluator, runner, and related contracts |
| `src/wds_optimizer/algorithm_api/sandbox/` | Existing sandbox framing, launcher, policy, and lifecycle foundations; inspect before extending |
| `WDS_Optimizer.spec` | Existing Host packaging specification; do not contaminate it with Worker-only packaging |

This master plan supplements the detailed service and threat documents; it does not silently replace their specific requirements. If two documents conflict, stop and reconcile the conflict explicitly rather than choosing whichever requirement is easier.

---

## 7. Historical implementation and verification log

> This section is retained as the chronological record of implementation slices and developer-reported evidence. Its older status statements and next-action notes are point-in-time history; use Section 0 for the current phase, checklist, blockers, and next action.

## 7. Current execution status and implementation history

### 7.1 Verified repository test results

The following results were reported by the developer after pulling the corresponding commits on the Windows development machine:

| Repository state | Command group | Result |
|---|---|---|
| `a4783cea55bdcf537cd5fc0c39006262af633043` | Windows process, pipes, and IPC tests | 64 passed |
| `a4783cea55bdcf537cd5fc0c39006262af633043` | Foundation, bootstrap, runtime builder, and manifest tests | 64 passed |
| `8ae05911231e65b9494a7296d44dc0b14c355c9a` | Windows run-scoped subprocess handshake and regression group | 2 + 131 passed |
| `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2` | Protocol session, IPC, and Windows process tests | 90 passed in 3.31s |
| `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2` | Windows pipes and real-subprocess protocol tests | 5 passed in 2.15s |
| `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2` | API v2 metadata/models, plugin metadata, sandbox foundation, bootstrap, runtime builder, and manifest regression group | 231 passed in 11.83s |
| `fcb595fecdf81dff4aef1269a09819a9745bee34` | A3.1 Evaluator RPC/Protocol Session tests | 30 passed in 1.19s |
| `fcb595fecdf81dff4aef1269a09819a9745bee34` | Worker Runtime builder/manifest/bootstrap tests | 28 passed in 2.82s |
| `fcb595fecdf81dff4aef1269a09819a9745bee34` | IPC, Windows process, Windows pipes, and foundation regression tests | 108 passed in 1.83s |

At commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`, the developer reported **326 passed, 0 failed** across the three A2.2 command groups (90 + 5 + 231). The Windows pipe group includes the actual fixed-bootstrap subprocess control exchange and its negative cases. These results establish the tested protocol, DTO validation, runtime regression, and Windows subprocess behavior only; they do not establish native AppContainer, Job Object enforcement, ACL, hard-storage, network, or production isolation. The results are developer-reported; this repository document does not imply an independent rerun by CI.

### 7.2 A2.1 run-scoped handshake implementation status

**Initial handshake status: VERIFIED for the tested Windows development environment** at commit `8ae05911231e65b9494a7296d44dc0b14c355c9a`. The developer ran the Windows-only fixed-bootstrap subprocess test (2 passed) and the stated regression group (131 passed). The native subprocess case exercises actual inherited anonymous-pipe endpoints, the 22-byte run preamble, and the correlated run-scoped hello/ready handshake. This verifies the tested Stage A transport path, not Windows security isolation.

### 7.3 A2.2 session, schema, and subprocess control exchange

**A2.2 focused verification: PASS on the developer's Windows 10 Pro x64 environment** at commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`.

The developer reported the following exact commands and results:

```powershell
pytest tests/test_algorithm_api_sandbox_protocol_session.py tests/test_algorithm_api_sandbox_ipc.py tests/test_algorithm_api_sandbox_windows_process.py -q
# 90 passed in 3.31s

pytest tests/test_algorithm_api_sandbox_windows_pipes.py -q
# 5 passed in 2.15s

pytest tests/test_algorithm_api_metadata.py tests/test_algorithm_api_models.py tests/test_algorithm_api_plugin_metadata.py tests/test_algorithm_api_sandbox_foundation.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py -q
# 231 passed in 11.83s
```

Total: **326 passed, 0 failed**. The second group includes real Windows pipe/subprocess protocol tests, including the initialize → source verification → execute-authorization control exchange and negative cases present in the suite. No supplied plugin source is imported or executed by this self-check.

This evidence supports the following limited status:

- A2.1 run-scoped pipe handshake: **VERIFIED for the tested Windows environment**.
- A2.2 protocol registry, session sequencing/correlation/state validation, DTO validation, provisional profile validation, and tested trusted-bootstrap subprocess control exchange: **VERIFIED for the test cases and environment recorded above**.
- Transport profile values: **PROVISIONAL — NOT APPROVED** pending representative payload measurement and product-level approval.
- Additional adversarial broken-pipe/replay coverage and integration with the full Host Supervisor/RPC adapter: **OUTSTANDING**.
- A3.1 Host Evaluator RPC adapter and Worker Remote Evaluator façade: **VERIFIED for the reported Windows test groups** at `fcb595fecdf81dff4aef1269a09819a9745bee34` (166 passed across the three focused command groups). This verifies in-memory RPC behavior and regressions, not real subprocess RPC.
- A3.2 fixed-bootstrap real Windows subprocess RPC test path: **IMPLEMENTED — NOT YET VERIFIED**; the new test requires the pinned CPython/Windows x64 NumPy wheel to build the isolated runtime. Full Supervisor integration and cancellation arbitration remain outstanding.
- Plugin import/dispatch, end-to-end algorithm run, and A4 lifecycle: **NOT IMPLEMENTED / OUTSTANDING**.

The results do not prove AppContainer, Job Object resource enforcement, ACL, network denial, filesystem isolation, hard per-run or aggregate disk limits, or arbitrary user-code isolation. Do not enable plugin dispatch.

### 7.4 Immediate next action

1. Review the exact API v2 DTO mapping and transport-profile limits against representative real network payloads; do not freeze caps based only on passing unit tests.
2. Add further negative subprocess coverage for broken pipes and failures after initialization/source verification, including Supervisor-observed transport failure and cleanup behavior.
3. Run the new A3.2 real trusted-bootstrap subprocess RPC test on Windows; then integrate the adapter with the per-run Supervisor/evaluator factory, implement cancellation during evaluation, and verify deterministic ownership/cleanup.
4. Keep source import and algorithm dispatch disabled until A4 and all applicable security release gates are complete.
5. Keep all work on `work/p2-windows-sandbox`; do not create a per-change branch or merge to `main`.

**Definition of done for the overall sandbox:** all applicable Stage A, B, and C acceptance gates have evidence; arbitrary user-plugin execution remains disabled until the required gates are actually verified.


### 7.5 A3.1 implementation slice

The initial Host Evaluator RPC layer has been added on `work/p2-windows-sandbox`:

- `sandbox/evaluator_rpc.py`: Host-only Evaluator adapter; excluded from the Worker runtime.
- `sandbox/remote_evaluator.py` and `sandbox/evaluator_rpc_dto.py`: Worker-side façade and pure DTO conversion; these are the only new RPC modules added to the curated Worker runtime.
- `evaluation_result` now carries Host-authoritative cumulative `nfe` and `n_sim`; the protocol enforces safe integer bounds, `n_sim <= nfe`, and monotonic counters.
- Candidate-major wire DTOs are converted to/from the API v2 population orientation `[NVar, NPopulation]`; results preserve candidate order.
- Hydraulic data is returned only for a single candidate; pressure arrays are checked against junction count and velocity arrays against pipe count.
- The Worker runtime allowlist and manifest fixtures include the façade module.
- New tests cover in-memory request/response flow, ordering/orientation, hydraulics, counters, DTO conversion, and adapter ownership.

**Status: VERIFIED for the reported Windows test groups** at `fcb595fecdf81dff4aef1269a09819a9745bee34`: 30 RPC/protocol tests, 28 runtime/bootstrap tests, and 108 IPC/process/pipes/foundation tests passed (166 total). This does not establish real subprocess RPC or full Supervisor integration. User plugin import and dispatch remain disabled.


### 7.6 A3.2 initial real-subprocess RPC test path

A fixed trusted-bootstrap test mode and Windows integration test have now been added:

- worker_bootstrap.py --rpc-self-check verifies and activates the curated Worker runtime, accepts the versioned initialize/source-snapshot/execute control sequence, and exercises the actual WorkerRemoteEvaluator over the inherited anonymous pipes.
- The Worker performs one population evaluation and one single-candidate hydraulic evaluation through RPC, then sends a protocol-validated terminal result. The source snapshot is used only for protocol/hash verification; it is never imported or executed.
- tests/test_algorithm_api_sandbox_windows_rpc.py launches the fixed bootstrap as a real Windows subprocess and serves both requests with the Host-only HostEvaluatorRpcAdapter and a deterministic repository-owned fake Evaluator. It checks matrix orientation, ordering, hydraulic dimensions, Host counters, terminal completion, and process exit.
- The integration test builds a fresh curated runtime with the exact pinned NumPy wheel for the active CPython version. It skips with an explicit reason if that wheel is not available in .worker-runtime-input or WDS_NUMPY_WHEEL.

**Status: VERIFIED on the developer's Windows environment at commit d722f78800f7bd9ba82ef3ec2c3445e379257819.** The developer reported:

```powershell
pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
# 1 passed in 18.48s
```

This verifies the fixed trusted-bootstrap real-subprocess RPC path, including runtime/NumPy preflight, inherited-pipe handshake, population and single-candidate evaluation, Host counter/result checks, terminal completion, and Worker exit. It is not an end-to-end user algorithm execution and not a native AppContainer/ACL/storage-isolation test. Full Supervisor integration and cancellation remained outstanding at that commit. Plugin source import and dispatch remain disabled.




### 7.8 A3.3 Worker-side asynchronous cancellation reception — initial slice

The Worker Remote Evaluator now has a single-reader control channel:

- `start_control_reader()` starts one dedicated daemon reader for the Host-to-Worker endpoint. The first evaluation call also starts it automatically.
- The reader is the sole consumer of Host-to-Worker messages after it starts. It validates each frame through the existing `ProtocolSession`, records an asynchronous `cancel` signal, and queues correlated `evaluation_result` messages for the synchronous Evaluator façade.
- `is_cancelled()` and `check_cancelled()` expose the run cancellation signal. `check_cancelled()` is suitable as the `AlgorithmContext.cancellation_check` callback.
- If cancellation arrives during an evaluation request, the reader consumes both the `cancel` control message and the matching cancelled evaluation response. The outstanding RPC is therefore resolved before `OptimizationCancelled` is raised.
- Unexpected inbound messages, EOF, malformed frames, and reader failures are surfaced as transport/protocol failures; they are not converted into successful cancellation or fabricated terminal messages.
- After receiving the Worker terminal message, the Host/Supervisor closes its Host-to-Worker write endpoint. This EOF is the reader's orderly end-of-run signal; `close()` then releases Worker-side state, while bootstrap retains ownership of the endpoint bundle and performs final idempotent cleanup. The Windows subprocess RPC test now exercises this shutdown ordering.

Focused tests were added for cancellation while algorithm code is between evaluator calls and cancellation during an outstanding RPC.

**Status: VERIFIED for the reported Windows development environment** at commit `acffb117deade3bd476b5f0eb5c556ccc0660d42`. The developer reported `pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q` → **2 passed in 31.58s**, and `pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q` → **35 passed in 0.62s**. This verifies the fixed trusted-bootstrap normal RPC and cooperative cancellation test paths, plus the focused Host/Worker cancellation and protocol cases. The tests do not import or execute the supplied source snapshot. It does not verify production algorithm cancellation wiring, the per-run Supervisor, wall-clock timeout enforcement, forced Job termination, crash/EOF recovery, or native security isolation.



Next sequence:

1. Run the focused Worker/Host cancellation and ProtocolSession tests on Windows.
2. Run the real Windows subprocess RPC regression.
3. Real subprocess cooperative cancellation test: VERIFIED at `acffb117deade3bd476b5f0eb5c556ccc0660d42` (2 Windows RPC tests passed, including cancellation).
4. Integrate the Remote Evaluator cancellation callback with the per-run Supervisor and AlgorithmContext when the trusted prototype entry point is implemented.
5. Keep plugin source import/dispatch disabled until A4 and all applicable native security release gates are complete.
### 7.7 A3.3 Host-side cancellation arbitration — first implementation slice

The Host Evaluator RPC adapter now has a run-scoped cancellation signal and per-batch response/cancellation arbitration:

- `HostEvaluationControl` is intended to be created before the Host Evaluator; its `is_cancelled` method is passed to the Evaluator as its `cancellation_check` callback.
- `HostEvaluatorRpcAdapter.request_cancel()` sets the shared cancellation signal and arbitrates cancellation against the active batch response.
- If cancellation wins before response reservation, Host writes `cancel` followed by the matching `evaluation_result(status="cancelled", results=[])`.
- If response reservation wins, Host completes the correlated `evaluation_result` write before sending `cancel`.
- Arbitration state is per batch, so ordinary successful evaluation batches do not prevent subsequent batches.
- Unsolicited `OptimizationCancelled` exceptions are propagated unless the Host cancellation signal is actually set.
- Focused tests cover cancellation winning during an evaluation, response reservation winning before a later cancel, and idempotent cancellation signaling.

**Status: IMPLEMENTED — NOT YET VERIFIED.** The new adapter changes and tests have not yet been run on the developer's Windows environment. This slice does not yet provide the complete Worker-side asynchronous cancellation reader, terminal cancellation arbitration for a running algorithm, or the per-run Supervisor. Do not treat A3.3 as complete until those pieces and lifecycle/cleanup tests pass.

Next implementation sequence:

1. Verify the Host adapter cancellation tests and existing two-batch Windows subprocess RPC regression.
2. Implement the Worker-side control-message handling so cancellation is observed even when the algorithm is not currently waiting for an evaluation response.
3. Add a per-run Supervisor that owns the Worker process, protocol session, Host Evaluator, RPC loop, wall-clock deadline, terminal result, and cleanup ordering.
4. Add real-subprocess tests for cooperative cancellation, timeout, Worker crash/EOF, forced Job termination, and cleanup failure. Never fabricate a terminal protocol message after transport failure.
5. Keep the production Worker suspended/inactive until the independent ACL and hard-storage gates are verified. No plugin dispatch is enabled by this work.


### 7.9 A3.3 real Windows subprocess cancellation test path

The fixed trusted bootstrap now has a dedicated --rpc-cancel-self-check mode and the Windows RPC test suite includes a real inherited-anonymous-pipe cancellation case:

- Host and Worker complete the ordinary run-scoped handshake, initialize, source-snapshot verification, and fixed execute authorization.
- Worker sends one real evaluate_batch request through WorkerRemoteEvaluator; its dedicated control-reader thread remains active while the synchronous RPC call waits for the response.
- A repository-owned blocking Host Evaluator signals when evaluation begins. The test then calls HostEvaluatorRpcAdapter.request_cancel(), which sets the run cancellation signal and sends the asynchronous cancel message.
- The Host Evaluator observes cancellation and raises OptimizationCancelled. The adapter sends the correlated evaluation_result(status="cancelled", results=[]) after the cancel message.
- Worker must consume both messages, raise OptimizationCancelled from the outstanding façade call, and send the protocol terminal cancelled message with no partial result.
- The test verifies terminal protocol state, normal subprocess exit, empty stdout/stderr, and endpoint cleanup. The fixture source snapshot is never imported or executed.

**Status: VERIFIED for the reported Windows development environment** at commit `acffb117deade3bd476b5f0eb5c556ccc0660d42`: `pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q` → **2 passed in 31.58s**. The earlier normal RPC/shutdown path also passed independently at commit `92627da26bc4498a67fa1e4fb72d33fa99d8f918` (1 passed in 20.57s).



Run after pulling the cancellation-test commits:

    pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
    pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q

A passing cancellation test verifies cooperative cancellation for this fixed trusted test mode only. It does not yet verify production algorithm integration, cancellation between arbitrary algorithm instructions, Supervisor deadlines, forced process/Job termination, crash/EOF recovery, or native security isolation. Those remain A3.4/A4 work. Plugin source import and dispatch remain disabled.


### 7.10 A3.3 verification record and A3.4 boundary

The developer has now reported successful Windows execution of the cooperative RPC cancellation test path:

    pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
    # 2 passed in 31.58s

    pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q
    # 35 passed in 0.62s

**A3.3 cooperative Host/Worker RPC cancellation: VERIFIED for these tests and the reported Windows environment.** The verified scope is limited to the Host cancellation signal/response arbiter, the Worker single-reader asynchronous control channel, and the fixed trusted-bootstrap real-subprocess RPC/cancellation test. No arbitrary algorithm source is imported or executed.

**A3.4 is the next implementation slice: per-run Supervisor and lifecycle ownership.** Before implementing it, define and test the Supervisor state machine and ownership contract. The Supervisor design must account for:

- One run ID and one ProtocolSession for the lifetime of a Worker.
- Ownership of process/Job handles, both Host pipe endpoints, Host Evaluator, RPC adapter, cancellation control, deadline, terminal result, and cleanup status.
- A single authoritative run outcome; terminal protocol completion, cooperative cancellation, wall-clock timeout, process crash/EOF, and setup/cleanup failure must remain distinguishable.
- RPC service must stop after cancellation or terminal state; no new batch may begin once cancellation has won.
- Wall-clock deadline must be measured by trusted Host monotonic time, not Worker clocks.
- On timeout or transport failure, request cooperative cancellation only when the transport is still usable; otherwise terminate the Job and confirm process exit before releasing handles.
- Never synthesize complete, cancelled, or failure protocol messages after transport loss.
- Cleanup must be idempotent and preserve ownership if process exit cannot be confirmed. A failed cleanup is an explicit run failure, not a successful close.
- The Supervisor must not resume a native suspended AppContainer Worker until independent ACL and hard-storage gates are verified. A3.4 orchestration tests may use injected/fake process backends and existing fixed trusted test modes; they must not bypass those release gates.

A3.4 acceptance tests should cover state transitions, duplicate cancel, cancellation/deadline races, response-in-flight races, process exit before/after terminal message, EOF/broken pipe, timeout escalation, Job termination confirmation, idempotent cleanup, and cleanup failure retention. Native Job Object enforcement evidence remains separate from mocked orchestration tests.


### 7.11 A3.4 Supervisor state/ownership model — first implementation slice

Added `sandbox/supervisor.py` with a pure, thread-safe `RunSupervisorState` model and focused tests in `tests/test_algorithm_api_sandbox_supervisor.py`.

This slice establishes:

- Explicit phases: new, prepared, running, cancelling, terminal, cleanup, closed, and failed.
- Distinct outcomes for completed, cancelled, timed out, Worker-declared failure, Worker crash, transport failure, setup failure, and cleanup failure.
- A deadline computed from a Host-supplied monotonic clock. Worker timestamps are not accepted.
- Idempotent cancellation requests and deadline arbitration. A deadline reached after a cooperative cancel becomes the authoritative timeout outcome.
- Exactly one accepted Worker terminal message (`complete`, `cancelled`, or `failure`). EOF/broken pipe is recorded without fabricating a terminal message.
- Process exit is separately confirmed. Exit without a terminal message is never treated as successful completion; a non-zero exit without a terminal message is classified as a Worker crash.
- Resource release is forbidden until process exit is confirmed. Cleanup failure preserves the prior outcome and records that resources remain unreleased.
- Setup failure distinguishes a known no-process case from a setup path where process creation may have succeeded.

**Status: IMPLEMENTED — NOT YET VERIFIED.** This is deliberately a state/ownership ledger only. It does not yet own or call `WindowsSuspendedWorker`, `WindowsJob`, pipe endpoints, `HostEvaluatorRpcAdapter`, or `WorkerRemoteEvaluator`; it does not start an RPC service loop, send cancellation frames, terminate a Job, or close native handles. No native worker is resumed by this module. The ACL and hard-storage release gates remain unchanged, and plugin source import/dispatch remains disabled.

Run locally after pulling:

```powershell
pytest tests/test_algorithm_api_sandbox_supervisor.py -q
pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q
pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
```

The next A3.4 slice will integrate this state model with injected process/pipe/evaluator ownership interfaces and a single Host-side message dispatcher. Native Windows process/Job integration and real timeout/EOF/forced-termination tests remain separate follow-up work behind the security release gates.


### 7.12 A3.4 — injected resource-owner integration (first slice)

Implemented on `work/p2-windows-sandbox`:

- `run_supervisor.py` adds a Host-side `RunSupervisor` coordinator around the pure `RunSupervisorState` ledger.
- The coordinator receives injected Worker and Host RPC resource owners. It does not construct native objects, launch a process, resume a suspended thread, or read IPC.
- Cooperative cancellation is delegated to the existing `HostEvaluatorRpcAdapter`; if the transport is unavailable or cancellation dispatch raises, the coordinator falls back to the Worker owner's Job termination and waits for affirmative process-exit confirmation.
- The Host deadline is applied through the state ledger. If transport remains usable, cancellation is requested cooperatively; otherwise Job teardown is used.
- Terminal and transport observations are reported by the single external Host IPC dispatcher through explicit coordinator methods. This slice intentionally does not introduce a second reader or compete with the RPC adapter for the Worker-to-Host pipe.
- Cleanup closes the Host Evaluator owner and then the Worker owner only after process exit is confirmed. Any close failure records `CLEANUP_FAILED`, preserves the prior outcome, and leaves resource release unconfirmed.
- Unit tests use fake owners only; they do not call Windows APIs.

**Not implemented / not authorized:** production dispatcher, native process creation/resume, AppContainer execution, ACL or hard-storage provisioning, arbitrary plugin-source execution, timeout escalation policy beyond explicit Job termination, or a claim that the sandbox is security-complete. The existing ACL and hard-storage gates remain mandatory.


### 7.13 A3.4 Host Message Dispatcher — first implementation slice

Added `sandbox/host_dispatcher.py`:

- The dispatcher is the sole reader of the Worker-to-Host stream during the post-execute phase.
- It routes validated `evaluate_batch` messages to `HostEvaluatorRpcAdapter.serve_request()`; that method does not read the pipe.
- The standalone `serve_once()` adapter method remains for existing isolated tests/embedders and must not be used concurrently with a dispatcher on the same stream.
- Validated `progress` messages are returned as events; `complete`, `cancelled`, and `failure` are recorded exactly once in the RunSupervisor.
- EOF/read/protocol failures are reported to the Supervisor as transport failure. No terminal message is synthesized.
- Cancellation is delegated through RunSupervisor to the existing adapter arbiter.
- Deadline checking is exposed as an explicit outer-loop call. It is not autonomous: a future production run loop must provide periodic watchdog scheduling. Timed reads are intentionally not used because ProtocolSession currently treats read timeout as a failed session.
- Initialization, source-snapshot negotiation, process/Job integration, graceful/forced exit orchestration, native security gates, and plugin source dispatch remain outside this slice.

Tests use fake session/resource owners and verify routing, single-reader behavior, terminal handling, and EOF classification. They do not prove native Windows process or AppContainer isolation.


### 7.14 A3.4 dispatcher contract correction and Windows cancellation startup investigation

The first Host Message Dispatcher test run exposed a contract mismatch: the dispatcher annotated its session as `ProtocolSession` and enforced that concrete class with `isinstance`, while the dispatcher tests intentionally inject a small session double implementing the same `read_message(reader, direction)` operation. The dispatcher now declares a structural `_MessageSession` Protocol and validates the required callable method. This preserves the runtime contract while allowing deterministic injected sessions; it does not weaken message validation performed by the real `ProtocolSession`.

The developer-reported results preceding this correction were:

- Dispatcher + Evaluator RPC + ProtocolSession group: **7 failed, 35 passed**. All seven failures were the concrete-class check above.
- Supervisor state/coordinator group: **37 passed**.
- Windows real-subprocess RPC group: **1 failed, 1 passed**. The cooperative-cancellation child failed before the IPC handshake, reporting exit code 1 with empty stdout/stderr. The normal RPC test in the same file passed.

The cancellation self-check had one startup-path inconsistency compared with the normal RPC self-check: `activate_verified_runtime(package_root)` ran outside its local exception-wrapping block, and its Windows test did not run the separate `--runtime-self-check` preflight. The activation call is now inside the cancellation function's guarded block, and the test now performs the same isolated runtime preflight before creating inherited pipe endpoints. These changes improve failure classification; **they do not yet establish the root cause of the previously observed exit code 1**.

**Verification status: IMPLEMENTED — AWAITING DEVELOPER WINDOWS RERUN.** Do not mark the Dispatcher correction or cancellation startup path verified until the focused tests pass on the target Windows environment. If cancellation still exits before handshake, preserve the new preflight output and continue diagnosis from the first failing boundary. No native security gate is changed; plugin source import/dispatch remains disabled.


### 7.15 A3.4 focused Windows verification after dispatcher and cancellation-startup corrections

After the changes recorded in 7.14 were pulled by the developer, all three focused test groups passed on the reported Windows 10 x64 development environment:

    pytest tests/test_algorithm_api_sandbox_host_dispatcher.py tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q
    # 42 passed in 3.17s

    pytest tests/test_algorithm_api_sandbox_run_supervisor.py tests/test_algorithm_api_sandbox_supervisor.py -q
    # 37 passed in 1.53s

    pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
    # 2 passed in 40.19s

**A3.4 dispatcher focused tests: VERIFIED for the reported environment.** The structural session contract correction passes the dispatcher, RPC, and protocol-session test group.

**A3.3 fixed trusted-bootstrap cooperative RPC cancellation regression: RE-VERIFIED for the reported environment.** Both real Windows subprocess RPC tests pass, including cancellation through inherited anonymous pipes. The previously observed pre-handshake child exit was not reproduced after moving runtime activation into the guarded bootstrap path and adding the cancellation runtime preflight. This is evidence that the corrected test path now passes; it does not independently prove the original exit-code-1 root cause.

The 37 Supervisor state/coordinator tests also pass. This verifies the tested state transitions and injected lifecycle coordination only; it does not establish native process/Job ownership or enforcement.

**Combined focused result: 81 passed, 0 failed.** These results are developer-reported; they were not executed by CI or independently run by the repository assistant.

The next engineering slice should integrate the dispatcher with the per-run orchestration boundary and define the production run-loop/watchdog/cleanup contract. Before that integration, inspect the current Supervisor and dispatcher APIs together for ownership gaps, especially: who owns and closes the RPC adapter and evaluator; how the sole-reader dispatcher stops on cancellation/terminal state; how deadline checks are scheduled without blocking reads; how process exit and transport EOF are reconciled with terminal state; and how cleanup failure retains the Worker lease. Continue to keep production Worker resume, AppContainer, ACL, hard-storage provisioning, and arbitrary plugin source execution disabled pending their independent native evidence.




### 7.17 A3.4 Windows focused verification after watchdog integration

Developer-reported Windows 10 Pro x64 verification on 2026-12-14, after pulling commit `320a717`:

```powershell
pytest tests/test_algorithm_api_sandbox_host_dispatcher.py tests/test_algorithm_api_sandbox_run_supervisor.py tests/test_algorithm_api_sandbox_supervisor.py tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py tests/test_algorithm_api_sandbox_windows_rpc.py -q
```

Result: **86 passed in 44.31s; 0 failed.**

This focused run covers the dispatcher, RunSupervisor, lifecycle state, Evaluator RPC, protocol session, and Windows subprocess RPC test modules. The result is developer-reported local Windows evidence, not a CI result and not an independent execution by the assistant.

The watchdog/cleanup integration has now passed the focused test suite on the target Windows environment. This does not establish native AppContainer isolation, production ACL enforcement, hard workspace quota enforcement, or arbitrary-source containment. Those remain separate open security gates.
### 7.16 A3.4 independent watchdog integration and cancellation grace

The Host dispatcher now runs an independent watchdog thread while the dispatching thread remains the sole Worker-to-Host IPC reader. The watchdog does not read, peek, or consume pipe data. It periodically calls the Host Supervisor deadline check and observes the shared run state, so the deadline remains serviceable while the sole reader is blocked waiting for a Worker message or while the dispatcher is serving a Host Evaluator RPC request.

When the Host deadline expires, the Supervisor sends the cooperative cancellation request through the existing RPC owner. Repeated watchdog ticks do not resend the deadline action. Explicit cancellation is observed through the same lifecycle state. If the Worker does not produce a terminal message before the configured cancellation grace (default 2 seconds), the watchdog requests Job termination and requires affirmative process-exit confirmation. A forced termination does not synthesize a Worker terminal message: timeout remains TIMED_OUT and user cancellation remains CANCELLED. The dispatcher raises a bounded sandbox timeout/process error after the transport read unwinds.

The watchdog is not a second IPC reader. The existing one-reader rule and the Host batch-response/cancellation arbitration remain unchanged. The new `HostMessageDispatcher.run_and_cleanup()` method is the post-execute orchestration boundary: it waits for dispatch to return or raise, then invokes Supervisor cleanup. This ordering ensures a synchronous Host Evaluator RPC call has unwound before the Evaluator owner is closed. The lower-level `dispatch_until_terminal()` remains available for controlled composition, but callers using it directly must invoke cleanup only after it returns. In particular, a Host hydraulic solve already in progress is not interrupted by terminating the Worker; if the Host evaluation call does not return, cleanup must not close the Evaluator concurrently. The run lease/resources must remain retained until that call unwinds and cleanup is confirmed.

The RunSupervisor deadline action is now idempotently dispatched once even though the lifecycle ledger continues to report that the deadline is expired on later checks.

**Implementation status:** code and deterministic injected tests added for the independent watchdog, cancellation-grace Job termination, no fabricated terminal, single deadline dispatch, and the dispatch-to-cleanup orchestration boundary. **Windows verification is pending developer execution.** The watchdog's native Job termination and pipe-unblock behavior are not claimed VERIFIED until the focused tests pass on the target Windows environment.

No production launch/resume path, AppContainer, ACL, hard-storage gate, or arbitrary user-source execution is enabled by this change.


### 7.18 Sandbox run orchestration integration boundary inspection

After the 86-test Windows verification, the current API v2 entry point was inspected before connecting the dispatcher to the public execution path.

`src/wds_optimizer/algorithm_api/runner.py::run_algorithm()` remains the generic in-process runner. It creates the Evaluator through `evaluator_factory`, invokes the algorithm callable in the current process, validates the result, and closes that Evaluator in a `finally` block. It has no Worker process, HostMessageDispatcher, RunSupervisor, or RPC-owner integration.

Consequently, `HostMessageDispatcher.run_and_cleanup()` is currently a lower-level post-launch orchestration primitive; it is **not** wired into `run_algorithm()` or a production sandbox launch path. It must not be represented as end-to-end sandbox execution.

The next integration unit should be a dedicated, explicitly gated Sandbox Run Coordinator (or equivalent service-layer object) that composes:
- Host-owned Evaluator and its RPC owner;
- Worker process/Job/session/pipe owner;
- RunSupervisorState and RunSupervisor;
- HostMessageDispatcher and the dispatch-to-cleanup boundary;
- validated terminal/result DTO translation back to the API caller.

The coordinator must not import or invoke arbitrary user algorithm source in the Host. It must also refuse launch/resume while the required native isolation and hard-storage gates are not verified. Keep the existing in-process `run_algorithm()` behavior unchanged.

**Status:** architecture boundary identified; coordinator implementation intentionally not started in this slice. First inspect the Worker owner construction/launch contract and current capability gates, then define injected coordinator tests before any production launch wiring.


### 7.19 Sandbox Run Coordinator contract and launch-gate inspection

A dedicated design contract was added at `docs/development/p2-sandbox-run-coordinator-contract.md`.

Inspection of the current Worker and gate code established:

- `create_suspended_windows_worker()` configures/verifies the Job and returns a suspended Worker; it does not resume it.
- **The current `WindowsSuspendedWorker.resume()` method has no executable ACL or hard-storage authorization check.** It validates only owner state and the native suspend count. The factory docstring warning is not a gate. This is an enforcement gap that must be closed at the resume boundary before any production integration.
- `windows.py::inspect_windows_host()` is an API-presence diagnostic, not proof of AppContainer/ACL/quota enforcement.
- `windows_acl.py` performs read-only path/security inspection and does not establish restrictive ACLs.
- `windows_quota_probe.py` is read-only and does not enforce hard quotas.
- The service contract continues to mark identity/token, quota, aggregate storage, storage coverage, IPC authentication, and recovery gates unverified.
- The ownership composition is viable in principle: Worker owner holds process/Job/session/pipes; RPC owner holds Host Evaluator; RunSupervisor receives both; HostMessageDispatcher remains the sole Worker-to-Host reader and owns the dispatch-to-cleanup boundary.

The new contract defines a run-bound, one-time, opaque resume authorization that must be enforced inside the Worker resume boundary, a proposed injected Coordinator interface, ownership transfer/rollback rules, a state model, and an 18-case injected test matrix. It explicitly preserves the public in-process `run_algorithm()` behavior and forbids arbitrary source execution in the Host.

Two watchdog blockers were also confirmed in `HostMessageDispatcher`:
1. A watchdog exception is recorded and the watchdog exits, but the dispatcher may still be blocked in its sole `read_message()` call; the current error propagation does not itself prove that the reader was released.
2. `watchdog.join()` is unbounded, so a stuck cancellation/RPC action can stall cleanup indefinitely.

**Decision:** do not wire the Coordinator to production launch/resume yet. Resolve watchdog failure/timeout semantics first, then enforce opaque authorization at the Worker resume boundary, then implement Coordinator with injected tests. The production verifier remains unavailable until native ACL and hard-storage evidence is complete. No public API, arbitrary plugin dispatch, or native activation is enabled by this design work.


### 7.20 A3.4 watchdog bounded-read and failure-retention implementation

The next A3.4 hardening slice is implemented in code and deterministic tests; target-Windows verification is pending.

Changes:
- Added `SandboxIpcReadTimeout`, a distinct nonfatal polling timeout. `ProtocolSession.read_message(timeout_seconds=...)` no longer marks the protocol session FAILED when a bounded poll expires without a complete frame.
- The Windows anonymous-pipe timeout path uses `PeekNamedPipe` to poll for a complete bounded frame. The dispatcher remains the only reader; the watchdog does not peek or consume IPC.
- `HostMessageDispatcher` now polls through the session at the watchdog interval, observes watchdog exceptions, tracks watchdog progress, and detects a watchdog stalled inside a cancellation/deadline action.
- Watchdog joining is bounded. If the action remains active after Worker termination is positively confirmed, `SandboxWatchdogError` is raised and `run_and_cleanup()` deliberately does not close the RPC or Worker owners. This avoids racing an active cancellation write; ownership remains available for cleanup after the action unwinds.
- Added injected tests for transient poll timeout, preserving ProtocolSession state, stuck watchdog termination, and owner retention until the RPC action unwinds. Existing dispatcher test sessions were adapted to the bounded-read interface.

**Verification (2026-12-14): VERIFIED —** the user ran the focused Windows regression set after pulling `def31e7`: 147 passed in 48.51s across Windows process, dispatcher, protocol session, IPC, RunSupervisor, Supervisor, and Windows RPC tests. This covers the implemented bounded pipe polling, watchdog ownership-retention path, and resume-boundary API behavior. It does not establish native ACL, hard-quota, token, or aggregate-storage enforcement.

**Roadmap position:** this is still **Stage A / A3.4** (Supervisor/Dispatcher/watchdog orchestration). It advances mechanics that also appear in the Stage A5 acceptance criteria, but **A5 is not declared complete** until its full cancellation-boundary, real-subprocess, timeout, crash, pipe-failure, and cleanup evidence is recorded. A6 end-to-end trusted prototype has not started. Stage B native isolation and Stage C release gates remain open.


### 7.21 A3.4 — run-bound one-time Worker resume authorization

Implemented on `work/p2-windows-sandbox`:

- `WindowsSuspendedWorker.resume()` now requires an opaque `ResumeAuthorization`; missing or invalid authorization is rejected before `ResumeThread`.
- The immutable authorization binds the run ID, process ID, AppContainer profile name, canonical workspace path, and complete resource-limit fingerprint. It also carries evidence references and a verifier version.
- The Worker validates every binding and consumes the authorization before the native resume call. The same authorization cannot be replayed, including after a failed native resume attempt.
- Synthetic unit-test issuance exercises the boundary, including missing authorization, cross-Worker replay, one-time consumption, and native-call failure.

**Verification (2026-12-14): VERIFIED —** the user ran `tests/test_algorithm_api_sandbox_windows_process.py` plus the dispatcher, protocol session, IPC, RunSupervisor, Supervisor, and Windows RPC regression set after pulling `def31e7`: 147 passed in 48.51s. This verifies the tested resume-boundary behavior on the target Windows environment, not the underlying production security gates.

**Security limitation:** the private `_issue_resume_authorization()` helper is only an internal issuance seam. It does not verify ACLs, hard per-run or aggregate quotas, writable-path coverage, token restrictions, Job evidence, or recovery controls. Test evidence references are synthetic. No production verifier exists, and production code must not call this helper. The in-process seal is not protection against hostile code already executing in the Host. The production Worker remains non-activating; native ACL and hard-storage gates remain NOT VERIFIED. The fixed-code probe path has no general-purpose authorization bypass.

**Next:** run the newly added injected Coordinator regression tests on the target Windows environment, fix any failures, and expand failure-path coverage. The production verifier remains unavailable and launch disabled. No arbitrary user source or production Worker activation is permitted.


### 7.22 A3.4 — injected Sandbox Run Coordinator (initial implementation)

Added `src/wds_optimizer/algorithm_api/sandbox/run_coordinator.py` and
`tests/test_algorithm_api_sandbox_run_coordinator.py`.

The one-shot Coordinator composes injected request validation, per-run resource
preparation, suspended Worker creation, Host RPC construction, mandatory
SecurityGate verification, RunSupervisor ownership transfer, Worker resume,
post-resume IPC handshake, Host dispatcher execution, and provisioning-resource
release. Default Supervisor/Dispatcher factories reuse the existing lifecycle
components; result translation remains an injected API-specific concern.

Key invariants:
- Invalid requests are rejected before resource acquisition.
- A missing or failing SecurityGate cannot reach Worker resume.
- The Worker itself remains responsible for validating and consuming its
  run-bound, one-time authorization at `resume(authorization)`.
- Worker/RPC ownership transfers exactly once to RunSupervisor.
- Before transfer, Coordinator performs rollback; after transfer, only
  RunSupervisor may close Worker/RPC owners.
- Provisioning resources are released only after transferred owners close.
- Watchdog failure retains transferred ownership and does not close RPC/Worker
  resources concurrently with a possibly active watchdog action.
- Incomplete rollback or cleanup retains references for recovery and never
  returns a successful result.

**Initial Windows verification (2026-12-14): VERIFIED —** the user ran the
focused eight-file Coordinator/Supervisor/Dispatcher/IPC/Windows regression
suite: **155 passed in 48.95s**. After adding post-resume handshake failure,
dispatcher failure cleanup, and Worker-close failure retention, the user
reran the same suite: **158 passed in 46.50s**. Both are user-reported
target-Windows results and neither establishes native security enforcement.

The subsequent partial-process recovery implementation and its new tests are
newer than the 158-pass run and remain **WINDOWS VERIFICATION PENDING**.

**Critical limitation:** this remains injected orchestration, not a production
sandbox launch path. No production SecurityGate/verifier, resource factory,
Worker factory, or RPC factory is wired. No production Worker is activated,
arbitrary plugin source remains disabled, and native ACL, hard per-run/aggregate
quota, token, storage-coverage, and recovery gates remain NOT VERIFIED.

Next: verify the partial-process recovery implementation on target Windows,
then inspect recovery-owner handoff at the future ResourceFactory boundary.
Do not start end-to-end trusted prototype wiring before these orchestration
failure paths are reviewed and every mandatory native gate has independently
verified evidence.


### 7.23 Partial native Worker setup ownership recovery

A review of the native Worker setup rollback path found that a failed Job assignment or post-assignment verification could trigger termination and then close native handles without first confirming process exit. This violated the accepted rule that process-owned handles remain retained until exit is proven.

The native Worker creation paths now use `WindowsPartialProcessOwner` to retain partially acquired process/thread/Job/IPC resources. It requests Job termination when assignment succeeded, direct process termination otherwise, waits for an affirmative process-exit signal, and only then closes owned handles. If exit or handle cleanup cannot be confirmed, the setup exception exposes the owner as `recovery_owner`; the caller must retain it and retry recovery. Nested recovery ownership returned by the low-level CreateProcess wrapper is adopted by the outer factory rather than discarded. An incomplete CreateProcess result without a process HANDLE is treated as ambiguous and its remaining handles are retained, not closed.

**Verification before this change:** the user ran the focused eight-file Coordinator/Supervisor/Dispatcher/IPC/Windows regression suite with **158 passed in 46.50s**. This predates the partial-process recovery changes below.

**Verification:** the user subsequently ran the focused Windows process suite (39 passed) and the focused eight-file regression suite (160 passed in 42.51s, 2026-12-14). This verifies the exercised partial-process cleanup paths only; no native security gate is thereby verified. Production Worker activation, arbitrary plugin source execution, ACL enforcement, hard per-run/aggregate quota, token isolation, and storage coverage remain disabled or NOT VERIFIED.

**Next:** run the focused Windows suite, then inspect recovery-owner handoff at the future ResourceFactory boundary. A factory must explicitly retain and retry any `recovery_owner` attached to setup exceptions; it must never convert that exception into a clean rollback or discard the owner.


### 7.24 — Partial Worker recovery-owner handoff

The user verified the preceding partial-process recovery slice on target
Windows: `tests/test_algorithm_api_sandbox_windows_process.py` passed **39
tests**, and the focused eight-file Coordinator/Supervisor/Dispatcher/IPC/
Windows regression suite passed **160 tests in 42.51s** (2026-12-14).

The Coordinator now hands an exception-attached `recovery_owner` to prepared
resources through `retain_recovery_owner(owner)`. The prepared bundle must
drain these owners before releasing dependent IPC/workspace/profile resources.
If the bundle lacks the handoff API or rejects the owner, the Coordinator
retains the owner and resources itself and does not close them.

Added `WindowsPartialProcessRecoveryRegistry` as a reusable Windows-specific
retention primitive. It deduplicates by identity, retries close, and removes
an owner only after its `is_closed` property confirms full cleanup. A failed
drain leaves the owner retained.

**Important integration boundary:** no concrete production ResourceFactory is
currently wired. It must own this registry (or an equivalent implementation)
and drain it first in its own `close()`. These changes do not activate a
Worker, execute arbitrary user source, or verify ACL, hard quota, token,
aggregate-storage, or other native security gates.


### 7.25 — Prepared Windows run-resource ownership bundle

Added `windows_run_resources.py` with `WindowsPreparedRunResources`, a
concrete lifecycle owner intended for the future ResourceFactory boundary.
It composes the existing partial-process recovery registry with ownership of
IPC endpoints, an AppContainer profile, and a workspace lease.

The bundle drains partial-process owners before releasing any dependencies.
An incomplete recovery aborts cleanup and retains every dependency. After
recovery succeeds, it closes IPC, profile, and workspace in order, clearing
each reference only after successful close so retries do not repeat completed
steps. New recovery owners are rejected once the bundle is closed.

Added focused tests for cleanup ordering, retained dependencies after failed
recovery, retry behavior after partial dependency cleanup, and post-close
rejection.

**Verification status:** implementation and tests are committed; target-Windows
test execution is pending. This bundle is not a ResourceFactory and does not
provision resources or satisfy any native security gate. Production Worker
activation and arbitrary user-source execution remain disabled; ACL, hard
per-run/aggregate quota, token, storage-coverage, and trusted-verifier gates
remain NOT VERIFIED.


### 7.26 — Retry-safe Host/Worker pipe endpoint cleanup

Hardened `WindowsHostPipeEndpoints.close()` after the prepared-resource owner
made retry semantics an explicit lifecycle requirement. Host streams and child
HANDLEs now have independent completion state. The endpoint owner is marked
closed only after every close operation succeeds; subsequent calls retry only
resources whose close did not complete. This avoids treating a partial close
as successful and prevents repeating already-successful HANDLE closes.

Added a deterministic fake-Win32 test covering one transient stream-close
failure and one child-HANDLE close failure, then verifies that the retry
attempt touches only those unfinished resources. Updated the existing native
pipe test to reflect explicit per-handle ownership tracking.

**Verification status:** code and tests are committed; target-Windows test
execution is pending. This change improves cleanup retry semantics only and
does not establish any sandbox isolation or native security gate.


### 7.27 — Injected Windows ResourceFactory assembly

Added `windows_resource_factory.py` with `WindowsRunResourceFactory`.
The factory requires an explicit workspace provider and assembles it with
per-run AppContainer profile and anonymous-pipe endpoint owners. It returns
the existing `WindowsPreparedRunResources` aggregate, which also owns the
partial-process recovery registry used by Coordinator recovery-owner handoff.

The factory acquires workspace, profile, then IPC. On any later preparation
failure it closes acquired owners in reverse order. If rollback is incomplete,
it keeps strong references in an internal retained-preparation registry and
exposes an explicit retry method. No owner is silently discarded.

The workspace provider remains injected by design: there is no verified
production workspace provisioner or hard quota/ACL implementation to wire.
This factory does not create workspace directories, apply ACLs, configure
quotas, verify native gates, create a Worker, or authorize resume.

Added focused tests for successful assembly, reverse-order rollback,
retention after rollback failure, retry of retained owners, and constructor
validation.

**Verification status:** implementation and tests are committed; target-Windows
execution is pending. The previously completed 175-test run applies to the
preceding commit, not this new ResourceFactory slice. Production Worker
activation and arbitrary user-source execution remain disabled; ACL, hard
per-run/aggregate quota, token, storage-coverage, and trusted-verifier gates
remain NOT VERIFIED.


### 7.28 — Retryable AppContainer partial-creation cleanup

Hardened `create_run_appcontainer_profile()` for failures during profile
creation cleanup. If `FreeSid` or `DeleteAppContainerProfile` fails, the
raised setup error now carries a `recovery_owner` that preserves the remaining
native resource. The profile owner independently tracks profile deletion and
SID release, allowing safe retry without double-freeing a SID or repeating a
successful profile deletion.

Added focused tests for both failure modes. This closes an ownership gap in
the built-in profile provider used by `WindowsRunResourceFactory`.

**Verification status:** code and tests are committed; target-Windows execution
is pending. The factory still depends on an injected workspace provider and
does not apply ACLs, enforce hard quotas, or verify native security gates.



### 7.29 — ResourceFactory recovery-owner handoff

A follow-up ownership audit found that a provider could raise after partially
creating a resource and attach a retryable `recovery_owner`, but
`WindowsRunResourceFactory` did not consume that ownership signal. This was
particularly relevant to the AppContainer profile provider, whose native
cleanup can fail before the profile owner is returned.

The factory now checks provider exceptions for `recovery_owner`. It attempts
that owner's cleanup before releasing any previously acquired dependency. If
recovery fails, the factory retains both the recovery owner and all earlier
acquired owners. `retry_retained_cleanup()` retries the recovery owner first
and does not release dependencies until recovery succeeds. It then retries
only dependencies whose close operation previously failed. If the recovery
owner closes immediately, normal reverse-order rollback proceeds.

Focused tests cover failed recovery retention, dependency preservation,
successful recovery followed by a separate dependency-close failure, and
retry ordering.

**Verification status:** implementation and tests are committed; target-Windows
execution is pending. This change establishes retryable ownership behavior in
the injected factory only. It does not configure ACLs, enforce quotas, verify
token restrictions, create a production workspace, or authorize Worker resume.


### 7.30 — Windows Sandbox Service IPC protocol design

Added `docs/development/p2-sandbox-service-ipc-contract.md` as the
versioned Host-to-Service protocol design artifact and linked it from the
parent Service contract.

The proposal defines:
- A bounded length-prefixed UTF-8 JSON frame (64 KiB provisional ceiling).
- Exact request/response envelopes and a closed six-operation registry:
  CreateRun, StartRun, GetRunStatus, CancelRun, ReleaseRun, and
  GetServiceStatus.
- Per-operation payload allowlists; no caller-selected paths, commands,
  executables, PIDs, SIDs, ACLs, volumes, or quota values.
- Fixed error codes, strict connection sequencing, request correlation,
  idempotency, lifecycle authorization, and conservative restart/recovery
  behavior.
- A minimal Host-visible status surface that excludes privileged identifiers
  and internal resource details.

**Critical unresolved gate:** the document explicitly does not claim that the
genuine Host can yet be authenticated against a hostile process running as
the same interactive user. A Named Pipe DACL, PID, process path, command
line, parent PID, or user-profile secret alone is insufficient. The
same-user authentication design and native proof remain blocking requirements
for privileged Service implementation.

**Next safe implementation slice:** after protocol review, implement only a
pure-Python frame codec, exact schema validation, and state-machine model
with deterministic tests. No Windows API calls, Service installation,
privileged operations, quota experiments, Workspace provisioning, Worker
resume, or arbitrary user-source execution are included or authorized.

**Verification:** documentation-only change; no tests were run for this
commit. The user's 21-test and 196-test results apply to commit
`95e9dbe` and precede this documentation commit. Those test results remain
valid for the code they exercised.


### 7.31 — Pure-Python Service IPC codec, schemas, and lifecycle model

Implemented the first non-native Service IPC slice:

- Added `sandbox/service_ipc.py` with the four-byte big-endian length
  prefix, strict UTF-8 JSON decoding, duplicate-key/non-finite rejection,
  bounded JSON depth/string/array/object/integer values, and partial
  stream-read/write handling.
- Added exact request and response validation for all six registered
  operations, including UUIDv4 identifiers, operation-specific payload
  allowlists, UTC timestamps, registered status/error values, and response
  correlation.
- Added a per-connection sequence/replay guard that closes the protocol
  session after malformed, mismatched, or out-of-sequence requests.
- Added a run lifecycle transition guard with explicit failure codes and
  forbidden-transition rejection.
- Added a thread-safe in-memory CreateRun idempotency model for same-request
  retries and conflicting reuse of an idempotency key.
- Added `tests/test_algorithm_api_sandbox_service_ipc.py` for framing,
  schema, sequencing, lifecycle, and idempotency behavior.

**Important limits:** the idempotency registry is process-local and is not
durable; it is a testable model, not production Service persistence. The
session assumes authentication has already succeeded. Neither the session
nor the lifecycle model performs native authentication, process/resource
management, cleanup, quota enforcement, or security-gate verification.
Successful frame decoding is not equivalent to schema validation,
authentication, or authorization.

**Verification:** the user executed the focused Service IPC suite on
Windows 10 Pro build 19045: **33 passed** after the deep-copy correction.
The 12-file sandbox regression suite then reported **196 passed**. These
results verify the pure-Python code paths exercised by those tests only.
No Windows Service, Named Pipe, privileged operation, quota experiment,
Workspace provisioning, Worker resume, or arbitrary user-source execution
was performed or authorized.

**Next:** durable run/idempotency records and a conservative restart-recovery
model are specified in
`p2-sandbox-service-persistence-recovery-contract.md`. Same-user Host
authentication remains a separate blocking gate.


### 7.32 — Durable Service records and conservative restart recovery contract

Added `p2-sandbox-service-persistence-recovery-contract.md`.

The contract specifies a bounded SQLite candidate for durable run records,
idempotency reservation, lifecycle transition journal, and external
resource-operation intent journal. It requires run creation and idempotency
reservation to commit atomically, state-version compare-and-swap, and a
durable intent before each future native side effect.

Restart handling is deliberately conservative: database state alone never
proves native resource ownership, process exit, or safe release. Incomplete
operations remain recovery-required; ambiguous or conflicting observations
are quarantined. No automatic cleanup or capacity reuse is permitted from
uncertain records.

**Implementation boundary:** the next code slice may implement an explicit-
path SQLite store and a synthetic recovery decision model using only the
Python standard library. It must not choose a production database path,
change ACLs, install/start a Service, inspect/terminate processes, perform
native cleanup, authenticate Host, or enable Worker execution.

**Verification:** documentation-only change; no tests were run for this
contract. Native restart recovery, database-directory protection, same-user
Host authentication, hard quotas, and all other native security gates remain
unverified.


### 7.33 — SQLite Service state store and synthetic recovery model

Added `sandbox/service_state_store.py` and
`tests/test_algorithm_api_sandbox_service_state_store.py`.

The implementation provides an explicit-path, standard-library SQLite store
with schema version checks, foreign-key/integrity checks, FULL synchronous
writes, and bounded busy timeout. It atomically reserves a CreateRun
idempotency key with its Service-generated run record, uses compare-and-swap
state/version transitions with an append-only transition journal, and records
resource-operation intent/confirmation/release phases.

The store enumerates incomplete records after reopening. A pure recovery
planner consumes injected observations keyed by opaque resource identifiers
and returns only conservative classifications: preserve active resources,
preserve inactive resources for cleanup, require reconciliation, or
quarantine. It never authorizes native deletion or process termination.

A failed execution remains `FAILED`; cleanup completion is tracked separately
and is accepted only after every journaled resource operation reaches
`RELEASED_CONFIRMED`. The store requires an explicit database path and an
already-existing parent directory. It does not choose a production Service
path or change filesystem permissions.

**Verification:** the user ran the focused Windows state-store suite:
**27 passed in 3.07s**. The 14-file Service/Coordinator/Supervisor/IPC/
Windows regression suite then reported **256 passed in 46.91s**. These
results verify the exercised pure-Python and mocked Windows code paths only.
They do not prove protected database storage, native resource ownership,
Service restart recovery, Host authentication, hard quota enforcement,
or Worker isolation.


### 7.34 — Read-only durable recovery candidate review

Added `sandbox/service_recovery_review.py` and
`tests/test_algorithm_api_sandbox_service_recovery_review.py`.

The review layer reads durable recovery candidates and their operation
journals, then combines them with explicitly injected observations. Missing
observations, unexplained recovery flags, ambiguous ownership, and conflicting
records remain quarantined. Active resources are preserved; inactive resources
are retained for a separately authorized cleanup decision. Unknown run or
resource references are rejected rather than attributed to another run.

This is deliberately a review/assessment layer, not a native Recovery
Orchestrator: it performs no process discovery, attachment, termination,
resource deletion, ACL change, or capacity release. It cannot manufacture
native observations and has no callback that performs cleanup.

**Verification:** implementation and tests are committed; target-Windows
execution is pending. No test result is claimed for this slice. The previous
user-reported **27 state-store tests** and **256 regression tests** predate
this review layer.


### 7.35 — Read-only Service startup Recovery Orchestrator

Added `sandbox/service_recovery.py` and
`tests/test_algorithm_api_sandbox_service_recovery.py`.

The orchestrator reads the durable recovery-candidate list, gathers one
read-only observation per unique pending resource key through an injected
provider, and delegates classification to
`service_recovery_review.review_recovery_candidates`.

Provider absence, exceptions, and unregistered values are treated as
uncertainty, never as proof of absence. The report identifies unresolved run
IDs, keeps capacity `UNKNOWN`, and unconditionally keeps mutating operations
blocked because Host authentication and native security gates are independent
of recovery-journal status. The orchestrator does not update SQLite records,
perform cleanup, inspect/terminate processes, or release capacity.

**Verification:** included in the user's latest focused Recovery Review /
Orchestrator result (**30 passed**) and 16-file regression result
(**286 passed in 40.06s**). These are Python-level and mocked-path results;
native resource discovery, Host authentication, native cleanup, and all OS
security gates remain unverified.


### 7.36 — Native resource discovery and authenticated observation contract

Added `p2-sandbox-native-resource-discovery-contract.md` and linked the next
recovery boundary to the durable persistence/recovery contract.

The document establishes that the current enum-returning injected observation
callable is a synthetic test seam, not an authenticated native provider. A
future provider must return immutable, versioned evidence bound to the exact
Service instance, run, operation, opaque resource key, and closed resource
type. Provider authority must come from the Service's controlled construction
and execution boundary, not from self-asserted fields in its result.

The contract defines conservative observation semantics, resource-specific
discovery requirements for Worker Process/Job, IPC endpoints, AppContainer
profile/SID, and Workspace/storage, as well as race handling, dependency
ordering, degraded startup, typed validation tests, and implementation gates.

**Important:** this is a documentation/design slice only. No native provider,
Windows discovery API, Service authentication, cleanup action, or capacity
release was implemented or authorized. Same-user Host authentication,
protected Service storage, process/Job ownership proof, IPC restart
reconciliation, AppContainer ownership, complete storage coverage, and hard
per-run/aggregate quota remain NOT VERIFIED.

**Verification:** documentation-only change; no tests were run for this
contract. The user's latest test evidence is **30 focused Recovery/Review
tests passed** and **286 tests passed in the 16-file regression suite in
40.06s**. Those results verify the code paths exercised by those tests, not
native resource discovery or enforcement.


### 7.37 — Immutable typed Recovery Evidence model

Added `sandbox/service_recovery_evidence.py` and
`tests/test_algorithm_api_sandbox_service_recovery_evidence.py`.

The new pure-Python model defines immutable, schema-versioned
`RecoveryEvidence`, a closed `RecoveryResourceType` registry, typed and
bounded `NativeIdentityEvidence`, and explicit COMPLETE / INCOMPLETE /
CONFLICT status. A strict validator binds evidence to the exact Service
instance, run, operation, opaque resource key, and resource type from the
durable operation record. It also validates UTC timestamps, bounded future
skew, and configurable freshness.

Only COMPLETE evidence with typed identity can pass the binding validator.
Incomplete/conflicting evidence must remain AMBIGUOUS and cannot support a
favorable recovery classification. Provider authority is deliberately not
represented as a self-asserted field: this model validates structure and
binding, not provider authenticity or native truth.

This slice does not yet integrate typed evidence into
`ServiceRecoveryOrchestrator` / `service_recovery_review`, does not modify
SQLite schema, and does not implement a native provider. The legacy enum
callback remains a synthetic test seam during this staged migration.

**Verification:** implementation and tests are committed. The user has not
yet run the new focused evidence tests or regression suite. No test result is
claimed for this slice. Native discovery, Host authentication, cleanup,
quota, and all OS enforcement gates remain NOT VERIFIED.


### 7.38 — Typed Recovery Evidence integration

Integrated the immutable evidence model into the read-only review and startup
orchestration layers.

- Added review_recovery_candidates_with_evidence(), which accepts evidence
  keyed by durable operation_id, validates Service/run/operation/resource/type
  binding and freshness, and downgrades missing, stale, incomplete, conflicting,
  or mismatched evidence to AMBIGUOUS.
- Added an evidence_provider path to ServiceRecoveryOrchestrator. It requests
  one result per pending journal operation rather than one observation per
  resource key. The legacy enum provider remains available only as a synthetic
  compatibility/test seam; the two provider modes cannot be combined.
- Multiple operations sharing one resource key must report the same observation;
  disagreement becomes AMBIGUOUS.
- The report continues to keep capacity UNKNOWN and mutating operations blocked.

The typed path still does not authenticate the provider, verify native identity,
persist a Service instance ID, or perform any native query or cleanup. The
Service instance ID is currently an explicit caller-supplied expectation, not
a durable Service identity. SQLite schema migration and provider trust-boundary
design remain subsequent work.

**Verification:** implementation and tests are committed; target-Windows
execution is pending. No result is claimed for this integration slice.


### 7.39 — SQLite Service state schema v2 and durable recovery identity

Upgraded the explicit-path SQLite state store from schema v1 to v2.

- New databases are created directly at schema v2.
- Existing v1 databases are upgraded through a single explicit transaction.
  The migration creates the singleton Service metadata record, rebuilds the
  resource-operation table with a closed resource-type constraint and
  correlation ID, copies all existing operation rows, recreates the index,
  and updates user_version only inside the transaction.
- Legacy operation types are mapped through a closed CASE registry. Their
  initial correlation ID is set to the existing operation_id, preserving
  uniqueness without inventing historical cross-operation relationships.
- A stable Service instance ID is persisted once per database. Callers may
  supply an expected ID at first creation; subsequent opens must match it.
  The typed Recovery Orchestrator defaults to this persisted ID and rejects
  a conflicting caller-supplied ID.
- New resource-operation intents persist their closed resource type and a
  caller-supplied or generated correlation ID. Reopen validation checks that
  persisted resource types still agree with their registered operation kinds.

The migration is fail-closed: an unregistered legacy operation kind violates
the v2 resource-type constraint and rolls back the complete migration, leaving
the v1 schema and rows intact.

This remains an explicit-path, unprotected SQLite model. The persisted
Service instance ID is not a cryptographic identity, the database directory
is not protected by this change, and the typed provider is not authenticated.
No native discovery, cleanup, capacity release, or Worker activation was
added.

**Verification status:** migration and regression tests are committed;
target-Windows execution is pending. The user's preceding verified result
was **78 focused tests passed** and **334 tests passed in 40.65s** before
this schema-v2 implementation.


### 7.40 — Pure schema-v3 action registry and endpoint model

Added the first OS-independent action-registry slice on
`work/p2-windows-sandbox`.

- Added a closed immutable registry for the 14 approved action names.
- Added immutable `ResourceEndpoint`, `ConfirmedAction`,
  `ActionRequirement`, `ActionRequest`, and `ActionContext` models.
- Distinguished primary, related, and prerequisite dependency endpoints so
  multi-resource actions bind to exact same-run resource incarnations.
- Added precondition checks for Workspace ACL, Worker creation prerequisites,
  Worker-to-Job assignment, SecurityGate + membership readback before resume,
  process-tree exit before dependent resource release, and positive
  unassigned proof before direct process termination.
- Added the dedicated v3 action-attempt phase vocabulary and transition table.
- Retired legacy generic action names rather than aliasing them; explicitly
  disabled `APPLY_STORAGE_POLICY` until hard-storage enforcement exists.
- Kept the model separate from schema v2: no SQLite schema, v2 enum, existing
  row, native API, or runtime behavior was changed.

The model accepts explicit confirmation and gate facts only for pure logical
validation. It does not authenticate those facts or prove native postconditions.

**Verification status:** focused tests were added; they have not yet been run
by the user on target Windows. This is not a native enforcement milestone.


#### 7.40 refinement — runtime and Worker state bindings

The action model now requires a caller-supplied product-runtime integrity
assertion before Worker creation, a typed suspended-state readback bound to
the exact Worker before Job assignment, and a typed Worker/Job membership
readback bound to both exact endpoint incarnations before resume or Job
termination. These are pure-model inputs only; no native provider or
authentication mechanism is implemented.


### 7.41 — Pure per-resource action-attempt sequencing model

Added:
- `service_action_sequence.py` with immutable `ActionAttempt` and
  `ResourceSequence` records.
- Independent, contiguous per-resource sequences starting at 1.
- One sequence assignment for every endpoint affected by a multi-resource
  action.
- Unique operation-ID validation and explicit prerequisite operation-ID
  references.
- Closed phase-history validation and unresolved-attempt blocking for
  `APPLIED_UNCONFIRMED` / `AMBIGUOUS`.
- Retry allowance after `NO_EFFECT_CONFIRMED`.

The validator consumes an already ordered history snapshot. It does not
allocate durable sequence numbers transactionally, persist v3 records,
authenticate native observations, or infer order from timestamps or
correlation IDs. The active SQLite store remains schema v2.
**Focused Windows execution is pending.**


#### 7.41 refinement — registry shape and unresolved intent

The sequence validator now checks primary/related endpoint types against the
closed action registry, requires each attempt history to start at
`INTENT_RECORDED`, and blocks later operations on a resource while an earlier
attempt remains at `INTENT_RECORDED`, `APPLIED_UNCONFIRMED`, or
`AMBIGUOUS`. Focused tests cover these boundaries.


### New implementation slice — Pure Service startup readiness classifier

Added `service_startup_readiness.py` and the corresponding focused test module, with the full gate semantics documented in `p2-sandbox-service-startup-readiness-contract.md`.

The model requires one explicit result for each of twelve gates. Any failed gate yields UNAVAILABLE; any unverified gate or operator-review requirement yields DEGRADED; READY requires every gate verified. Capacity remains UNKNOWN unless the dedicated capacity-accounting gate is verified and an authoritative AVAILABLE/AT_LIMIT value is supplied.

This is a pure classifier, not startup orchestration. No Store/recovery adapter, authenticated Service transport, native evidence authority, storage enforcement, or capacity manager is implemented by this slice.

**Verification:** focused tests are committed; target-Windows execution is pending. No result is claimed.


### New implementation slice — Version-specific Service startup assessment adapters

Added `service_startup_assessment.py` and `test_algorithm_api_sandbox_service_startup_assessment.py`.

The adapter accepts only the discriminated v2/v3 Store selection. For v2 it invokes `ServiceRecoveryOrchestrator` without a synthetic observation provider; for v3 it invokes `review_v3_startup_recovery()` with the exact selected production Store and verifier. Unresolved Runs set operator review and keep the Recovery gate UNVERIFIED. A v3 invalid journal or reviewer failure fails closed. The model explicitly leaves Service identity, code integrity, ACL, transport, Host authentication, native evidence authority, storage enforcement, resource-policy verification, and capacity accounting UNVERIFIED. Capacity is therefore always UNKNOWN in this implementation.

The adapter does not accept a provider callback, perform writes, authorize cleanup, or claim that a successful journal review proves native state. It is not yet connected to the router's GetServiceStatus provider.

**Verification:** implementation and focused tests committed; target-Windows execution pending. The prior 17 + 37 test results apply to the readiness classifier and existing status/router code, not this new adapter.


### New implementation slice — GetServiceStatus startup-assessment wiring

Updated `service_request_router.py` so `GetServiceStatus` no longer accepts an injected Service-status callback. Each validated request recomputes `assess_service_startup()` from the exact typed v2/v3 Store selection and projects only the existing protocol fields: `service_state`, `capacity_state`, and `protocol_version`. No cached readiness snapshot is reused. `GetRunStatus` keeps its explicit read-only reader, and all state-changing operations remain disabled.

The route maps assessment exceptions or malformed projections to the existing generic retryable `SERVICE_UNAVAILABLE` response. The protocol payload is intentionally unchanged. Since native identity, code integrity, ACL, transport, Host authentication, native evidence, storage, resource policy, and capacity gates remain UNVERIFIED, the current model cannot report READY or AVAILABLE/AT_LIMIT.

**Verification:** user ran the focused router suite on Windows: 12 passed in 0.36s. A combined run reported 95 passed and one failure in the older Run-status test because it still supplied the removed third callback argument. The stale test constructor is being corrected; the broader suite must be rerun before this slice is fully verified.


**P3.1 Consumer inventory and read-path separation**
- [x] Complete tracked-file lexical inventory across `src`, `tests`, docs, scripts, notebooks, examples, and root configuration; classify v2 writer call sites, v3 migration fixtures, and the submodule export surface in `p2-sandbox-schema-v3-legacy-consumer-audit.md`.
- [~] External/downstream callers, untracked local integrations, and dynamic/reflection-based use cannot be established by repository grep; retain as an explicit compatibility limitation.
- [x] Define migration readiness order and cutover prerequisites in `p2-sandbox-schema-v2-to-v3-migration-readiness.md`.
- [x] Preserve v2 rows in a separate immutable archive and unresolved legacy quarantine in the v3 model.
- [x] Add an explicit v3 archive read adapter returning `LegacyResourceOperationRecord` DTOs.
- [x] Add a separate read-only legacy recovery reviewer over archived v2 DTOs and v3 quarantine; Windows tests verified.
- [x] Add a separate read-only evidence review adapter for archived v2 DTOs, preserving exact legacy evidence binding and conservative ambiguity; Windows tests verified.
- [x] Verify aggregate startup report: candidate enumeration, semantic verification, v3 attempts, archived-v2 operations, and quarantine are captured from one SQLite snapshot; evidence providers run only after the snapshot closes. Unresolved legacy quarantine suppresses archived-v2 evidence collection.
- [x] Complete repository-wide tracked-file consumer inventory and public import/export review; no internal production-source call site of the two v2 writers was found outside their definitions. Historical v2 behavior tests and v2 migration fixtures remain intentional consumers.
- [x] Define the design-only V2 Writer Retirement contract in `p2-sandbox-v2-writer-retirement-contract.md`; no schema behavior or writer semantics changed.
- [x] Make the legacy typed-evidence provider annotation explicit (`LegacyResourceOperationRecord`); seven-module v2 compatibility/recovery regression passed (**136 passed in 6.78s**, 2026-12-17).
- [x] Replace v2-only recovery candidate enumeration in the startup path with the v3 aggregate startup review: v3 Run candidates, archived-v2 operations, legacy quarantine, and unresolved v3 action attempts are reviewed from one SQLite snapshot; legacy evidence providers run only after the snapshot closes.
- [x] Add and target-Windows verify cross-version tests proving archived v2 records cannot satisfy v3 action prerequisites or resource closure (10 lifecycle tests passed in 0.99s).
- [x] Implement the pure read-only request router for GetRunStatus/GetServiceStatus; target-Windows verification passed (10 router tests in 0.49s; lifecycle suite 10 passed in 1.13s).
- [x] Implement explicit v2/v3 Run status readers and v3 full-Service Run projection; target-Windows verification passed (6 focused tests; router + production store/schema regression 31 passed). Missing Runs map to RUN_NOT_FOUND.
- [x] Define the pure fail-closed Service startup readiness classifier and twelve mandatory gates in `service_startup_readiness.py` and its contract; target-Windows verification passed (17 tests).
- [x] Implement `service_startup_assessment.py`: exact v2/v3 Store dispatch to the matching read-only recovery reviewer; unresolved work requires operator review; native/security gates remain UNVERIFIED; capacity remains UNKNOWN.
- [x] Target-Windows verify the startup assessment adapter and its v2/v3 recovery/error cases (5 focused tests; 52-test readiness/recovery/dispatch regression).
- [x] Replace the injected GetServiceStatus provider with a fresh immutable readiness assessment on every request; native gates remain UNVERIFIED and capacity UNKNOWN.
- [x] Target-Windows verify GetServiceStatus router integration and assessment exception handling (12 focused router tests passed).
- [x] Update the legacy Run-status test to the current two-argument router constructor; target-Windows verification passed: 6 focused Run-status tests and 96 combined router/startup/readiness/recovery/store-dispatch/production-schema tests.

**P3.2 Writer and lifecycle boundary**
- [x] Define the version-specific v3 write boundary and v2 writer-retirement invariants in `p2-sandbox-v2-writer-retirement-contract.md` (design only; implementation remains pending).
- [ ] Ensure no active code path can write new resource operations to the v2 journal after cutover.
- [ ] Refactor Run lifecycle predicates to use v3 action attempts, resource incarnations, and legacy quarantine consistently.
- [ ] Verify RELEASED / FAILED cleanup invariants against every materialized resource type and every unresolved legacy case.
- [ ] Add concurrency, idempotency, crash-after-commit, uncertain-commit, and retry tests at the Service boundary.
- [~] Decide the external compatibility/deprecation schedule for the submodule-exported v2 store methods; the contract identifies the surface but does not choose a breaking-change release.
- [x] Define explicit schema-version dispatch rules, fail-closed behavior, and version-specific store/recovery/lifecycle routing in `p2-sandbox-service-store-version-dispatch-contract.md` (design only; no runtime behavior changed).
- [x] Implement and target-Windows verify the read-only schema inspector and discriminated v2/v3 dispatcher in `service_store_dispatch.py` (12 focused tests; v2 136-test and v3/dispatcher 159-test regressions passed). New-database default remains v2; migration-on-open is prohibited.
- [x] Define the Service request-handling and startup-orchestration contract in `p2-sandbox-service-request-handling-contract.md`.
- [x] Implement and target-Windows verify the pure typed read-only request router and version-specific Run status readers.
- [x] Implement and target-Windows verify the pure typed startup readiness classifier and mandatory gate contract (17 tests).
- [x] Implement and target-Windows verify version-specific v2/v3 startup assessment adapters over the existing read-only reviewers (5 focused tests; 52-test readiness/recovery/dispatch regression). Native/security gates intentionally remain UNVERIFIED and capacity UNKNOWN.
- [x] Wire GetServiceStatus to recompute the immutable startup assessment on each request; target-Windows verification is recorded above. Current `service_ipc.py` remains protocol-only and no production Service entrypoint exists yet.

**P3.3 Migration implementation (separate, test-only entry point first)**
- [x] Prove SQLite transactional rename of `resource_operations` to `legacy_resource_operations_v2` on a valid v2 database, including commit/reopen and rollback/reopen paths.
- [ ] Implement a separate test-only v2→v3 migration entry point; do not wire it into default initialization.
- [ ] Migrate v2 records transactionally into immutable archive + explicit quarantine records; do not infer v3 action attempts or invent resource sequences from legacy timestamps/UUIDs/correlation IDs.
- [ ] Verify preservation of every v2 row, ID, field, index/constraint requirement, Run record, idempotency record, transition journal entry, and Service instance identity.
- [ ] Test rollback at every migration boundary and prove the source v2 schema remains fully usable after failure.
- [ ] Test malformed/corrupt/partial v2 databases, foreign-key violations, duplicate IDs, missing metadata, and unknown enum values; fail closed without partial cutover.
- [ ] Test uncertain commit by reopening and inspecting schema version, archive/quarantine cardinality, and semantic digests.
- [ ] Test concurrent readers/writers and migration lock behavior.
- [ ] Verify migrated v3 database with full schema contract and semantic verifier.

**P3.4 Controlled cutover**
- [ ] Independent review of migration code, consumer inventory, and rollback evidence.
- [ ] Only after P3.1–P3.3 pass, wire migration into Service initialization behind an explicit schema/version gate.
- [ ] Retire or hard-disable v2 write APIs at the active Service boundary.
- [ ] Run the complete Service/recovery/lifecycle regression suite against the migrated database.
- [ ] Record the exact migration version, backup/rollback strategy, and compatibility behavior.

**P3 exit condition:** every Service read/write/lifecycle consumer has an explicit v3 or archive/quarantine contract; migration is atomic and reversible; no new v2 journal writes occur after cutover; old records remain preserved and auditable. **Current position: P3.1 tracked-file inventory, legacy typing, v3 read/recovery adapters, and version-specific startup assessment are complete. P3.2 has the writer-retirement, schema-dispatch, and Service request-handling contracts; the typed v2/v3 dispatcher is target-Windows verified (12 focused, 136 v2 regression, 159 v3/dispatcher regression). GetServiceStatus now recomputes the version-specific startup assessment on every request; its router integration awaits target-Windows verification. The reduced v3 harness lacks Run metadata, but the full-Service production v3 schema preserves it; only the production adapter may serve v3 status. The active database remains v2; v2→v3 migration, external API policy, production Service integration, and native trust gates remain open.**

#### P4 — Native Windows security enforcement (**BLOCKING RELEASE GATES**)

Evidence-level boundary:
- **Python policy/wrapper:** implemented and unit-tested where stated.
- **Native adapter:** implemented in source for token inspection/cleanup and SDDL helpers, not native-verified.
- **SID structural validation:** implemented and Python/mocked tested; direct Windows/native proof is pending.
- **Thread lifecycle:** production native adapter is disabled until a dedicated OS-thread owner exists; caller-supplied/Boolean lease retirement is not considered enforced.
- **Mocked Win32 verification:** limited success/failure cleanup tests; not native enforcement evidence.
- **Direct Windows native:** blocked/pending; mocked/native-adapter tests are not proof.
- **Actual Named Pipe transport:** no live Service accept/dispatch path implemented or verified.
- **Production deployment:** blocked; no Service installation or activation.
**P4.2 server transport checkpoint (2026-12-17):** bounded pure-Python
server-side Named Pipe lifecycle/dispatch code exists, including server-owned
connection IDs, replay/sequence checks, handle-owner cleanup seams, and stable
exception responses. It is not a live Windows Named Pipe accept/dispatch
implementation. The existing control protocol does not currently define a
server-issued connection-ID handshake; production transport therefore remains
disabled rather than inventing a wire amendment. Native Ctypes caller
inspection remains unavailable pending a dedicated OS-thread owner.
**P4.2 transport lifecycle correction (2026-12-17):** public connection construction no longer accepts an authoritative external connection ID; the server-generated ID and handshake payload are owned by the connection. Native handle closure is owned by the connection and terminalized exactly once. Responses are validated and correlated before framing. Live Windows transport/native authentication remains unimplemented and production-unavailable.
**P4.2 native handle state-machine remediation (2026-12-17):** logical retirement is independent from native handle closure. Protocol identity/sequence/replay retirement closes the native handle through exactly one close attempt; failed or uncertain close permanently prevents reuse. Counting-close regressions cover mismatch, replay, sequence, repeated/concurrent close, and failed cleanup. Actual Windows Named Pipe transport/native authentication remains unimplemented.
**Latest P4.2 native cleanup code-bearing commit:** `7797c65`.
**Latest P4.2 lifecycle code-bearing commit:** `63b76b1`.
**Latest P4.2 transport code-bearing commit:** `1b14f40`.
**P4.2 closure update:** native Ctypes Named Pipe caller inspection is
disabled/unavailable until an actual dedicated OS-thread owner and server-side
pipe accept/dispatch implementation exist. Caller-supplied IDs/Boolean
quarantine are not represented as OS thread retirement.

##### P4.1 — Protected Service Identity and Deployment Integrity

- [~] Define protected Service SID/account, process-token assumptions, executable/dependency integrity, private state/journal ACLs, interactive-user/Supervisor/Worker separation, fail-closed deployment prerequisites, and recovery implications.
- [~] Add pure production-deployment prerequisite policy; unit-tested, but not a Service identity or native deployment verification.
- [ ] Produce native evidence for the protected deployment identity and executable/dependency boundary.

Acceptance: no production Service installation or activation; [x] only for implemented and directly native-evidenced controls. Python policy/tests and deployment manifests are not native proof.

##### P4.2 — Authenticated Named Pipe and Session Boundary

- [~] Design the accepted local Windows user/logon-session client model; exact Host executable authentication is rejected.
- [~] Document local-only Named Pipe configuration, restrictive DACL intent, remote rejection, impersonation/token inspection, owner/session binding, revert fail-stop behavior, AppContainer rejection, and per-operation authorization.
- [~] Add unit-testable complete-session token policy, Run-owner authorization, replay/operation checks, session/machine allocation policy, and explicit restricted pipe-SDDL construction; no native token/pipe transport implementation or enforcement claim.
- [~] Add an authenticated read-only router wrapper and native caller-token adapter seam. Native Pipe transport, post-connect token transport wiring, local-only/remote rejection, and direct Windows evidence remain incomplete.
- [x] Complete bounded Python transport lifecycle substage: lock-scope, close-completion, exactly-once close, terminal retirement and deterministic lock-scope/concurrency regression coverage. Native transport/authentication is not included.
- [ ] Implement and native-test control/data pipe authentication, Run ownership/cross-owner isolation, replay and ownership-confusion defenses, resource limits, and hostile same-session-process confinement.

Acceptance: direct Windows token/pipe evidence, including successful revert and fail-stop behavior, is required. [!] remains until native evidence exists.

##### P4.2 native Named Pipe integration implementation plan and blocker

1. **Server pipe lifecycle:** create a local-only pipe instance with an explicit restrictive DACL, accept one connection, bind a server-generated connection ID, and create a fresh instance for subsequent connections.
2. **Client/handshake:** adopt a reviewed server-issued connection-ID handshake before application requests; the existing protocol v1 currently has no such handshake and must not be silently amended.
3. **Authentication/session mapping:** post-accept call OS authentication/impersonation, inspect the effective client token, derive the owner/session tuple, and only then map it to the logical connection.
4. **Dispatch:** read bounded frames on the pipe owner thread, validate schema/correlation/sequence/replay, authorize Run ownership, dispatch only the read-only router or explicitly approved operations, and write a validated response.
5. **Thread ownership:** native pipe handle, accept, read, write and close operations require one dedicated owner thread/executor; work submission and shutdown/cancellation need a concrete owner implementation.
6. **Cleanup:** retire terminal connections atomically and close exactly once; close uncertainty prevents reuse and shutdown must observe the owner thread.
7. **Tests/evidence:** platform-independent lifecycle tests, mocked Win32 call-order/error tests, opt-in non-mutating native pipe round trips, and, separately, Service/deployment evidence.

**Current blocker:** repository source has no concrete `CreateNamedPipeW`/`AcceptNamedPipe` Service transport; no live server side exists. `CtypesNamedPipeCallerTokenProvider` is explicitly unavailable for production use without a dedicated OS-thread owner, and no reviewed server-issued handshake/protocol amendment has been adopted. Native authentication can therefore not be integrated safely in this task. The implementation stops at the blocked boundary rather than substituting mocks or in-memory streams for native authentication/transport. A real native vertical slice requires architecture review and dedicated-thread/transport implementation; P4.2 native integration remains open.

##### P4.3 — Worker Token, AppContainer, Job Object, and Handle Inheritance

- [~] Design suspended-process/AppContainer/Job launch and exact handle-inheritance boundaries.
- [~] Maintain and test Python/native-adapter launch and resource-factory components.
- [ ] Native-verify exact package SID/token, pre-import identity, suspended-to-resume ordering, applied Job settings/read-back, child/breakaway behavior, CPU/memory/process/deadline enforcement, kill-on-close, handle allowlist, and partial-launch rollback.

Acceptance: configured limits are insufficient; direct applied-settings and behavior evidence is required.

##### P4.4 — Runtime, Workspace, Filesystem ACL, and Hard Storage Enforcement

- [~] Define runtime/workspace/TEMP/TMP/LOCALAPPDATA/source-snapshot and cross-Run ACL boundaries and accounting inputs.
- [~] Maintain independently testable runtime/resource abstractions.
- [!] Implement and native-verify hard per-Run **and aggregate** storage limits covering staging, partial, final and every Worker-writable location. Periodic cleanup and soft monitoring are not release gates.
- [ ] Native-test traversal/reparse-point defenses and crash/abandoned-Run recovery.

Acceptance: hard-quota feasibility or a precise infeasibility boundary must keep this gate open; no production volumes, VHDs, quotas, shared directories, personal directories or machine ACLs may be mutated.

##### P4.5 — Native Evidence, Recovery, and Adversarial Qualification

- [~] Define the evidence trust boundary and resource-specific/freshness/replay/restart expectations.
- [~] Add evidence-level classification so unit/mocked evidence cannot be represented as native claim; no authenticated native evidence provider exists.
- [ ] Construct authenticated evidence providers inside the protected Service boundary.
- [ ] Native-bind evidence to exact Run/process/Job/AppContainer/workspace/Service identities and prove stale, conflicting, partial and recovery ambiguity fail closed.
- [ ] Complete adversarial failure injection and supported-configuration qualification.

Acceptance: typed evidence, mocks and Python assertions are not native proof; missing, stale, unauthenticated or inconsistent native evidence must fail closed.

**P4 exit condition:** each accepted native control has direct Windows evidence under the intended deployment identity and supported OS matrix. Until then, production Worker resume and arbitrary user source execution remain disabled.

#### P5 — End-to-end trusted prototype and controlled integration

- [ ] Complete P1 exit criteria and resolve the remaining Supervisor/Coordinator/ResourceFactory verification gaps.
- [ ] Build one explicit trusted-code run path through Coordinator → Worker owner → Supervisor → Dispatcher → Host RPC → trusted Evaluator.
- [ ] Prove the existing public `run_algorithm()` and legacy optimization route remain unchanged.
- [ ] Prove final Worker result validation and Host-side independent best-candidate re-evaluation.
- [ ] Exercise cancellation, timeout, Worker crash, EOF/broken pipe, setup rollback, partial cleanup, retry and lease retention end to end.
- [ ] Benchmark startup, IPC, serialization, evaluation throughput and representative network/algorithm workloads.
- [ ] Keep the trusted prototype distinct from arbitrary user-plugin execution and do not expose it as a production sandbox.

#### P6 — Production release qualification

- [ ] Complete all applicable P1–P5 exit criteria and threat checklist controls.
- [ ] Approve transport/resource caps and supported runtime/Windows matrix.
- [ ] Complete adversarial and recovery testing, including Service restart and concurrent operations.
- [ ] Complete user-facing consent, status, cancellation, failure and recovery UX.
- [ ] Document residual risks and obtain explicit product acceptance for any out-of-scope threats.
- [!] Keep arbitrary user-plugin execution disabled until hard-storage, Host-authentication, Service identity, ACL, Job/AppContainer and all other applicable release gates are independently verified.

### 0.4 Current work: why this is the next task

We are not implementing migration yet. We are first making the old and new data models coexist safely.

The v3 journal represents action attempts, exact resource incarnations, endpoint roles and per-resource sequences. The v2 journal represents a different operation lifecycle and does not contain enough information to safely reconstruct v3 action attempts or sequence history. Therefore:

1. The original v2 operation rows must be preserved unchanged in an immutable archive.
2. Unresolved legacy rows must remain visible in a separate quarantine ledger.
3. Recovery and lifecycle consumers must read both models without conflating them.
4. Only after all consumers are migrated or retired can v2 writers be disabled and a migration function implemented.
5. Only after migration, rollback, corruption, concurrency and uncertain-commit tests pass can Service initialization be switched.

The archive reader is the first verified read-compatibility step in P3.1. A separate legacy recovery reviewer has now been added: it reads the v2 archive and v3 quarantine in one SQLite snapshot, keeps v3 action attempts in their separate reviewer, and performs no writes. Its local verification is pending. Once verified, the next slice is the legacy typed-evidence adapter, followed by the remaining v2 consumer audit. No Python journal result authenticates native Windows state.

### 0.5 Change control for this living plan

This is a living plan, not a frozen contract. I may add, split, merge, reorder, defer, or remove checklist items when repository inspection, test results, a newly discovered dependency, or a security review justifies it.

For every material plan change, update this dashboard in the same commit as the implementation or design change and record:
- what changed;
- why it changed;
- which dependency, test result, risk, or design finding caused the change;
- whether phase status or the next action changed.

Do not delete completed evidence to make the plan shorter. If an item becomes obsolete, mark it **SUPERSEDED** and state what replaced it. If work is blocked, mark the blocker and its owner/exit condition rather than silently skipping it. Keep detailed test commands/results in the evidence log and summarize only the latest relevant evidence here.


---

## 1. Product objective and security boundary

WDS Optimizer is a Windows desktop engineering application for water-distribution-network optimization. It supports built-in optimization algorithms and is being extended to support user-supplied Python algorithms through Algorithm API v2.

The Worker architecture must let an algorithm interact with the optimization problem through a narrow public API without giving it direct access to trusted Host implementation objects.

The central boundary is:

- **Host owns trusted engineering execution:** WNTR/EPANET integration, hydraulic simulation, the real Evaluator, authoritative evaluation state, application state, GUI, and final result validation.
- **Worker owns algorithm execution:** algorithm lifecycle, algorithm-local state, and calls through a Remote Evaluator façade.
- **Supervisor owns process lifecycle:** Worker launch, IPC endpoints, timeouts, process/Job handles, termination, exit confirmation, and cleanup coordination.
- **Bootstrap is trusted Worker startup code:** it validates startup parameters and runtime prerequisites before any plugin source can be imported.
- **Plugin code is untrusted input at the Host boundary:** it is never imported or executed in the Host process.

The intended data path is:

`User algorithm → Worker → versioned IPC → Host RPC adapter → Host Evaluator → hydraulic backend`

The Worker never receives the real Evaluator, WNTR model, solver/backend objects, GUI objects, Host callbacks, internal caches, or privileged Service handles.

### 1.1 What the first prototype is—and is not

Stage A is a **trusted-code real-subprocess prototype**. It proves package separation, process startup, IPC, RPC, and lifecycle mechanics using repository-authored or otherwise trusted test algorithms.

Stage A is not a security sandbox for arbitrary user code. It must not be exposed as a production plugin execution route and must not silently fall back to in-process execution.

AppContainer, Job Object enforcement, ACLs, hard storage isolation, and any claimed network restriction require separate native evidence before arbitrary user-plugin execution can be enabled.

---

## 2. Accepted architectural decisions

The following decisions are the baseline for implementation. Reopen them only when repository inspection or a concrete test demonstrates a contradiction.

### 2.1 Host and Worker ownership

1. Host constructs the trusted problem using the existing problem-building path.
2. Host creates exactly one real API v2 Evaluator for a run using the existing internal evaluator construction path (`api._build_evaluator()`).
3. Host retains ownership of the Evaluator and its private runtime, hydraulic backend, cache, and counters.
4. Worker receives only serializable public DTOs and a Remote Evaluator façade.
5. The Remote Evaluator implements the API v2 surface over IPC. Its `close()` closes only the local façade; it never closes Host resources.
6. Host closes the real Evaluator only after the Worker has exited or been confirmed terminated and no Host evaluation operation remains active.
7. Host independently validates the Worker result and re-evaluates the reported best candidate through the trusted Evaluator.

### 2.2 API v2 and legacy compatibility

- The public API v2 model behavior remains unchanged.
- The current public optimization route still uses the legacy experiment runner; it must not be silently rerouted as part of the prototype.
- The prototype has a dedicated explicit trusted-test entry point.
- No in-process fallback is permitted.
- Worker imports must not transitively import `wds_optimizer.api`, Streamlit, GUI modules, WNTR, hydraulic backends, or the real Host Evaluator.
- The top-level `wds_optimizer/__init__.py` import behavior must be accounted for. Importing a submodule does not automatically imply an isolated package import.

### 2.3 Runtime

- Use a fixed, product-controlled CPython executable and trusted bootstrap.
- The initial candidate is the selected embeddable CPython runtime, subject to actual compatibility evidence.
- Launch the interpreter with isolated startup settings appropriate to the chosen runtime. Do not assume CPython flags have identical behavior in a frozen executable.
- Use explicit controlled import paths. Do not depend on the current working directory, user site-packages, arbitrary environment paths, or plugin-controlled paths.
- NumPy and every required native extension/DLL must be proven to load from the curated Worker layout.
- Keep Host and Worker packaging/dependency collection separate. Do not collect WNTR, Streamlit, Plotly, or unrelated Host dependencies into the Worker.

### 2.4 IPC and process launch

The eventual Stage A Windows subprocess prototype uses two unidirectional anonymous pipes:

- Host → Worker: Host owns the write endpoint; Worker inherits the read endpoint.
- Worker → Host: Worker inherits the write endpoint; Host owns the read endpoint.

Only the two Worker endpoints may be inherited. The launcher passes exactly those endpoints through an explicit Windows handle-inheritance list. The numeric handle values are passed to the fixed trusted bootstrap as decimal command-line arguments; inheritance alone does not tell the child their values.

Do not use stdout/stderr or environment variables as the IPC transport.

The bootstrap validates the arguments and pipe handles before normal protocol traffic. It rejects missing, malformed, out-of-range, zero, invalid, non-pipe, or identical handle values. Directional handshake tests must fail closed.

The Host sends a fixed 22-byte preamble before normal messages:

- 4 bytes: ASCII `WDSW`
- 2 bytes: unsigned big-endian bootstrap protocol version (initially 1)
- 16 bytes: raw UUIDv4 run ID

The Worker validates the preamble and sends `hello` as its first normal message. The Host verifies the run ID and protocol/build compatibility before initialization.

The preamble correlates a run; it is not authentication. The Worker is not trusted merely because it knows the run ID.

### 2.5 Message envelope and framing

The target envelope is:

- `protocol_version`
- `run_id`
- per-direction `sequence`
- unique `message_id`
- `correlation_id` (nullable where explicitly allowed)
- `type`
- `payload`

Requirements:

- Strict UTF-8 and JSON parsing.
- Four-byte length prefix and a documented maximum frame size.
- Reject duplicate JSON keys, non-finite JSON numbers, unknown fields, invalid types, unsupported versions, wrong direction, invalid sequence, duplicate/replayed IDs, invalid correlation, and illegal message order.
- Every payload has an exact schema; unknown keys are rejected.
- One in-flight evaluation batch per run in the first prototype.
- One serialized writer per direction. Frames must never interleave.
- EOF, broken pipe, or process exit without a valid terminal message is a supervisor-level transport/forced-termination outcome, not a fabricated protocol error.

The current `sandbox/protocol.py` provides bounded length-prefixed JSON framing, duplicate-key rejection, non-finite-number rejection, the run-scoped envelope, the closed A2.2 application message registry, DTO validation, session-wide sequencing/replay/correlation enforcement, and fail-closed state transitions. The developer reported successful Windows verification of the A2.2 focused test groups at commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`; the evidence is recorded in section 7.3.

### 2.6 Evaluator RPC semantics

- Wire candidate arrays are candidate-major. The Host adapter maps them to the existing API v2 population matrix orientation `[NVar, NPopulation]`.
- Preserve candidate order and return exactly one result per accepted candidate on success.
- For `return_hydraulics=false`, Host calls `Evaluator.evaluate_population()`.
- For `return_hydraulics=true`, exactly one candidate is allowed and Host calls `Evaluator.evaluate(candidate, return_hydraulics=True)`.
- The population method does not accept a `return_hydraulics` parameter.
- Validate a complete request before starting evaluation; do not return partial population results.
- The Host Evaluator checks cancellation before a population and between candidates, but cannot interrupt a hydraulic solve already in progress.
- Worker-supplied diagnostics contain only `algorithm_specific`. Host supplies authoritative `nfe`, `n_sim`, and elapsed runtime.
- The Host validates the final result and independently evaluates the best candidate.

### 2.7 Serialization rules

- Public API v2 model semantics must not be silently changed to fit transport constraints.
- `EvaluationResult.feasible` must equal `(violation == 0)`.
- Nonconverged result values must satisfy the exact model invariants, including `+inf` cost, `INVALID_VIOLATION`, and absent hydraulic arrays.
- JSON cannot represent infinity. Encode positive infinity as `null` only in explicitly permitted nonconverged cost and convergence-history cost fields; reconstruct and validate it on the receiving side.
- Do not permit null cost for a converged result or arbitrary nonconverged violation values.
- Transport caps for frame size, candidate count, dimensions, metadata, diagnostics, strings, nesting, and integer magnitude are new Worker transport-profile restrictions. They are not existing `AlgorithmConfig` model guarantees. Select, document, test, and approve them before freezing the protocol.

### 2.8 Static plugin metadata and source lifecycle

- Host reads one immutable source snapshot and hashes the exact original bytes with SHA-256.
- Host statically parses API v2 metadata without importing or executing plugin code.
- Require exactly one direct module-level simple assignment to `ALGORITHM_META`; reject duplicate, nested, dynamic, or non-literal bindings according to the agreed parser rules.
- Use `ast.literal_eval()` on the assignment value, then the API v2 metadata validator.
- Worker independently verifies source size, digest, strict UTF-8 decoding (with only the explicitly accepted BOM behavior), and normalized metadata before import.
- Source is transferred over IPC, never placed on the command line.
- Worker imports source only after the explicit execute transition.
- The existing legacy `plugin_metadata.parse_plugin_metadata()` is an API v1 parser; it is not a substitute for the API v2 extraction path.

### 2.9 Cancellation, terminal arbitration, and cleanup

Host and Worker each use one serialized writer for their outgoing direction.

For each accepted `evaluate_batch`, Host records one outstanding request and commits exactly one correlated `evaluation_result` while the pipe remains usable.

The batch-response reservation and Host cancellation decision share one arbitration lock:

- If response reservation wins, the complete response frame is written first; a later `cancel` follows.
- If cancellation wins before response reservation, Host writes `cancel` and then the one matching `evaluation_result(status="cancelled", results=[])`.
- Worker processes `cancel` and sets its cancellation state, but keeps the corresponding RPC pending until the correlated batch response arrives. A cancelled batch response resolves the RPC; it is not the run's terminal message.
- Once frame writing begins, finish that frame as the same frame. A broken pipe is a transport failure, not a reason to replace the response.
- Worker terminal arbitration is atomic: exactly one of `complete`, `cancelled`, or `failure` may be committed.
- If Worker processes cancellation before terminal commitment, cancellation wins. If terminal commitment wins first, a later cancellation request is recorded as ineffective and must not rewrite the outcome.
- If Worker ignores cancellation, Supervisor enforces the configured grace/deadline, terminates the Job/process, and confirms process exit. Without a received terminal message, report forced termination, not a fabricated `cancelled` or `complete`.

Ownership and cleanup:

- Host owns the real Evaluator.
- Worker owns only its remote façade and inherited pipe endpoints.
- Supervisor owns process/thread/Job handles and Host-side pipe endpoints.
- Host serializes access to its single real Evaluator operation.
- Close the real Evaluator only after Worker exit/confirmed termination and completion of any active Host evaluation.
- Close pipe endpoints and run resources only after their owners have stopped using them.
- Retain the Worker lease until process exit, active Host evaluation completion, handle closure, and run/profile/workspace cleanup are confirmed.
- If cleanup is uncertain, retain the lease and report the sandbox unavailable; do not reuse the run slot.

A hydraulic solve already executing in Host cannot be interrupted by Worker termination. A separate Host-side solve timeout/recovery policy is required before production.

---

## 3. Threat model and protection policy

The existing `p2-threat-protection-checklist.md` remains the detailed threat register. Its status vocabulary is authoritative: PROPOSED, ACCEPTED, IMPLEMENTATION REQUIRED, IMPLEMENTED — NOT VERIFIED, VERIFIED, and OUT OF SCOPE.

Do not mark a threat VERIFIED merely because a related class, Windows API call, or unit test exists. Record the acceptance test, environment, exact command, result, and relevant build/runtime identity.

### 3.1 Threat areas to track

The threat register includes, among others:

- T1: plugin crash or Host unresponsiveness.
- T2: access to trusted Evaluator/Solver/internal objects.
- T3: modification of trusted WDS assets.
- T4: cross-run private data access.
- T5: forged or invalid data sent to Host.
- T6: execution continuing after cancellation/completion.
- T7: CPU/memory exhaustion.
- T8: disk exhaustion and storage impact.
- T9: network access.
- T10: personal-file access.
- T11: excessive child processes/threads.
- T12: incomplete cleanup and orphaned resources.
- T13: IPC/Supervisor identity or trust-boundary spoofing.
- T14: malformed/oversized IPC and resource exhaustion.
- T15: path traversal, links, or reparse-point escape.

The exact accepted scope and required protection for each threat must remain aligned with the detailed checklist. Do not silently convert every proposed threat into a product promise.

### 3.2 Resource controls

- CPU time, memory, process count, and wall-clock controls are to be implemented and verified through the appropriate Windows Job Object mechanisms where accepted.
- A configured limit is not evidence of enforcement. Read back the applied configuration and test actual behavior under the intended Worker token/runtime.
- Thread and handle counts are not automatically hard-bounded by the basic Job limits; document residual exposure and decide whether additional controls are required.
- A Worker process limit of one does not by itself prove that no child process can be created; test the actual Job policy and breakaway behavior.

### 3.3 Filesystem and hard-disk isolation

**Hard per-run and aggregate storage isolation remains an independent production release gate.**

The existing service contract explores a restricted resource-broker design and a dedicated fixed-capacity NTFS volume with per-run identities/quotas as a candidate. It is not a verified solution and must remain subject to native feasibility evidence.

A hard disk limit may not be claimed until all Worker-writable locations are covered, including Workspace, TEMP/TMP, LOCALAPPDATA, working directories, runtime-generated files, and any other writable path.

Soft monitoring, periodic cleanup, or a disk-full recovery handler are not substitutes for a required hard limit.

No disk, VHD, quota, volume, or destructive filesystem experiment is authorized by this roadmap. Such experiments require a separate explicit plan and authorization.

### 3.4 Network policy

Do not claim network denial merely because the product is expected to work offline or because the Worker does not intentionally use networking. If network denial becomes an accepted product requirement, define the threat, enforcement boundary, and native tests before claiming it.

### 3.5 User personal files

The existing threat checklist records a distinction between protecting WDS trusted assets/private runs and promising protection for every personal file belonging to the interactive OS user. Preserve that boundary unless a product decision explicitly changes it.

---

## 4. Staged implementation roadmap

The work is deliberately ordered to avoid building the entire security stack before the basic Worker architecture is useful.

### Stage A — Trusted-code real-subprocess prototype

**Purpose:** prove the separate-process architecture and the API v2 Worker execution path using trusted test code only.

#### A0. Contract and baseline

- Keep this master plan, service contract, threat checklist, and API v2 contracts mutually consistent.
- Inspect the current repository and record baseline tests/branch state before implementation.
- Keep changes on `work/p2-windows-sandbox`; no per-change branch creation and no merge to `main`.

**Acceptance evidence:** documented baseline, clean/understood worktree, no legacy route changes.

#### A1. Worker Runtime and Trusted Bootstrap

- Audit the actual import graph starting at `wds_optimizer/__init__.py` and API v2 modules.
- Create a curated Worker package boundary that avoids Host-only dependencies.
- Implement a fixed trusted bootstrap and explicit controlled import paths.
- Evaluate the embeddable CPython candidate and prove required standard-library imports.
- Prove NumPy import and native DLL closure, or record the precise blocker and smallest viable alternative.
- Keep Host and Worker packaging separate; add a separate Worker spec only if justified.
- Add import-boundary, bootstrap, controlled-path, missing-runtime, and real-subprocess tests.
- Do not implement IPC, plugin import, algorithm execution, or native isolation in this phase.

**Acceptance evidence:** real subprocess starts with the selected interpreter; import audit proves no Host-only modules are loaded; runtime/dependency evidence is recorded.

#### A2. IPC transport and Windows handle launch

- Implement the two anonymous pipes and explicit child-handle inheritance list.
- Pass numeric inherited handle values only to the fixed bootstrap.
- Validate handles and pipe directions.
- Implement the 22-byte run-ID preamble and first-message hello handshake.
- Implement bounded framing and strict UTF-8/JSON parsing.
- Add exact envelope, message schemas, sequence, correlation, direction, and state-machine validation.
- Select and document transport caps as a separate profile.

**Acceptance evidence:** real subprocess bidirectional tests, invalid-handle/handshake tests, framing/schema negative tests, EOF and broken-pipe behavior. These tests prove Stage A mechanics, not AppContainer isolation.

#### A3. Host Evaluator RPC adapter and Worker Remote Evaluator

- Create one Host-owned real Evaluator per run.
- Implement the narrow Host RPC adapter and Worker Remote Evaluator façade.
- Implement candidate-major wire vectors and matrix orientation conversion.
- Implement the single-candidate hydraulics rule.
- Enforce one in-flight batch and exact response correlation.
- Keep Host counters authoritative.

**Acceptance evidence:** real subprocess tests for single and batch evaluations, ordering, orientation, cache/counter behavior, invalid inputs, hydraulics, and evaluator ownership.

#### A4. Static metadata, source snapshot, and plugin lifecycle

- Implement API v2 static AST metadata extraction on the exact source snapshot.
- Hash source bytes and validate digest/size on Worker.
- Compare normalized metadata independently on Host and Worker.
- Import source only after the explicit execute message.
- Map import/entrypoint/runtime failures to deterministic bounded failure codes.
- Do not import source in Host.

**Acceptance evidence:** tests prove dynamic metadata is rejected without execution; source tampering, invalid encoding, digest mismatch, metadata mismatch, missing entrypoint, and import-time failures are contained in Worker.

#### A5. Cancellation, terminal arbitration, and cleanup

- Implement the shared Host batch-response/cancellation arbitration.
- Implement Worker cancellation processing and one terminal arbiter.
- Add bounded cancellation grace/deadline and forced termination.
- Confirm process exit before releasing handles or Worker lease.
- Add Host-side active-evaluation tracking and evaluator close ordering.
- Specify a Host hydraulic-solve timeout/recovery policy before production use.

**Acceptance evidence:** deterministic state/race tests plus real subprocess tests for cancellation at every boundary, ignored cancellation, Worker crash, timeout, pipe failure, cleanup, and no duplicate terminal.

#### A6. End-to-end trusted prototype

- Run one repository-authored test algorithm through the dedicated prototype entry point.
- Use a representative test network and real Host Evaluator.
- Verify Host-side final candidate re-evaluation.
- Verify legacy optimization route remains unchanged.
- Benchmark basic startup, import, serialization, IPC, evaluation throughput, and end-to-end wall time.
- Document limitations and do not expose arbitrary user plugins.

**Acceptance evidence:** reproducible integration command and recorded output; no silent in-process fallback; no claims of native security isolation.

### Stage B — Native Windows isolation and enforcement

**Purpose:** establish actual Windows security enforcement before arbitrary user code is enabled.

#### B1. AppContainer identity and token

- Create/configure the intended AppContainer identity.
- Verify the actual Worker token and AppContainer SID before user source import.
- Verify effective access, not merely requested configuration.
- Fail closed if token creation, assignment, or read-back fails.

#### B2. Job Object enforcement

- Assign the Worker to the Job while suspended and before resuming trusted bootstrap/user source.
- Apply and read back accepted process, memory, CPU/time, and kill-on-close policies.
- Test child-process behavior, breakaway behavior, timeout, termination, and cleanup.
- Confirm process exit after termination.

#### B3. Handle and IPC isolation

- Prove only the intended IPC handles are inherited.
- Verify unrelated Host handles are not exposed.
- Verify the Worker cannot access management/service IPC or privileged handles.
- Test malformed IPC, endpoint closure, and process-exit behavior on the packaged runtime.

#### B4. ACL and filesystem access

- Define protected runtime, workspace, temporary, and product-data locations.
- Verify effective ACL behavior under the actual Worker identity.
- Test denial of Host binaries/configuration, other run data, and protected paths.
- Test standard-user startup and fail-closed behavior.

#### B5. Runtime/package closure

- Run the curated Worker package under the real AppContainer/Job configuration.
- Prove Python, NumPy, native extensions, and required DLLs load without broadening access.
- Test on the supported Windows editions/builds and standard-user configuration.

**Stage B acceptance:** native tests on the intended Windows environment prove the actual token, Job membership/configuration, handle inheritance, ACL behavior, process limits, termination, and package closure. Mocks and generic subprocess tests are not native enforcement evidence.

### Stage C — Production release gates

Do not enable arbitrary user-plugin execution until all applicable gates pass:

1. All accepted threat controls have implementation and evidence.
2. Worker runtime and dependency closure are verified for the supported Windows/Python matrix.
3. All plugin execution entry points go through the Supervisor.
4. A second run is rejected with a deterministic `WORKER_BUSY` outcome if the product policy allows only one active Worker.
5. There is no silent in-process fallback.
6. Host validates every Worker result and re-evaluates the best candidate.
7. Cancellation, timeout, crash, cleanup, and recovery behavior are tested.
8. Transport and resource caps are approved, documented, and benchmarked.
9. Performance is benchmarked on small and large networks and representative GA, PSO, DE, and SADE workloads.
10. Hard per-run and aggregate disk isolation is independently verified if retained as a mandatory product requirement. If it is unproven, arbitrary user-plugin execution remains disabled under that policy.
11. Network restrictions are claimed only if they are an accepted requirement and independently verified.
12. User-facing consent, failure, cancellation, and recovery behavior is complete.
13. Release documentation accurately distinguishes verified controls from residual risks.

---

## 5. Required test and evidence discipline

Every control must have a test or a documented reason why it requires native/manual evidence.

### 5.1 Test layers

| Layer | What it can establish | What it cannot establish alone |
|---|---|---|
| Unit tests | Input validation, schemas, state machines, mapping, deterministic error handling | Windows kernel enforcement |
| Package/import tests | Curated import closure in the tested interpreter | AppContainer/ACL enforcement |
| Real subprocess tests | Process boundary, IPC behavior, crashes, EOF, basic lifecycle | Native security token/Job/ACL guarantees |
| Win32 integration tests | Actual handle inheritance, Job, token, ACL behavior in the tested environment | Universal support across untested Windows configurations |
| Packaged-runtime tests | Dependency/DLL closure and behavior of the shipped Worker | Untested OS editions or configurations |
| Adversarial tests | Specific tested hostile inputs and bypass attempts | Absence of all possible vulnerabilities |

### 5.2 Evidence record

For each security acceptance test, record:

- Threat/control ID.
- Test name and exact command.
- Repository commit SHA.
- Windows edition/build and architecture.
- Python/Worker runtime identity and package build.
- Whether the test was elevated or standard-user.
- Exact result, exit code, and relevant output.
- Any skipped test and why it was skipped.
- Status: IMPLEMENTED — NOT VERIFIED or VERIFIED.

Never mark a native control VERIFIED from a mocked test.

### 5.3 Execution and approval workflow

- Design and code changes may be prepared without asking the user to approve every small architectural decision.
- Before a test that executes code, changes the OS, requires elevation, creates/deletes system resources, modifies ACLs, or performs native experiments, present the exact command, expected effects, risks, and cleanup. Obtain explicit user approval for that test/action.
- Routine repository unit tests may be run in the development environment when available; report exact commands and results.
- Do not run destructive filesystem, VHD, quota, disk, account, service-installation, or privileged experiments without a separate explicit authorization.
- Do not commit, push, merge, or alter the default branch without explicit authorization.
- Keep work on `work/p2-windows-sandbox` unless the user changes that instruction.

---

## 6. Current repository artifacts and their roles

| Artifact | Role |
|---|---|
| `docs/development/p2-sandbox-master-plan.md` | This master architecture contract and implementation roadmap |
| `docs/development/p2-sandbox-service-contract.md` | Restricted privileged resource-broker/service candidate and hard storage-isolation contract |\n| `docs/development/p2-ipc-protocol-contract.md` | Run-scoped IPC preamble, initial handshake, A2.2 message registry, session sequencing/correlation, and state-machine contract |
| `docs/development/p2-threat-protection-checklist.md` | Threat register, protection status vocabulary, and acceptance criteria |
| `src/wds_optimizer/algorithm_api/` | Public API v2 models, metadata, evaluator, runner, and related contracts |
| `src/wds_optimizer/algorithm_api/sandbox/` | Existing sandbox framing, launcher, policy, and lifecycle foundations; inspect before extending |
| `WDS_Optimizer.spec` | Existing Host packaging specification; do not contaminate it with Worker-only packaging |

This master plan supplements the detailed service and threat documents; it does not silently replace their specific requirements. If two documents conflict, stop and reconcile the conflict explicitly rather than choosing whichever requirement is easier.

---

## 7. Historical implementation and verification log

> This section is retained as the chronological record of implementation slices and developer-reported evidence. Its older status statements and next-action notes are point-in-time history; use Section 0 for the current phase, checklist, blockers, and next action.

## 7. Current execution status and implementation history

### 7.1 Verified repository test results

The following results were reported by the developer after pulling the corresponding commits on the Windows development machine:

| Repository state | Command group | Result |
|---|---|---|
| `a4783cea55bdcf537cd5fc0c39006262af633043` | Windows process, pipes, and IPC tests | 64 passed |
| `a4783cea55bdcf537cd5fc0c39006262af633043` | Foundation, bootstrap, runtime builder, and manifest tests | 64 passed |
| `8ae05911231e65b9494a7296d44dc0b14c355c9a` | Windows run-scoped subprocess handshake and regression group | 2 + 131 passed |
| `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2` | Protocol session, IPC, and Windows process tests | 90 passed in 3.31s |
| `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2` | Windows pipes and real-subprocess protocol tests | 5 passed in 2.15s |
| `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2` | API v2 metadata/models, plugin metadata, sandbox foundation, bootstrap, runtime builder, and manifest regression group | 231 passed in 11.83s |
| `fcb595fecdf81dff4aef1269a09819a9745bee34` | A3.1 Evaluator RPC/Protocol Session tests | 30 passed in 1.19s |
| `fcb595fecdf81dff4aef1269a09819a9745bee34` | Worker Runtime builder/manifest/bootstrap tests | 28 passed in 2.82s |
| `fcb595fecdf81dff4aef1269a09819a9745bee34` | IPC, Windows process, Windows pipes, and foundation regression tests | 108 passed in 1.83s |

At commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`, the developer reported **326 passed, 0 failed** across the three A2.2 command groups (90 + 5 + 231). The Windows pipe group includes the actual fixed-bootstrap subprocess control exchange and its negative cases. These results establish the tested protocol, DTO validation, runtime regression, and Windows subprocess behavior only; they do not establish native AppContainer, Job Object enforcement, ACL, hard-storage, network, or production isolation. The results are developer-reported; this repository document does not imply an independent rerun by CI.

### 7.2 A2.1 run-scoped handshake implementation status

**Initial handshake status: VERIFIED for the tested Windows development environment** at commit `8ae05911231e65b9494a7296d44dc0b14c355c9a`. The developer ran the Windows-only fixed-bootstrap subprocess test (2 passed) and the stated regression group (131 passed). The native subprocess case exercises actual inherited anonymous-pipe endpoints, the 22-byte run preamble, and the correlated run-scoped hello/ready handshake. This verifies the tested Stage A transport path, not Windows security isolation.

### 7.3 A2.2 session, schema, and subprocess control exchange

**A2.2 focused verification: PASS on the developer's Windows 10 Pro x64 environment** at commit `29fe3701a0bd6db42ca30f76f7dcf65129b3b2e2`.

The developer reported the following exact commands and results:

```powershell
pytest tests/test_algorithm_api_sandbox_protocol_session.py tests/test_algorithm_api_sandbox_ipc.py tests/test_algorithm_api_sandbox_windows_process.py -q
# 90 passed in 3.31s

pytest tests/test_algorithm_api_sandbox_windows_pipes.py -q
# 5 passed in 2.15s

pytest tests/test_algorithm_api_metadata.py tests/test_algorithm_api_models.py tests/test_algorithm_api_plugin_metadata.py tests/test_algorithm_api_sandbox_foundation.py tests/test_algorithm_api_worker_bootstrap.py tests/test_algorithm_api_worker_runtime_builder.py tests/test_algorithm_api_worker_runtime_manifest.py -q
# 231 passed in 11.83s
```

Total: **326 passed, 0 failed**. The second group includes real Windows pipe/subprocess protocol tests, including the initialize → source verification → execute-authorization control exchange and negative cases present in the suite. No supplied plugin source is imported or executed by this self-check.

This evidence supports the following limited status:

- A2.1 run-scoped pipe handshake: **VERIFIED for the tested Windows environment**.
- A2.2 protocol registry, session sequencing/correlation/state validation, DTO validation, provisional profile validation, and tested trusted-bootstrap subprocess control exchange: **VERIFIED for the test cases and environment recorded above**.
- Transport profile values: **PROVISIONAL — NOT APPROVED** pending representative payload measurement and product-level approval.
- Additional adversarial broken-pipe/replay coverage and integration with the full Host Supervisor/RPC adapter: **OUTSTANDING**.
- A3.1 Host Evaluator RPC adapter and Worker Remote Evaluator façade: **VERIFIED for the reported Windows test groups** at `fcb595fecdf81dff4aef1269a09819a9745bee34` (166 passed across the three focused command groups). This verifies in-memory RPC behavior and regressions, not real subprocess RPC.
- A3.2 fixed-bootstrap real Windows subprocess RPC test path: **IMPLEMENTED — NOT YET VERIFIED**; the new test requires the pinned CPython/Windows x64 NumPy wheel to build the isolated runtime. Full Supervisor integration and cancellation arbitration remain outstanding.
- Plugin import/dispatch, end-to-end algorithm run, and A4 lifecycle: **NOT IMPLEMENTED / OUTSTANDING**.

The results do not prove AppContainer, Job Object resource enforcement, ACL, network denial, filesystem isolation, hard per-run or aggregate disk limits, or arbitrary user-code isolation. Do not enable plugin dispatch.

### 7.4 Immediate next action

1. Review the exact API v2 DTO mapping and transport-profile limits against representative real network payloads; do not freeze caps based only on passing unit tests.
2. Add further negative subprocess coverage for broken pipes and failures after initialization/source verification, including Supervisor-observed transport failure and cleanup behavior.
3. Run the new A3.2 real trusted-bootstrap subprocess RPC test on Windows; then integrate the adapter with the per-run Supervisor/evaluator factory, implement cancellation during evaluation, and verify deterministic ownership/cleanup.
4. Keep source import and algorithm dispatch disabled until A4 and all applicable security release gates are complete.
5. Keep all work on `work/p2-windows-sandbox`; do not create a per-change branch or merge to `main`.

**Definition of done for the overall sandbox:** all applicable Stage A, B, and C acceptance gates have evidence; arbitrary user-plugin execution remains disabled until the required gates are actually verified.


### 7.5 A3.1 implementation slice

The initial Host Evaluator RPC layer has been added on `work/p2-windows-sandbox`:

- `sandbox/evaluator_rpc.py`: Host-only Evaluator adapter; excluded from the Worker runtime.
- `sandbox/remote_evaluator.py` and `sandbox/evaluator_rpc_dto.py`: Worker-side façade and pure DTO conversion; these are the only new RPC modules added to the curated Worker runtime.
- `evaluation_result` now carries Host-authoritative cumulative `nfe` and `n_sim`; the protocol enforces safe integer bounds, `n_sim <= nfe`, and monotonic counters.
- Candidate-major wire DTOs are converted to/from the API v2 population orientation `[NVar, NPopulation]`; results preserve candidate order.
- Hydraulic data is returned only for a single candidate; pressure arrays are checked against junction count and velocity arrays against pipe count.
- The Worker runtime allowlist and manifest fixtures include the façade module.
- New tests cover in-memory request/response flow, ordering/orientation, hydraulics, counters, DTO conversion, and adapter ownership.

**Status: VERIFIED for the reported Windows test groups** at `fcb595fecdf81dff4aef1269a09819a9745bee34`: 30 RPC/protocol tests, 28 runtime/bootstrap tests, and 108 IPC/process/pipes/foundation tests passed (166 total). This does not establish real subprocess RPC or full Supervisor integration. User plugin import and dispatch remain disabled.


### 7.6 A3.2 initial real-subprocess RPC test path

A fixed trusted-bootstrap test mode and Windows integration test have now been added:

- worker_bootstrap.py --rpc-self-check verifies and activates the curated Worker runtime, accepts the versioned initialize/source-snapshot/execute control sequence, and exercises the actual WorkerRemoteEvaluator over the inherited anonymous pipes.
- The Worker performs one population evaluation and one single-candidate hydraulic evaluation through RPC, then sends a protocol-validated terminal result. The source snapshot is used only for protocol/hash verification; it is never imported or executed.
- tests/test_algorithm_api_sandbox_windows_rpc.py launches the fixed bootstrap as a real Windows subprocess and serves both requests with the Host-only HostEvaluatorRpcAdapter and a deterministic repository-owned fake Evaluator. It checks matrix orientation, ordering, hydraulic dimensions, Host counters, terminal completion, and process exit.
- The integration test builds a fresh curated runtime with the exact pinned NumPy wheel for the active CPython version. It skips with an explicit reason if that wheel is not available in .worker-runtime-input or WDS_NUMPY_WHEEL.

**Status: VERIFIED on the developer's Windows environment at commit d722f78800f7bd9ba82ef3ec2c3445e379257819.** The developer reported:

```powershell
pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
# 1 passed in 18.48s
```

This verifies the fixed trusted-bootstrap real-subprocess RPC path, including runtime/NumPy preflight, inherited-pipe handshake, population and single-candidate evaluation, Host counter/result checks, terminal completion, and Worker exit. It is not an end-to-end user algorithm execution and not a native AppContainer/ACL/storage-isolation test. Full Supervisor integration and cancellation remained outstanding at that commit. Plugin source import and dispatch remain disabled.




### 7.8 A3.3 Worker-side asynchronous cancellation reception — initial slice

The Worker Remote Evaluator now has a single-reader control channel:

- `start_control_reader()` starts one dedicated daemon reader for the Host-to-Worker endpoint. The first evaluation call also starts it automatically.
- The reader is the sole consumer of Host-to-Worker messages after it starts. It validates each frame through the existing `ProtocolSession`, records an asynchronous `cancel` signal, and queues correlated `evaluation_result` messages for the synchronous Evaluator façade.
- `is_cancelled()` and `check_cancelled()` expose the run cancellation signal. `check_cancelled()` is suitable as the `AlgorithmContext.cancellation_check` callback.
- If cancellation arrives during an evaluation request, the reader consumes both the `cancel` control message and the matching cancelled evaluation response. The outstanding RPC is therefore resolved before `OptimizationCancelled` is raised.
- Unexpected inbound messages, EOF, malformed frames, and reader failures are surfaced as transport/protocol failures; they are not converted into successful cancellation or fabricated terminal messages.
- After receiving the Worker terminal message, the Host/Supervisor closes its Host-to-Worker write endpoint. This EOF is the reader's orderly end-of-run signal; `close()` then releases Worker-side state, while bootstrap retains ownership of the endpoint bundle and performs final idempotent cleanup. The Windows subprocess RPC test now exercises this shutdown ordering.

Focused tests were added for cancellation while algorithm code is between evaluator calls and cancellation during an outstanding RPC.

**Status: VERIFIED for the reported Windows development environment** at commit `acffb117deade3bd476b5f0eb5c556ccc0660d42`. The developer reported `pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q` → **2 passed in 31.58s**, and `pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q` → **35 passed in 0.62s**. This verifies the fixed trusted-bootstrap normal RPC and cooperative cancellation test paths, plus the focused Host/Worker cancellation and protocol cases. The tests do not import or execute the supplied source snapshot. It does not verify production algorithm cancellation wiring, the per-run Supervisor, wall-clock timeout enforcement, forced Job termination, crash/EOF recovery, or native security isolation.



Next sequence:

1. Run the focused Worker/Host cancellation and ProtocolSession tests on Windows.
2. Run the real Windows subprocess RPC regression.
3. Real subprocess cooperative cancellation test: VERIFIED at `acffb117deade3bd476b5f0eb5c556ccc0660d42` (2 Windows RPC tests passed, including cancellation).
4. Integrate the Remote Evaluator cancellation callback with the per-run Supervisor and AlgorithmContext when the trusted prototype entry point is implemented.
5. Keep plugin source import/dispatch disabled until A4 and all applicable native security release gates are complete.
### 7.7 A3.3 Host-side cancellation arbitration — first implementation slice

The Host Evaluator RPC adapter now has a run-scoped cancellation signal and per-batch response/cancellation arbitration:

- `HostEvaluationControl` is intended to be created before the Host Evaluator; its `is_cancelled` method is passed to the Evaluator as its `cancellation_check` callback.
- `HostEvaluatorRpcAdapter.request_cancel()` sets the shared cancellation signal and arbitrates cancellation against the active batch response.
- If cancellation wins before response reservation, Host writes `cancel` followed by the matching `evaluation_result(status="cancelled", results=[])`.
- If response reservation wins, Host completes the correlated `evaluation_result` write before sending `cancel`.
- Arbitration state is per batch, so ordinary successful evaluation batches do not prevent subsequent batches.
- Unsolicited `OptimizationCancelled` exceptions are propagated unless the Host cancellation signal is actually set.
- Focused tests cover cancellation winning during an evaluation, response reservation winning before a later cancel, and idempotent cancellation signaling.

**Status: IMPLEMENTED — NOT YET VERIFIED.** The new adapter changes and tests have not yet been run on the developer's Windows environment. This slice does not yet provide the complete Worker-side asynchronous cancellation reader, terminal cancellation arbitration for a running algorithm, or the per-run Supervisor. Do not treat A3.3 as complete until those pieces and lifecycle/cleanup tests pass.

Next implementation sequence:

1. Verify the Host adapter cancellation tests and existing two-batch Windows subprocess RPC regression.
2. Implement the Worker-side control-message handling so cancellation is observed even when the algorithm is not currently waiting for an evaluation response.
3. Add a per-run Supervisor that owns the Worker process, protocol session, Host Evaluator, RPC loop, wall-clock deadline, terminal result, and cleanup ordering.
4. Add real-subprocess tests for cooperative cancellation, timeout, Worker crash/EOF, forced Job termination, and cleanup failure. Never fabricate a terminal protocol message after transport failure.
5. Keep the production Worker suspended/inactive until the independent ACL and hard-storage gates are verified. No plugin dispatch is enabled by this work.


### 7.9 A3.3 real Windows subprocess cancellation test path

The fixed trusted bootstrap now has a dedicated --rpc-cancel-self-check mode and the Windows RPC test suite includes a real inherited-anonymous-pipe cancellation case:

- Host and Worker complete the ordinary run-scoped handshake, initialize, source-snapshot verification, and fixed execute authorization.
- Worker sends one real evaluate_batch request through WorkerRemoteEvaluator; its dedicated control-reader thread remains active while the synchronous RPC call waits for the response.
- A repository-owned blocking Host Evaluator signals when evaluation begins. The test then calls HostEvaluatorRpcAdapter.request_cancel(), which sets the run cancellation signal and sends the asynchronous cancel message.
- The Host Evaluator observes cancellation and raises OptimizationCancelled. The adapter sends the correlated evaluation_result(status="cancelled", results=[]) after the cancel message.
- Worker must consume both messages, raise OptimizationCancelled from the outstanding façade call, and send the protocol terminal cancelled message with no partial result.
- The test verifies terminal protocol state, normal subprocess exit, empty stdout/stderr, and endpoint cleanup. The fixture source snapshot is never imported or executed.

**Status: VERIFIED for the reported Windows development environment** at commit `acffb117deade3bd476b5f0eb5c556ccc0660d42`: `pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q` → **2 passed in 31.58s**. The earlier normal RPC/shutdown path also passed independently at commit `92627da26bc4498a67fa1e4fb72d33fa99d8f918` (1 passed in 20.57s).



Run after pulling the cancellation-test commits:

    pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
    pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q

A passing cancellation test verifies cooperative cancellation for this fixed trusted test mode only. It does not yet verify production algorithm integration, cancellation between arbitrary algorithm instructions, Supervisor deadlines, forced process/Job termination, crash/EOF recovery, or native security isolation. Those remain A3.4/A4 work. Plugin source import and dispatch remain disabled.


### 7.10 A3.3 verification record and A3.4 boundary

The developer has now reported successful Windows execution of the cooperative RPC cancellation test path:

    pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
    # 2 passed in 31.58s

    pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q
    # 35 passed in 0.62s

**A3.3 cooperative Host/Worker RPC cancellation: VERIFIED for these tests and the reported Windows environment.** The verified scope is limited to the Host cancellation signal/response arbiter, the Worker single-reader asynchronous control channel, and the fixed trusted-bootstrap real-subprocess RPC/cancellation test. No arbitrary algorithm source is imported or executed.

**A3.4 is the next implementation slice: per-run Supervisor and lifecycle ownership.** Before implementing it, define and test the Supervisor state machine and ownership contract. The Supervisor design must account for:

- One run ID and one ProtocolSession for the lifetime of a Worker.
- Ownership of process/Job handles, both Host pipe endpoints, Host Evaluator, RPC adapter, cancellation control, deadline, terminal result, and cleanup status.
- A single authoritative run outcome; terminal protocol completion, cooperative cancellation, wall-clock timeout, process crash/EOF, and setup/cleanup failure must remain distinguishable.
- RPC service must stop after cancellation or terminal state; no new batch may begin once cancellation has won.
- Wall-clock deadline must be measured by trusted Host monotonic time, not Worker clocks.
- On timeout or transport failure, request cooperative cancellation only when the transport is still usable; otherwise terminate the Job and confirm process exit before releasing handles.
- Never synthesize complete, cancelled, or failure protocol messages after transport loss.
- Cleanup must be idempotent and preserve ownership if process exit cannot be confirmed. A failed cleanup is an explicit run failure, not a successful close.
- The Supervisor must not resume a native suspended AppContainer Worker until independent ACL and hard-storage gates are verified. A3.4 orchestration tests may use injected/fake process backends and existing fixed trusted test modes; they must not bypass those release gates.

A3.4 acceptance tests should cover state transitions, duplicate cancel, cancellation/deadline races, response-in-flight races, process exit before/after terminal message, EOF/broken pipe, timeout escalation, Job termination confirmation, idempotent cleanup, and cleanup failure retention. Native Job Object enforcement evidence remains separate from mocked orchestration tests.


### 7.11 A3.4 Supervisor state/ownership model — first implementation slice

Added `sandbox/supervisor.py` with a pure, thread-safe `RunSupervisorState` model and focused tests in `tests/test_algorithm_api_sandbox_supervisor.py`.

This slice establishes:

- Explicit phases: new, prepared, running, cancelling, terminal, cleanup, closed, and failed.
- Distinct outcomes for completed, cancelled, timed out, Worker-declared failure, Worker crash, transport failure, setup failure, and cleanup failure.
- A deadline computed from a Host-supplied monotonic clock. Worker timestamps are not accepted.
- Idempotent cancellation requests and deadline arbitration. A deadline reached after a cooperative cancel becomes the authoritative timeout outcome.
- Exactly one accepted Worker terminal message (`complete`, `cancelled`, or `failure`). EOF/broken pipe is recorded without fabricating a terminal message.
- Process exit is separately confirmed. Exit without a terminal message is never treated as successful completion; a non-zero exit without a terminal message is classified as a Worker crash.
- Resource release is forbidden until process exit is confirmed. Cleanup failure preserves the prior outcome and records that resources remain unreleased.
- Setup failure distinguishes a known no-process case from a setup path where process creation may have succeeded.

**Status: IMPLEMENTED — NOT YET VERIFIED.** This is deliberately a state/ownership ledger only. It does not yet own or call `WindowsSuspendedWorker`, `WindowsJob`, pipe endpoints, `HostEvaluatorRpcAdapter`, or `WorkerRemoteEvaluator`; it does not start an RPC service loop, send cancellation frames, terminate a Job, or close native handles. No native worker is resumed by this module. The ACL and hard-storage release gates remain unchanged, and plugin source import/dispatch remains disabled.

Run locally after pulling:

```powershell
pytest tests/test_algorithm_api_sandbox_supervisor.py -q
pytest tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q
pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
```

The next A3.4 slice will integrate this state model with injected process/pipe/evaluator ownership interfaces and a single Host-side message dispatcher. Native Windows process/Job integration and real timeout/EOF/forced-termination tests remain separate follow-up work behind the security release gates.


### 7.12 A3.4 — injected resource-owner integration (first slice)

Implemented on `work/p2-windows-sandbox`:

- `run_supervisor.py` adds a Host-side `RunSupervisor` coordinator around the pure `RunSupervisorState` ledger.
- The coordinator receives injected Worker and Host RPC resource owners. It does not construct native objects, launch a process, resume a suspended thread, or read IPC.
- Cooperative cancellation is delegated to the existing `HostEvaluatorRpcAdapter`; if the transport is unavailable or cancellation dispatch raises, the coordinator falls back to the Worker owner's Job termination and waits for affirmative process-exit confirmation.
- The Host deadline is applied through the state ledger. If transport remains usable, cancellation is requested cooperatively; otherwise Job teardown is used.
- Terminal and transport observations are reported by the single external Host IPC dispatcher through explicit coordinator methods. This slice intentionally does not introduce a second reader or compete with the RPC adapter for the Worker-to-Host pipe.
- Cleanup closes the Host Evaluator owner and then the Worker owner only after process exit is confirmed. Any close failure records `CLEANUP_FAILED`, preserves the prior outcome, and leaves resource release unconfirmed.
- Unit tests use fake owners only; they do not call Windows APIs.

**Not implemented / not authorized:** production dispatcher, native process creation/resume, AppContainer execution, ACL or hard-storage provisioning, arbitrary plugin-source execution, timeout escalation policy beyond explicit Job termination, or a claim that the sandbox is security-complete. The existing ACL and hard-storage gates remain mandatory.


### 7.13 A3.4 Host Message Dispatcher — first implementation slice

Added `sandbox/host_dispatcher.py`:

- The dispatcher is the sole reader of the Worker-to-Host stream during the post-execute phase.
- It routes validated `evaluate_batch` messages to `HostEvaluatorRpcAdapter.serve_request()`; that method does not read the pipe.
- The standalone `serve_once()` adapter method remains for existing isolated tests/embedders and must not be used concurrently with a dispatcher on the same stream.
- Validated `progress` messages are returned as events; `complete`, `cancelled`, and `failure` are recorded exactly once in the RunSupervisor.
- EOF/read/protocol failures are reported to the Supervisor as transport failure. No terminal message is synthesized.
- Cancellation is delegated through RunSupervisor to the existing adapter arbiter.
- Deadline checking is exposed as an explicit outer-loop call. It is not autonomous: a future production run loop must provide periodic watchdog scheduling. Timed reads are intentionally not used because ProtocolSession currently treats read timeout as a failed session.
- Initialization, source-snapshot negotiation, process/Job integration, graceful/forced exit orchestration, native security gates, and plugin source dispatch remain outside this slice.

Tests use fake session/resource owners and verify routing, single-reader behavior, terminal handling, and EOF classification. They do not prove native Windows process or AppContainer isolation.


### 7.14 A3.4 dispatcher contract correction and Windows cancellation startup investigation

The first Host Message Dispatcher test run exposed a contract mismatch: the dispatcher annotated its session as `ProtocolSession` and enforced that concrete class with `isinstance`, while the dispatcher tests intentionally inject a small session double implementing the same `read_message(reader, direction)` operation. The dispatcher now declares a structural `_MessageSession` Protocol and validates the required callable method. This preserves the runtime contract while allowing deterministic injected sessions; it does not weaken message validation performed by the real `ProtocolSession`.

The developer-reported results preceding this correction were:

- Dispatcher + Evaluator RPC + ProtocolSession group: **7 failed, 35 passed**. All seven failures were the concrete-class check above.
- Supervisor state/coordinator group: **37 passed**.
- Windows real-subprocess RPC group: **1 failed, 1 passed**. The cooperative-cancellation child failed before the IPC handshake, reporting exit code 1 with empty stdout/stderr. The normal RPC test in the same file passed.

The cancellation self-check had one startup-path inconsistency compared with the normal RPC self-check: `activate_verified_runtime(package_root)` ran outside its local exception-wrapping block, and its Windows test did not run the separate `--runtime-self-check` preflight. The activation call is now inside the cancellation function's guarded block, and the test now performs the same isolated runtime preflight before creating inherited pipe endpoints. These changes improve failure classification; **they do not yet establish the root cause of the previously observed exit code 1**.

**Verification status: IMPLEMENTED — AWAITING DEVELOPER WINDOWS RERUN.** Do not mark the Dispatcher correction or cancellation startup path verified until the focused tests pass on the target Windows environment. If cancellation still exits before handshake, preserve the new preflight output and continue diagnosis from the first failing boundary. No native security gate is changed; plugin source import/dispatch remains disabled.


### 7.15 A3.4 focused Windows verification after dispatcher and cancellation-startup corrections

After the changes recorded in 7.14 were pulled by the developer, all three focused test groups passed on the reported Windows 10 x64 development environment:

    pytest tests/test_algorithm_api_sandbox_host_dispatcher.py tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py -q
    # 42 passed in 3.17s

    pytest tests/test_algorithm_api_sandbox_run_supervisor.py tests/test_algorithm_api_sandbox_supervisor.py -q
    # 37 passed in 1.53s

    pytest tests/test_algorithm_api_sandbox_windows_rpc.py -q
    # 2 passed in 40.19s

**A3.4 dispatcher focused tests: VERIFIED for the reported environment.** The structural session contract correction passes the dispatcher, RPC, and protocol-session test group.

**A3.3 fixed trusted-bootstrap cooperative RPC cancellation regression: RE-VERIFIED for the reported environment.** Both real Windows subprocess RPC tests pass, including cancellation through inherited anonymous pipes. The previously observed pre-handshake child exit was not reproduced after moving runtime activation into the guarded bootstrap path and adding the cancellation runtime preflight. This is evidence that the corrected test path now passes; it does not independently prove the original exit-code-1 root cause.

The 37 Supervisor state/coordinator tests also pass. This verifies the tested state transitions and injected lifecycle coordination only; it does not establish native process/Job ownership or enforcement.

**Combined focused result: 81 passed, 0 failed.** These results are developer-reported; they were not executed by CI or independently run by the repository assistant.

The next engineering slice should integrate the dispatcher with the per-run orchestration boundary and define the production run-loop/watchdog/cleanup contract. Before that integration, inspect the current Supervisor and dispatcher APIs together for ownership gaps, especially: who owns and closes the RPC adapter and evaluator; how the sole-reader dispatcher stops on cancellation/terminal state; how deadline checks are scheduled without blocking reads; how process exit and transport EOF are reconciled with terminal state; and how cleanup failure retains the Worker lease. Continue to keep production Worker resume, AppContainer, ACL, hard-storage provisioning, and arbitrary plugin source execution disabled pending their independent native evidence.




### 7.17 A3.4 Windows focused verification after watchdog integration

Developer-reported Windows 10 Pro x64 verification on 2026-12-14, after pulling commit `320a717`:

```powershell
pytest tests/test_algorithm_api_sandbox_host_dispatcher.py tests/test_algorithm_api_sandbox_run_supervisor.py tests/test_algorithm_api_sandbox_supervisor.py tests/test_algorithm_api_sandbox_evaluator_rpc.py tests/test_algorithm_api_sandbox_protocol_session.py tests/test_algorithm_api_sandbox_windows_rpc.py -q
```

Result: **86 passed in 44.31s; 0 failed.**

This focused run covers the dispatcher, RunSupervisor, lifecycle state, Evaluator RPC, protocol session, and Windows subprocess RPC test modules. The result is developer-reported local Windows evidence, not a CI result and not an independent execution by the assistant.

The watchdog/cleanup integration has now passed the focused test suite on the target Windows environment. This does not establish native AppContainer isolation, production ACL enforcement, hard workspace quota enforcement, or arbitrary-source containment. Those remain separate open security gates.
### 7.16 A3.4 independent watchdog integration and cancellation grace

The Host dispatcher now runs an independent watchdog thread while the dispatching thread remains the sole Worker-to-Host IPC reader. The watchdog does not read, peek, or consume pipe data. It periodically calls the Host Supervisor deadline check and observes the shared run state, so the deadline remains serviceable while the sole reader is blocked waiting for a Worker message or while the dispatcher is serving a Host Evaluator RPC request.

When the Host deadline expires, the Supervisor sends the cooperative cancellation request through the existing RPC owner. Repeated watchdog ticks do not resend the deadline action. Explicit cancellation is observed through the same lifecycle state. If the Worker does not produce a terminal message before the configured cancellation grace (default 2 seconds), the watchdog requests Job termination and requires affirmative process-exit confirmation. A forced termination does not synthesize a Worker terminal message: timeout remains TIMED_OUT and user cancellation remains CANCELLED. The dispatcher raises a bounded sandbox timeout/process error after the transport read unwinds.

The watchdog is not a second IPC reader. The existing one-reader rule and the Host batch-response/cancellation arbitration remain unchanged. The new `HostMessageDispatcher.run_and_cleanup()` method is the post-execute orchestration boundary: it waits for dispatch to return or raise, then invokes Supervisor cleanup. This ordering ensures a synchronous Host Evaluator RPC call has unwound before the Evaluator owner is closed. The lower-level `dispatch_until_terminal()` remains available for controlled composition, but callers using it directly must invoke cleanup only after it returns. In particular, a Host hydraulic solve already in progress is not interrupted by terminating the Worker; if the Host evaluation call does not return, cleanup must not close the Evaluator concurrently. The run lease/resources must remain retained until that call unwinds and cleanup is confirmed.

The RunSupervisor deadline action is now idempotently dispatched once even though the lifecycle ledger continues to report that the deadline is expired on later checks.

**Implementation status:** code and deterministic injected tests added for the independent watchdog, cancellation-grace Job termination, no fabricated terminal, single deadline dispatch, and the dispatch-to-cleanup orchestration boundary. **Windows verification is pending developer execution.** The watchdog's native Job termination and pipe-unblock behavior are not claimed VERIFIED until the focused tests pass on the target Windows environment.

No production launch/resume path, AppContainer, ACL, hard-storage gate, or arbitrary user-source execution is enabled by this change.


### 7.18 Sandbox run orchestration integration boundary inspection

After the 86-test Windows verification, the current API v2 entry point was inspected before connecting the dispatcher to the public execution path.

`src/wds_optimizer/algorithm_api/runner.py::run_algorithm()` remains the generic in-process runner. It creates the Evaluator through `evaluator_factory`, invokes the algorithm callable in the current process, validates the result, and closes that Evaluator in a `finally` block. It has no Worker process, HostMessageDispatcher, RunSupervisor, or RPC-owner integration.

Consequently, `HostMessageDispatcher.run_and_cleanup()` is currently a lower-level post-launch orchestration primitive; it is **not** wired into `run_algorithm()` or a production sandbox launch path. It must not be represented as end-to-end sandbox execution.

The next integration unit should be a dedicated, explicitly gated Sandbox Run Coordinator (or equivalent service-layer object) that composes:
- Host-owned Evaluator and its RPC owner;
- Worker process/Job/session/pipe owner;
- RunSupervisorState and RunSupervisor;
- HostMessageDispatcher and the dispatch-to-cleanup boundary;
- validated terminal/result DTO translation back to the API caller.

The coordinator must not import or invoke arbitrary user algorithm source in the Host. It must also refuse launch/resume while the required native isolation and hard-storage gates are not verified. Keep the existing in-process `run_algorithm()` behavior unchanged.

**Status:** architecture boundary identified; coordinator implementation intentionally not started in this slice. First inspect the Worker owner construction/launch contract and current capability gates, then define injected coordinator tests before any production launch wiring.


### 7.19 Sandbox Run Coordinator contract and launch-gate inspection

A dedicated design contract was added at `docs/development/p2-sandbox-run-coordinator-contract.md`.

Inspection of the current Worker and gate code established:

- `create_suspended_windows_worker()` configures/verifies the Job and returns a suspended Worker; it does not resume it.
- **The current `WindowsSuspendedWorker.resume()` method has no executable ACL or hard-storage authorization check.** It validates only owner state and the native suspend count. The factory docstring warning is not a gate. This is an enforcement gap that must be closed at the resume boundary before any production integration.
- `windows.py::inspect_windows_host()` is an API-presence diagnostic, not proof of AppContainer/ACL/quota enforcement.
- `windows_acl.py` performs read-only path/security inspection and does not establish restrictive ACLs.
- `windows_quota_probe.py` is read-only and does not enforce hard quotas.
- The service contract continues to mark identity/token, quota, aggregate storage, storage coverage, IPC authentication, and recovery gates unverified.
- The ownership composition is viable in principle: Worker owner holds process/Job/session/pipes; RPC owner holds Host Evaluator; RunSupervisor receives both; HostMessageDispatcher remains the sole Worker-to-Host reader and owns the dispatch-to-cleanup boundary.

The new contract defines a run-bound, one-time, opaque resume authorization that must be enforced inside the Worker resume boundary, a proposed injected Coordinator interface, ownership transfer/rollback rules, a state model, and an 18-case injected test matrix. It explicitly preserves the public in-process `run_algorithm()` behavior and forbids arbitrary source execution in the Host.

Two watchdog blockers were also confirmed in `HostMessageDispatcher`:
1. A watchdog exception is recorded and the watchdog exits, but the dispatcher may still be blocked in its sole `read_message()` call; the current error propagation does not itself prove that the reader was released.
2. `watchdog.join()` is unbounded, so a stuck cancellation/RPC action can stall cleanup indefinitely.

**Decision:** do not wire the Coordinator to production launch/resume yet. Resolve watchdog failure/timeout semantics first, then enforce opaque authorization at the Worker resume boundary, then implement Coordinator with injected tests. The production verifier remains unavailable until native ACL and hard-storage evidence is complete. No public API, arbitrary plugin dispatch, or native activation is enabled by this design work.


### 7.20 A3.4 watchdog bounded-read and failure-retention implementation

The next A3.4 hardening slice is implemented in code and deterministic tests; target-Windows verification is pending.

Changes:
- Added `SandboxIpcReadTimeout`, a distinct nonfatal polling timeout. `ProtocolSession.read_message(timeout_seconds=...)` no longer marks the protocol session FAILED when a bounded poll expires without a complete frame.
- The Windows anonymous-pipe timeout path uses `PeekNamedPipe` to poll for a complete bounded frame. The dispatcher remains the only reader; the watchdog does not peek or consume IPC.
- `HostMessageDispatcher` now polls through the session at the watchdog interval, observes watchdog exceptions, tracks watchdog progress, and detects a watchdog stalled inside a cancellation/deadline action.
- Watchdog joining is bounded. If the action remains active after Worker termination is positively confirmed, `SandboxWatchdogError` is raised and `run_and_cleanup()` deliberately does not close the RPC or Worker owners. This avoids racing an active cancellation write; ownership remains available for cleanup after the action unwinds.
- Added injected tests for transient poll timeout, preserving ProtocolSession state, stuck watchdog termination, and owner retention until the RPC action unwinds. Existing dispatcher test sessions were adapted to the bounded-read interface.

**Verification (2026-12-14): VERIFIED —** the user ran the focused Windows regression set after pulling `def31e7`: 147 passed in 48.51s across Windows process, dispatcher, protocol session, IPC, RunSupervisor, Supervisor, and Windows RPC tests. This covers the implemented bounded pipe polling, watchdog ownership-retention path, and resume-boundary API behavior. It does not establish native ACL, hard-quota, token, or aggregate-storage enforcement.

**Roadmap position:** this is still **Stage A / A3.4** (Supervisor/Dispatcher/watchdog orchestration). It advances mechanics that also appear in the Stage A5 acceptance criteria, but **A5 is not declared complete** until its full cancellation-boundary, real-subprocess, timeout, crash, pipe-failure, and cleanup evidence is recorded. A6 end-to-end trusted prototype has not started. Stage B native isolation and Stage C release gates remain open.


### 7.21 A3.4 — run-bound one-time Worker resume authorization

Implemented on `work/p2-windows-sandbox`:

- `WindowsSuspendedWorker.resume()` now requires an opaque `ResumeAuthorization`; missing or invalid authorization is rejected before `ResumeThread`.
- The immutable authorization binds the run ID, process ID, AppContainer profile name, canonical workspace path, and complete resource-limit fingerprint. It also carries evidence references and a verifier version.
- The Worker validates every binding and consumes the authorization before the native resume call. The same authorization cannot be replayed, including after a failed native resume attempt.
- Synthetic unit-test issuance exercises the boundary, including missing authorization, cross-Worker replay, one-time consumption, and native-call failure.

**Verification (2026-12-14): VERIFIED —** the user ran `tests/test_algorithm_api_sandbox_windows_process.py` plus the dispatcher, protocol session, IPC, RunSupervisor, Supervisor, and Windows RPC regression set after pulling `def31e7`: 147 passed in 48.51s. This verifies the tested resume-boundary behavior on the target Windows environment, not the underlying production security gates.

**Security limitation:** the private `_issue_resume_authorization()` helper is only an internal issuance seam. It does not verify ACLs, hard per-run or aggregate quotas, writable-path coverage, token restrictions, Job evidence, or recovery controls. Test evidence references are synthetic. No production verifier exists, and production code must not call this helper. The in-process seal is not protection against hostile code already executing in the Host. The production Worker remains non-activating; native ACL and hard-storage gates remain NOT VERIFIED. The fixed-code probe path has no general-purpose authorization bypass.

**Next:** run the newly added injected Coordinator regression tests on the target Windows environment, fix any failures, and expand failure-path coverage. The production verifier remains unavailable and launch disabled. No arbitrary user source or production Worker activation is permitted.


### 7.22 A3.4 — injected Sandbox Run Coordinator (initial implementation)

Added `src/wds_optimizer/algorithm_api/sandbox/run_coordinator.py` and
`tests/test_algorithm_api_sandbox_run_coordinator.py`.

The one-shot Coordinator composes injected request validation, per-run resource
preparation, suspended Worker creation, Host RPC construction, mandatory
SecurityGate verification, RunSupervisor ownership transfer, Worker resume,
post-resume IPC handshake, Host dispatcher execution, and provisioning-resource
release. Default Supervisor/Dispatcher factories reuse the existing lifecycle
components; result translation remains an injected API-specific concern.

Key invariants:
- Invalid requests are rejected before resource acquisition.
- A missing or failing SecurityGate cannot reach Worker resume.
- The Worker itself remains responsible for validating and consuming its
  run-bound, one-time authorization at `resume(authorization)`.
- Worker/RPC ownership transfers exactly once to RunSupervisor.
- Before transfer, Coordinator performs rollback; after transfer, only
  RunSupervisor may close Worker/RPC owners.
- Provisioning resources are released only after transferred owners close.
- Watchdog failure retains transferred ownership and does not close RPC/Worker
  resources concurrently with a possibly active watchdog action.
- Incomplete rollback or cleanup retains references for recovery and never
  returns a successful result.

**Initial Windows verification (2026-12-14): VERIFIED —** the user ran the
focused eight-file Coordinator/Supervisor/Dispatcher/IPC/Windows regression
suite: **155 passed in 48.95s**. After adding post-resume handshake failure,
dispatcher failure cleanup, and Worker-close failure retention, the user
reran the same suite: **158 passed in 46.50s**. Both are user-reported
target-Windows results and neither establishes native security enforcement.

The subsequent partial-process recovery implementation and its new tests are
newer than the 158-pass run and remain **WINDOWS VERIFICATION PENDING**.

**Critical limitation:** this remains injected orchestration, not a production
sandbox launch path. No production SecurityGate/verifier, resource factory,
Worker factory, or RPC factory is wired. No production Worker is activated,
arbitrary plugin source remains disabled, and native ACL, hard per-run/aggregate
quota, token, storage-coverage, and recovery gates remain NOT VERIFIED.

Next: verify the partial-process recovery implementation on target Windows,
then inspect recovery-owner handoff at the future ResourceFactory boundary.
Do not start end-to-end trusted prototype wiring before these orchestration
failure paths are reviewed and every mandatory native gate has independently
verified evidence.


### 7.23 Partial native Worker setup ownership recovery

A review of the native Worker setup rollback path found that a failed Job assignment or post-assignment verification could trigger termination and then close native handles without first confirming process exit. This violated the accepted rule that process-owned handles remain retained until exit is proven.

The native Worker creation paths now use `WindowsPartialProcessOwner` to retain partially acquired process/thread/Job/IPC resources. It requests Job termination when assignment succeeded, direct process termination otherwise, waits for an affirmative process-exit signal, and only then closes owned handles. If exit or handle cleanup cannot be confirmed, the setup exception exposes the owner as `recovery_owner`; the caller must retain it and retry recovery. Nested recovery ownership returned by the low-level CreateProcess wrapper is adopted by the outer factory rather than discarded. An incomplete CreateProcess result without a process HANDLE is treated as ambiguous and its remaining handles are retained, not closed.

**Verification before this change:** the user ran the focused eight-file Coordinator/Supervisor/Dispatcher/IPC/Windows regression suite with **158 passed in 46.50s**. This predates the partial-process recovery changes below.

**Verification:** the user subsequently ran the focused Windows process suite (39 passed) and the focused eight-file regression suite (160 passed in 42.51s, 2026-12-14). This verifies the exercised partial-process cleanup paths only; no native security gate is thereby verified. Production Worker activation, arbitrary plugin source execution, ACL enforcement, hard per-run/aggregate quota, token isolation, and storage coverage remain disabled or NOT VERIFIED.

**Next:** run the focused Windows suite, then inspect recovery-owner handoff at the future ResourceFactory boundary. A factory must explicitly retain and retry any `recovery_owner` attached to setup exceptions; it must never convert that exception into a clean rollback or discard the owner.


### 7.24 — Partial Worker recovery-owner handoff

The user verified the preceding partial-process recovery slice on target
Windows: `tests/test_algorithm_api_sandbox_windows_process.py` passed **39
tests**, and the focused eight-file Coordinator/Supervisor/Dispatcher/IPC/
Windows regression suite passed **160 tests in 42.51s** (2026-12-14).

The Coordinator now hands an exception-attached `recovery_owner` to prepared
resources through `retain_recovery_owner(owner)`. The prepared bundle must
drain these owners before releasing dependent IPC/workspace/profile resources.
If the bundle lacks the handoff API or rejects the owner, the Coordinator
retains the owner and resources itself and does not close them.

Added `WindowsPartialProcessRecoveryRegistry` as a reusable Windows-specific
retention primitive. It deduplicates by identity, retries close, and removes
an owner only after its `is_closed` property confirms full cleanup. A failed
drain leaves the owner retained.

**Important integration boundary:** no concrete production ResourceFactory is
currently wired. It must own this registry (or an equivalent implementation)
and drain it first in its own `close()`. These changes do not activate a
Worker, execute arbitrary user source, or verify ACL, hard quota, token,
aggregate-storage, or other native security gates.


### 7.25 — Prepared Windows run-resource ownership bundle

Added `windows_run_resources.py` with `WindowsPreparedRunResources`, a
concrete lifecycle owner intended for the future ResourceFactory boundary.
It composes the existing partial-process recovery registry with ownership of
IPC endpoints, an AppContainer profile, and a workspace lease.

The bundle drains partial-process owners before releasing any dependencies.
An incomplete recovery aborts cleanup and retains every dependency. After
recovery succeeds, it closes IPC, profile, and workspace in order, clearing
each reference only after successful close so retries do not repeat completed
steps. New recovery owners are rejected once the bundle is closed.

Added focused tests for cleanup ordering, retained dependencies after failed
recovery, retry behavior after partial dependency cleanup, and post-close
rejection.

**Verification status:** implementation and tests are committed; target-Windows
test execution is pending. This bundle is not a ResourceFactory and does not
provision resources or satisfy any native security gate. Production Worker
activation and arbitrary user-source execution remain disabled; ACL, hard
per-run/aggregate quota, token, storage-coverage, and trusted-verifier gates
remain NOT VERIFIED.


### 7.26 — Retry-safe Host/Worker pipe endpoint cleanup

Hardened `WindowsHostPipeEndpoints.close()` after the prepared-resource owner
made retry semantics an explicit lifecycle requirement. Host streams and child
HANDLEs now have independent completion state. The endpoint owner is marked
closed only after every close operation succeeds; subsequent calls retry only
resources whose close did not complete. This avoids treating a partial close
as successful and prevents repeating already-successful HANDLE closes.

Added a deterministic fake-Win32 test covering one transient stream-close
failure and one child-HANDLE close failure, then verifies that the retry
attempt touches only those unfinished resources. Updated the existing native
pipe test to reflect explicit per-handle ownership tracking.

**Verification status:** code and tests are committed; target-Windows test
execution is pending. This change improves cleanup retry semantics only and
does not establish any sandbox isolation or native security gate.


### 7.27 — Injected Windows ResourceFactory assembly

Added `windows_resource_factory.py` with `WindowsRunResourceFactory`.
The factory requires an explicit workspace provider and assembles it with
per-run AppContainer profile and anonymous-pipe endpoint owners. It returns
the existing `WindowsPreparedRunResources` aggregate, which also owns the
partial-process recovery registry used by Coordinator recovery-owner handoff.

The factory acquires workspace, profile, then IPC. On any later preparation
failure it closes acquired owners in reverse order. If rollback is incomplete,
it keeps strong references in an internal retained-preparation registry and
exposes an explicit retry method. No owner is silently discarded.

The workspace provider remains injected by design: there is no verified
production workspace provisioner or hard quota/ACL implementation to wire.
This factory does not create workspace directories, apply ACLs, configure
quotas, verify native gates, create a Worker, or authorize resume.

Added focused tests for successful assembly, reverse-order rollback,
retention after rollback failure, retry of retained owners, and constructor
validation.

**Verification status:** implementation and tests are committed; target-Windows
execution is pending. The previously completed 175-test run applies to the
preceding commit, not this new ResourceFactory slice. Production Worker
activation and arbitrary user-source execution remain disabled; ACL, hard
per-run/aggregate quota, token, storage-coverage, and trusted-verifier gates
remain NOT VERIFIED.


### 7.28 — Retryable AppContainer partial-creation cleanup

Hardened `create_run_appcontainer_profile()` for failures during profile
creation cleanup. If `FreeSid` or `DeleteAppContainerProfile` fails, the
raised setup error now carries a `recovery_owner` that preserves the remaining
native resource. The profile owner independently tracks profile deletion and
SID release, allowing safe retry without double-freeing a SID or repeating a
successful profile deletion.

Added focused tests for both failure modes. This closes an ownership gap in
the built-in profile provider used by `WindowsRunResourceFactory`.

**Verification status:** code and tests are committed; target-Windows execution
is pending. The factory still depends on an injected workspace provider and
does not apply ACLs, enforce hard quotas, or verify native security gates.



### 7.29 — ResourceFactory recovery-owner handoff

A follow-up ownership audit found that a provider could raise after partially
creating a resource and attach a retryable `recovery_owner`, but
`WindowsRunResourceFactory` did not consume that ownership signal. This was
particularly relevant to the AppContainer profile provider, whose native
cleanup can fail before the profile owner is returned.

The factory now checks provider exceptions for `recovery_owner`. It attempts
that owner's cleanup before releasing any previously acquired dependency. If
recovery fails, the factory retains both the recovery owner and all earlier
acquired owners. `retry_retained_cleanup()` retries the recovery owner first
and does not release dependencies until recovery succeeds. It then retries
only dependencies whose close operation previously failed. If the recovery
owner closes immediately, normal reverse-order rollback proceeds.

Focused tests cover failed recovery retention, dependency preservation,
successful recovery followed by a separate dependency-close failure, and
retry ordering.

**Verification status:** implementation and tests are committed; target-Windows
execution is pending. This change establishes retryable ownership behavior in
the injected factory only. It does not configure ACLs, enforce quotas, verify
token restrictions, create a production workspace, or authorize Worker resume.


### 7.30 — Windows Sandbox Service IPC protocol design

Added `docs/development/p2-sandbox-service-ipc-contract.md` as the
versioned Host-to-Service protocol design artifact and linked it from the
parent Service contract.

The proposal defines:
- A bounded length-prefixed UTF-8 JSON frame (64 KiB provisional ceiling).
- Exact request/response envelopes and a closed six-operation registry:
  CreateRun, StartRun, GetRunStatus, CancelRun, ReleaseRun, and
  GetServiceStatus.
- Per-operation payload allowlists; no caller-selected paths, commands,
  executables, PIDs, SIDs, ACLs, volumes, or quota values.
- Fixed error codes, strict connection sequencing, request correlation,
  idempotency, lifecycle authorization, and conservative restart/recovery
  behavior.
- A minimal Host-visible status surface that excludes privileged identifiers
  and internal resource details.

**Critical unresolved gate:** the document explicitly does not claim that the
genuine Host can yet be authenticated against a hostile process running as
the same interactive user. A Named Pipe DACL, PID, process path, command
line, parent PID, or user-profile secret alone is insufficient. The
same-user authentication design and native proof remain blocking requirements
for privileged Service implementation.

**Next safe implementation slice:** after protocol review, implement only a
pure-Python frame codec, exact schema validation, and state-machine model
with deterministic tests. No Windows API calls, Service installation,
privileged operations, quota experiments, Workspace provisioning, Worker
resume, or arbitrary user-source execution are included or authorized.

**Verification:** documentation-only change; no tests were run for this
commit. The user's 21-test and 196-test results apply to commit
`95e9dbe` and precede this documentation commit. Those test results remain
valid for the code they exercised.


### 7.31 — Pure-Python Service IPC codec, schemas, and lifecycle model

Implemented the first non-native Service IPC slice:

- Added `sandbox/service_ipc.py` with the four-byte big-endian length
  prefix, strict UTF-8 JSON decoding, duplicate-key/non-finite rejection,
  bounded JSON depth/string/array/object/integer values, and partial
  stream-read/write handling.
- Added exact request and response validation for all six registered
  operations, including UUIDv4 identifiers, operation-specific payload
  allowlists, UTC timestamps, registered status/error values, and response
  correlation.
- Added a per-connection sequence/replay guard that closes the protocol
  session after malformed, mismatched, or out-of-sequence requests.
- Added a run lifecycle transition guard with explicit failure codes and
  forbidden-transition rejection.
- Added a thread-safe in-memory CreateRun idempotency model for same-request
  retries and conflicting reuse of an idempotency key.
- Added `tests/test_algorithm_api_sandbox_service_ipc.py` for framing,
  schema, sequencing, lifecycle, and idempotency behavior.

**Important limits:** the idempotency registry is process-local and is not
durable; it is a testable model, not production Service persistence. The
session assumes authentication has already succeeded. Neither the session
nor the lifecycle model performs native authentication, process/resource
management, cleanup, quota enforcement, or security-gate verification.
Successful frame decoding is not equivalent to schema validation,
authentication, or authorization.

**Verification:** the user executed the focused Service IPC suite on
Windows 10 Pro build 19045: **33 passed** after the deep-copy correction.
The 12-file sandbox regression suite then reported **196 passed**. These
results verify the pure-Python code paths exercised by those tests only.
No Windows Service, Named Pipe, privileged operation, quota experiment,
Workspace provisioning, Worker resume, or arbitrary user-source execution
was performed or authorized.

**Next:** durable run/idempotency records and a conservative restart-recovery
model are specified in
`p2-sandbox-service-persistence-recovery-contract.md`. Same-user Host
authentication remains a separate blocking gate.


### 7.32 — Durable Service records and conservative restart recovery contract

Added `p2-sandbox-service-persistence-recovery-contract.md`.

The contract specifies a bounded SQLite candidate for durable run records,
idempotency reservation, lifecycle transition journal, and external
resource-operation intent journal. It requires run creation and idempotency
reservation to commit atomically, state-version compare-and-swap, and a
durable intent before each future native side effect.

Restart handling is deliberately conservative: database state alone never
proves native resource ownership, process exit, or safe release. Incomplete
operations remain recovery-required; ambiguous or conflicting observations
are quarantined. No automatic cleanup or capacity reuse is permitted from
uncertain records.

**Implementation boundary:** the next code slice may implement an explicit-
path SQLite store and a synthetic recovery decision model using only the
Python standard library. It must not choose a production database path,
change ACLs, install/start a Service, inspect/terminate processes, perform
native cleanup, authenticate Host, or enable Worker execution.

**Verification:** documentation-only change; no tests were run for this
contract. Native restart recovery, database-directory protection, same-user
Host authentication, hard quotas, and all other native security gates remain
unverified.


### 7.33 — SQLite Service state store and synthetic recovery model

Added `sandbox/service_state_store.py` and
`tests/test_algorithm_api_sandbox_service_state_store.py`.

The implementation provides an explicit-path, standard-library SQLite store
with schema version checks, foreign-key/integrity checks, FULL synchronous
writes, and bounded busy timeout. It atomically reserves a CreateRun
idempotency key with its Service-generated run record, uses compare-and-swap
state/version transitions with an append-only transition journal, and records
resource-operation intent/confirmation/release phases.

The store enumerates incomplete records after reopening. A pure recovery
planner consumes injected observations keyed by opaque resource identifiers
and returns only conservative classifications: preserve active resources,
preserve inactive resources for cleanup, require reconciliation, or
quarantine. It never authorizes native deletion or process termination.

A failed execution remains `FAILED`; cleanup completion is tracked separately
and is accepted only after every journaled resource operation reaches
`RELEASED_CONFIRMED`. The store requires an explicit database path and an
already-existing parent directory. It does not choose a production Service
path or change filesystem permissions.

**Verification:** the user ran the focused Windows state-store suite:
**27 passed in 3.07s**. The 14-file Service/Coordinator/Supervisor/IPC/
Windows regression suite then reported **256 passed in 46.91s**. These
results verify the exercised pure-Python and mocked Windows code paths only.
They do not prove protected database storage, native resource ownership,
Service restart recovery, Host authentication, hard quota enforcement,
or Worker isolation.


### 7.34 — Read-only durable recovery candidate review

Added `sandbox/service_recovery_review.py` and
`tests/test_algorithm_api_sandbox_service_recovery_review.py`.

The review layer reads durable recovery candidates and their operation
journals, then combines them with explicitly injected observations. Missing
observations, unexplained recovery flags, ambiguous ownership, and conflicting
records remain quarantined. Active resources are preserved; inactive resources
are retained for a separately authorized cleanup decision. Unknown run or
resource references are rejected rather than attributed to another run.

This is deliberately a review/assessment layer, not a native Recovery
Orchestrator: it performs no process discovery, attachment, termination,
resource deletion, ACL change, or capacity release. It cannot manufacture
native observations and has no callback that performs cleanup.

**Verification:** implementation and tests are committed; target-Windows
execution is pending. No test result is claimed for this slice. The previous
user-reported **27 state-store tests** and **256 regression tests** predate
this review layer.


### 7.35 — Read-only Service startup Recovery Orchestrator

Added `sandbox/service_recovery.py` and
`tests/test_algorithm_api_sandbox_service_recovery.py`.

The orchestrator reads the durable recovery-candidate list, gathers one
read-only observation per unique pending resource key through an injected
provider, and delegates classification to
`service_recovery_review.review_recovery_candidates`.

Provider absence, exceptions, and unregistered values are treated as
uncertainty, never as proof of absence. The report identifies unresolved run
IDs, keeps capacity `UNKNOWN`, and unconditionally keeps mutating operations
blocked because Host authentication and native security gates are independent
of recovery-journal status. The orchestrator does not update SQLite records,
perform cleanup, inspect/terminate processes, or release capacity.

**Verification:** included in the user's latest focused Recovery Review /
Orchestrator result (**30 passed**) and 16-file regression result
(**286 passed in 40.06s**). These are Python-level and mocked-path results;
native resource discovery, Host authentication, native cleanup, and all OS
security gates remain unverified.


### 7.36 — Native resource discovery and authenticated observation contract

Added `p2-sandbox-native-resource-discovery-contract.md` and linked the next
recovery boundary to the durable persistence/recovery contract.

The document establishes that the current enum-returning injected observation
callable is a synthetic test seam, not an authenticated native provider. A
future provider must return immutable, versioned evidence bound to the exact
Service instance, run, operation, opaque resource key, and closed resource
type. Provider authority must come from the Service's controlled construction
and execution boundary, not from self-asserted fields in its result.

The contract defines conservative observation semantics, resource-specific
discovery requirements for Worker Process/Job, IPC endpoints, AppContainer
profile/SID, and Workspace/storage, as well as race handling, dependency
ordering, degraded startup, typed validation tests, and implementation gates.

**Important:** this is a documentation/design slice only. No native provider,
Windows discovery API, Service authentication, cleanup action, or capacity
release was implemented or authorized. Same-user Host authentication,
protected Service storage, process/Job ownership proof, IPC restart
reconciliation, AppContainer ownership, complete storage coverage, and hard
per-run/aggregate quota remain NOT VERIFIED.

**Verification:** documentation-only change; no tests were run for this
contract. The user's latest test evidence is **30 focused Recovery/Review
tests passed** and **286 tests passed in the 16-file regression suite in
40.06s**. Those results verify the code paths exercised by those tests, not
native resource discovery or enforcement.


### 7.37 — Immutable typed Recovery Evidence model

Added `sandbox/service_recovery_evidence.py` and
`tests/test_algorithm_api_sandbox_service_recovery_evidence.py`.

The new pure-Python model defines immutable, schema-versioned
`RecoveryEvidence`, a closed `RecoveryResourceType` registry, typed and
bounded `NativeIdentityEvidence`, and explicit COMPLETE / INCOMPLETE /
CONFLICT status. A strict validator binds evidence to the exact Service
instance, run, operation, opaque resource key, and resource type from the
durable operation record. It also validates UTC timestamps, bounded future
skew, and configurable freshness.

Only COMPLETE evidence with typed identity can pass the binding validator.
Incomplete/conflicting evidence must remain AMBIGUOUS and cannot support a
favorable recovery classification. Provider authority is deliberately not
represented as a self-asserted field: this model validates structure and
binding, not provider authenticity or native truth.

This slice does not yet integrate typed evidence into
`ServiceRecoveryOrchestrator` / `service_recovery_review`, does not modify
SQLite schema, and does not implement a native provider. The legacy enum
callback remains a synthetic test seam during this staged migration.

**Verification:** implementation and tests are committed. The user has not
yet run the new focused evidence tests or regression suite. No test result is
claimed for this slice. Native discovery, Host authentication, cleanup,
quota, and all OS enforcement gates remain NOT VERIFIED.


### 7.38 — Typed Recovery Evidence integration

Integrated the immutable evidence model into the read-only review and startup
orchestration layers.

- Added review_recovery_candidates_with_evidence(), which accepts evidence
  keyed by durable operation_id, validates Service/run/operation/resource/type
  binding and freshness, and downgrades missing, stale, incomplete, conflicting,
  or mismatched evidence to AMBIGUOUS.
- Added an evidence_provider path to ServiceRecoveryOrchestrator. It requests
  one result per pending journal operation rather than one observation per
  resource key. The legacy enum provider remains available only as a synthetic
  compatibility/test seam; the two provider modes cannot be combined.
- Multiple operations sharing one resource key must report the same observation;
  disagreement becomes AMBIGUOUS.
- The report continues to keep capacity UNKNOWN and mutating operations blocked.

The typed path still does not authenticate the provider, verify native identity,
persist a Service instance ID, or perform any native query or cleanup. The
Service instance ID is currently an explicit caller-supplied expectation, not
a durable Service identity. SQLite schema migration and provider trust-boundary
design remain subsequent work.

**Verification:** implementation and tests are committed; target-Windows
execution is pending. No result is claimed for this integration slice.


### 7.39 — SQLite Service state schema v2 and durable recovery identity

Upgraded the explicit-path SQLite state store from schema v1 to v2.

- New databases are created directly at schema v2.
- Existing v1 databases are upgraded through a single explicit transaction.
  The migration creates the singleton Service metadata record, rebuilds the
  resource-operation table with a closed resource-type constraint and
  correlation ID, copies all existing operation rows, recreates the index,
  and updates user_version only inside the transaction.
- Legacy operation types are mapped through a closed CASE registry. Their
  initial correlation ID is set to the existing operation_id, preserving
  uniqueness without inventing historical cross-operation relationships.
- A stable Service instance ID is persisted once per database. Callers may
  supply an expected ID at first creation; subsequent opens must match it.
  The typed Recovery Orchestrator defaults to this persisted ID and rejects
  a conflicting caller-supplied ID.
- New resource-operation intents persist their closed resource type and a
  caller-supplied or generated correlation ID. Reopen validation checks that
  persisted resource types still agree with their registered operation kinds.

The migration is fail-closed: an unregistered legacy operation kind violates
the v2 resource-type constraint and rolls back the complete migration, leaving
the v1 schema and rows intact.

This remains an explicit-path, unprotected SQLite model. The persisted
Service instance ID is not a cryptographic identity, the database directory
is not protected by this change, and the typed provider is not authenticated.
No native discovery, cleanup, capacity release, or Worker activation was
added.

**Verification status:** migration and regression tests are committed;
target-Windows execution is pending. The user's preceding verified result
was **78 focused tests passed** and **334 tests passed in 40.65s** before
this schema-v2 implementation.


### 7.40 — Pure schema-v3 action registry and endpoint model

Added the first OS-independent action-registry slice on
`work/p2-windows-sandbox`.

- Added a closed immutable registry for the 14 approved action names.
- Added immutable `ResourceEndpoint`, `ConfirmedAction`,
  `ActionRequirement`, `ActionRequest`, and `ActionContext` models.
- Distinguished primary, related, and prerequisite dependency endpoints so
  multi-resource actions bind to exact same-run resource incarnations.
- Added precondition checks for Workspace ACL, Worker creation prerequisites,
  Worker-to-Job assignment, SecurityGate + membership readback before resume,
  process-tree exit before dependent resource release, and positive
  unassigned proof before direct process termination.
- Added the dedicated v3 action-attempt phase vocabulary and transition table.
- Retired legacy generic action names rather than aliasing them; explicitly
  disabled `APPLY_STORAGE_POLICY` until hard-storage enforcement exists.
- Kept the model separate from schema v2: no SQLite schema, v2 enum, existing
  row, native API, or runtime behavior was changed.

The model accepts explicit confirmation and gate facts only for pure logical
validation. It does not authenticate those facts or prove native postconditions.

**Verification status:** focused tests were added; they have not yet been run
by the user on target Windows. This is not a native enforcement milestone.


#### 7.40 refinement — runtime and Worker state bindings

The action model now requires a caller-supplied product-runtime integrity
assertion before Worker creation, a typed suspended-state readback bound to
the exact Worker before Job assignment, and a typed Worker/Job membership
readback bound to both exact endpoint incarnations before resume or Job
termination. These are pure-model inputs only; no native provider or
authentication mechanism is implemented.


### 7.41 — Pure per-resource action-attempt sequencing model

Added:
- `service_action_sequence.py` with immutable `ActionAttempt` and
  `ResourceSequence` records.
- Independent, contiguous per-resource sequences starting at 1.
- One sequence assignment for every endpoint affected by a multi-resource
  action.
- Unique operation-ID validation and explicit prerequisite operation-ID
  references.
- Closed phase-history validation and unresolved-attempt blocking for
  `APPLIED_UNCONFIRMED` / `AMBIGUOUS`.
- Retry allowance after `NO_EFFECT_CONFIRMED`.

The validator consumes an already ordered history snapshot. It does not
allocate durable sequence numbers transactionally, persist v3 records,
authenticate native observations, or infer order from timestamps or
correlation IDs. The active SQLite store remains schema v2.
**Focused Windows execution is pending.**


#### 7.41 refinement — registry shape and unresolved intent

The sequence validator now checks primary/related endpoint types against the
closed action registry, requires each attempt history to start at
`INTENT_RECORDED`, and blocks later operations on a resource while an earlier
attempt remains at `INTENT_RECORDED`, `APPLIED_UNCONFIRMED`, or
`AMBIGUOUS`. Focused tests cover these boundaries.


### New implementation slice — Pure Service startup readiness classifier

Added `service_startup_readiness.py` and the corresponding focused test module, with the full gate semantics documented in `p2-sandbox-service-startup-readiness-contract.md`.

The model requires one explicit result for each of twelve gates. Any failed gate yields UNAVAILABLE; any unverified gate or operator-review requirement yields DEGRADED; READY requires every gate verified. Capacity remains UNKNOWN unless the dedicated capacity-accounting gate is verified and an authoritative AVAILABLE/AT_LIMIT value is supplied.

This is a pure classifier, not startup orchestration. No Store/recovery adapter, authenticated Service transport, native evidence authority, storage enforcement, or capacity manager is implemented by this slice.

**Verification:** focused tests are committed; target-Windows execution is pending. No result is claimed.


### New implementation slice — Version-specific Service startup assessment adapters

Added `service_startup_assessment.py` and `test_algorithm_api_sandbox_service_startup_assessment.py`.

The adapter accepts only the discriminated v2/v3 Store selection. For v2 it invokes `ServiceRecoveryOrchestrator` without a synthetic observation provider; for v3 it invokes `review_v3_startup_recovery()` with the exact selected production Store and verifier. Unresolved Runs set operator review and keep the Recovery gate UNVERIFIED. A v3 invalid journal or reviewer failure fails closed. The model explicitly leaves Service identity, code integrity, ACL, transport, Host authentication, native evidence authority, storage enforcement, resource-policy verification, and capacity accounting UNVERIFIED. Capacity is therefore always UNKNOWN in this implementation.

The adapter does not accept a provider callback, perform writes, authorize cleanup, or claim that a successful journal review proves native state. It is not yet connected to the router's GetServiceStatus provider.

**Verification:** implementation and focused tests committed; target-Windows execution pending. The prior 17 + 37 test results apply to the readiness classifier and existing status/router code, not this new adapter.


### New implementation slice — GetServiceStatus startup-assessment wiring

Updated `service_request_router.py` so `GetServiceStatus` no longer accepts an injected Service-status callback. Each validated request recomputes `assess_service_startup()` from the exact typed v2/v3 Store selection and projects only the existing protocol fields: `service_state`, `capacity_state`, and `protocol_version`. No cached readiness snapshot is reused. `GetRunStatus` keeps its explicit read-only reader, and all state-changing operations remain disabled.

The route maps assessment exceptions or malformed projections to the existing generic retryable `SERVICE_UNAVAILABLE` response. The protocol payload is intentionally unchanged. Since native identity, code integrity, ACL, transport, Host authentication, native evidence, storage, resource policy, and capacity gates remain UNVERIFIED, the current model cannot report READY or AVAILABLE/AT_LIMIT.

**Verification:** user ran the focused router suite on Windows: 12 passed in 0.36s. A combined run reported 95 passed and one failure in the older Run-status test because it still supplied the removed third callback argument. The stale test constructor is being corrected; the broader suite must be rerun before this slice is fully verified.

### CreateRun Store verification refinement — committed response-loss replay

Added a focused Store test that commits the complete reservation transaction, then
injects a one-time exception at the transaction-context boundary to model the
caller losing the response after the durable commit. The test reopens the
database and retries the same semantic request with a different connection ID.
It requires the retry to return the existing `REQUESTED` Run (not create a
second Run), with exactly one Run row, one idempotency row, and one initial
transition-journal row.

This is a deterministic **post-commit response-loss** test. It does not simulate
power loss, storage-controller behavior, filesystem durability failure, or an
SQLite `COMMIT` call that reports an ambiguous error after possibly committing.
Those cases remain separate fault-injection / platform-verification work. It
also does not change the router: `CreateRun` remains disabled, and a reservation
is not a prepared Run.

**Latest user-verified results before this test was added:** the Store suite
reported **36 passed**, and the Store + Request Router + IPC group reported
**81 passed**. The new response-loss test is committed but awaits local
Windows execution.


### CreateRun Store fault-injection refinement — COMMIT reports an error after commit

Added a distinct Store regression that wraps the SQLite connection and injects
an `sqlite3.OperationalError` only after the underlying `commit()` call has
returned successfully. This drives the real `_Transaction.__exit__` commit-error
path, including its rollback attempt and error translation. The test then
reopens the database and retries the same semantic request over a different
connection identity; it requires the existing `REQUESTED` reservation and
exactly one Run, idempotency, and initial transition-journal row.

This is a deterministic wrapper-level ambiguity test, not evidence about an
actual SQLite/VFS error after an indeterminate disk commit, power loss, storage
controller behavior, or filesystem durability. Target-Windows execution is
pending. The operation router remains read-only and `CreateRun` remains
disabled.


### Service client-authentication decision and CreateRun alignment — 2026-12-17

Added `p2-sandbox-client-authentication-decision.md` and reconciled the
Service IPC, CreateRun preparation, and native evidence trust-boundary
contracts. The accepted architecture authenticates a bounded local Windows
user/logon-session client, not the exact WDS Host executable. This matches the
T8.2-A threat model: a hostile same-session process may request only its own
strictly bounded Run allocation, while the Service must independently enforce
per-session/aggregate limits, resource policy, owner isolation, and no
arbitrary paths or commands.

Host UI consent is not independently authenticated by the Service under this
model. Client-supplied source remains untrusted and must eventually enter
through a bounded transfer path into Service-controlled immutable storage,
where the Service computes/verifies its digest. Native pipe/token/session
enforcement and immutable ingress are not implemented or verified. If product
requirements demand proof of the exact Host executable or independently
authenticated consent, this decision must be reopened as a stronger trust
boundary.

Latest user-verified Windows results at this update: Store **38 passed**;
Store + Request Router + IPC **83 passed**; `git diff --check` clean.
`CreateRun` and all mutation routes remain disabled.


## P4.2 dispatch failure semantics checkpoint (2026-12-18)

The pure-Python dispatcher now distinguishes failures before and after a complete request is accepted. EOF/truncated-frame protocol failures close and propagate without a fabricated response; low-level transport loss yields no fabricated response. An unexpected authenticated-provider exception after request acceptance yields one bounded, request-correlated `INTERNAL_ERROR` frame, followed by terminal connection closure. A response validation failure closes and propagates; a failed/partial response write never triggers a replacement frame. Close uncertainty remains terminal. This is Python dispatch hardening only: no native Named Pipe accept/read/write backend, token inspection, dedicated OS-thread owner, or Service deployment is implemented or verified. Focused test execution is pending.

## P4.2 connection cleanup uncertainty propagation — 2026-12-18

The pure-Python Named Pipe connection lifecycle now routes protocol identity,
sequence, and replay violations through checked terminal retirement. If the
injected close callback fails, the caller receives a stable cleanup-uncertain
transport error instead of seeing only the original protocol violation.
`terminal_retire()` and the dispatcher close helper use the same checked
path. The connection remains terminal and non-reusable.

The connection class documentation now explicitly states that it is a
Python lifecycle model, not an OS handle/thread owner: its injected close
callback executes on whichever thread wins the close operation. A genuine
dedicated OS-thread owner and native Named Pipe backend remain unimplemented.

A focused regression test was added for protocol violation combined with
close failure. **Execution is pending**; no Python test result, direct Windows
native evidence, actual Named Pipe transport, or Service deployment is claimed.


## P4.2 — bounded inspection owner thread foundation (2026-12-18)

Added `sandbox/service_inspection_thread_owner.py` and focused tests. The
owner creates its own daemon OS thread, obtains the thread ID from inside the
thread, and serializes one fixed inspection callback through a bounded queue
(maximum one waiting command). No caller-provided thread ID or arbitrary
command dispatch is accepted. Reentrant submission is rejected.

Callback failure and execution timeout permanently quarantine the owner.
A timeout does not kill a Python thread: the owner may remain alive while a
blocked callback unwinds, and is reported STOPPED only after actual thread
exit. Shutdown is bounded and returns success only when thread exit is
confirmed.

This is a Python concurrency foundation only. It is not connected to the
Ctypes token provider, impersonation/revert, native pipe-handle ownership,
or native accept/read/write/close. The native provider remains disabled;
no Native Windows enforcement, Service deployment, or Production readiness
is claimed. Local Python tests are pending.


## P4.2 verification and design checkpoint — 2026-12-18 (Protocol v2 + native owner boundary)

**Verified remote branch HEAD before this checkpoint:** `95ffb4ca596b82cb7287bd51570d22cf72acbabc`.

The user pulled this commit on Windows, confirmed a clean/synchronized branch and a clean `git diff --check`, then reported:

- Protocol-v2 handshake suite: **18 passed in 1.05s**.
- v1 IPC + Python Named Pipe transport + authenticated-router regression group: **63 passed in 6.91s**.

This verifies the isolated Python v2 HELLO/HELLO_ACK/AUTH_COMPLETE schemas, downgrade rejection, nonce/connection binding, frame round trips, and the named v1 regression group. It does not verify a native endpoint, authentication, DACL, impersonation, token inspection, revert, or Service deployment.

The protocol-v2 contract is implemented and locally verified as a pure-Python Stage 1 artifact. Runtime adoption remains pending; v1 remains the only active Service protocol.

A source audit identified a critical boundary: `DedicatedInspectionThreadOwner` owns a Python thread but does not create or own a pipe handle; its callback accepts a handle supplied by another thread. `DedicatedNamedPipeInspectionThread` remains a fail-closed placeholder, and `CtypesNamedPipeCallerTokenProvider` still fails closed at construction. The Python owner foundation is not a native owner and must not be wired directly to the token provider.

The new `p4.2-native-pipe-instance-owner-design.md` defines the next gates: per-instance owner creates/owns the handle; owner-only overlapped I/O and terminal completion; cancellation followed by observed completion; same-thread impersonation/token inspection/revert; independent process-level fail-stop supervisor for revert failure; then native session binding and v2 dispatch. Implementation has not started. Endpoint/DACL, concurrency limits, supervisor boundary, and deployment policy remain unresolved.

**Current status:**
- [x] Protocol-v2 pure-Python contract/codec implementation.
- [x] User-reported Windows tests: 18 v2 tests + 63 v1 regressions passed.
- [x] Native owner design/source-boundary audit recorded.
- [ ] Native pipe-instance owner state model (Stage 2A).
- [ ] Strict Win32 adapter and mocked call-order suite (Stage 2B).
- [ ] Non-privileged Windows overlapped-pipe vertical slice (Stage 2C).
- [ ] Independent fail-stop supervisor proof (Stage 2D).
- [ ] Native token inspection and revert evidence (Stage 3).
- [ ] Authenticated v2 session/router integration (Stage 4).

P4.2 remains OPEN. No Service installation/activation, privileged operation, machine-wide ACL change, or production Worker activation was performed or authorized.


## P4.2 Stage 2A implementation checkpoint — native owner state model

Added `service_native_pipe_owner_model.py` and
`test_algorithm_api_sandbox_service_native_pipe_owner_model.py`. The
platform-independent model covers ordered creation/connect/handshake,
HELLO/HELLO_ACK sequencing, authentication and AUTH_COMPLETE gates, one
outstanding I/O operation, operation-ID uniqueness, cancellation versus
terminal completion, retirement-before-close, cleanup uncertainty,
revert-failure FAIL_STOP, supervisor termination observation, and separate
resource-close and owner-thread-exit observations.

This is a pure model with no Win32 calls or native handles. Its tests are
committed but target-Windows execution is pending. Stage 2A is implemented,
not yet locally verified. Stages 2B–2D, Stage 3 native token inspection, and
Stage 4 authenticated v2 dispatch remain open.


## P4.2 Stage 2B implementation checkpoint — injectable Win32 API adapter

Added `service_win32_named_pipe_api.py` and
`test_algorithm_api_sandbox_service_win32_named_pipe_api.py`. The adapter
configures explicit ctypes prototypes for pipe creation/connect, overlapped
read/write/completion/cancellation, disconnect/close, and event/wait APIs.
It requires injected API and last-error dependencies, binds calls to the
constructing OS thread, and performs no DLL loading or native operation at
construction. Cancellation-not-found remains distinct from observed I/O
completion.

The focused suite uses fake API functions only. It does not exercise Windows
kernel behavior, native handle ownership, DACLs, impersonation, or Service
deployment. Stage 2B implementation is committed; local test execution is
pending. Stage 2C and Stage 2D remain prerequisites before native
authentication or endpoint adoption.


## P4.2 verification checkpoint — Stage 2A passed; Stage 2B adapter committed

The user locally verified commit `d11ab0e8fbf747c53eb11d98d66ef26af8a36d67`:

- `test_algorithm_api_sandbox_service_native_pipe_owner_model.py`: **13 passed in 0.39s**.
- inspection-thread owner + protocol-v2 handshake + native owner model:
  **36 passed in 0.94s**.
- `git diff --check`: clean.
- Pull fast-forwarded to the branch head and reported synchronized. Git printed
  pack-index unlink warnings, but the operation completed and tests ran.

Stage 2A is now locally verified. Stage 2B adapter and mocked tests are
committed at the current branch head; local execution is pending. The adapter
does not load a DLL or invoke Win32 during construction. Its mocked contract
suite must pass before any discussion of a real Windows pipe vertical slice.
No native endpoint, DACL, impersonation, token inspection, Service activation,
or production readiness is claimed.


Stage 2B adapter contract was tightened before local test handoff:
pipe creation requires an explicit security-attributes pointer and
`FILE_FLAG_OVERLAPPED`, max instances are bounded to 255, immediate
ReadFile/WriteFile byte counts are preserved, and completion queries are
nonblocking. The presence of an explicit security-attributes pointer does
not prove its DACL is restrictive; that remains a separate native test gate.


## P4.2 Stage 2B verification and Stage 2C native test handoff — 2026-12-18

The user pulled branch commit 9292fa574d7a329b617a4ad6ee5d712eaf731256
on Windows/Python 3.12.10. Reported results:

- Strict Win32 API adapter mocked suite: **19 passed in 0.82s**.
- Combined Stage 2B adapter + Stage 2A owner model + inspection owner +
  protocol-v2 handshake + Python transport + Windows auth regression group:
  **94 passed in 1.82s**.
- Pull fast-forwarded; branch reported synchronized; git diff --check
  produced no reported errors.

Stage 2B's local mocked-contract gate is closed. No claim is made about real
Win32 API execution, native pipe creation, actual OS-thread handle ownership,
DACL enforcement, remote-client rejection, impersonation, token inspection,
revert, or Service deployment.

Added the opt-in Stage 2C test
tests/test_algorithm_api_sandbox_service_native_named_pipe_vertical_slice.py.
When explicitly enabled on Windows, it attempts one uniquely named local
Named Pipe using a test-only restrictive DACL (SYSTEM + current user),
PIPE_REJECT_REMOTE_CLIENTS, bounded overlapped server I/O, a local test
client, cancellation followed by observed completion, disconnect, and close.
It does not impersonate, install a Service, modify machine-wide ACLs, or run
user-supplied code. Native execution is pending.

Run only after pulling the commit:

~~~powershell
$env:WDS_RUN_WINDOWS_NAMED_PIPE_VERTICAL_SLICE = "1"
python -m pytest -vv -s -rs tests/test_algorithm_api_sandbox_service_native_named_pipe_vertical_slice.py
Remove-Item Env:WDS_RUN_WINDOWS_NAMED_PIPE_VERTICAL_SLICE
~~~

The test is deliberately opt-in. A pass would establish only the exercised
local transport path on this machine. It would not prove effective DACL
readback, remote-host rejection, authentication, token inspection/revert,
independent fail-stop supervision, Service integration, or production
readiness. If it fails or hangs, preserve the full output; do not broaden
permissions or disable security flags as a workaround.

**Current P4.2 gates:**
- [x] Stage 2A Python owner state model and user-reported local tests.
- [x] Stage 2B injectable Win32 adapter and user-reported mocked tests.
- [ ] Stage 2C opt-in local native pipe vertical slice — implementation added;
      target-Windows execution pending.
- [ ] Stage 2D independent fail-stop supervisor proof.
- [ ] Stage 3 native token inspection and successful revert evidence.
- [ ] Stage 4 authenticated v2 session and read-only router integration.

P4.2 remains OPEN. v1 remains the only active Service protocol. The v2
endpoint, native caller-token provider, mutation routes, Service activation,
and production Worker remain disabled.


## P4.2 Stage 2C native verification and Stage 2D-1 handoff — 2026-12-18

The user pulled commit 822e5240b24a24ddca950a7e6e075c67da0ab643 on
Windows/Python 3.12.10, confirmed the branch was synchronized and
git diff --check reported no errors, then explicitly enabled and ran
tests/test_algorithm_api_sandbox_service_native_named_pipe_vertical_slice.py:

- Real local Windows Named Pipe overlapped exchange/cancellation/cleanup:
  **1 passed in 0.48s**.

This closes the narrow Stage 2C local native transport smoke-test gate on that
machine. The result is direct evidence for the exercised local pipe creation,
local client connection, bounded overlapped byte exchange, cancellation
completion observation, disconnect, and cleanup path. It is not evidence of
DACL read-back/effective access, a remote-host rejection test, client token
inspection, impersonation/revert, a dedicated native owner thread, or
production readiness.

Added the opt-in Stage 2D-1 process-boundary probe:
tests/test_algorithm_api_sandbox_service_fail_stop_supervisor_probe.py.
It starts a disposable uncooperative target process and a separate supervisor
process. On explicit input, the supervisor opens the target process with
terminate/query/synchronize rights, calls TerminateProcess, waits for
WAIT_OBJECT_0, and reads the resulting exit code. The test requires the
supervisor's observed exit code and the target's actual process exit.

Run only on Windows after pulling, with the explicit opt-in:

~~~powershell
$env:WDS_RUN_WINDOWS_FAIL_STOP_SUPERVISOR_PROBE = "1"
python -m pytest -vv -s -rs tests/test_algorithm_api_sandbox_service_fail_stop_supervisor_probe.py
Remove-Item Env:WDS_RUN_WINDOWS_FAIL_STOP_SUPERVISOR_PROBE
~~~

This is a disposable test harness, not a production Service supervisor. The
test control input is a local inherited stdin pipe, not an authenticated
production control channel. It does not install a Service, use SCM, configure
restart policy, impersonate, or alter machine-wide settings. Stage 2D-1 native
execution is pending.

Stage 2D is split into explicit evidence gates:
- [ ] 2D-1: independent supervisor process can terminate a disposable target
      and positively observe its exit — test committed; Windows execution pending.
- [ ] 2D-2: owner hang/crash, shutdown, cancellation/completion race, and
      cleanup-uncertainty lifecycle matrix.
- [ ] 2D-3: reviewed production supervisor boundary, authenticated control
      channel, Service process/job identity, restart/backoff and SCM policy.

A passing 2D-1 probe will prove only the tested same-user process-termination
mechanism. It will not authorize or implement a production supervisor and
does not satisfy 2D-2 or 2D-3. Native impersonation remains disabled.


## 7.XX — P4.2 Stage 2D-2 Windows lifecycle evidence and Stage 2D-3 handoff

The user reran the focused Windows/Python 3.12.10 suite after commit
`2fe31951912c781692e66d1e69ea865d4d0d5b86` and reported **21 passed in
2.20s**:

- Three opt-in independent-process cases passed: supervisor termination
  followed by kernel-observed target exit; observation of a spontaneous
  target crash; and observation of a graceful target exit.
- All 13 native pipe owner state-model tests passed.
- All five inspection-thread owner tests passed.
- The preceding `git pull --ff-only` fast-forwarded the local branch to
  `2fe3195`; `git status --short --branch` showed the branch synchronized,
  and `git diff --check` reported no errors.

This closes Stage 2D-2 only for the explicit cases above. The process probe
still uses an inherited-stdin test command channel, not an authenticated
production supervisor channel. The Python model tests do not prove a native
pipe-owner thread or handle lifecycle. Stage 2D overall remains OPEN.

Stage 2D-3 design review is recorded in
`p4.2-stage-2d3-supervisor-boundary-review.md`. The review evaluates
supervisor topology, process/job ownership, inherited-handle control
channels, SCM recovery, and—critically—the provenance of client-token
evidence across a process boundary. No production supervisor,
Service configuration, token transfer, or native authentication is
implemented by that review. Native token inspection and impersonation remain
disabled pending explicit resolution and direct Windows evidence.


## 7.XX — Stage 2D-3 token-provenance finding

A focused review of Microsoft Win32 contracts was added to
`p4.2-stage-2d3-supervisor-boundary-review.md`. The recommended prototype
keeps `ImpersonateNamedPipeClient`, `OpenThreadToken`, token validation,
`AccessCheck`, and `RevertToSelf` within the dedicated child pipe-owner
thread. The child returns only a bounded authorization decision correlated
to the connection and policy version; no raw token handle is transferred to
the coordinator.

The review distinguishes token-object inspection from token provenance:
`DuplicateHandle` can transfer a token handle for independent querying, but
does not independently prove that the child obtained that token from the
last message read on the relevant pipe instance. The child is therefore
explicitly treated as a small trusted computing base, not as an untrusted
algorithm worker. If the threat model requires resilience after arbitrary
compromise of that child, a stronger broker/kernel-mediated design is
required; token duplication alone is insufficient.

Microsoft's documented contract also says a failed `RevertToSelf` leaves
the thread running as the client and the process should shut down. The
proposed child boundary therefore requires process-fatal handling for
revert failure. No native authentication code was enabled or implemented by
this documentation update.


## 7.XX — Stage 2D-3 disposable native supervisor prototype contract

A focused Win32 contract is recorded in
`p4.2-stage-2d3-disposable-native-supervisor-prototype-contract.md`.
The next prototype is restricted to one fixed, repository-owned child process
and a standard-user local test. It must retain the exact
`PROCESS_INFORMATION.hProcess` returned by `CreateProcessW`; PID reopening
is not an acceptable lifecycle mechanism.

The prototype selects `PROC_THREAD_ATTRIBUTE_JOB_LIST` as the primary
creation-time Job Object assignment mechanism, combined with
`CREATE_SUSPENDED` and an `IsProcessInJob` check before `ResumeThread`.
It must not silently fall back to post-creation assignment if JOB_LIST is
unsupported. The Job handle remains non-inheritable and private; kill-on-last-
handle-close is a separately tested behavior, not assumed from ordinary
termination tests.

The two directional anonymous-pipe channels are passed through an explicit
`PROC_THREAD_ATTRIBUTE_HANDLE_LIST`. The inheritable-handle concurrency
hazard is documented: production must control every process-creation path,
not merely this one launch. The first implementation slice is limited to
suspended creation/Job membership, handle allowlisting, graceful exit, and
forced termination with process-object observation.

This is a test-only trusted-child lifecycle prototype. It does not enable
native impersonation, token inspection, production DACLs, Service installation,
user algorithm execution, or hard storage enforcement. Stage 2D remains OPEN;
Stage 3 remains BLOCKED.


## 7.XX — Stage 2D-3 disposable Native Supervisor implementation slice

Commit `93498ae02c4f274436794dc4a76db24577c16819` adds the injected
`service_win32_process_supervisor_api.py` adapter and
`test_algorithm_api_sandbox_service_win32_process_supervisor_api.py`.
The adapter configures Win32 signatures without loading kernel32 or invoking
native APIs during construction. It creates a suspended child with explicit
HANDLE_LIST and creation-time JOB_LIST attributes, retains the returned
process/thread handles, and exposes bounded pipe I/O, process wait/termination,
and exit-code retrieval.

The user ran the opt-in Native Windows test on Python 3.12.10: **5 passed in
1.31s**. The tests cover creation-time Job membership before resume, an
explicit two-handle inheritance list with an excluded inheritable sentinel,
graceful exit, and forced termination observed through the retained process
handle. The child is fixed repository-owned Python code, not user algorithm
code.

The implementation is a prototype adapter/test slice only. Kill-on-close after
coordinator crash, adversarial concurrent handle-inheritance testing, Service
integration, native impersonation/token provenance, production DACLs,
AppContainer/restricted-token policy, and hard storage quotas remain open.


## 7.XX — Native Job kill-on-close probe added

The user ran the initial Native process-supervisor slice on Windows with Python
3.12.10: **5 passed in 1.31s**. This includes injected-adapter construction,
constant checks, invalid handle-list rejection, creation-time Job membership
before resume, explicit handle allowlisting, graceful exit, and forced
termination observed through the retained process handle.

A separate opt-in test has now been added for the next evidence case:
start the fixed repository-owned child in the Job, keep it blocked on its
control pipe, close the coordinator's only verified non-inheritable Job
handle, and require the retained process handle to become signaled. Local
execution is pending. Parent/coordinator crash containment remains a distinct
test and is not inferred from this last-handle-close probe.

The implementation remains a disposable trusted-child prototype. No Service,
production supervisor, native token inspection/impersonation, user algorithm
execution, or hard storage quota enforcement is enabled. Stage 2D remains
OPEN; Stage 3 remains BLOCKED.


## 7.XX — Native Coordinator-crash containment probe added

A new opt-in test exercises abrupt Coordinator-process termination. A
disposable Coordinator creates a fixed trusted child inside a kill-on-close
Job using the repository Win32 adapter, verifies membership before resume,
and waits while the child remains non-cooperative. The harness opens the
child process handle first, forcibly terminates the Coordinator, and then
requires the child process handle to become signaled. The child does not
depend on pipe EOF or cooperative shutdown.

**Local verification (2026-12-18):** ordinary execution with the opt-in
variable unset produced **3 passed, 4 skipped**. The explicit Native run on
Windows / Python 3.12.10 produced **7 passed in 1.16s**. The crash case
observed Coordinator exit code `0xE0434343` and then observed the independently
opened child process handle become signaled. This closes the tested
Coordinator-crash containment probe only; it is not Service crash-recovery
or production-supervisor evidence.

The next useful Native lifecycle case is abrupt Coordinator termination
after child creation but **before** the child is resumed. That specifically
tests containment of a still-suspended process during partial startup.
Handle-creation failure paths, concurrent handle-inheritance races, SCM
recovery, production Service behavior, native authentication, and hard
storage quotas remain open. Stage 2D remains OPEN; Stage 3 remains BLOCKED.

## 7.XX — Native Coordinator-crash containment during suspended startup

A second opt-in Native lifecycle case has been added for the partial-startup
boundary. A disposable Coordinator creates the fixed child suspended with
creation-time Job assignment, verifies membership, publishes the child PID,
and never resumes the primary thread. The harness independently opens the
child process handle, confirms the process remains unsignaled, forcibly
terminates the Coordinator, and requires the suspended child's process
object to become signaled.

This separates "created and assigned but never resumed" from the previously
verified "running and non-cooperative" Coordinator-crash case. The new case
is committed and awaits local Windows execution. It does not close all
CreateProcess/attribute-list failure paths, concurrent handle-inheritance
races, SCM recovery, production Service behavior, native authentication, or
hard storage quotas. Stage 2D remains OPEN; Stage 3 remains BLOCKED.

## 7.XX — Coordinator probe readiness-publication race correction

The first combined Native run after adding the suspended-startup case reported
7 passed and 1 failed. The failing running-child Coordinator-crash probe saw
its readiness file before the PID write had completed; the failure was an
empty payload `ValueError`, not a failed Job Object termination assertion.
The suspended-child Coordinator-crash probe passed. Both Coordinator test
scripts now publish readiness by writing a temporary sibling file and
atomically renaming it into place, so the harness cannot observe a partially
written PID. This test-only correction awaits a repeat Native run. Do not
count the running-child crash case as closed until that rerun passes.



## P4.2 Stage 2D-3 process-wide handle-inheritance finding — 2026-12-18

The user pulled commit 6e6e3ef844c0d1636a00ccf53f18a1ef71b0c6c2, confirmed the local branch synchronized,
and reported:
- ordinary Win32 process-supervisor adapter suite: **6 passed, 5 skipped**;
- opt-in Native Windows process-supervisor suite: **11 passed in 2.21s**;
- py_compile and git show --check: no reported errors.

A follow-up review of Microsoft Win32 and Python Windows subprocess contracts
identified a remaining process-wide handle-inheritance race. The adapter's
PROC_THREAD_ATTRIBUTE_HANDLE_LIST restricts inheritance into its own
selected child, but does not stop a different concurrent process-creation
path in the same process from inheriting all currently inheritable handles.
The two child-side anonymous-pipe handles remain inheritable from pipe
creation until the intended CreateProcessW completes. Python explicitly
warns about this multithreaded pattern.

The existing disposable Coordinator tests use a minimal process with one
controlled child-launch path; they do not exercise a second broad-inheritance
process creator in that same Coordinator. Consequently the current Native
passes do not close the process-wide race. The adapter's owner-thread check
does not constrain unrelated subprocess, os.system, native-library, or
other-thread process creation.

The detailed finding and alternatives are recorded in
p4.2-stage-2d3-handle-inheritance-race-review.md. The current prototype
is restricted to a dedicated minimal Coordinator with a single controlled
process-creation authority; it must not be embedded in the general application
process. A local adapter mutex is not an adequate mitigation. Production
integration remains blocked pending either a complete process-wide launch
discipline or a separately reviewed no-inheritance control-channel design.

The review considered post-creation DuplicateHandle into a suspended child
and child-opened named-pipe rendezvous. Neither is selected yet: remote-handle
bootstrap and named-pipe DACL/identity semantics need separate review.
Stage 2D remains OPEN; Stage 3 remains BLOCKED. Native token inspection,
impersonation, Service activation, production control-channel authentication,
and Worker activation remain disabled.

A follow-up negative-control test has been added to the opt-in Native process
supervisor suite. It creates the same two inheritable child-side pipe handles
as the adapter, then starts an unrelated process using broad handle inheritance
and checks whether that process can access both handles. The expected result
is a demonstrated leak (both handles visible), not a security pass. Local
execution is pending. The test is intended to make the process-wide race
observable before a mitigation is selected; it does not change or close the
production integration gate.


The first Native execution of the broad-inheritance negative control passed,
but one existing Coordinator-crash probe encountered a transient/underlying
Windows PermissionError while reading its atomically published readiness
marker. Both Coordinator-crash probes now use a bounded five-second reader
that retries only PermissionError/FileNotFoundError, detects early Coordinator
exit, and fails with a diagnostic if access does not recover. This is test
harness robustness only; it does not change the supervisor or prove a Job
Object lifecycle result. Native re-execution is pending.


## P4.2 Stage 2D-3 — Native Supervisor verification and no-inheritance next step (2026-12-18)

The user pulled `70dda6299a2430aeb6c70560308094517a713763` and reported:
- focused running-child Coordinator-crash probe: **1 passed in 1.90s**;
- full opt-in Native Supervisor API module: **12 passed in 1.64s**;
- local branch synchronized; `git show --check` and `py_compile` produced no reported errors.

The 12 Native passes include the deliberate broad-inheritance negative control, Job membership/child lifecycle cases, last-Job-handle-close containment, and both Coordinator-crash cases. The readiness-marker regression is closed for this run. The broad-inheritance negative control still demonstrates that an unrelated broad-inheritance process creator can obtain the anonymous-pipe handles. It is a demonstrated exposure, not a security pass.

The next prototype investigation is documented in
`p4.2-stage-2d3-no-inheritance-named-pipe-prototype-contract.md`.
It proposes a child-opened local named pipe, explicit and read-back-verified DACL, non-inheritable pipe handle, `PIPE_REJECT_REMOTE_CLIENTS`, `FILE_FLAG_FIRST_PIPE_INSTANCE`, and server-side client-PID binding to the exact process created by the Coordinator. The process must be launched with `bInheritHandles=FALSE` and a Job-only extended startup attribute list; the current adapter hardcodes HANDLE_LIST + JOB_LIST and cannot be reused unchanged.

This is a candidate disposable prototype contract, not production approval. Pipe name/nonce are correlation data, not authentication. Same-user connection-race denial of service remains possible and must fail closed. Native token inspection/impersonation, Service activation, production control-channel authentication, Worker activation, and hard storage quota enforcement remain disabled/unresolved. Stage 2D remains OPEN; Stage 3 remains BLOCKED.


### No-inheritance process-creation adapter — implementation slice started

A new process-creation path is being added for the candidate no-inheritance
named-pipe prototype. It uses a JOB_LIST-only STARTUPINFOEX attribute list and
`CreateProcessW(bInheritHandles=FALSE)`; it does not pass a HANDLE_LIST.
The existing anonymous-pipe path remains available only for the historical
disposable probes and broad-inheritance negative control. This adapter slice
does not yet establish the named-pipe rendezvous, effective DACL, client PID
binding, remote-client rejection, or Native Windows behavior.


## P4.2 Stage 2D-3 checkpoint — no-inheritance Named Pipe (2026-12-18)

- [x] User-reported ordinary process-supervisor adapter tests at `79a060b6067814a9b29fa4f76d9d571ac7235856`: **10 passed, 6 opt-in Native tests skipped**.
- [x] User-reported explicit Native process/Job probe at the same commit: **16 passed in 2.36s**.
- [x] Job-only process creation uses `bInheritHandles=FALSE` and a JOB_LIST-only extended attribute list; the Native suite also retains the anonymous-pipe broad-inheritance negative control.
- [ ] Implement the no-inheritance Named Pipe endpoint as a separate disposable orchestration slice: fixed local endpoint policy, non-inheritable server handle, effective DACL read-back, child-opened client rendezvous, exact created-PID binding, and bounded READY/STOP/STOPPED exchange.
- [ ] Add mocked failure-injection coverage before enabling any Native endpoint probe.
- [ ] Resolve exact test principal (user SID vs logon SID), expected owner, minimal access mask, security-descriptor query/free API pairing, and all partial-cleanup semantics before Native execution.

The implementation design and test ladder are recorded in `p4.2-stage-2d3-named-pipe-native-endpoint-design-review.md`. These results do not close Stage 2D, do not verify token inspection/impersonation, and do not change the hard-storage-quota release blocker. Stage 3 remains blocked.


## P4.2 endpoint DACL correction checkpoint — baseline 2bde659

The first endpoint review resolved the disposable-prototype identity policy and
found an access-mask issue in the existing SDDL helper. The previous client
ACE `FRFW` mapped to FILE_GENERIC_READ | FILE_GENERIC_WRITE; for named pipes,
FILE_GENERIC_WRITE includes FILE_CREATE_PIPE_INSTANCE. The helper now emits a
narrower creator ACE (`GRGW`, required by the duplex server handle) and a
client data ACE (`0x00000003`, FILE_READ_DATA | FILE_WRITE_DATA). The child
must request these specific data rights. This change is a DACL construction
correction only; it does not yet inspect the effective descriptor returned by
Windows or create an endpoint.

For the disposable probe, expected owner is the Coordinator token's actual
TOKEN_OWNER SID (queried with GetTokenInformation(TokenOwner)), the allowed
client principal is its actual logon SID from TokenGroups, and LocalSystem is
not granted by default. Do not assume TOKEN_OWNER always equals TokenUser:
an eligible group SID can be the default owner. The verifier records the
owner-defaulted flag but accepts it only when the returned owner SID exactly
matches the runtime TOKEN_OWNER SID. Because the child inherits the same
user token, the creator SID ACE also applies to it; this does not isolate
same-user processes. Keep one instance, FIRST_PIPE_INSTANCE, PID binding, and
fail-closed handling. Same-logon connection races remain a denial-of-service
risk, not an authentication bypass accepted by the design.

The next implementation unit is a dedicated injected security-descriptor
read-back/verifier adapter with Mock/failure-injection coverage, followed by
the endpoint orchestrator. Native endpoint probes remain blocked.


## P4.2 effective Named Pipe security-descriptor reader checkpoint — baseline fbd272d

Added `service_win32_security_descriptor_api.py` and its Mock/failure-injection
suite. The reader queries the effective descriptor from the actual pipe handle
using `GetSecurityInfo` with owner and DACL information only, parses the owner
SID and bounded ACL/ACE data, and releases the descriptor through `LocalFree`
in a `finally` path. The separate pure verifier requires the exact expected
owner and ordered ACE list, protected and non-defaulted DACL, supported ACL
revision, basic allow ACEs only, zero ACE flags, and exact trustee/mask pairs.
Unknown, inherited, deny, object, callback, duplicate, missing, or extra ACEs
are rejected.

The adapter is injected; construction configures signatures but loads no DLL
and makes no native calls. Tests are Mock contract evidence only. The Native
GetSecurityInfo path is not yet verified. The eventual endpoint factory must
open the pipe handle with `READ_CONTROL` so the owner/DACL query is authorized;
it must not broaden access as a fallback. No endpoint, client authentication,
or Service integration is enabled by this checkpoint.


Reader hardening follow-up: the parser rejects trailing opaque bytes in a
basic allowed ACE, and a non-null descriptor pointer returned alongside a
failed GetSecurityInfo status is freed before propagating the failure. Owner-
defaulted metadata is recorded but is not rejected by itself; exact equality
with the Coordinator token's TOKEN_OWNER SID is authoritative. These checks
are covered by the Mock suite; native behavior remains unverified.


Native API mapping correction: the reader now selects \`SE_KERNEL_OBJECT\`
for the Named Pipe handle and validates the object-mapped creator ACE mask
(\`FILE_GENERIC_READ | FILE_GENERIC_WRITE = 0x0012019F\`) rather than the
pre-mapping SDDL generic bits. The client data mask remains \`0x00000003\`.
The \`PIPE_ACCESS_DUPLEX\` handle already includes \`FILE_GENERIC_READ\`,
which supplies the \`READ_CONTROL\` needed by \`GetSecurityInfo\`; no separate
\`READ_CONTROL\` open-mode flag is to be added. Native verification remains
pending.


Owner identity refinement: the expected owner is now the actual
\`TOKEN_OWNER\` SID from the Coordinator token, not an assumed \`TokenUser\`
SID. The \`SE_OWNER_DEFAULTED\` flag is retained as metadata but is not rejected
on its own; exact equality with the runtime \`TOKEN_OWNER\` SID is required.
This follows the Windows token contract: \`TOKEN_OWNER\` supplies the default
owner SID for newly created objects and may be an eligible group SID.


## P4.2 Security Descriptor reader cleanup semantics — 2026-12-18

The reader's allocation ownership and failure precedence are now explicit.
Every non-null string allocation returned by `ConvertSidToStringSidW` and
every non-null descriptor allocation returned by `GetSecurityInfo` is
released exactly once with `LocalFree`, including non-null outputs returned
alongside failed API statuses. Null outputs are not passed to LocalFree.

A failed LocalFree is surfaced. When cleanup fails during an existing parse
or SID-conversion exception, the cleanup exception is raised and the original
failure remains available as Python exception context. When GetSecurityInfo
returns an error and freeing its partial output also fails, the GetSecurityInfo
status remains the primary exception and the cleanup failure is chained as
its cause. This avoids losing either diagnostic signal.

The user reported **51 passed, 2 skipped** for the focused reader, Named Pipe
security, and Named Pipe API suites at baseline `c7b1a6b`. The new
failure-injection cases in this checkpoint still require local execution.
All evidence remains Python/Mock only; Native GetSecurityInfo/LocalFree
behavior and the endpoint remain unverified. Stage 2D remains OPEN and
Stage 3 remains BLOCKED.


Reader failure-path coverage extension: the Mock suite now checks a
successful GetSecurityInfo call that returns a null descriptor, plus failures
from GetSecurityDescriptorOwner, GetSecurityDescriptorControl,
GetSecurityDescriptorDacl, and GetAclInformation. It verifies exactly-once
descriptor release and, where acquired, owner SID string release. These new
tests require local execution; native behavior remains unverified.



## P4.2 SECURITY_ATTRIBUTES descriptor cleanup follow-up — 2026-12-18

The explicit NamedPipeSecurityDescriptor.close() path now checks the
LocalFree return value. A non-NULL return is surfaced as SandboxSetupError;
the object is not marked closed, preserving ownership state for an explicit
retry or quarantine. Successful close remains idempotent. The destructor is
intentionally best-effort and suppresses exceptions; deterministic callers
must use explicit close/context-manager cleanup.

Mock tests cover failed-free retry and successful idempotence. Native SDDL
conversion and allocator behavior remain unverified. This does not implement
or activate a Named Pipe endpoint, authentication, Service, or Worker.
Stage 2D remains OPEN; Stage 3 remains BLOCKED.



## P4.2 SDDL conversion output validation — 2026-12-18

The SDDL conversion wrapper validates non-null descriptor output and a
positive returned descriptor length. A non-null partial output accompanying
a failed conversion status is released with LocalFree. The conversion
Win32 error is captured before cleanup and remains the primary exception if
cleanup also fails; the cleanup error is chained. Explicit close and partial
cleanup share a LocalFree helper that checks its return value.

Mock coverage now includes partial-output failure, simultaneous conversion
and cleanup failure, invalid successful outputs, and SECURITY_ATTRIBUTES
pointer/length/lifetime wiring. Native SDDL conversion and allocator behavior
remain unverified. Stage 2D remains OPEN; Stage 3 remains BLOCKED.


### P4.2 Stage 2D-3 — endpoint read-back adapter prerequisites

At the `7433de3` checkpoint, SDDL conversion/cleanup and effective
security-descriptor parsing have passed their reported focused Mock suites.
The Named Pipe adapter now has explicit owner-thread-bound read-back
primitives for handle inheritance (`GetHandleInformation`) and connected
client PID (`GetNamedPipeClientProcessId`). These are prerequisites for,
not an implementation of, the disposable endpoint Coordinator. The next
slice must test exact creation flags and resource lifetime, then compose
pipe creation, effective DACL verification, no-inheritance child launch,
connection completion, and exact child-PID binding. No Native endpoint,
token authentication, Service, or production Worker is enabled.



### P4.2 Stage 2D-3 — strict local Named Pipe server primitive

The Named Pipe adapter now has a dedicated strict local server constructor
that fixes first-instance, overlapped duplex, byte-mode, remote-client
rejection, and single-instance settings, then verifies the returned handle
is non-inheritable. The caller must keep the explicit security descriptor
and \`SECURITY_ATTRIBUTES\` alive during creation. Effective DACL read-back,
token-derived principal selection, child launch/connect/PID binding, and
full endpoint cleanup orchestration remain separate gates. This is still a
Mock-tested adapter primitive, not a Native endpoint or production service.


## P4.2 Native effective Named Pipe DACL read-back probe — 2026-12-18

An opt-in Windows-only probe now creates one uniquely named, first-instance,
overlapped, local-only duplex Named Pipe with explicit SDDL-derived
SECURITY_ATTRIBUTES. It reads the effective owner and DACL from the created
kernel object using GetSecurityInfo, then checks the protected/non-defaulted
DACL, exact ordered allow-ACE trustees, and the Windows-mapped creator and
client data masks. The pipe handle and converted descriptor are released in
finally cleanup. The probe uses a fixed SYSTEM SID in both test ACEs solely
to validate SDDL-to-kernel-object mapping; it is not the eventual runtime
Coordinator TOKEN_OWNER/logon-SID policy. It does not connect a client, launch
a child, authenticate a token, or enable a Service/Worker. Run only with
WDS_RUN_WINDOWS_NAMED_PIPE_DACL_TESTS=1. Native execution remains pending.


## P4.2 Stage 2D-3 — runtime token identity reader contract (2026-12-18)

The opt-in Native effective-DACL probe has now passed on the user's Windows
machine. It validates SDDL-to-kernel-object mapping and effective owner/DACL
read-back for a temporary local pipe using fixed SYSTEM test SIDs only. It
does not yet validate the runtime Coordinator identity or connect a client.

The next implementation unit is a read-only injected token identity reader:
obtain the Coordinator token's actual TOKEN_OWNER SID and exactly one logon
SID from TokenGroups (SE_GROUP_LOGON_ID). It must use TOKEN_QUERY only,
bounded GetTokenInformation buffers, in-buffer SID pointer/length validation,
checked LocalFree and CloseHandle cleanup, and no token mutation or
impersonation. The detailed contract is in
`p4.2-stage-2d3-token-identity-reader-contract.md`. Mock/failure-injection
coverage precedes a Native read-only identity probe. Only after that gate may
the DACL probe be switched from fixed test SIDs to runtime token identities.

The fixed-SID Native DACL mapping probe remains a separate regression test.
No client connection, PID binding, token authentication, impersonation,
Service, Worker, or production endpoint is enabled by this checkpoint.
Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.


## P4.2 Stage 2D-3 — token identity reader implementation slice 1

The token identity reader contract has been reviewed against the existing
injected Win32 adapter conventions. The first implementation slice will
introduce a separate read-only adapter for the current process token, with
TOKEN_QUERY only, two-call bounded GetTokenInformation retrieval for
TokenOwner and TokenGroups, in-buffer SID validation, and deterministic
LocalFree/CloseHandle handling. It remains separate from pipe creation and
client authentication.

The contract document's trailing whitespace has been removed. Implementation
and Mock failure-injection coverage are the next gate; Native identity probing
must not be attempted until those tests pass. No token mutation,
impersonation, Service, Worker, or production endpoint is enabled.
Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.


### Token Identity Reader — implementation slice 1

Added the initial injected read-only token adapter and focused Mock tests.
The adapter opens the current process token with TOKEN_QUERY, reads
TokenOwner and TokenGroups using bounded two-call GetTokenInformation
queries, validates SID pointers and payload lengths against the returned
buffers, requires exactly one SE_GROUP_LOGON_ID SID, and checks LocalFree
and CloseHandle results. No token mutation or impersonation is present.

This is an initial implementation slice, not yet locally compiled or tested.
The user must run the focused test module before this code is considered
verified. Native token identity probing remains blocked until the Mock suite
passes and any defects are corrected. No pipe endpoint, client authentication,
Service, or Worker is enabled.


## P4.2 Token Identity Reader — first local Mock run (2026-12-18)

The user pulled implementation baseline `dd80674`; `py_compile` completed without reported errors. The first focused Mock run reported **9 passed, 2 failed**. Both failures were test-expectation defects rather than demonstrated adapter defects: the ABI assertion compared ctypes type identity instead of DWORD width, and the multiple-logon-SID fixture correctly reached the fail-closed “exactly one logon SID” check rather than the buffer-overrun check. The tests now assert DWORD-width compatibility and the actual uniqueness invariant. The corrected Mock suite requires a fresh local run before the Native identity probe can be considered. No Native token query has been run; no pipe endpoint, impersonation, Service, or Worker is enabled. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## P4.2 Token Identity Reader — failure-path review (2026-12-18)

The first focused Windows Mock run at `cecbe9c` passed **11 tests in 0.36s**. A follow-up source review found two defensive gaps: an unexpected non-null token output on failed `OpenProcessToken` was not released, and `IsValidSid` failure was reported using a fabricated Win32 error number even though the API's Boolean result is the relevant signal. The adapter now attempts exactly-once cleanup of an unexpected partial token handle while preserving the OpenProcessToken error as primary and chaining cleanup failure; invalid SID results now produce a direct validation error without inventing a GetLastError code. Added Mock cases cover both partial-handle cleanup outcomes and invalid-SID rejection. These changes require local compile and focused Mock verification. Native identity probing remains gated on that result. No token mutation, impersonation, pipe endpoint, Service, or Worker is enabled; Stage 2D remains OPEN, Stage 3 BLOCKED, and hard storage quotas unresolved.


## P4.2 Native Token Identity Probe — added, awaiting local execution (2026-12-18)

The user verified the hardened Token Identity Reader Mock suite at `f37e5d6`: **14 passed in 0.63s**, with `py_compile`, `git show --check`, and `git diff --check` reporting no issues. Added an opt-in, read-only Windows probe gated by `WDS_RUN_WINDOWS_TOKEN_IDENTITY_TESTS=1`. It queries only the current process token with `TOKEN_QUERY`, asserts canonical SID string shape for TOKEN_OWNER and the unique Logon SID, and does not print or persist either SID. It performs no token mutation, impersonation, pipe creation, DACL change, child launch, Service activation, or Worker execution. Native evidence is pending the user's local run; the effective DACL probe still uses its separate fixed test identity until the runtime identity probe passes. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## P4.2 Native runtime-identity DACL probe — added, awaiting local execution (2026-12-18)

The user ran the opt-in current-process Token Identity probe on Windows and reported **1 passed in 0.23s**. Added a second opt-in Native DACL probe that obtains TOKEN_OWNER and the unique Logon SID through the read-only Token Identity Reader, builds a disposable local Named Pipe DACL with the owner SID as creator/service principal and the logon SID as the sole allowed client principal, reads back the kernel object's effective descriptor, and invokes the existing exact verifier against those runtime identities. The earlier fixed-SYSTEM-SID effective-DACL probe remains unchanged as a separate low-level regression. Neither probe prints or persists SID values. Await local execution of both DACL probes; this does not inspect a connected client token, authenticate a peer, bind a client PID, or activate Service/Worker. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## P4.2 Native runtime Token Identity and DACL gates — locally verified (2026-12-18)

At commit `0019343`, the user reported the focused Security Descriptor Mock suite passing (**36 passed, 2 skipped**) and both opt-in Native effective-DACL probes passing (**2 passed in 0.23s**): the fixed-SYSTEM-SID mapping regression and the runtime-identity probe. The separate current-process Token Identity Native probe had already passed (**1 passed in 0.23s**) and its Mock suite passed (**14 passed in 0.63s**). The runtime probe derives TOKEN_OWNER and the unique SE_GROUP_LOGON_ID SID from the current process token, builds a disposable local pipe DACL, reads back the effective kernel-object descriptor, and verifies exact owner/ACE policy. SID values are not recorded in repository artifacts or test output.

**Gate disposition:** read-only current-process token identity extraction and runtime-identity effective DACL construction/read-back are locally verified on the user's Windows environment. The fixed-SID DACL mapping regression also passed. This is not client-token inspection, client authentication, PID binding, impersonation, or production endpoint evidence.

**Next bounded implementation slice:** compose a disposable endpoint probe from the existing independently tested adapters: strict first-instance local server with runtime DACL; no-inheritance suspended fixed trusted child in the intended Job; resume only after preflight; overlapped connection with bounded deadline; compare server-observed client PID with the exact PID returned by that CreateProcessW call while independently confirming the retained process handle remains unsignaled; then accept only a bounded correlated READY/STOP/STOPPED exchange. A different first connector, PID mismatch, dead child, malformed frame, timeout, or uncertain I/O cleanup must retire/fail closed. Keep the existing native DACL tests as separate regressions. Do not add impersonation, AccessCheck, Service activation, Worker activation, or arbitrary algorithm execution in this slice.

Stage 2D remains OPEN pending endpoint composition and adversarial Native probes. Stage 3 remains BLOCKED. Hard storage quotas remain unresolved.


## P4.2 Job Object setup cleanup hardening — pending local verification

The disposable endpoint Coordinator depends on a private kill-on-close Job
Object. The process adapter previously ignored CloseHandle failure when
SetInformationJobObject failed, when handle-inheritance inspection failed,
or when the Job handle was found inheritable. These paths now check cleanup
and preserve the primary setup failure while chaining any CloseHandle failure.
Focused failure-injection tests cover primary-error preservation and cleanup
uncertainty. This change is not yet locally verified; the endpoint composition
slice remains gated on the user's test results. No Native endpoint, client
authentication, Service, or Worker is enabled.

## P4.2 Disposable endpoint Coordinator — pure model added, local verification pending

Added a Python-only lifecycle model and focused tests for the no-inheritance
Coordinator sequence: strict pipe preflight; suspended fixed-child creation
with retained process/thread handles and handle inheritance disabled; expected
Job membership before resume; exact prior suspend-count validation; connect;
server-observed peer PID equality with the retained CreateProcessW result;
and an independent unsignaled retained-process-handle check before READY.
Mismatch and preflight failures retire the model; uncertain cleanup quarantines
it. The model does not call Win32, create a pipe/process, authenticate a token,
or implement READY/STOP/STOPPED framing. Await local py_compile and Mock tests.
Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.

## P4.2 Pre-connect launch Coordinator — implementation added, local verification pending

Added injected-adapter orchestration for runtime TOKEN_OWNER/logon-SID DACL
construction, strict local pipe creation, effective security-descriptor
read-back, private kill-on-close Job creation, suspended no-inheritance child
creation, Job membership verification before resume, and post-resume liveness
check. Failure cleanup attempts child termination/observation, closes pipe
and process/thread handles, and closes the Job handle last; cleanup errors are
chained to the primary failure. This slice stops before ConnectNamedPipe,
client PID verification, client-token inspection, or authentication. Await
local compile and focused Mock tests. Stage 2D remains OPEN; Stage 3 remains
BLOCKED; hard storage quotas remain unresolved.


## P4.2 Native endpoint connection Coordinator — implementation added, local verification pending

Added an injected-adapter connection slice for the retained fixed child. It starts one overlapped ConnectNamedPipe operation, waits on both the retained process handle and the operation event under a bounded deadline, drains pending I/O after timeout or child exit, obtains the server-reported client PID, compares it to the exact CreateProcessW PID, and independently requires the retained process handle to remain unsignaled. Cancellation returning ERROR_NOT_FOUND is never treated as completion; the event and GetOverlappedResult must establish terminal I/O before OVERLAPPED/event release. A connected but rejected peer is disconnected. Uncertain cancellation, disconnect, or event cleanup requires quarantine. This slice does not inspect or impersonate a client token, authorize a user, exchange application frames, or activate a Service/Worker. Await local compile and Mock tests. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## Native endpoint connection probe — opt-in only

Added a Windows-only, explicit-opt-in probe that composes the existing launch and connection Coordinators. It creates one strict local first-instance pipe, launches a fixed Python probe child in the private KILL_ON_JOB_CLOSE Job with handle inheritance disabled, waits for the overlapped connection, verifies `GetNamedPipeClientProcessId` against the exact `CreateProcessW` PID, and confirms the retained process handle remains unsignaled. The child only opens the pipe and remains alive for parent cleanup. No application frames, token inspection/impersonation, authorization, Service, Worker, or user algorithm execution. Run only with `WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE=1` on Windows after focused Mock tests pass. Native evidence is limited to this one local child/pipe connection. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## Native endpoint unexpected-peer diagnostics — implementation added, local verification pending

The opt-in Native connection probe now takes a best-effort, read-only process
snapshot when the server-reported pipe client PID differs from the retained
CreateProcessW child PID. It attempts OpenProcess with
PROCESS_QUERY_LIMITED_INFORMATION, then queries the executable image path and
process exit code, and closes the temporary query handle. If the peer has
already exited or access is denied, the diagnostic records the Win32 error
rather than treating missing metadata as evidence of identity. The PID match
remains mandatory; this diagnostic does not authorize or accept a peer and
does not change the DACL. Await local py_compile and the opt-in Native probe.
Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.


## Native endpoint peer-PID diagnostic parser correction

The first unexpected-peer diagnostic run exposed a test-harness defect: its
regular expression searched for a literal backslash before the PID digits,
so it never reached OpenProcess and always reported the process snapshot as
unavailable. The probe now uses a dedicated numeric-PID extraction helper
with a normal-case and no-match unit test. This changes diagnostics only; the
coordinator's exact CreateProcessW PID comparison and fail-closed behavior
are unchanged. Re-run the focused Mock test and then the opt-in Native probe
before drawing conclusions about the unexpected peer process.
Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.


## Native endpoint unexpected-peer parent-process diagnostics — implementation added

The latest focused endpoint-connection Mock run passed **75 tests with 1
expected opt-in skip**. The Native probe still fails closed: the CreateProcessW
PID and PID independently read from its retained process handle matched
(`1544`), while GetNamedPipeClientProcessId reported `17376`. The same-run
read-only process query identified a Python executable and
`STILL_ACTIVE` exit status. A later CIM query found that PID had exited before
post-run inspection, so its parent and command line remain unknown.

The Toolhelp32 snapshot identified the unexpected Python peer as a direct
child of the exact CreateProcessW-launched Python process
(`created_pid=13948`, `peer_pid=14152`, parent image `python.exe`). This
narrows the investigation: the launched interpreter is creating a second
Python process before the pipe connection. One plausible source is system-level
Python site initialization (.pth or sitecustomize), because `-I` does not
suppress importing `site`. The disposable probe command now adds `-S` to
suppress site initialization and keep the child to the fixed script. This is
a diagnostic isolation change only; it does not accept an unexpected peer,
relax the DACL, alter exact PID comparison, or change endpoint lifecycle
behavior. Mock verification and one opt-in Native rerun are required. Stage
2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.


## Native endpoint probe — bypass Windows venv executable redirector hypothesis

At commit `3a9c75d`, the focused endpoint suite passed **76 tests, 1
expected skip**. The opt-in Native probe still failed closed: the exact
CreateProcessW PID and retained process-handle PID were both `16496`, while
the server-reported Named Pipe client PID was `7668`. Toolhelp32 showed
that `7668` was a live `python.exe` process directly parented by `16496`.
The previous `-I -S` isolation did not remove the extra process.

The next diagnostic change launches `sys._base_executable` (falling back
to `sys.executable` only if unavailable) as both the explicit
CreateProcessW application name and the command-line executable. This tests
the hypothesis that the Windows virtual-environment `python.exe` is a
redirector that starts the base interpreter as a second process. No PID
comparison is relaxed; an unexpected peer continues to be rejected. Await
focused Mock verification and a new opt-in Native run. Stage 2D remains OPEN;
Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## Native endpoint exact-child connection — locally verified

At commit `12f37ac`, the user reported the focused endpoint-connection Mock
suite passing **76 tests, 1 expected opt-in skip** in 1.54s. The opt-in
Native endpoint connection module then passed **3 tests in 0.37s** on Windows
CPython 3.12.10. The native test established that the peer PID returned by
`GetNamedPipeClientProcessId` exactly matched the PID returned by the
`CreateProcessW` call and independently read from its retained process
handle; the retained process handle remained unsignaled.

The earlier mismatches were traced to the test launching the virtual
environment's `python.exe`, which spawned a second Python process that
actually connected to the pipe. Launching `sys._base_executable` directly
(with `sys.executable` only as a fallback) removed the observed extra
process in this probe. The exact PID comparison remains mandatory.

**Gate disposition:** disposable local endpoint creation, runtime-identity
DACL read-back, and exact-child pipe connection now have narrow Native
evidence. This is not a production listener or an authenticated client
session. No application frames were exchanged; no connected-client token
was inspected or impersonated; no AccessCheck, Service, Worker, or arbitrary
algorithm execution occurred.

**Next bounded slice:** implement and verify fixed-size overlapped byte-stream
read/write on the connected endpoint, including partial completion, bounded
wait, cancellation/drain, and cleanup uncertainty. Then design the correlated
READY/STOP/STOPPED probe. Stage 2D remains OPEN; Stage 3 remains BLOCKED;
hard storage quotas remain unresolved.


## P4.2 Native endpoint byte-stream I/O — implementation added, local verification pending

Added a separate owner-thread-bound stream coordinator for the verified
disposable endpoint. It provides bounded exact reads and complete writes with
a 64 KiB prototype cap, tracks partial completions by byte offset, waits on
the retained child process handle and per-operation event, and checks process
liveness after each terminal completion. Each operation retains its buffer,
OVERLAPPED, and event through terminal completion. Timeout, child exit,
zero-byte read/write, invalid completion counts, and Win32 failures retire
the one-shot pipe; cancellation is followed by bounded event wait and
GetOverlappedResult, and ERROR_NOT_FOUND is never treated as completion.
Uncertain cancellation/drain/disconnect/event cleanup requires quarantine.

The Native echo probe is a separate follow-up task; this initial commit adds
only the coordinator and Mock tests. No application framing, authentication,
token inspection/impersonation, AccessCheck, Service, Worker, or user
algorithm execution is added. Implementation and Mock tests are unverified
until the user runs the focused compile/test commands. Stage 2D remains OPEN;
Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## P4.2 Native endpoint byte-stream echo probe — locally verified

Extended the existing opt-in disposable endpoint probe with a fixed eight-byte
request/echo exchange. The fixed base-Python child opens the local pipe,
performs synchronous bounded-size ReadFile/WriteFile for exactly eight bytes,
and then remains alive for parent-controlled Job cleanup. After the existing
exact-child PID verification returns a VerifiedNativePipePeer, the parent
uses NativeEndpointStreamCoordinator for overlapped write_all/read_exact and
asserts byte-for-byte equality. The PID check, DACL policy, no-inheritance
launch, and fail-closed cleanup remain unchanged.

At commit `b145f24`, the user reported py_compile success, the focused Mock
regression passing **89 tests with 1 expected opt-in skip in 1.51s**, and the
opt-in Native endpoint probe passing **3 tests in 0.83s**. This establishes
only the fixed eight-byte stream exchange on the disposable local endpoint.
It does not add a general application protocol, client-token inspection or
impersonation, AccessCheck, Service/Worker activation, or arbitrary user-code
execution. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas
remain unresolved.


## P4.2 Native endpoint correlated control exchange — locally verified

Extended the opt-in disposable endpoint probe from a byte echo to a fixed-size
READY/STOP/STOPPED exchange. Each frame is exactly 32 bytes and contains a
fixed magic, probe wire version, message kind, zero reserved field, 16-byte
per-probe correlation value, and fixed sequence number. The parent generates
the correlation value; the child receives it only as test correlation material.
The parent strictly validates READY before sending STOP and validates STOPPED
before cleanup. The child rejects any STOP frame with a different type,
version, reserved field, correlation value, or sequence.

The child performs synchronous client-side reads/writes with explicit
partial-transfer loops. The parent continues to use the owner-thread-bound
overlapped stream coordinator, including bounded waits, process-liveness checks,
cancellation/drain, and fail-closed cleanup. The child remains idle after
STOPPED so the parent can validate the terminal control frame before closing
the private Job. STOPPED means the probe's control loop has stopped; it is not
a claim that the child process has exited.

At commit `2253773`, the user reported the focused Mock suite passing
**91 tests with 1 expected opt-in skip in 1.42s**, and the opt-in Native
probe passing **5 tests in 0.45s**. This is a probe-only control format, not
the production protocol-v2 handshake, not authentication, and not a Service
message schema. The 16-byte value is correlation data, not a credential.
No client-token inspection/impersonation, AccessCheck, Service/Worker
activation, or arbitrary user-code execution is added. Stage 2D remains OPEN;
Stage 3 remains BLOCKED; hard storage quotas remain unresolved.

## P4.2 Native malformed-control rejection probe — implementation added, local verification pending

Extended the opt-in Native endpoint probe with a second child behavior. In
addition to the normal correlated READY/STOP/STOPPED exchange, the child can
send a structurally valid READY frame containing a deliberately incorrect
16-byte correlation value, then remain alive waiting for STOP. The parent must
reject that frame with strict validation before sending any STOP response; the
test also verifies the child is still alive at the rejection point. The
existing exact-child PID binding, runtime DACL read-back, overlapped bounded
stream I/O, and Job-based cleanup remain unchanged.

This is a negative protocol-framing test, not authentication: the correlation
value is not a credential and no untrusted algorithm code is executed. The
change requires local py_compile and focused Mock verification, followed by
the explicit opt-in Native run. Stage 2D remains OPEN; Stage 3 remains BLOCKED;
hard storage quotas remain unresolved.


## P4.2 Native peer-disconnect / EOF probe — implementation added, local verification pending

Added a third opt-in Native endpoint behavior in which the exact verified child
opens the pipe and waits for a one-byte parent release signal. The parent first
verifies the exact child PID, then sends that release byte; the child closes its
client pipe handle before sending READY and remains alive. The parent starts an
overlapped exact read and must observe either
a zero-byte EOF reported by the stream coordinator or a Win32 broken-pipe,
no-data, or pipe-not-connected terminal error. The test separately confirms the retained child process
handle is still unsignaled at the rejection point, distinguishing pipe closure
from process exit. The existing exact-child PID check, runtime DACL read-back,
bounded I/O, and Job-based cleanup are unchanged.

This probe tests peer disconnect handling and stream retirement only. It does
not add a production protocol, client authentication, token inspection or
impersonation, AccessCheck, Service/Worker activation, or arbitrary user-code
execution. Await local py_compile, focused Mock regression, and the explicit
opt-in Native run. Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage
quotas remain unresolved.


## P4.2 Native child-exit-before-READY probe — implementation added, local verification pending

Added a fourth opt-in Native endpoint behavior. After the server has connected
and verified the exact child PID, the parent sends a one-byte release signal.
The child then closes its pipe handle and exits before sending READY. The parent
must observe a terminal stream/pipe failure and independently wait for the
retained process handle to become signaled. This complements the peer-disconnect
case, where the child closes its pipe handle but intentionally remains alive.

The test distinguishes channel termination from process termination without
weakening PID binding, bounded overlapped I/O, or Job cleanup. It remains a
fixed disposable child and test-only probe. No authentication, token inspection
or impersonation, AccessCheck, Service/Worker activation, or arbitrary
user-code execution is introduced. Local py_compile, focused Mock regression,
and explicit opt-in Native verification are pending. Stage 2D remains OPEN;
Stage 3 remains BLOCKED; hard storage quotas remain unresolved.


## P4.2 Native endpoint quarantine ownership and retry-safe retirement — implementation added, local verification pending

Introduced a process-lifetime quarantine registry for native endpoint resources
whose terminal I/O completion or child-process exit cannot be established.
Stream and connection coordinators now retain the endpoint, OVERLAPPED,
buffer/event state, adapters, and failure evidence when cancellation/drain is
uncertain; they do not disconnect the pipe or close the event while an
OVERLAPPED operation may still be pending. Cleanup failures after terminal I/O
also quarantine the endpoint rather than allowing reuse.

Prepared endpoint retirement now requires confirmed child exit before closing
any endpoint handles. Successful individual CloseHandle operations are
recorded immediately by zeroing only that handle; failed handles remain
available for a controlled retry. An endpoint becomes unavailable for new I/O
as soon as retirement starts. If child exit is uncertain, all endpoint
handles remain open and the endpoint is permanently quarantined. Failed-launch
cleanup follows the same exit-before-release rule and retains any handles it
cannot close.

This is a fail-stop prototype mechanism, not a production supervisor or
recovery service. Quarantine intentionally retains resources for the process
lifetime; it does not attempt unsafe reclamation. Await local py_compile,
focused Mock regression, and opt-in Native regression after Mock passes.
Stage 2D remains OPEN; Stage 3 remains BLOCKED; hard storage quotas remain
unresolved.



## P4.2 Endpoint retirement follow-up — implementation added, local verification pending

A second lifecycle review found two edge cases in the new quarantine/retirement
slice. First, the process-wide quarantine registry was described as authoritative
for immutable/slotted endpoint wrappers, but the reuse guard consulted only an
instance attribute. The guard now also checks registry identity. Second, after
a terminal stream or connection failure, successful cleanup could disconnect
the one-shot pipe and then re-raise the original error without marking the
endpoint unavailable. Both coordinators now mark the endpoint retiring after a
failure path whose cleanup completed safely, while uncertain cleanup continues
to quarantine it. Focused tests cover immutable endpoint quarantine lookup and
prevention of reuse after transient event-close failure. Await local compile and
Mock regression before any further Native run. Stage 2D remains OPEN; Stage 3
remains BLOCKED; hard storage quotas remain unresolved.



## P4.2 CloseHandle failure test correction

Local Mock results for commit 2d9464a exposed an incorrect expectation in the
two newly added transient CloseHandle tests. A failed CloseHandle does not prove
that the handle was released; the implementation correctly retains the endpoint
and uncertain resources in process-lifetime quarantine. The tests now assert
quarantine state, retained resources, successful prior disconnect, and rejection
of subsequent use without additional native calls. They no longer expect a
retiring-only state or attempt automatic handle-close retry. This is a test
expectation correction, not a weakening of cleanup behavior. Re-run compile and
Mock regression before any Native execution. Stage 2D remains OPEN; Stage 3
remains BLOCKED; hard storage quotas remain unresolved.
