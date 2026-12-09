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

For the Owner-to-Observer Worker-handle transfer, Controller must retain the exact process handles for both test processes and, before Owner enters any F0–F3 critical sequence, provision Owner's handle table with a non-inheritable, restricted handle to that exact Observer process. Controller performs this bootstrap using its exact Owner process handle and exact Observer process handle; it must not reopen either process by PID. For this bootstrap, Controller's exact Owner process handle must include `PROCESS_DUP_HANDLE`; the same handle also has only the independently required `PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION` rights for termination, waiting, and identity checks (no `PROCESS_ALL_ACCESS`). Controller validates Observer identity (PID, creation time, and fixed executable identity) before provisioning it. Controller calls `DuplicateHandle(GetCurrentProcess(), hObserver, hOwner, &hObserverInOwner, PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, 0)`. It publishes the resulting target-process handle value in a one-time, fixed-size bootstrap record that Controller alone may write and Owner alone may read. The record binds the attempt ID and exact Owner/Observer identities. Before entering F0–F3, Owner validates the record and verifies that the supplied handle value resolves to the expected Observer PID and creation time; a missing, stale, malformed, or mismatched record/handle is fail-closed. Owner must use this pre-provisioned handle as the target process handle for `DuplicateHandle`; it must not call `OpenProcess` by PID or acquire broader Observer access. Owner closes this Observer process handle immediately after the matching Worker-handle receipt acknowledgement is validated, and before any Worker resume. The fixed Owner source review must verify that this temporary right is used only for the specified Worker-handle transfer and never to duplicate the controlling Job handle.

**`DuplicateHandle` output-value rule (all three permitted transfers):** `lpTargetHandle` points to storage in the process making the `DuplicateHandle` call. On success, the API writes the numeric value of the newly created handle in the target process's handle table into that caller-owned storage; it does not write into the target process's memory. The caller must explicitly publish that numeric value over the corresponding pre-created, bounded, directionally protected channel. For Controller-to-Owner bootstrap, Controller publishes the returned Owner-table handle value in the one-time bootstrap record. For Owner-to-Observer Worker transfer, Owner publishes the returned Observer-table Worker-handle value in a separate Owner-writable/Observer-readable transfer record bound to attempt ID, sequence, phase, and expected Worker identity; Observer reads that value and validates the handle before acknowledging receipt. For the F3 Observer-pulls-child path, Observer is the caller and receives the new Observer-table child handle value directly in its own caller-side output variable; Worker publishes only the source child-handle value from the Worker's own table. No participant may interpret a numeric handle value from another process's table as a local handle.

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

The barrier objects and access rights are part of the security contract, not implementation details:

- The Controller creates a fresh, per-attempt release event and retains the only handle with `EVENT_MODIFY_STATE`. Owner receives a non-inheritable handle with `SYNCHRONIZE` only; it cannot signal or reset the release event. No other process receives modify rights.
- The checkpoint-ready object has the inverse narrow access: Owner may signal it, while Controller may wait and read the published record. The control channel and event objects are created before the tested operation and are never reused across attempts.
- Before any F0–F3 operation, Controller provisions both the one-time Owner-readable bootstrap record described in §2 and a separate bounded, bidirectional-by-separate-sections Owner/Observer handle-transfer channel. Its Owner-to-Observer direction contains the transfer record: Owner alone writes the attempt/sequence/phase-bound target-handle value and transfer identity; Observer has read-only access. Owner alone has `EVENT_MODIFY_STATE` on the per-attempt transfer-ready event, and Observer has `SYNCHRONIZE`-only access. Its Observer-to-Owner direction contains the receipt acknowledgement: Observer alone writes the acknowledgement record and alone has `EVENT_MODIFY_STATE` on its per-attempt acknowledgement event; Owner has read-only access to the acknowledgement section and `SYNCHRONIZE`-only access to that event. Observer waits for the transfer-ready event, reads and validates the published target-handle value as a handle in its own table, then publishes the complete acknowledgement bound to attempt ID, transfer sequence, Worker PID, creation time, and phase, and signals the acknowledgement event. Owner may proceed only after observing the acknowledgement event and validating the matching acknowledgement record. Both events are pre-created, non-inheritable, and have explicit DACLs granting no other participant modify rights. This channel is distinct from the Worker-to-Observer child-record/acknowledgement sections in F3; no generally writable shared view is permitted. Its DACLs, mapping rights, event rights, record state transitions, and memory-ordering rules must be fixed before implementation.
- The release event starts nonsignaled. In a normal non-faulted control path, Controller must first publish a matching, bounded release record and only then signal the event. In every F0–F3 fault-injection attempt, Controller deliberately does not signal it.
- Owner uses a fixed finite barrier wait bound declared before implementation. It may pass the barrier only when its wait returns `WAIT_OBJECT_0` and the matching release record is valid. `WAIT_TIMEOUT`, `WAIT_FAILED`, any other wait result, malformed/stale records, or channel errors must cause Owner to exit without performing the protected next operation. It must not retry the wait or continue through an alternate path. No error or timeout path may be interpreted as permission to continue.
- If Controller crashes or exits before signaling release, the event remains nonsignaled because Owner retains its wait-only handle. Owner remains blocked until its fixed wait bound expires, then exits without the protected operation; it must not infer release from Controller-process exit, a timeout, or loss of the Controller's other handles. The test is FAIL/INCONCLUSIVE unless the Controller/independent harness can positively verify the resulting process states. Preserve resources and evidence on uncertainty.
- After validating the checkpoint, Controller calls `TerminateProcess` only on its exact Owner process handle, then performs a bounded wait on that same handle. Only `WAIT_OBJECT_0` confirms Owner termination. A timeout, wait error, or other result leaves Job-handle closure and Worker fate unproven; mark FAIL/INCONCLUSIVE and preserve all resources. A successful `TerminateProcess` return by itself is not proof that Owner has terminated or that its Job handle has closed.

The release object exists to make the barrier protocol explicit and testable; in the fault-injection case the Controller deliberately does not release Owner. **No timeout, Controller failure, wait error, or malformed message may automatically release Owner into the next operation.**

Each checkpoint is a distinct fresh test attempt with one disposable Job and at most one Worker. Do not combine several fault points into one attempt.

### F0 — Before CreateProcessW

- Owner reaches the barrier immediately before the single fixed `CreateProcessW` call.
- No Worker process has been created; the process handle output is not yet populated.
- Controller validates the F0 record and terminates Owner while it is blocked.
- Acceptance requires no Worker from this attempt and no retry while the attempt remains unreconciled.

### F1 — Post-return, pre-membership-verification

- Owner calls `CreateProcessW` successfully with the Worker suspended and Job-list attribute.
- Owner uses its pre-provisioned exact Observer process handle as the target process in `DuplicateHandle(GetCurrentProcess(), hWorker, hObserver, ...)`, requesting a non-inheritable Worker process handle with only `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION` in Observer's handle table. The returned numeric Observer-table handle value is stored in Owner's caller-side output variable and explicitly published by Owner in the bounded Owner-to-Observer transfer record described in §2; it is not written directly into Observer's memory by `DuplicateHandle`.
- Observer reads that published target-handle value as a handle in its own table, validates it against PID, creation time, and fixed executable identity, and confirms the Worker has not emitted its entry-point marker. Observer does **not** claim to independently prove that the primary thread is suspended because it receives no primary-thread handle. The suspended state is established by the fixed Owner control-flow ordering: Owner created the process with `CREATE_SUSPENDED` and has not called `ResumeThread`; source review must verify that no alternate resume path exists. Observer then publishes the matching Owner-readable acknowledgement record and signals the receipt event.
- Owner validates the matching acknowledgement, closes its temporary Observer process handle, and only then publishes F1 and blocks **before** calling `IsProcessInJob(hWorker, hExpectedJob)`. If transfer, identity validation, acknowledgement, or channel state is missing, malformed, stale, or ambiguous, Owner must not proceed; the attempt is FAIL/INCONCLUSIVE.
- Controller validates the F1 record and terminates Owner. Observer waits on the exact Worker process handle and must observe it become signaled after the last controlling Job handle closes.
- This is not an instantaneous interruption at API return. The interval between successful return and Observer's validated receipt acknowledgement is outside F1 and remains in F4. If Owner terminates before the acknowledgement is validated, process reconciliation is ambiguous and F4 must report FAIL/INCONCLUSIVE.

### F2 — Exact membership verified, before ResumeThread

- Owner calls `IsProcessInJob(hWorker, hExpectedJob)` and records success for the exact expected Job.
- While the primary thread remains suspended, Owner transfers the exact Worker process handle to Observer using the pre-provisioned Observer process handle and requests only `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION` on the destination handle. Owner explicitly publishes the returned Observer-table handle value in the bounded transfer record; Observer reads and validates that exact local handle against process identity and confirms no entry-point marker. Observer does not independently claim primary-thread suspension: that fact is supported by Owner's fixed control-flow ordering and source review showing that `ResumeThread` has not been called and has no alternate path. Observer then publishes and signals the matching Owner-readable receipt acknowledgement. Owner validates that acknowledgement, closes its temporary Observer process handle, and only then publishes F2 and blocks before calling `ResumeThread`.
- Controller validates the successful exact-Job result and F2 record, then terminates Owner.
- Observer confirms the Worker never emits its entry-point marker and becomes signaled through its exact process handle.

### F3 — ResumeThread succeeded, before durable RUNNING

- Owner calls `ResumeThread` only after successful exact-Job verification **and** after Observer has validated the exact Worker process handle and Owner has validated the matching, attempt-bound receipt acknowledgement. The detailed F3 transfer and acknowledgement sequence below is a mandatory precondition, not an optional post-resume check.
- Worker and each fixed descendant enter a designated, benign hold gate after startup. Each process receives only `SYNCHRONIZE` access to its pre-created per-attempt hold event, which starts nonsignaled; Controller is the sole process with modify access and does not signal it during an F3 fault-injection attempt. Each fixed descendant has its own pre-created readiness event: the child alone receives `EVENT_MODIFY_STATE`, and Worker receives `SYNCHRONIZE`-only access to that event. After signaling its readiness event, the child's next operation is to wait indefinitely on its nonsignaled hold event, with no intervening application work or alternate path. Worker waits for each child's readiness event and, only after observing it, publishes that child's `HOLD_READY` slot in the Worker-to-Observer record section. Worker publishes its own `HOLD_READY` state directly in its own record slot before entering its own indefinite hold wait. Observer does not need a child readiness-event handle: it waits on the pre-created Worker-to-Observer record-ready event (Worker alone has `EVENT_MODIFY_STATE`; Observer has `SYNCHRONIZE`-only access), consumes each fully published `HOLD_READY` record, and independently confirms each corresponding exact process handle remains nonsignaled before reporting the tree as held. A readiness signal/record is a protocol assertion backed by fixed code ordering, not a kernel assertion that the thread is already blocked inside the wait call; source review must verify there is no work or alternate exit/resume path between readiness signaling/publication and entering the hold wait. Missing readiness, an early process exit, or an unexpected state invalidates the attempt. The hold wait has no self-release timeout; the intended release mechanism is termination of the last controlling Job handle. The Owner's separate finite barrier bound remains the upper bound on the test attempt.
- After successful resume, Owner publishes F3 and blocks before committing the durable `RUNNING` transition.
- Before terminating Owner, Controller requires Observer to confirm through each exact process handle that Worker and every expected descendant are still nonsignaled and that all expected handles/identities have been validated. If any process is already signaled, missing, or ambiguous, the attempt is FAIL/INCONCLUSIVE and Controller must not claim a Job-close containment result. Controller then terminates Owner and confirms the exact Owner process handle is signaled. Observer must subsequently confirm that Worker and every deliberately created bounded descendant become signaled.
- Before resuming the Worker in an F3 attempt, Owner transfers Observer a non-inheritable Worker process handle with `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`. This extra `PROCESS_DUP_HANDLE` right is specific to the F3 descendant-observation protocol; F1/F2 need only `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`. Owner performs this transfer through the pre-provisioned exact Observer process handle described in §2. Observer validates the Worker identity and publishes/signals the matching Owner-readable receipt acknowledgement; Owner must validate that acknowledgement and close its temporary Observer process handle before `ResumeThread`. Observer never receives a Job handle.
- For each fixed descendant, Worker creates it suspended, without handle inheritance and without breakaway flags. Worker retains the exact child process handle and publishes a fixed-size slot containing the attempt/sequence ID, child role, local child-handle value in the Worker's handle table, PID, and creation time into the pre-created bounded shared control block.
- Observer uses its exact Worker process handle as the source process in `DuplicateHandle`, and the published child-handle value as the source handle. The destination is Observer's own process; the destination handle is non-inheritable and requests only `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`. The operation is one-way: Worker receives no Observer-process handle and no right to duplicate handles from Observer.
- Observer validates the duplicated handle against the published PID and creation time and checks the expected fixed helper image identity using the preflighted executable identity. It writes an acknowledgement bound to the same attempt/sequence/child slot and signals that slot's acknowledgement event. Worker may resume the child only after it observes and validates that matching acknowledgement. A failed, late, mismatched, or unverifiable handoff leaves the child suspended and makes the attempt FAIL/INCONCLUSIVE; it must not fall back to PID-based observation or termination.
- Child slots, records, descendants, readiness events, and waits have fixed upper bounds established before implementation. For each child, the child itself signals its dedicated readiness event at the hold gate; Worker observes that event and publishes the child's `HOLD_READY` record, which Observer consumes from the Worker-to-Observer section. Observer verifies the corresponding exact process handle remains nonsignaled. The readiness signal is accepted only with the source-level invariant that the child's next operation is the indefinite hold-event wait and no application work or alternate path occurs between signal and wait. Worker reports tree-ready only after all expected child handles have been acknowledged, all expected `HOLD_READY` records (including its own) have been observed by Observer, and Observer has confirmed every exact process handle remains nonsignaled. Owner may publish the F3 barrier only after that tree-ready state, and before committing durable `RUNNING`. Observer then waits on its exact Worker and descendant process handles after Owner termination.
- This test may demonstrate process containment behavior for its fixed tree. It does not prove durable recovery will avoid a duplicate Worker; that belongs to NATIVE-RECOVERY.

#### F3 shared-control-block publication and access contract

The implementation must not rely on sleeps, polling delays, or unsynchronized shared-memory writes. Before implementation, the control-block layout, record sizes, slot count, sequence width, and all wait bounds must be fixed and reviewed.

- Use separate directional shared sections for Worker-to-Observer records and Observer-to-Worker acknowledgements. Worker has write access to its designated record section and read-only access to the acknowledgement section; Observer has read-only access to the record section and write access to the acknowledgement section. Do not give both processes a generally writable view of the same control section.
- Each record/slot has one writer. Its state follows a fixed state machine (for example, EMPTY → WRITING → READY → ACKNOWLEDGED); the writer fills all payload fields before publishing READY with a Windows interlocked operation that provides the required memory-ordering barrier. The reader observes state with the corresponding interlocked operation before reading payload fields. A reader must never consume a WRITING, stale, partially published, or wrong-attempt record.
- Acknowledgements are separate Observer-owned records, bound to the attempt ID, sequence ID, child role/slot, and validated process identity. Observer publishes the complete acknowledgement before signaling the corresponding acknowledgement event. Worker validates every field and the expected state transition before resuming the child.
- Slot ownership and legal transitions are fixed: Worker alone writes child identity records; Observer alone writes acknowledgements; Controller alone writes Controller-owned release/checkpoint decisions; no participant may rewrite another participant's record. Duplicate, out-of-range, stale, malformed, or conflicting records fail closed and make the attempt FAIL/INCONCLUSIVE.
- Event handles are non-inheritable and have explicit least-privilege access: Owner alone receives modify access to checkpoint-ready; Controller alone receives modify access to the Owner release event and the F3 hold event; Worker receives only wait access to the hold event and child-ack events; Observer receives only the modify access needed for child-ack events and wait access to checkpoint-ready. Each fixed child receives `SYNCHRONIZE` on its own hold event and `EVENT_MODIFY_STATE` only on its own dedicated readiness event; Worker receives `SYNCHRONIZE` on each child readiness event. Worker alone receives `EVENT_MODIFY_STATE` on the Worker-to-Observer record-ready event, and Observer receives `SYNCHRONIZE` only. No child receives modify rights to another child's readiness event. Any additional event/section handle required by a fixed child must be explicitly enumerated in its restricted handle list and documented before implementation. No process receives broader rights for convenience.
- The implementation must document the security descriptor/DACL and exact handle access mask for every mapping, event, and transferred process handle. If the required directional access cannot be enforced or verified on the target Windows build, the attempt fails closed; do not silently substitute a shared read/write mapping or broader handle rights.

## 5. F4 — Exploratory in-call / pre-publication gap

F4 covers stress injection around the actual `CreateProcessW` call and the interval after successful API return but before the exact Worker process handle has been published and acknowledged by Observer.

User-mode fault injection cannot deterministically terminate Owner inside every kernel transition or at every instruction boundary. Repeated successful stress attempts are diagnostic observations only; they cannot prove universal coverage.

If Owner terminates in this gap and no exact Worker handle is available to Observer, the result is ambiguous unless another pre-approved, independent mechanism can positively reconcile the process. Preserve evidence and block cleanup/retry. Do not turn a timeout, absence of a marker, or inability to find a process by name into proof that no Worker exists.

F4 is never a substitute for F0–F3 and cannot close the architectural gap. If the production threat model requires a guarantee stronger than the documented API/ownership design can establish, the architecture remains **UNPROVEN** and must be redesigned or receive a stronger independent supervisor before any production Worker is authorized.

## 6. Process identity, handles, and evidence

- Controller terminates only the exact Owner process handle it created.
- Observer's Worker process handle is restricted by test phase: F1/F2 use `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`; F3 additionally grants `PROCESS_DUP_HANDLE` solely so Observer can pull the published child handle from the fixed Worker. No broader process access is permitted. The exact Observer process handle temporarily provisioned in Owner is a separate capability: `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`; Owner closes it immediately after the Worker-handle receipt acknowledgement and before Worker resume. Controller's bootstrap transfer must use exact process handles, not PID-based reopen, and must document the exact rights needed on the Owner process handle.
- The only permitted remote-handle duplications are: (a) Controller-to-Owner bootstrap of the restricted Observer process handle; (b) Owner-to-Observer transfer of the exact Worker process handle, using the pre-provisioned Observer process handle and phase-specific destination rights in §4; and (c) for F3 only, the fixed Worker-to-Observer child-handle handoff. For (c), the source process is the exact Worker handle already held by Observer; the source handle value comes from the matching bounded child record; destination rights are `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`; destination inheritance is disabled. No other remote-handle duplication path is permitted.
- A PID is only an identifier. Validate process creation time and expected fixed executable identity after obtaining a handle; never use PID alone for termination or exit inference.
- All handle transfers use pre-created bounded channels, explicit access masks, non-inheritable destination handles, sequence-bound acknowledgements, and fixed record/child limits. No generic handle-transfer facility is permitted.
- The controlling Job handle remains Owner-only. Observer must not retain a Job handle, even for post-termination accounting.
- Record source/binary hashes, Windows build, architecture, token/elevation state, Job limits, checkpoint records, API return values, Win32 errors, PID plus creation time, handle-transfer results, entry markers, exit observations, timeouts, and retained evidence paths.
- Each attempt has explicit process-count, record-size, and timeout bounds. On uncertainty, preserve resources and evidence; do not clean up.

## 7. Acceptance criteria

F0–F3 can be reported as bounded PASS only when all applicable criteria are met:

1. The Controller validated the correct checkpoint record, terminated only the exact Owner process handle, and then observed that same process handle become signaled within the declared bound. A successful `TerminateProcess` return without the subsequent signaled state is insufficient.
2. F0: no Worker was created by the attempt.
3. F1: Observer received and validated the exact Worker handle through the published target-handle value; Owner's source-level ordering proves the Worker was created with `CREATE_SUSPENDED` and no `ResumeThread` call occurred before the F1 barrier; Observer independently confirmed identity and no entry marker; after confirmed Owner termination, the Worker handle became signaled. Observer must not claim independent primary-thread suspension verification without a separately approved thread-handle transfer.
4. F2: Owner's exact `IsProcessInJob(hWorker, hExpectedJob)` succeeded before the barrier; Owner's source-level ordering proves no `ResumeThread` call occurred before the F2 barrier; Observer independently confirmed Worker identity and no entry marker; the Worker became signaled after confirmed Owner termination.
5. F3: Worker and every fixed bounded descendant were independently observed through exact process handles and became signaled after confirmed Owner termination. Every descendant handle was obtained and validated through the specified one-way handoff before the child was resumed.
6. No Worker or descendant was resumed without the required successful exact-Job verification / matching child-handle acknowledgement. In F1–F3, Owner must not proceed to the corresponding checkpoint or `ResumeThread` until Observer has validated the exact Worker process handle and Owner has validated the matching, attempt-bound receipt acknowledgement. For F3, every expected child must additionally signal its own dedicated readiness event at the fixed hold gate, and Observer must verify each exact process handle remains nonsignaled before tree-ready is accepted; source review must establish that the child's next operation after readiness signaling is the indefinite hold wait with no intervening application work.
7. No retry or second Worker was started while the first attempt/tree remained unresolved.
8. Observer never held the controlling Job handle; Owner's Job handle was the sole and last controlling handle. Source review must verify that no duplicate or transferred controlling Job handle exists.
9. If Owner termination, any process exit, any handle transfer, or any reconciliation step is unconfirmed or times out, the result is FAIL/INCONCLUSIVE and resources/evidence remain preserved. No ambiguous result may be converted to PASS.
10. Every process, event, and evidence record was reconciled within its declared bound.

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
