# P2 — Durable Journal and Crash-Recovery Contract

**Status:** T8.2-C2 design decisions accepted; implementation and native verification not started  
**Date:** 2026-12-08  
**Branch:** `work/p2-windows-sandbox`  
**Related documents:**
- `p2-sandbox-service-contract.md`
- `p2-ipc-threat-model.md`
- `p2-ipc-protocol-v1.md`
- `p2-snapshot-data-plane-contract.md`

## 1. Purpose and decision boundary

This document proposes the durable state model required for the Windows Sandbox Service to survive Host termination, Service crashes, abrupt power loss, and interrupted resource operations without duplicating, prematurely releasing, or incorrectly deleting per-Run resources.

It is a design contract proposal only. It does not authorize implementation of a database, journal, Service, recovery worker, privileged Windows operation, installation, or production Worker activation.

The journal is not a substitute for inspecting actual operating-system state. A committed database record cannot prove that an external Windows operation completed, and an absent completion record cannot prove that the operation did not complete. Every operation that crosses the database/OS boundary therefore requires a durable intent, a bounded side effect, independent reconciliation, and a durable outcome.

## 2. Security and recovery invariants

1. **No duplicate side effects:** retries and Service restarts must not create a second Run identity, storage allocation, quota, snapshot, or Worker for the same logical operation.
2. **No optimistic cleanup:** a timeout, missing journal row, missing process handle, or guessed resource name is not proof that a resource is safe to delete.
3. **Intent before effect:** persist the operation intent before performing an external side effect.
4. **Verify before completion:** persist completion only after independently checking the resulting OS resource and its binding to the Run.
5. **Reconcile, do not replay blindly:** recovery compares durable intent/outcome with actual OS state and either safely completes, safely compensates, or preserves the resource as unresolved.
6. **Fail closed:** corrupt, unsupported, incomplete, or contradictory journal state blocks new provisioning and Worker starts.
7. **Service-only authority:** the journal and recovery metadata are writable only by the Service security identity and SYSTEM; neither Host nor Worker may read or modify them.
8. **Bounded persistence:** journal size, records, deduplication entries, tombstones, and recovery work are bounded by Service policy.
9. **Quota separation:** journal storage is Service-private control-plane storage, not Worker-writable storage. Run snapshots and all Worker-writable bytes remain subject to the mandatory per-Run and aggregate hard quotas.
10. **Conservative preservation:** unknown resources, unrecognized files, and uncertain ownership are preserved for diagnosis; recovery never broadens its authority based on filenames alone.

## 3. Journal storage and technology

### 3.1 Location and access control

The journal resides in a fixed, Service-owned private data directory on a local NTFS volume selected during explicit Service installation/configuration. It must not be located:
- inside a plugin directory, Host-writable directory, Worker workspace, or per-Run quota volume;
- under a user profile or a path whose ACL inherits write access from an interactive user;
- on a network share, removable drive, or reparse-point path.

The directory and every database/sidecar file require an explicit protected DACL. Only the dedicated Service identity and SYSTEM receive the minimum required access. Host users, per-Run identities, AppContainer identities, and ordinary interactive groups receive no access. The exact SDDL, owner, inheritance, reparse-point handling, and service identity remain native implementation gates.

Journal protection must not rely on obscurity, encryption alone, a hidden filename, or the assumption that a same-user Host process is trusted.

### 3.2 Proposed persistence engine

**Proposal:** use SQLite as a single-writer transactional journal, with a pinned and tested SQLite build and explicit durability settings. The Service is the only process allowed to open it. WAL mode may be used only if the database, WAL, and shared-memory sidecar files are all protected by the same Service-only directory policy and recovery procedure.

The implementation must explicitly configure and verify a durability mode equivalent to SQLite `synchronous=FULL`, and must test commit durability across process termination and power-loss simulations on supported storage configurations. A successful API return alone is not evidence that the underlying storage honored the required flush semantics.

The Service must:
- serialize state-changing transactions through one controlled writer;
- use transactions for each journal state transition and deduplication update;
- bound database, WAL, and temporary-file growth;
- checkpoint and compact only through controlled maintenance;
- run integrity/schema checks before accepting new work after restart;
- fail closed on corruption, unsupported schema, failed integrity checks, or uncertain durability.

A custom append-only format is not preferred for the first implementation because torn writes, record framing, compaction, and concurrent deduplication would require a separate transaction/recovery engine. This preference can be revisited if SQLite cannot meet the native durability or deployment requirements.

## 4. Durable data model

The journal stores only the minimum control-plane facts needed to reconcile operations. It must not store plugin source, full metadata, user credentials, passwords, reusable tokens, access tokens, privileged handles, or arbitrary exception text.

### 4.1 Run record

A Run record should include:
- schema version and Service instance/installation identifier;
- Service-generated opaque Run ID;
- authenticated principal binding (user SID and logon/session binding required by the accepted IPC model; never caller-supplied identity);
- registered plugin snapshot SHA-256 and expected byte limit;
- lifecycle state and monotonic state revision;
- timestamps for diagnostics only (never used as proof of ownership, liveness, or safe cleanup);
- resource identifiers generated by the Service, such as per-Run identity SID, AppContainer identity, storage allocation ID, quota configuration ID, snapshot object ID, and Job correlation ID;
- per-resource provisioning/cleanup step state;
- last stable public error code and an internal bounded recovery classification.

Do not persist raw process, Job, token, or pipe handles. Handles are process-local capabilities and cannot be restored after Service restart. Persist only identifiers sufficient to rediscover and verify OS objects; if an object cannot be rediscovered unambiguously, preserve the resources and require recovery intervention.

### 4.2 Operation and request-deduplication record

For each accepted IPC request, persist:
- authenticated principal/session key;
- UUIDv4 request ID;
- operation name and digest of the normalized, validated request body;
- associated Run ID, if any;
- operation state (accepted, in progress, completed, failed-recoverable, or unresolved);
- bounded stable result/status needed to answer a retry without repeating side effects;
- creation/update timestamps for retention and diagnostics.

The same principal/session + request ID + same normalized request must return the existing safe result/current state without repeating a non-idempotent effect. Reuse with a different operation or request digest returns `REQUEST_ID_REUSE`.

The deduplication entry and operation intent must be committed atomically before any external side effect. A reply lost after commit must therefore be safely retryable. Request IDs are not authorization credentials.

### 4.3 Resource-step records

Each independently created or destroyed external resource has a durable step record:
- stable Service-generated resource ID;
- operation type and Run binding;
- intended parameters selected from Service policy (not caller-controlled);
- step state: `INTENT`, `EFFECT_OBSERVED`, `VERIFIED`, `CLEANUP_INTENT`, `CLEANED`, or `UNRESOLVED`;
- verification evidence summary (for example, exact SID/volume/object identity and expected policy fingerprint), without storing reusable handles or secrets.

A single Run-level state is not enough to recover a partially provisioned set of OS resources.

## 5. Transaction pattern for external side effects

No database transaction is held open across a potentially blocking Windows operation. Each side effect follows this sequence:

1. Validate the request and current Run state.
2. In one durable transaction, create/update the request-dedup record and write a resource-step `INTENT`.
3. Commit and confirm the configured durable commit succeeded.
4. Perform exactly the one bounded OS operation using Service-generated parameters.
5. Independently inspect the resulting OS object and verify its ownership, identity, Run binding, configuration, and expected security properties.
6. In a new durable transaction, record `VERIFIED` and advance the Run state if all prerequisites are satisfied.
7. Only then return the corresponding success state to Host.

If the Service crashes between any two steps, recovery does not infer success or failure from the journal alone. It inspects the actual resource:
- If the exact intended resource exists and passes all checks, record it as verified.
- If it does not exist and absence is positively established, the step may be retried under the same operation identity.
- If a partial, conflicting, inaccessible, or ambiguous resource exists, mark it `UNRESOLVED`, block dependent steps, and preserve it.

A resource operation must be designed to be discoverable and idempotent using a Service-generated stable identifier. If an operation cannot be reconciled safely after a crash, it must not be used in the production lifecycle.

## 6. Run lifecycle and recovery

### 6.1 Provisioning

Provisioning is a sequence of separately journaled steps, not one opaque operation. At minimum:
1. Create durable Run and `CreateRun` dedup intent.
2. Provision the per-Run Windows identity; verify its exact SID and account properties.
3. Provision or reserve the Run's storage allocation; verify fixed capacity, volume identity, and aggregate-capacity accounting.
4. Create the Run storage root and required ACLs; verify exact owner and effective access policy.
5. Configure and verify the per-Run hard quota and aggregate storage controls.
6. Stage the snapshot; journal transfer start/partial state, then verify exact byte count and SHA-256 before atomic publication.
7. Create the Job Object and configure all required limits; verify the effective configuration.
8. Create the Worker only through the approved suspended-start sequence; verify token, AppContainer, Job membership, inherited handles, environment, current directory, and writable-path restrictions.
9. Mark the Run `PREPARED` only after every mandatory gate has been independently rechecked.

Any missing or failed prerequisite blocks `PREPARED` and `StartRun`. Provisioning recovery may finish a step only if its exact result is discoverable and verified. Otherwise it preserves the resource and leaves the Run unavailable.

### 6.2 Worker start and at-most-one execution

The Service must guarantee at most one Worker execution per Run, including the crash window around process creation and resume.

Proposed sequence:
1. Persist the `StartRun` request-dedup record and `START_INTENT`.
2. Create the Worker in a suspended state using only the fixed executable and Service-generated configuration.
3. Ensure the process is assigned to the preconfigured Job Object before it can execute user code.
4. Persist the process/Job correlation and observed suspended state; independently verify the process token and containment.
5. Persist `RESUME_INTENT`.
6. Resume the primary thread and verify the process entered the expected running state.
7. Persist `RUNNING` and complete the request record.

**Critical feasibility gate:** a crash between process creation and confirmed Job assignment must not leave an uncontained suspended process. The implementation must prove a safe creation/assignment sequence (for example, atomic Job assignment at process creation where supported) or provide an equally strong native mechanism. If it cannot, the architecture is not acceptable. The Service must also prove that Service termination closes the controlling Job handle and that the configured kill-on-job-close behavior terminates the Worker and all descendants, with no handle duplication or breakaway path.

After restart, a process is never started again merely because the journal lacks a `RUNNING` record. Recovery first reconciles the recorded process/Job identity. If the Service cannot positively establish that the previous Worker and descendants are gone, the Run remains `CLEANUP_PENDING`/ `UNRESOLVED`; it is not restarted or released.

### 6.3 Cancellation and release

- Persist `CANCEL_INTENT` before initiating termination.
- Cancellation acknowledgement means only that termination was requested or is in progress; it does not mean the process tree exited.
- Confirm Job/process-tree termination through OS state, not a timeout or stale PID.
- Persist cleanup intent separately for each resource.
- Unmount/release storage only after Worker and descendant absence is confirmed and no active transfer or file handle can still reference it.
- Verify that the storage is detached, ownership/accounting is consistent, and no Run-owned object remains in use before deleting the identity or releasing reserved capacity.
- Persist `RELEASED` only after every required cleanup step is verified.
- If any check fails or is ambiguous, retain the resource and mark `CLEANUP_PENDING` or `UNRESOLVED`.

A released Run retains a bounded tombstone and request-dedup history for safe retries. Repeating `ReleaseRun` for a retained tombstone returns `RELEASED` without repeating cleanup.

## 7. Host, Service, Worker, and system failure policy

### 7.1 Host termination

A Host process exit or Named Pipe disconnect is not by itself proof that the user cancelled the Run. The Service must not treat a broken client connection as authorization to release resources. Runs remain bounded by Service policy and explicit cancellation/lifecycle rules.

The exact policy for detecting Host process loss, session logoff, and abandoned interactive sessions remains an open decision. PID/path checks alone are not a reliable Host authentication or liveness mechanism.

### 7.2 Service crash or stop

**Proposal:** configure the Worker Job so that Service process termination closes the only controlling Job handle and triggers kill-on-job-close for the entire contained process tree. On Service restart, reconcile every nonterminal Run and confirm process-tree termination before cleanup or re-provisioning.

This behavior is a mandatory native gate, not an assumed Windows guarantee. The design must test abrupt Service termination, orderly stop, process descendants, attempted breakaway, and the crash window during suspended process creation/Job assignment. If Service crash cannot reliably terminate all Workers, an alternative independent supervisor must be designed; no Worker may be allowed to continue unsupervised by default.

### 7.3 Machine restart or power loss

After boot, no pre-crash Worker process is assumed alive or dead based only on the journal. The Service enumerates only its own known resource namespace, verifies identities/storage/volume state, and reconciles each recorded Run. A mounted volume, account, quota, snapshot, or directory is not deleted merely because the previous process no longer exists.

## 8. Recovery algorithm and fail-closed behavior

On every Service start, before accepting new provisioning or Worker-start requests:

1. Acquire exclusive ownership of the journal; ensure no second Service instance can mutate it.
2. Verify protected journal location, owner/DACL, database/schema version, integrity, and durability prerequisites.
3. If the journal is missing unexpectedly, corrupt, truncated, inaccessible, or from an unknown future schema, enter recovery-only/unhealthy mode. Do not silently create a fresh empty journal.
4. Enumerate only resource namespaces and object classes explicitly owned by this Service installation. Never recursively scan/delete arbitrary user paths.
5. Load nonterminal Run/resource-step records and reconcile each one against actual OS state.
6. Reconcile request-dedup records so retries cannot repeat completed or in-progress side effects.
7. Mark ambiguous records `UNRESOLVED`; preserve their resources and reserve their capacity.
8. Recompute aggregate capacity from verified active allocations plus unresolved reservations. Never free capacity merely because a journal row is absent or uncertain.
9. Run a second consistency check before publishing Service `READY`.
10. Accept new provisioning/StartRun requests only if all mandatory recovery and security gates pass.

If journal corruption prevents reliable resource mapping, the Service must not guess which resources belong to which Run. It enters a restricted recovery-only state, preserves candidate resources, and requires explicit repair procedures outside the normal IPC API.

No automatic reset, database recreation, tombstone purge, resource deletion, or quota removal is permitted as a response to corruption.

## 9. Schema evolution, retention, and bounded storage

- Every journal and record has an explicit schema version.
- Unknown newer versions fail closed; no best-effort interpretation.
- Migrations are offline or performed under exclusive Service ownership, transactionally, with a verified pre-migration backup/recovery strategy.
- A failed or interrupted migration must leave the original journal recoverable and block new work.
- Retention limits must cover the maximum client retry window, Service recovery window, and supported operational outage window.
- Purge only terminal tombstones/dedup records whose retention has expired and whose related resources are verified released.
- Never purge unresolved or cleanup-pending records.
- Bound total Runs, resource-step records per Run, dedup entries per principal, tombstone count, database/WAL bytes, and recovery time.
- When a bound is reached, reject new work with a stable capacity/service error; do not delete live or unresolved history to make room.

Exact retention periods, database size limits, backup strategy, and migration policy require implementation-stage measurement and explicit approval.

## 10. Observability and privacy

Host receives only the minimal public state and stable error codes already defined by IPC v1. It must not receive journal paths, raw SIDs, volume paths, process IDs, Job handles, account names, ACLs, credentials, or raw exception/OS diagnostic text.

Service diagnostics may record bounded event IDs, Run correlation IDs, step IDs, timestamps, and sanitized error classifications. They must not log plugin source, environment contents, credentials, or arbitrary plugin output. Diagnostic logs are not authoritative state and cannot replace the journal.

## 11. Mandatory verification gates

All items are **NOT TESTED** until demonstrated by repeatable native tests:

1. Journal directory and database/sidecar DACLs deny Host, Worker, and AppContainer read/write access while allowing the Service.
2. SQLite transaction and durability behavior under process termination, forced power-loss simulation, disk-full, delayed writes, and filesystem errors.
3. Corrupt, truncated, missing, unknown-version, and partially migrated journal behavior fails closed without automatic reset.
4. Request dedup survives lost replies, concurrent retries, Service crash, and restart; same request ID with changed body is rejected.
5. Crash injection after every intent, OS side effect, verification, and completion commit produces no duplicate resources or unsafe cleanup.
6. Provisioning reconciliation correctly distinguishes absent, complete, partial, conflicting, and inaccessible resources.
7. At-most-one Worker across every StartRun crash window, including process creation before Job assignment and resume before journal completion.
8. Job kill-on-close, descendant termination, breakaway denial, and Service crash/stop behavior on every supported Windows version.
9. Cancellation/release never removes storage while a Worker, descendant, transfer, or open handle can still use it.
10. Aggregate quota reservations survive crash and include unresolved resources; no capacity is double-allocated.
11. Snapshot partial/final state reconciles with the C1 transfer contract and never promotes incomplete bytes.
12. Schema migration, tombstone retention, bounded journal growth, and recovery-time limits.
13. Host termination, session logoff, Service restart, OS restart, and power-loss recovery policy.
14. Cross-version and supported-filesystem matrix.

A passing test on Windows 10 Pro build 19045 is evidence only for that tested configuration.

## 12. T8.2-C2 accepted decisions

| ID | Accepted decision |
|---|---|
| C2-01 | Use a Service-only private journal directory on a local NTFS control-plane volume, separate from Host/Worker writable paths and the per-Run quota volume. |
| C2-02 | Prefer a single-writer SQLite transactional journal with explicit full-durability settings, protected WAL/sidecars, bounded growth, and native crash/power-loss testing. |
| C2-03 | Persist Run state, per-resource step state, and IPC request-deduplication records in the same transactional journal. |
| C2-04 | Use durable intent → bounded OS side effect → independent verification → durable completion for every external resource operation; never replay blindly. |
| C2-05 | Persist request deduplication atomically with operation intent; same request ID/body never repeats a non-idempotent side effect, and changed body returns `REQUEST_ID_REUSE`. |
| C2-06 | Provision and clean up resources as separately journaled steps; preserve partial, conflicting, inaccessible, or ambiguous resources as unresolved. |
| C2-07 | Enforce at-most-one Worker per Run; a Worker must be contained in its preconfigured Job before it can execute user code. The create/assign crash window is a release-blocking feasibility gate. |
| C2-08 | On Service termination, the default target is to terminate the Worker process tree through a Service-owned Job with kill-on-job-close; prove this natively before relying on it. |
| C2-09 | On restart, reconcile journal and actual OS state before READY; corruption or unknown schema blocks new work, and unresolved resources continue reserving aggregate capacity. |
| C2-10 | Release resources only after positive process-tree/handle/storage verification; retain bounded tombstones and never purge unresolved records. |
| C2-11 | Host disconnect alone does not cancel or release a Run; exact Host-loss/session-logoff policy remains an explicit open decision. |
| C2-12 | Journal contains no plugin source, credentials, reusable tokens, privileged handles, or raw exception text; Host receives only the existing minimal IPC status projection. |
| C2-13 | No journal implementation, Service installation, privileged OS changes, Worker execution, or production activation is authorized by approval of this design proposal alone. |

## 13. Open decisions deliberately deferred

The following cannot be responsibly finalized without native feasibility evidence or separate policy approval:
- Exact Service identity, journal SDDL, journal root, and volume provisioning.
- Exact SQLite version/build, Windows durability settings, backup/checkpoint strategy, and measured size/retention bounds.
- Whether SQLite WAL mode is suitable for the deployment/storage configuration.
- Exact per-Run resource discovery identifiers and reconciliation APIs.
- Atomic process creation/Job assignment mechanism and supported Windows baseline.
- Host process-loss/session-logoff behavior and any liveness/lease policy.
- Whether an independent supervisor is needed to guarantee Worker termination on Service failure.
- Repair procedure for journal corruption or resources that cannot be mapped safely.

## 14. Current security boundary

The user accepted all decisions C2-01 through C2-13 on 2026-12-08. These are binding design constraints unless explicitly revisited. Acceptance does not authorize implementation, installation, privileged OS changes, Worker execution, or production activation.

T8.2-C2 is an accepted design contract only. It does not prove the Service architecture feasible, the SQLite journal durable on target systems, the Worker Job lifecycle safe, or any hard quota enforced.

The previously accepted mandatory requirements remain unchanged:
- Hard independent per-Run quota and hard aggregate storage ceiling.
- Complete coverage of every Worker-writable location.
- No soft-monitoring fallback.
- No unsandboxed fallback.
- No production Worker until every mandatory gate passes and the user explicitly authorizes activation.
- No hidden elevation, real Ledger ACL changes, or privileged machine configuration changes without separate explicit approval.
