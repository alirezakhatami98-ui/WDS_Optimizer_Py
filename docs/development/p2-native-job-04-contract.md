# P2 — NATIVE-JOB-04 Contract: Creator Termination at Process-Creation Boundaries

**Status:** REVISED DESIGN DOCUMENTED; design approval only (2026-12-09); implementation, portable tests, compile/link, native execution, and cleanup NOT AUTHORIZED  
**Date:** 2026-12-09  
**Branch:** `work/p2-windows-sandbox`  
**Parent plan:** `p2-native-feasibility-test-plan.md`, §4.4  
**Related tests:** NATIVE-JOB-01, NATIVE-JOB-02, NATIVE-JOB-03, NATIVE-RECOVERY-01

## 1. Purpose and security question

This is a bounded feasibility design for what happens if the process that solely owns a controlling Windows Job handle terminates around Worker creation, exact Job-membership verification, and initial-thread resume.

The test asks whether the fixed Worker can execute before verified assignment, remain alive after the last controlling Job handle closes, or be started again while the first attempt is unresolved.

This contract is not a production Service design, a proof of every Windows scheduling interleaving, or authorization to implement or execute a helper.

## 2. Roles and non-negotiable ownership

1. **External Controller:** launches the test-only Owner and Observer, owns their exact process handles, drives barrier events, injects the selected Owner termination, and collects bounded evidence. It is not a production Service.
2. **Creator / Owner:** creates the disposable Job, configures `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, creates the fixed Worker with `PROC_THREAD_ATTRIBUTE_JOB_LIST` and `CREATE_SUSPENDED`, verifies membership in that exact Job, and resumes only after that verification. Owner is the sole holder of the controlling Job handle.
3. **Fixed Worker:** repository-authored benign executable; no shell, Python, plugin loader, arbitrary command execution, or network activity. All behavior and descendants are fixed and bounded.
4. **Independent Observer:** receives restricted process handles and validates Worker identity, execution markers, and process exit. It never receives, inherits, duplicates, or retains the controlling Job handle.

The controlling Job handle is non-inheritable and is excluded from all explicit handle lists, command lines, environments, files, shared memory, and IPC. No Worker resume path may bypass successful exact-Job verification. Process termination and exit observation use exact process handles; a PID alone is never authority to terminate.

## 3. Distinguish exact Job verification from independent process observation

The phrase **exact Job-membership verification** has one precise meaning in this test: Owner calls `IsProcessInJob(hWorker, hExpectedJob)` using the exact Worker process handle and the controlling handle for the intended Job.

Because Observer must not receive the controlling Job handle, Observer cannot independently call that same exact-Job query. The test must not claim otherwise.

Responsibilities are therefore split:

- **Owner:** verifies that the exact Worker is in the exact intended Job before resume. It publishes the API result and checkpoint state to the Controller/Observer.
- **Observer:** independently validates the Worker process identity (PID, creation time, and expected fixed executable identity), checks the expected suspended/no-entry-marker condition at F1/F2, and waits for process exit using its exact process handle.
- **Controller:** validates the checkpoint protocol and terminates only the exact Owner process handle it created.

An optional `IsProcessInJob(hWorker, NULL)` query by Observer would establish only that the process is in some Job, not that it is in the intended Job. It must not be presented as exact-Job verification or used to replace Owner's check.

## 4. Deterministic barrier protocol for F0–F3

A timing delay, polling loop, or "reached checkpoint" log line is not a deterministic barrier.

For each selected F0–F3 attempt, the harness must pre-create a bounded control channel and checkpoint/release synchronization objects before the tested operation. Owner follows this protocol:

1. Complete all setup needed to reach the selected checkpoint.
2. Publish a fixed-size checkpoint record containing test correlation ID, checkpoint ID, Owner PID and creation time, and the relevant Worker identity/state if a Worker exists.
3. Signal the checkpoint-ready object only after the record is fully published.
4. Block on a Controller-owned release object. Owner must not perform the next protected operation while blocked.
5. Controller independently reads and validates the checkpoint record and exact Owner identity. It then terminates Owner through the exact Owner process handle; it does not signal release.
6. Observer records the exact process states and bounded exit observations. If Owner exits or the checkpoint protocol becomes ambiguous before Controller validates it, result is FAIL/INCONCLUSIVE.

The release object exists only to make the barrier protocol explicit and testable; in the fault-injection case the Controller deliberately does not release Owner. A timeout, lost event, malformed/stale record, mismatched correlation ID, or uncertain Owner state is FAIL/INCONCLUSIVE. **No timeout or error path may automatically release Owner into the next operation.**

Each checkpoint is a distinct fresh test attempt with one disposable Job and at most one Worker. Do not combine several fault points into one attempt.

### F0 — Before CreateProcessW

- Owner reaches the barrier immediately before the single fixed `CreateProcessW` call.
- No Worker process has been created; the process handle output is not yet populated.
- Controller validates the F0 record and terminates Owner while it is blocked.
- Acceptance requires no Worker from this attempt and no retry while the attempt remains unreconciled.

### F1 — Post-return, pre-membership-verification

- Owner calls `CreateProcessW` successfully with the Worker suspended and Job-list attribute.
- Owner publishes/duplicates the exact Worker process handle to Observer using the pre-established, restricted, non-inheritable handle-transfer channel.
- Observer validates PID, creation time, and fixed executable identity, confirms the Worker remains suspended/no entry marker, and acknowledges handle receipt.
- Owner then publishes F1 and blocks **before** calling `IsProcessInJob(hWorker, hExpectedJob)`.
- Controller validates the F1 record and terminates Owner. Observer waits on the exact Worker process handle and must observe it become signaled after the last controlling Job handle closes.
- This is not an instantaneous interruption at API return. The interval between successful return and Observer handle receipt is outside F1 and remains in F4.

### F2 — Exact membership verified, before ResumeThread

- Owner calls `IsProcessInJob(hWorker, hExpectedJob)` and records success for the exact expected Job.
- While the primary thread remains suspended, Owner publishes F2 and blocks before calling `ResumeThread`.
- Controller validates the successful exact-Job result and F2 record, then terminates Owner.
- Observer confirms the Worker never emits its entry-point marker and becomes signaled through its exact process handle.

### F3 — ResumeThread succeeded, before durable RUNNING

- Owner calls `ResumeThread` only after successful exact-Job verification.
- After successful resume, Owner publishes F3 and blocks before committing the durable `RUNNING` transition.
- Controller validates F3 and terminates Owner.
- Observer confirms Worker and every deliberately created bounded descendant become signaled after the last controlling Job handle closes.
- For descendants, the implementation must define before approval a bounded exact-handle observation protocol: each child identity is published with PID and creation time; Observer obtains a restricted process handle through a reviewed handoff, validates identity, and waits on that exact handle. PID-only termination or exit inference is prohibited. The handoff must not expose the controlling Job handle or give Worker access to Observer's process.
- This test may demonstrate process containment behavior for its fixed tree. It does not prove durable recovery will avoid a duplicate Worker; that belongs to NATIVE-RECOVERY.

## 5. F4 — Exploratory in-call / pre-publication gap

F4 covers stress injection around the actual `CreateProcessW` call and the interval after successful API return but before the exact Worker process handle has been published and acknowledged by Observer.

User-mode fault injection cannot deterministically terminate Owner inside every kernel transition or at every instruction boundary. Repeated successful stress attempts are diagnostic observations only; they cannot prove universal coverage.

If Owner terminates in this gap and no exact Worker handle is available to Observer, the result is ambiguous unless another pre-approved, independent mechanism can positively reconcile the process. Preserve evidence and block cleanup/retry. Do not turn a timeout, absence of a marker, or inability to find a process by name into proof that no Worker exists.

F4 is never a substitute for F0–F3 and cannot close the architectural gap. If the production threat model requires a guarantee stronger than the documented API/ownership design can establish, the architecture remains **UNPROVEN** and must be redesigned or receive a stronger independent supervisor before any production Worker is authorized.

## 6. Process identity, handles, and evidence

- Controller terminates only the exact Owner process handle it created.
- Observer's Worker process handle is restricted to the minimum rights needed for synchronization and identity queries; any additional rights such as `PROCESS_DUP_HANDLE` must be justified and separately reviewed.
- A PID is only an identifier. Validate process creation time and expected fixed executable identity after obtaining a handle; never use PID alone for termination.
- All handle transfers use a pre-created bounded channel, explicit access masks, non-inheritable destination handles, and acknowledgements. No generic handle-transfer facility is permitted.
- The controlling Job handle remains Owner-only. Observer must not retain a Job handle, even for post-termination accounting.
- Record source/binary hashes, Windows build, architecture, token/elevation state, Job limits, checkpoint records, API return values, Win32 errors, PID plus creation time, handle-transfer results, entry markers, exit observations, timeouts, and retained evidence paths.
- Each attempt has explicit process-count, record-size, and timeout bounds. On uncertainty, preserve resources and evidence; do not clean up.

## 7. Acceptance criteria

F0–F3 can be reported as bounded PASS only when all applicable criteria are met:

1. The Controller validated the correct checkpoint record and terminated the exact Owner handle while Owner was blocked at that barrier.
2. F0: no Worker was created by the attempt.
3. F1: Observer received and validated the exact Worker handle; Worker remained suspended; after Owner termination the Worker handle became signaled.
4. F2: Owner's exact `IsProcessInJob(hWorker, hExpectedJob)` succeeded before the barrier; Worker remained suspended, emitted no entry marker, and became signaled after Owner termination.
5. F3: Worker and all fixed bounded descendants were independently observed through exact process handles and became signaled after Owner termination.
6. No Worker was resumed without successful exact-Job verification.
7. No retry or second Worker was started while the first attempt/tree remained unresolved.
8. Observer never held the controlling Job handle; Owner's Job handle was the last controlling handle.
9. Every process, event, and evidence record was reconciled within its bound; no ambiguous result was converted to PASS.

F4 is diagnostic only and is not part of acceptance. A successful F0–F3 run proves only the exact harness, binary, invocation, and Windows configuration tested. It is not a proof of every scheduling interleaving, all process escape techniques, durable journal recovery, or production Service/Worker safety.

## 8. Recovery boundary

NATIVE-JOB-04 tests the process/Job ownership behavior under controlled Owner termination. It does not prove that the real Service's durable journal, deduplication key, resource manifest, or restart/reconciliation algorithm prevents duplicate Worker creation.

NATIVE-RECOVERY tests must separately establish that an unresolved creation attempt is not blindly replayed, unknown resources are preserved, and a second Worker cannot be created until the prior process tree is positively reconciled. A JOB-04 PASS must not be described as a recovery PASS.

## 9. Authorization sequence and exclusions

The authorization stages remain separate:

1. design/documentation approval;
2. implementation and portable source-contract test approval;
3. source review and compile/link approval for the exact source hash;
4. read-only native preflight;
5. explicit approval for each exact native execution;
6. separate cleanup approval.

The user's approval recorded for this revision covers documentation only. Implementation, portable-test changes, compilation, native execution, cleanup, production Worker activity, Service installation, elevation, account/ACL/volume/quota changes, and any unsandboxed fallback remain **NOT AUTHORIZED**.
