# P2 — Native Feasibility Test Plan

**Status:** T8.3-B implementation in progress; NATIVE-JOB-01 PASS and NATIVE-JOB-02 PASS on Windows 10 Pro 22H2 build 19045 for the recorded bounded feasibility probes; NATIVE-JOB-03 Owner-pulls-child-handle source implemented, 56 portable source-contract tests PASS, corrected source compile/link PASS, and corrected-source runtime breakaway-denial probe PASS on Windows 10 Pro build 19045 (2026-12-09); cleanup not authorized; NATIVE-JOB-04-DUPHANDLE-01 fixed helper/static tests implemented; user-reported 11 tests passed at ec734e2; 22 static source-contract tests are now present after further source-review corrections, including a fix for malformed Recipient evidence-path string escapes; the user-reported current retest at c857684 passed 22 static tests; compile/link and native execution not authorized; standalone complete handle-table audit helper design approved; fixed source implementation and portable tests authorized 2026-12-10 and committed; user-reported 35/35 passed at 6b5cd80; final review then found a truncated/duplicated Controller and additional helper/Controller hardening items; Controller rebuilt, source-contract tests rebuilt, current 9 parser + 29 source-contract (38 total) retest pending; compile/link, native execution, ACL/security-descriptor changes, and cleanup not authorized
**Date:** 2026-12-08
**Branch:** `work/p2-windows-sandbox`
**Related documents:**
- `p2-sandbox-service-contract.md`
- `p2-ipc-threat-model.md`
- `p2-ipc-protocol-v1.md`
- `p2-snapshot-data-plane-contract.md`
- `p2-durable-journal-recovery-contract.md`
- `p2-threat-protection-checklist.md`
- `p2-native-job-04-contract.md`
- `p2-native-job-04-dacl-manifest.md`
- `p2-native-job-04-handle-audit-contract.md`
- `p2-native-job-04-duplicatehandle-contract.md`
- `p2-native-job-04-handle-audit-helper-design.md`

## 1. Purpose and authorization boundary

This document defines a controlled native test plan for T8.3. It turns the accepted Service, IPC, snapshot, and durable-journal contracts into falsifiable Windows feasibility tests.

This plan is not implementation approval. It does not authorize:
- installing, registering, starting, or configuring a Windows Service;
- Administrator elevation, privilege changes, account creation, token-policy changes, ACL changes to real WDS state, or machine-wide configuration;
- attaching or formatting a VHD/VHDX, changing NTFS quota configuration, or changing volume settings;
- running Python plugin code, user algorithms, or any untrusted code;
- starting or activating the production Worker;
- changing the approved security boundary or accepting a soft quota fallback.

Native execution requires a separate explicit user approval after the exact test implementation, commands, expected effects, and cleanup procedure have been reviewed. Tests must use repository-authored fixed test code, disposable resources, and the least privilege available. If a test cannot be performed without elevation or persistent machine changes, stop and report the blocker; do not improvise.

The user's current reference environment is Windows 10 Pro 22H2, build 19045, on local NTFS. Results from that host do not establish support for other Windows releases or filesystems.

## 2. Test principles

1. **Fixed benign test code only.** No Python interpreter, plugin loader, user algorithm, arbitrary command runner, or network access is part of these tests.
2. **Disposable resources only.** Use unique test directories, temporary SQLite databases, unnamed or uniquely named Job Objects, and fixed helper processes. Never use the real consent ledger, real private WDS state, plugin directories, or production storage.
3. **No silent privilege escalation.** Tests must report their effective token and privilege state. They must not request elevation or enable privileges.
4. **No production Service.** A small test-only Service-surrogate process may be used to model ownership and abrupt process termination. It is not installed as a Windows Service and must not run under a privileged identity.
5. **Observe independently.** A test process must inspect OS state independently of the component under test wherever possible. A successful API return alone is insufficient.
6. **Bound every resource.** Use explicit timeouts, process-count limits, byte limits, and cleanup ownership. A timeout is inconclusive, not proof of termination or access denial.
7. **Preserve on uncertainty.** If process exit, handle closure, file ownership, database state, or cleanup cannot be positively verified, preserve the disposable evidence and stop.
8. **Separate evidence from inference.** Record exact Windows build, filesystem, API return values, Win32 errors, process exit states, and database checks. Do not generalize beyond the tested configuration.

## 3. Test matrix and status

| ID | Feasibility question | Proposed method | Required outcome | Current status |
|---|---|---|---|---|
| NATIVE-JOB-01 | Can a process be assigned to a preconfigured Job before its initial thread executes? | Fixed helper created suspended with `PROC_THREAD_ATTRIBUTE_JOB_LIST`; independent membership check before resume | Child remains suspended until Job membership is verified; no uncontained fallback | **PASS — Win10 Pro 22H2 build 19045; evidence recorded in §7.3** |
| NATIVE-JOB-02 | Does closing the last Job handle terminate all contained descendants? | Disposable Job with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; fixed helper spawns bounded child/grandchild; owner closes its only Job handle | All known process handles become signaled; observer holds no Job handle | PASS on Windows 10 Pro 22H2 build 19045; compile evidence §7.7 and native result §7.8 |
| NATIVE-JOB-03 | Can the fixed Worker break away from its Job, and is the controlling Job handle structurally withheld from the Probe? | Fixed runtime breakaway-denial probe plus bounded source/handle-transfer review; see `p2-native-job-03-contract.md` §14 | The tested breakaway attempt returns `ERROR_ACCESS_DENIED`; structural review confirms the specified Owner-pulls-child path but does not prove resistance to arbitrary malicious handle duplication | **RUNTIME PART A PASS on Win10 Pro build 19045; Part B bounded structural review only; no general escape-resistance claim** — evidence in contract §14 |
| NATIVE-JOB-04-DUPHANDLE-01 | Can Creator provision required restricted Event/Section handles under `OW:RC`, and can Recipient later duplicate them with forbidden rights? | Fixed Creator/Recipient harness; separate unnamed Event and Section cases; cross-process trusted provisioning followed by same-process self-duplication; exact granted-access audits and positive/negative operation probes; see `p2-native-job-04-duplicatehandle-contract.md` | Provisioning must succeed with exact restricted masks and positive wait/read capability; upgrade attempts must not grant forbidden rights or enable forbidden operations; Creator broad handles close before Recipient resumes | **SOURCE-REVIEW CORRECTIONS COMMITTED; earlier 11-test result applies only to ec734e2; 21 current static tests await user execution; complete handle-table audit remains a blocker; compile/link, native execution, ACL changes, and cleanup NOT AUTHORIZED** |
| NATIVE-JOB-04-HANDLE-AUDIT-01 | Can a fixed helper compare its complete own handle table against an exact allowlist and prove pre/post snapshot consistency? | Standalone fixed fixture; complete `SystemExtendedHandleInformation` enumeration; exact manifest comparison; temporary-handle closure; two-snapshot consistency; deterministic negative controls; see `p2-native-job-04-handle-audit-helper-design.md` | Every expected handle matches exactly, no unknown/missing/duplicate handle is accepted, all temporary audit handles are absent from final snapshot, and all negative controls are rejected | **Source implementation and portable tests committed (2026-12-10); user-reported 35/35 passed at 6b5cd80, then final review found and corrected a truncated/duplicated Controller plus helper hardening issues. Current 38-test retest and PowerShell parse check pending. C compile/link, Controller execution, native helper execution, ACL changes, and cleanup NOT AUTHORIZED. See design §13.** |
| NATIVE-JOB-04 | What happens when Creator terminates at deterministic creation/verification/resume barriers, and what crash window remains unproven? | Fixed Owner/Worker harness, Controller-enforced fail-closed barriers, Controller-preprovisioned restricted Observer-process handle in Owner only after Observer's startup baseline audit passes through a one-shot Controller-validated channel, explicit Observer and staged F3 Worker handle-table manifests/audits, a limited initial Worker-handle transfer from `hWorker`, plus an F3-only second Worker handle duplicated from the separate Owner `hWorkerDupSource` already carrying `PROCESS_DUP_HANDLE`, explicit target-handle publication and attempt-bound acknowledgements for both transfers, exact Owner-termination confirmation, Observer exact-process-handle observation, F0–F4 fault model, F3 per-process hold-readiness signals, restricted child hold/readiness event handles inherited through the exact two-entry PROC_THREAD_ATTRIBUTE_HANDLE_LIST and delivered through fixed startup argument records, directional shared-control sections, and least-privilege event/section handles; see `p2-native-job-04-contract.md` | F0–F3 require wait-only Owner release handles, no automatic continuation on Controller loss/error, confirmed Owner termination, Controller's retained `hObserverControl` wait/query-only handle plus a separate bootstrap-only `hObserverDupSource` process-wide capability that is closed before Owner resumes, an audited minimal Observer handle table because Owner's transferred `PROCESS_DUP_HANDLE` right is process-wide, an initial Worker handle without duplication rights, a second F3-only Worker handle with `PROCESS_DUP_HANDLE` only after Worker has created/resumed the fixed children, reached HOLD_READY, closed the writable record section and child-specific event-source handles, and passed its final table audit (leaving only the hold event, restricted child process handles, and record-ready event), restricted child handles pulled and acknowledged before the second Worker handle is closed, no unsupported Observer claim that it independently verified primary-thread suspension, per-child readiness signaling, restricted two-handle inheritance lists, and fixed startup argument records, and proof that the F3 Worker/tree are alive immediately before Owner termination; directional single-writer records and explicit per-object access masks are mandatory; unresolved trees or untracked handles block retry/cleanup; F4 remains exploratory and cannot close either the process-creation or remote-handle pre-publication gap | **REVISED DESIGN DOCUMENTED; design approval only; implementation NOT AUTHORIZED; F0–F4 NOT TESTED** |
| NATIVE-SQLITE-01 | Are SQLite transactions recoverable and durable under process termination and bounded I/O failures? | Disposable database; explicit journal mode and synchronous setting; kill test writer at controlled transaction boundaries; reopen and integrity/reconciliation checks | Database is structurally valid; each transaction is either fully committed or absent; no silent reset | NOT TESTED |
| NATIVE-SQLITE-02 | What happens on disk-full, write/flush failure, and WAL recovery? | Disposable bounded test volume/directory where safely achievable, or controlled fault injection at SQLite/VFS boundary; exercise checkpoint and reopen | Failures surface; no false success; committed state is reconciled; journal remains recoverable or service blocks | NOT TESTED |
| NATIVE-RECOVERY-01 | Can resource reconciliation distinguish known, missing, conflicting, and ambiguous resources? | Test-only resource manifest plus disposable OS objects; inject crash between intent/effect/verification/completion | Known exact resources reconcile; ambiguous/conflicting resources remain unresolved and are not deleted/recreated | NOT TESTED |



**NATIVE-JOB-04-HANDLE-AUDIT-01 design-review note (2026-12-10):** The standalone helper design now proposes a single audited process with paired Event, Section, Process, Thread, and Job handles (10 persistent handles), no child process, fixed negative-control realizations, a post-Snapshot-B evidence-file boundary, and Controller-side recording of the actual exit code/report hash. These refinements are a proposed frozen design pending user confirmation; they do not authorize implementation or any later gate.

## 4. Job Object tests

### 4.1 NATIVE-JOB-01 — Assignment before execution

**Question:** Can the test launcher create a fixed child process whose initial thread cannot execute until the child is already assigned to the intended Job?

**Candidate mechanism:** `STARTUPINFOEX` with `PROC_THREAD_ATTRIBUTE_JOB_LIST`, passed to `CreateProcessW` with the extended startup information flag. The Job must be created and configured before process creation. The attribute list must contain only the Service/test-harness-owned Job handle(s). Do not rely on a post-creation `AssignProcessToJobObject` call as the only containment step.

**Test shape:**
1. Create a uniquely named or unnamed disposable Job.
2. Configure required limits before creating the child, including `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; do not set either breakaway flag.
3. Create a fixed test executable with a minimal environment. This NATIVE-JOB-01 helper needs no inherited handles or report channel, so call `CreateProcessW` with handle inheritance disabled (`bInheritHandles=FALSE`). Do not pass the Job handle to the child. If a later test genuinely needs a report handle, that separate harness must use and review an explicit handle list containing only that channel.
4. Supply the Job list through the extended process-creation attribute and request `CREATE_SUSPENDED`.
5. While the primary thread is still suspended, independently query `IsProcessInJob` and verify the expected Job membership.
6. Resume only the fixed test executable after successful verification. There is no fallback to post-creation assignment or an uncontained launch.
7. The helper reports a fixed marker and exits. It does not interpret input, load scripts, invoke a shell, or launch Python.
8. Independently confirm process exit and the expected Job accounting while a valid Job handle is still held by the test owner.

**Acceptance:**
- Process creation succeeds only with the intended Job assignment configuration.
- The process is observed in the expected Job while its primary thread is still suspended and before `ResumeThread` is called.
- The primary thread remains suspended until the independent membership check completes.
- No inherited handles are present in this helper's child process because handle inheritance is disabled; no alternate Job membership is observed.
- Any unsupported attribute, assignment error, token restriction, or ambiguous state is a failure/blocker; do not fall back silently to an uncontained launch.

**Important limitation:** this test establishes behavior for the tested creation path and Windows build. It does not by itself prove every Service-crash interleaving around the kernel process-creation call. That is addressed separately by NATIVE-JOB-04.

### 4.2 NATIVE-JOB-02 — Last-handle close and descendant termination

**Test shape:**
1. A test owner creates and configures a disposable Job with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`.
2. The owner creates a fixed helper in that Job using NATIVE-JOB-01's approved creation path.
3. The helper creates a bounded child and grandchild using ordinary process creation; no breakaway flags are enabled.
4. The independent observer confirms all expected processes are in the Job and records process handles/PIDs for observation only.
5. The test owner closes its only Job handle and exits. The test must not leave a duplicate or inheritable Job handle in the observer or descendants.
6. The observer holds only process handles for the known helper/descendants (not a Job handle), waits on those handles, and records each signaled process exit. Because the observer intentionally has no Job handle, it must not claim to query Job accounting after the last Job handle has closed.

**Acceptance:**
- Every process in the Job hierarchy terminates after the last Job handle closes.
- No process remains alive outside the Job as a result of a child creation path.
- Every known process handle becomes signaled; the test does not infer a post-close Job query from an observer that has no Job handle.
- A timeout, inaccessible process, lost observation handle, or ambiguous process tree is inconclusive and blocks acceptance.

The test must distinguish “the owner process exited” from “the last Job handle closed.” The latter is the condition being tested. The harness must prove by construction that no other process received or duplicated the Job handle; it must not retain an observer Job handle merely to inspect the Job after closure.

### 4.3 NATIVE-JOB-03 — Handle and breakaway containment

The detailed accepted design and acceptance criteria are recorded in
`p2-native-job-03-contract.md`. NATIVE-JOB-03 has two separate parts:

1. **Runtime breakaway-denial probe:** a fixed in-Job process makes exactly one
   `CreateProcessW` attempt using
   `CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED`. The only passing creation
   result is failure with `ERROR_ACCESS_DENIED`. If creation unexpectedly
   succeeds, the child must remain suspended and be checked using its exact
   process handle. The helper requests termination and waits boundedly; if exit
   is not confirmed, it makes one further termination attempt through that same
   handle and performs a second bounded wait. The process handle is closed only
   after a signaled wait. Otherwise the helper emits a fatal diagnostic,
   retains the handle until Probe exit, and returns nonzero. Failure to confirm
   exit is FAIL/INCONCLUSIVE, never a cleanup pass.
2. **Structural handle-transfer review:** inspect every actual process-creation
   call, Job-handle inheritance setting, explicit handle list, duplication path,
   IPC/data path, and fallback. The controlling Job handle must remain
   non-inheritable and owned only by the designated Owner; no Job handle may be
   inherited, duplicated, placed in an explicit child handle list, or exposed
   through arguments, environment, files, or IPC. Ordinary process creation
   must disable handle inheritance unless a separately reviewed explicit list
   of non-Job report handles is genuinely required.

The fixed helper must not use undocumented process-handle-table inspection or
claim resistance to arbitrary malicious handle duplication. Portable tests are
source-contract guards only; they do not prove native Windows behavior. The
production boundary must be enforced structurally: the Worker never receives
the Service-owned Job handle or rights to the Service process, IPC never
exposes the handle, and only the Service owns the controlling handle.

Implementation, compile/link, native execution, and cleanup are separate
authorization gates. Design approval alone authorizes none of those later
stages.

### 4.4 NATIVE-JOB-04 — Creator termination at critical boundaries

The detailed revised design, deterministic barrier protocol, role boundaries,
acceptance criteria, and limitations are specified in
`p2-native-job-04-contract.md`. The per-object protected-DACL proposal is
recorded separately in `p2-native-job-04-dacl-manifest.md`; it remains a
design proposal pending reconciliation with the exact object-creation APIs
and access masks, not implementation authorization.

**Design status:** the revised documentation is recorded after the user's
approval of the five documentation corrections (2026-12-09). This remains
design/documentation approval only. It does not authorize implementation,
portable-test changes, compilation, native execution, cleanup, or production
use.

The revised contract makes the F0–F3 barrier failure semantics explicit.
Controller creates a fresh release event and retains the only modify-capable
handle; Owner receives a wait-only handle. A Controller crash before release
leaves the event nonsignaled; Owner waits only for its fixed bound and then
exits without continuing. Timeout, wait failure, malformed records, or
channel errors never permit automatic continuation. After fault injection,
Controller must wait on its exact Owner process handle and observe it
signaled before claiming Owner termination or Job-handle closure. A
successful `TerminateProcess` return alone is insufficient.

The exact Job-membership check belongs to Owner because it alone holds the
controlling Job handle. Observer independently validates Worker identity and
observes execution/exit through exact process handles; it does not claim to
verify membership in that particular Job.

**Trust boundary:** Controller, Owner, Observer, and the repository-authored Worker/descendant helpers are fixed test-harness components. Worker is the process tree whose Job containment and termination behavior is under test, but its code is a benign fixed helper, not arbitrary user algorithm code. NATIVE-JOB-04 does not model malicious Worker behavior or a compromised Controller, Owner, or Observer. The process-wide `PROCESS_DUP_HANDLE` capabilities (Controller's `hOwnerBootstrap` to Owner and `hObserverDupSource` to Observer, Owner's `hObserver`, Owner's F3-only `hWorkerDupSource`, and Observer's second Worker handle) are not claims of isolation against trusted harness processes. Microsoft warns that this right can also duplicate a target process's pseudo handle to obtain maximum access. The raw `PROCESS_ALL_ACCESS` process handles returned by `CreateProcessW` are themselves temporary process-wide `PROCESS_DUP_HANDLE` capabilities; with the raw `THREAD_ALL_ACCESS` thread handles, they must be narrowed/closed before their suspended targets resume. JOB-04 therefore validates only the fixed helper's process-creation, Job-ownership, Owner-termination, and descendant-cleanup behavior; it does not establish resistance to malicious Worker code or production plugin escape attempts. See the JOB-04 contract's trust-boundary limitation.

Controller creates Owner and Observer suspended with their exact restricted launch lists, then resumes Observer alone. Observer performs its in-process baseline audit and publishes a bounded result through its startup-only unnamed record section/event pair; it unmaps its writable view and closes the record-section handle before signaling the one-shot manual-reset event. Controller waits, validates and copies the result, then closes its baseline reader/waiter handles. Only after a valid baseline PASS may Controller use `hObserverDupSource` as the source handle value (with `GetCurrentProcess()` as `hSourceProcessHandle`) and `hOwnerBootstrap` as the target process handle to provision the still-suspended Owner with a non-inheritable Observer process handle limited to `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`. Controller publishes the one-time bootstrap record and resumes Owner only after that setup is validated. Any baseline failure, malformed record, event timeout, or resume result other than exactly 1 prevents Owner from starting and is FAIL/INCONCLUSIVE.
After bootstrap, Controller retains only `hObserverControl` with
`SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION` on Observer; during the
bootstrap call, `hObserverDupSource` is the source handle value and carries
`PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`. The
`DuplicateHandle` source process is the current-process pseudo-handle and the
target process handle is `hOwnerBootstrap`, which carries
`PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE` only.
The separate `hOwnerControl` carries
`PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE` for
termination/wait/query. Because the transferred `PROCESS_DUP_HANDLE` right is
process-wide, Observer's handle table must be
minimal and audited: only enumerated test coordination objects and required
process handles may be present, never the controlling Job, privileged/service
handles, unrelated files/tokens, or secrets. No unrelated handles may be
added while Owner retains this capability.

The JOB-04 contract now defines an explicit Observer handle-table manifest
and a staged Worker handle-table inventory for F3. The audit is an
in-process operation: Observer and Worker audit their own tables, and Owner
also audits its own table wherever the contract relies on Owner-table
minimality. No external process receives PROCESS_DUP_HANDLE merely to audit
another process. The standalone
`p2-native-job-04-handle-audit-contract.md` first tests the candidate audit
mechanism against a controlled self-owned fixture; passing that test does
not by itself validate Observer or Worker integration. The initial Worker handle
is limited and carries no duplication right. Only after Worker has created
and resumed the fixed descendants, all processes have reached HOLD_READY,
transient handles have been closed, and the final Worker table has been
audited does Owner transfer a second Worker handle carrying
`PROCESS_DUP_HANDLE`. This right remains process-wide, so the final Worker
table is restricted to the Worker hold-event handle, the exact child
process handles needed for observation, and the already-signaled one-shot
record-ready event; it is not scoped to one published child handle.
The Controller-to-Owner bootstrap uses two temporary process-wide
capabilities: `hOwnerBootstrap` over Owner as the target process handle and
`hObserverDupSource` over Observer as the source handle value. Controller
closes both immediately after the restricted Observer process handle has
been duplicated into Owner and the bootstrap record has been published, before
Owner resumes or enters F0–F3. The separate `hOwnerControl` termination/wait/
query handle was created directly from the raw Owner process handle and remains
for exact Owner termination and observation; `hObserverControl` remains for
Observer identity and wait only. Owner's process-wide capability over Observer is
closed after the initial receipt acknowledgement in F1/F2; in F3 it is
retained only until the second Worker-handle transfer and complete child-set
acknowledgement, then closed before the F3 fault barrier. Observer's
process-wide capability over Worker exists only after F3 tree-ready and the
final Worker table audit, and is closed immediately after all exact child
handles have been pulled and acknowledged. The five process-wide capability lifetimes (Controller's `hOwnerBootstrap` over Owner, Controller's `hObserverDupSource` over Observer, Owner's `hObserver` over Observer, Owner's F3-only `hWorkerDupSource` over Worker, and Observer's second Worker handle over Worker) and their close/narrow steps are mandatory acceptance conditions. These are the five deliberately retained process-wide capabilities; raw full-access process handles returned by `CreateProcessW` are separate transient setup handles and must be narrowed/closed while targets remain suspended, before resume. The manifest enumerates the permitted
process, event, and directional-section handles and their exact rights;
prohibits ambient/inherited standard-I/O, diagnostic, Job, Service,
privileged, token, unrelated file, directory, network, or secret-bearing
handles; and requires an Observer baseline audit after initialization, a final
Observer audit only after Owner has closed its process-wide
PROCESS_DUP_HANDLE capability and sent a phase-bound closure notification,
a final Worker audit before its tree-ready signal, and Owner self-audits at
the declared quiescent checkpoints. Observer publishes a final-audit
acknowledgement only after its local audit passes; Owner must validate it
before entering F1/F2/F3. The capability-closed notification and final-audit
acknowledgement use pre-created, bounded, directional channels included in
the audited manifests. Any unlisted handle, missing notification, failed
acknowledgement, or unverifiable table is FAIL/INCONCLUSIVE. The standalone
audit helper and the later in-process integration are separate gates. This
remains a design inventory. The JOB-04 contract now specifies unnamed IPC objects, exact restricted `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` launch lists for Owner and Observer, the Owner-to-Worker restricted handoff, and an explicit Owner handle manifest. The per-object owner/DACL manifest now proposes SYSTEM:GA plus OWNER RIGHTS:RC, and specifies the section/event masks and creator verification sequence; JOB-04 requires read-only owner/protected-DACL verification before any recipient handle is duplicated or inherited. Event creation is revised to CreateEventW with explicit security attributes and a temporary EVENT_ALL_ACCESS creator handle. API-by-API reconciliation, the reliable audit mechanism, and source-level enforcement remain required before implementation. `SECTION_MAP_WRITE`/`FILE_MAP_WRITE` provides a read/write-capable view, not a write-only view; directional separation must use distinct writer-owned section objects and read-only reader handles/views. The Observer baseline audit has a trusted-Controller quiescence assumption because Controller temporarily holds `hObserverDupSource`; it does not prove resistance to a compromised Controller. DACLs are defense in depth and are not the per-process isolation boundary for same-SID processes. The OW:RC duplicate-rights restriction remains unproven until native negative tests establish that restricted event/section handles cannot be upgraded through DuplicateHandle; a same-SID process holding PROCESS_DUP_HANDLE over a creator process may still duplicate its broad creator handles.

**Owner Job-handle access decision:** Owner creates the unnamed Job with `CreateJobObjectW(&jobSecurityAttributes, NULL)`, where the `SECURITY_ATTRIBUTES` supplies the accepted explicit per-object descriptor and sets `bInheritHandle=FALSE`. The API returns a non-inheritable handle with `JOB_OBJECT_ALL_ACCESS`. Public documentation does not specify a minimum mask for `PROC_THREAD_ATTRIBUTE_JOB_LIST`; it documents `JOB_OBJECT_ASSIGN_PROCESS` for the separate `AssignProcessToJobObject` API. The baseline therefore retains the documented full-access handle only inside trusted Owner. It is never inherited or duplicated to Worker, Observer, Controller, or any other process. This is a deliberate trusted-Owner exception, not a Worker capability. A future reduced-mask optimization would require a separate version-specific design/test gate but is not required for JOB-04 acceptance.
Controller creates four separate non-inheritable restricted process handles from the full-access `CreateProcessW` results: `hOwnerBootstrap` (`PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`) as the target process handle, `hOwnerControl` (`PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`) for Owner termination/wait, `hObserverDupSource` (`PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`) as the source handle value, and `hObserverControl` (`PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`) for Observer identity/wait. The raw full-access process handles are closed after these restricted duplicates are created while both targets remain suspended. Controller validates Observer identity using `hObserverControl` and calls `DuplicateHandle(GetCurrentProcess(), hObserverDupSource, hOwnerBootstrap, &hObserverInOwner, PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, 0)`; neither process may be reopened by PID. `hOwnerBootstrap` and `hObserverDupSource` are closed after the bootstrap transfer; the separate `hOwnerControl` and `hObserverControl` remain. Controller publishes the resulting target-process handle value in a one-time, fixed-size bootstrap record that Controller alone writes and Owner alone reads. The record binds the attempt and exact Owner/Observer identities.
Before F0–F3, Owner validates the record and confirms that the supplied handle
value resolves to the expected Observer PID and creation time; missing,
stale, malformed, or mismatched state fails closed.

Owner uses only this pre-provisioned handle as the target process handle for `DuplicateHandle` when transferring Worker process handles to Observer. In all phases, Owner creates `hWorker` with `PROCESS_QUERY_LIMITED_INFORMATION + SYNCHRONIZE` from the raw full-access Worker process handle returned by `CreateProcessW`. Only in F3, while Worker remains suspended, Owner also creates `hWorkerDupSource` with `PROCESS_DUP_HANDLE + PROCESS_QUERY_LIMITED_INFORMATION + SYNCHRONIZE` from that same raw process handle; F1/F2 do not create this process-wide capability. Owner closes the raw `PROCESS_ALL_ACCESS` process handle after the required restricted duplicates are created and before membership verification or Worker resume. F1/F2 close the raw `THREAD_ALL_ACCESS` primary-thread handle without duplication; F3 narrows it to a non-inheritable `THREAD_SUSPEND_RESUME` handle and closes the raw original before the single authorized resume. In F3, Owner retains `hWorkerDupSource` until tree-ready and the final Worker handle-table audit, then uses it for the second transfer with the same exact access mask and closes it after the complete-set acknowledgement. This avoids depending on `DuplicateHandle` to grant more access than its source handle; Microsoft's API documentation says that such upgrades are possible in some cases but not all. Each call writes the numeric target-table handle value into
caller-owned `lpTargetHandle` storage; it does not write into the target
process's memory. Owner must explicitly publish each returned Observer-table
handle value in a bounded Owner-writable/Observer-readable transfer record,
with distinct sequence/phase identifiers. Observer validates each exact
handle's PID, creation time, and fixed executable identity and only then
publishes the matching attempt/sequence/phase-bound receipt acknowledgement.
After pulling and validating all child handles, Observer closes the second
Worker handle and acknowledges the complete set; Owner then closes its
pre-provisioned Observer process handle before the F3 fault barrier.
Controller-to-Owner bootstrap likewise publishes the returned Owner-table
handle value in the one-time bootstrap record. For the F3 Observer-pulls-child
path, Observer is the caller and receives the new Observer-table child handle
value in its own caller-side output variable; Worker publishes only its
source child-handle value. A numeric handle value is never treated as valid
in another process's table without this explicit transfer protocol.

The bounded transfer channel has two separate directions and events:
Owner alone writes the target-handle transfer record and signals the
transfer-ready event (Observer has read-only record access and wait-only
event access); Observer alone writes the attempt/sequence/phase-bound receipt
record and signals the acknowledgement event (Owner has read-only record
access and wait-only event access). Each event is pre-created and unnamed. Controller supplies exact restricted handles through the suspended Owner/Observer launch lists; the attribute-list storage and every array passed to `UpdateProcThreadAttribute` remain valid until `DeleteProcThreadAttributeList` is called. Temporary inheritable duplicates stay open until after the corresponding `CreateProcessW` call returns and its attribute list is deleted, then are closed. After launch, each received handle must have inheritance disabled. DACLs are defense in depth, not the separation boundary for same-SID processes. Owner must validate the matching initial acknowledgement before publishing
F1/F2 or calling `ResumeThread`; no checkpoint progression or Worker resume
is allowed without that acknowledgement. Owner closes its temporary Observer
process handle after the initial acknowledgement in F1/F2. In F3, Owner
retains that handle for the later second transfer and closes it only after
the complete child-set acknowledgement, before publishing the F3 barrier.
F1/F2 and the initial F3 Worker handle grant Observer only
`SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`; only the second F3
Worker handle, transferred after tree-ready and the final Worker-table
audit, additionally grants `PROCESS_DUP_HANDLE`. F1/F2 Observer independently
validates Worker identity and absence of the entry marker, but does not
claim to verify that the primary thread remains suspended because no
primary-thread handle is transferred. The suspended condition is supported
by Owner's fixed `CREATE_SUSPENDED`/no-`ResumeThread` source ordering, which
must be verified during source review.

For F3, each fixed child is created suspended with STARTUPINFOEX and an exact two-entry PROC_THREAD_ATTRIBUTE_HANDLE_LIST. For the hold event, Worker creates the unnamed object with a non-inheritable creator handle requesting `SYNCHRONIZE | READ_CONTROL`, duplicates a restricted inheritable child handle with only `SYNCHRONIZE`, and closes the creator handle; no handle with `EVENT_MODIFY_STATE` is created for the hold event. For the readiness event, Worker creates the object with a non-inheritable creator handle requesting `SYNCHRONIZE | EVENT_MODIFY_STATE | READ_CONTROL`, duplicates a non-inheritable `SYNCHRONIZE` source handle for Worker waiting and a restricted inheritable child handle with only `EVENT_MODIFY_STATE`, then closes the creator handle. Those two inheritable handles, and no others, form the explicit handle list. Windows requires listed handles to be inheritable; all other Worker handles remain non-inheritable. Worker calls CreateProcessW with bInheritHandles=TRUE, EXTENDED_STARTUPINFO_PRESENT, and CREATE_SUSPENDED. The explicit list restricts which handles are inherited; the controlling Job handle is never in the list. Child creation is serialized, and Worker makes no concurrent or nested process-creation call while the temporary inheritable handles exist.

Immediately after CreateProcessW returns, Worker calls `DeleteProcThreadAttributeList`, frees the stable attribute-list/handle-array storage, and then closes its two temporary inheritable event duplicates. While the child remains suspended, Worker narrows the raw `PROCESS_ALL_ACCESS` process handle to a non-inheritable `PROCESS_QUERY_LIMITED_INFORMATION + SYNCHRONIZE` handle and the raw `THREAD_ALL_ACCESS` primary-thread handle to a non-inheritable `THREAD_SUSPEND_RESUME` handle, then closes both raw originals. The child retains its own event-handle copies while suspended. If creation fails, Worker closes both duplicates and no child exists. Worker publishes a fixed-format bounded startup argument record containing only the two inherited handle values and attempt/child-slot identity; the child receives no arbitrary command, path, or generic input. Worker retains only its non-inheritable readiness source handle for waiting and a restricted child process handle with SYNCHRONIZE + PROCESS_QUERY_LIMITED_INFORMATION. No child process handle has PROCESS_DUP_HANDLE or PROCESS_TERMINATE. Worker calls ResumeThread exactly once and requires a return value of 1, the expected previous suspend count for CREATE_SUSPENDED. A return of (DWORD)-1, zero, or any other value is FAIL/INCONCLUSIVE; no second resume attempt or protocol continuation is permitted. Worker closes the primary-thread handle immediately after the expected successful return. The child validates the exact startup argument format, attempt/slot identity, and both handle values before application work; it then signals its readiness event and enters the indefinite hold wait. Worker does not directly terminate children; failure follows the fixed Worker exit path so Owner can close the controlling Job handle and contain the tree. No broad-inheritance fallback is allowed.

Every handle in PROC_THREAD_ATTRIBUTE_HANDLE_LIST must be inheritable, and the list must contain exactly the two restricted child event handles. It must not contain a Job, process, thread, mapping, file, token, or coordination handle. Any unlisted inheritable handle, failed attribute-list setup, unexpected list entry, or inability to verify the effective child handle set is FAIL/INCONCLUSIVE. The implementation must verify the inherited handles' object identity and granted access before child application work. Temporary inheritable duplicates remain open through `CreateProcessW` and are closed only after `DeleteProcThreadAttributeList` and attribute-list/handle-array storage cleanup; the next child launch cannot begin until they are closed.

Worker waits for each child readiness signal, then publishes a bounded
Worker-to-Observer record containing attempt/sequence ID, child role/slot,
the local child process-handle value in Worker's table, PID, creation time,
and readiness state. Worker publishes its own `HOLD_READY` record before
entering its hold wait. The child readiness signal and Worker record are
protocol assertions backed by fixed source ordering, not kernel assertions
that a thread is already blocked inside its wait. There must be no application
work or alternate resume/exit path between readiness signaling and the
indefinite hold wait.

After all expected children and Worker itself have reached `HOLD_READY`,
Worker writes the complete `WORKER_TREE_READY` record containing the fixed
child count and all child slots into the Worker-to-Observer section. It then
unmaps its writable record view, closes the record section, and closes all
child-specific event-source handles while retaining its own hold-event
handle. Before signaling record-ready, Worker audits its remaining handle
table. That table must contain only its own `SYNCHRONIZE`-only hold-event
handle, one exact process handle per fixed child with only
`SYNCHRONIZE + PROCESS_QUERY_LIMITED_INFORMATION`, and the Worker-to-Observer
record-ready event with `EVENT_MODIFY_STATE`. No primary-thread, event-source,
acknowledgement, shared-section, standard-I/O, diagnostic, or unrelated
runtime handle may remain. If the audit cannot be completed reliably or
finds an unlisted handle, Worker exits nonzero and the attempt fails closed.
If the audit passes, Worker signals the record-ready event and creates no
further handles; it retains this bounded event handle until its own exit.
Immediately before Owner's second Worker-handle transfer, the remaining table
therefore contains only its own hold-event handle, the restricted child
process handles, and the record-ready event. Observer already holds only
`SYNCHRONIZE` on that event and must not request or retain a duplicate with
modify access; the event is the only additional synchronization object
exposed by the Worker-wide duplication capability.

Observer waits for the Worker-to-Observer record-ready event, which Worker
signals only after its final handle-table audit passes, then consumes the
complete `WORKER_TREE_READY` record and validates its attempt/sequence
identity, fixed child count, slot uniqueness, and field completeness. At this preliminary stage Observer confirms through its initial limited
Worker process handle that Worker itself remains nonsignaled, but does not
claim to have validated child process handles or confirmed child liveness
through child process handles. It writes a `WORKER_TREE_READY_ACK` record
to the existing Observer-to-Owner acknowledgement section and signals the
existing Observer-to-Owner acknowledgement event. Owner validates this
acknowledgement before proceeding.

Only after the preliminary acknowledgement, Owner uses its retained exact
Observer process handle to duplicate a second Worker process handle into
Observer with
`PROCESS_DUP_HANDLE + PROCESS_QUERY_LIMITED_INFORMATION + SYNCHRONIZE`.
Owner explicitly publishes the returned Observer-table handle value in a
distinct bounded transfer record. Observer validates that exact Worker
handle and uses it as the source process for `DuplicateHandle` to pull each
published child process handle from Worker's table. Each destination child
handle is non-inheritable and requests only
`SYNCHRONIZE + PROCESS_QUERY_LIMITED_INFORMATION`. Observer validates every
child handle against the published PID, creation time, and expected fixed
executable identity, and confirms Worker and every child process handle
remain nonsignaled. Observer closes the temporary second Worker handle and
writes an `OBSERVER_TREE_CONFIRMED` complete-set acknowledgement to Owner,
bound to the attempt, sequence, expected child count, and every validated
child slot/identity. Worker retains its child process handles until its own
exit; it has no Observer acknowledgement dependency.

Owner validates the `OBSERVER_TREE_CONFIRMED` acknowledgement, closes its
pre-provisioned Observer process handle, and confirms both temporary
process-wide duplication capabilities are closed. Only then may Owner
publish the F3 checkpoint and block before committing durable `RUNNING`.
Before terminating Owner, Controller requires Observer to confirm through
each exact process handle that Worker and every expected descendant are
still nonsignaled. Controller terminates only the exact Owner process handle
and confirms that same handle becomes signaled. Observer must then confirm
that Worker and every bounded descendant become signaled after the last
controlling Job handle closes. A process already signaled, missing,
ambiguous, or not confirmed within its bound makes the attempt
FAIL/INCONCLUSIVE; it cannot be counted as a Job-close containment result.

The shared control block is directional rather than jointly writable:
Worker-to-Observer records and Observer-to-Owner acknowledgements use
separate sections with one writer per record/slot, fixed state transitions,
interlocked publication/observation, attempt/sequence/slot binding, and
fail-closed handling of partial, stale, duplicate, malformed, or conflicting
records. After launch, event and section handles are non-inheritable and use explicitly documented least-privilege access masks; no broad shared read/write mapping or convenience rights are permitted. The Controller-created unnamed IPC objects are delivered only through exact restricted handle lists. DACLs are defense in depth and cannot distinguish Owner from Observer when they share a SID. The revised OWNER RIGHTS:READ_CONTROL policy and CreateEventW creation sequence require exact-build native validation, including negative DuplicateHandle access-escalation tests, before implementation. Exact section rights, mapping-view rights, event rights, record layout, and memory-ordering operations must be fixed before implementation. If directional access cannot be enforced and verified, the
attempt fails closed.

Unconfirmed Owner termination, failed or mismatched child-handle transfer,
unconfirmed pre-termination liveness or post-termination process exit, or
any timeout is FAIL/INCONCLUSIVE; preserve resources and block retry.
Duplicate-Worker prevention by durable recovery is outside this test's proof
boundary and remains a NATIVE-RECOVERY responsibility.

The Controller-created F3 Worker hold event is passed to Owner and then Worker with `SYNCHRONIZE` only. Controller creates the hold event with a creator handle requesting only `SYNCHRONIZE | READ_CONTROL`, then closes that creator handle after provisioning the restricted wait-only handles; no handle with `EVENT_MODIFY_STATE` is created for this hold event, so it remains nonsignaled and the last Job-handle close is the only Worker release mechanism. For each fixed child, Worker creates the hold event with a non-inheritable creator handle requesting only `SYNCHRONIZE | READ_CONTROL`, duplicates the restricted inheritable child handle with only `SYNCHRONIZE`, and closes the creator handle; no handle with `EVENT_MODIFY_STATE` is created for that hold event, and no participant can signal it.

F4 remains exploratory only. It includes both the process-creation return-to-publication gap and the remote-handle duplication-to-publication/acknowledgement gap. If duplication inserts a Worker handle into Observer but Owner dies before publishing its numeric target-table value, the handle is untracked: never guess its value, enumerate handles, reopen by PID, or terminate Observer to clear it while Worker fate is unresolved. Preserve all processes/resources/evidence, block retry and cleanup, and require a separately designed and approved independent reconciliation mechanism. Stress results cannot establish all kernel interleavings or close either gap. Even a PASS at F0–F3 does not prove
production Service safety or eliminate this architectural limitation.

#### NATIVE-JOB-04-HANDLE-AUDIT-01 — effective handle-table audit feasibility

The detailed standalone test contract is
`p2-native-job-04-handle-audit-contract.md`. It defines the bounded fixture,
candidate APIs, exact per-handle checks, quiescence, evidence, and
PASS/FAIL/INCONCLUSIVE criteria.


**Question:** Can the standalone helper reliably audit its own deliberately constructed handle table on the reference Windows 10 Pro build 19045—including numeric handle values, object type/identity, exact granted access, and inheritance state—and can the same reviewed module later be integrated and invoked in-process by Owner, Observer, and Worker against their respective exact manifests? The standalone fixture does not remotely inspect Worker or Observer and does not by itself prove their integration.

**Required investigation:**
- Compare the observed tables against deliberately constructed, fixed inventories containing known process, event, section/mapping, and synchronization handles.
- Determine whether a supported, documented API can establish every required property. GetProcessHandleCount is not sufficient because a count cannot establish handle identity, object type, granted access, or inheritance state.
- If a candidate depends on an undocumented/native query API, identify the exact API and information class, review its documented support status and known limitations, and validate it only for the exact reference build. Do not infer cross-version compatibility.
- Cross-check the audit output against the helper's source-level handle-creation/close inventory and controlled known-handle fixtures. A count-only match or source review alone is not an effective-table audit.
- Record access denied, unsupported information class, inconsistent snapshots, races, unknown handles, or inability to determine an access mask as FAIL/INCONCLUSIVE. Do not close unknown handles or weaken the manifest.

**Acceptance:** The selected method reliably identifies every handle and verifies the exact properties required by the standalone fixture on the tested build. If that gate passes, separate integration tests must show that Owner, Observer, and Worker invoke the same module at the exact declared quiescent points and match the Owner, Observer, and Worker manifests in `p2-native-job-04-contract.md`. The fixture PASS alone does not establish those integrations. If no method can do so, the minimal-table property is unproven and JOB-04 cannot pass; redesign the capability boundary rather than substituting GetProcessHandleCount or an assumed undocumented behavior.

**Authorization boundary:** This is a test-plan definition only. It does not authorize implementation, portable tests, compilation, native execution, or cleanup. Each later stage requires its own explicit approval for the exact source, commands, expected effects, and evidence-retention procedure.
#### NATIVE-JOB-04-HANDLE-AUDIT-01 — effective handle-table audit feasibility

The detailed standalone audit-method feasibility test is specified in
`p2-native-job-04-handle-audit-contract.md`. It validates the exact
source-handle access-mask and object-identity method against controlled
self-owned fixtures. It does not authorize implementation or execution.

### 4.5 NATIVE-JOB-04-DUPHANDLE-01 — restricted-handle duplication feasibility

The detailed bounded test design is specified in
`p2-native-job-04-duplicatehandle-contract.md`. It tests the proposed
protected DACL independently for unnamed Event and Section objects, in two
separate paths:

**Source-review update (2026-12-10):** The helper now uses explicit NTSTATUS
classification for system-handle snapshot retries, strict returned-length and
entry-count bounds, in-buffer validation of the NtQueryObject type-name
string, native-query failure diagnostics, a read-only exact-executable
duplicate-instance check, and a fail-stop wait that retains the Controller's
exact process handle when exit remains uncertain. The earlier user-reported
11-test result at commit `ec734e2` predates these changes; the current
revision must be retested. The complete exact-table inventory, unexpected
handle rejection, pre/post consistency, external branch/source/binary hash
verification, and complete failure-evidence review remain open blockers.


1. **Required provisioning:** Creator uses the broad handle returned by
   `CreateEventW` or `CreateFileMappingW` to duplicate exactly
   `SYNCHRONIZE` (Event) or `SECTION_MAP_READ` (Section) into a suspended
   Recipient. The actual target access mask is independently inspected, and
   the recipient proves the capability with a successful zero-time Event wait
   (`WAIT_TIMEOUT` for the nonsignaled Event) or a successful read-only
   Section view. If the proposed `OW:RC` DACL prevents this required
   provisioning, the corresponding object design FAILS.
2. **Recipient self-upgrade attempt:** after Creator's broad object handle is
   closed and Creator has exited, Recipient duplicates its restricted handle
   into its own process while requesting forbidden rights. No hostile
   cross-process process-handle capability is introduced.

The test independently inspects actual granted access, verifies object
identity, and attempts only the corresponding disposable operation
(`SetEvent` or `MapViewOfFile(FILE_MAP_WRITE)`). Same-access duplicate
cases provide controls. Event and Section results are classified separately;
one object type cannot stand in for the other.

A successful `DuplicateHandle` return is not by itself a security failure or
proof of success: the actual granted mask and operation result determine the
outcome. Any required provisioning denial, unexpected delivered mask,
positive-capability failure, forbidden right actually granted, successful
forbidden operation, descriptor mismatch, retained Creator broad handle,
unexpected handle, or unverified process exit blocks acceptance. The test
does not address a separate hostile process that obtains
`PROCESS_DUP_HANDLE` over Creator; that remains an explicit
production-security limitation.

**Implementation checkpoint (2026-12-10):** the fixed helper source
`tests/native/windows_job04_duplicatehandle_probe.c` and static source-contract
tests `tests/test_algorithm_api_job04_duplicatehandle.py` have been added after
separate approval. The user reported 21 passing tests at commit `9f470b5`. A
subsequent source review found and corrected malformed C escapes in the two
Recipient evidence-path strings and added a dedicated 22nd test; the corrected
22-test suite has not yet been run locally. The source has not been compiled or
executed. The known gaps listed in §10 of
`p2-native-job-04-duplicatehandle-contract.md` remain blockers for compile
approval, including the incomplete full-table audit integration and external
preflight/hash requirements.

**Authorization boundary:** implementation and static-test authoring only are
authorized in this increment. Portable test execution is pending the user's
local run. Compile/link, native execution, ACL changes, and cleanup each
require their own separate review and explicit approval.

## 5. SQLite durability and recovery tests

### 5.1 NATIVE-SQLITE-01 — Process termination and transaction boundaries

Use a disposable local NTFS directory with a strict size bound. Record SQLite library version, compile options, database mode, and the effective values of `journal_mode`, `synchronous`, `foreign_keys`, and any relevant busy/locking configuration.
Test at minimum:
1. Create and commit a baseline database/schema.
2. Begin a transaction that inserts a Run intent and request-dedup record atomically.
3. Terminate the writer process before COMMIT.
4. Reopen from a separate process and verify the transaction is absent while the baseline remains intact.
5. Repeat with termination immediately after COMMIT returns.
6. Repeat with a committed resource intent and a simulated external side effect not yet marked complete.
7. Reopen and verify recovery sees the intent and reconciles the external disposable resource instead of replaying the side effect blindly.
8. Run SQLite integrity/schema checks and compare the logical record set with the expected transaction outcomes.

**Acceptance:**
- No partially committed logical transaction is exposed.
- A transaction whose COMMIT returned success is present after process termination and reopen on the tested configuration.
- An intent without a completion record remains recoverable and is not interpreted as “the side effect did not happen.”
- Corrupt/unsupported state fails closed; the test never deletes and recreates the database automatically.

Process termination is not a power-loss test. It tests process-crash recovery only.

### 5.2 NATIVE-SQLITE-02 — I/O failure and WAL behavior

First establish the chosen mode in a disposable test harness. If WAL is selected, all database, `-wal`, and `-shm` files must remain within the protected disposable directory and be included in size/accounting checks.

Test:
- write failure or disk-full during a transaction;
- flush/sync error surfaced by the storage layer or a controlled SQLite VFS fault injector;
- checkpoint failure;
- process termination with uncheckpointed WAL content;
- reopen/recovery after each injected failure;
- bounded growth and behavior at the configured maximum database/WAL size.

**Acceptance:**
- A failed write/flush is never reported as a successful durable state transition.
- SQLite returns an observable failure and the Service does not advance the resource step to VERIFIED.
- Reopen either recovers a consistent database or produces an explicit fail-closed error.
- No automatic reset, silent journal recreation, or deletion of unresolved records occurs.

A true sudden power-loss test is distinct from process termination and software fault injection. It may require physical power interruption or specialized storage fault equipment. It is **out of scope** for this initial non-elevated protocol and requires a separate proposal and explicit approval. A VM power-off test, if later proposed, must clearly state that it tests the virtualized storage stack, not necessarily the user's physical disk/controller behavior.

### 5.3 SQLite acceptance is not a hardware guarantee

Even `synchronous=FULL` depends on the operating system, filesystem, storage driver, controller, and device honoring flush requests. A passing test on one NTFS volume does not establish power-loss durability across all supported hardware. Release claims must be limited to tested configurations and documented storage assumptions.

## 6. Resource reconciliation tests

Use only test-created resources with a dedicated prefix/namespace and a test manifest. Never enumerate or delete arbitrary local accounts, volumes, mount points, quotas, directories, or processes.

For each resource type supported by the test harness, exercise:
1. durable intent written, resource absent;
2. durable intent written, resource created but completion not written;
3. resource exists with exact expected identity and configuration;
4. resource exists but ownership/configuration conflicts;
5. resource is inaccessible or cannot be identified uniquely;
6. cleanup intent written, resource still present;
7. resource removed but cleanup completion not written.

**Acceptance:**
- Exact known resources are independently verified and reconciled.
- Positively established absence may permit retry under the same logical operation ID.
- Conflicting, inaccessible, partially created, or ambiguous resources become UNRESOLVED and remain untouched.
- Unknown resources are never deleted based only on naming convention.
- Unresolved allocations remain reserved against aggregate capacity.
- A restart/retry cannot create a duplicate identity, storage allocation, quota, snapshot, or Worker.

The first implementation should use a small resource adapter and deterministic fault injection. It must not provision actual Windows local accounts, attach VHDX, or configure NTFS quotas in this stage.

## 7. Execution order and stop conditions

Recommended order:
1. Implement and unit-test the fixed native test harness only.
2. Run focused non-native tests and static checks.
3. Run NATIVE-JOB-01.
4. If it passes, run NATIVE-JOB-02 and NATIVE-JOB-03.
5. If those pass, run NATIVE-JOB-04 with bounded fault injection.
6. Run SQLite process-crash tests, then controlled I/O-fault tests.
7. Run resource-reconciliation tests.
8. Review evidence and decide whether the architecture remains viable.

Stop immediately if:
- a process executes before verified Job membership;
- any child/descendant survives a last-handle-close test;
- a Job handle is inherited or duplicated unexpectedly;
- an uncontained or unidentified process remains;
- any database operation reports success despite an injected failure;
- recovery proposes deleting or recreating an ambiguous resource;
- a test requires elevation, machine configuration, a real account, real volume, real quota, or production state;
- cleanup cannot be independently confirmed.

A failed test does not authorize weakening the accepted security requirements. It triggers redesign or an explicit decision to abandon the candidate architecture.


## 7.1 T8.3-B initial harness implementation

The first implementation increment is deliberately limited to **NATIVE-JOB-01**:

- `tests/native/windows_job_probe.c` is a fixed Win32 C executable. It creates a disposable Job with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, configures `PROC_THREAD_ATTRIBUTE_JOB_LIST`, and starts its own fixed marker-only child with `CREATE_SUSPENDED`.
- Before calling `ResumeThread`, it independently checks `IsProcessInJob` against the intended Job handle. A failed or false check terminates the test path; there is no post-creation assignment fallback.
- The Job handle is non-inheritable, and process handle inheritance is disabled with `bInheritHandles=FALSE`. This helper has no report channel and therefore needs no inherited handles or explicit handle list. A future test that needs a report channel must define a separate explicit handle list and review it independently. The child accepts no executable path, file path, script, command, or arbitrary payload. It writes one fixed marker under the current temporary directory, using its own PID in the filename.
- The wait is bounded to 10 seconds. The helper deletes its marker only after a successful complete probe; failed evidence is not silently removed.
- All three generated paths/command-line strings use `StringCchPrintfW` with the destination array capacity; truncation or formatting failure stops the probe before process execution (or enters failure cleanup after process creation).
- Failure cleanup requests Job termination, waits for the process, attempts direct termination if needed, and closes the final Job handle as a further kill-on-close measure. A failed Job-handle close does not clear the stored handle; the final cleanup path retries it.
- Every cleanup failure (termination, wait, handle close, or heap release) forces a nonzero result. Process exit is checked again after the final Job-handle close and before the process handle is released. If exit remains unconfirmed, the helper reports a fatal condition and preserves marker evidence; it does not claim cleanup succeeded.
- Marker verification also treats a marker-file close failure as a failed probe. The marker is deleted only when the entire probe and cleanup path succeeds; a residual marker after failure is intentional evidence and must be inspected before manual cleanup.
- The ordinary process creation call disables handle inheritance; the Job handle is explicitly non-inheritable. Neither breakaway flag nor `CREATE_BREAKAWAY_FROM_JOB` is used.
- Build requires the Microsoft C compiler from a Visual Studio Developer Command Prompt. No build or native execution is performed by ordinary pytest.

Non-native source-contract tests are in `tests/test_algorithm_api_sandbox_native_harness.py`. They inspect the fixed helper source and assert the ordering of Job-list configuration, suspended process creation, pre-resume membership verification, and resume; they also check bounded failure cleanup, success-only marker deletion, the single success transition, Job-handle nulling after successful close, and absence of breakaway configuration. These checks are source-level regression guards only: they do not execute C control flow, inject Win32 API failures, or prove that the Windows APIs work on a real host.

**Not implemented in this increment:** NATIVE-JOB-02, NATIVE-JOB-03, NATIVE-JOB-04, NATIVE-SQLITE-01, NATIVE-SQLITE-02, and NATIVE-RECOVERY-01. At the time this initial harness increment was written, native execution had not occurred. The later NATIVE-JOB-01 result is recorded in §7.3. This helper does not establish last-handle-close descendant termination, independent observer behavior, crash-window behavior, SQLite durability, or resource reconciliation.

The fixed C helper is test infrastructure only. It does not modify `windows_process.py`, does not change the production launch path, and does not authorize or start a production Worker.

## 7.2 T8.3-C — NATIVE-JOB-01 execution procedure (executed once; retained for audit)

This section is the exact proposed procedure for the first native run only. It is limited to the implemented fixed NATIVE-JOB-01 helper. It does not execute NATIVE-JOB-02/03/04, SQLite tests, recovery tests, quota tests, a Service, or a production Worker.

**Authorization/evidence state:** the user separately approved Phase A, Phase B, and one Phase C execution after reviewing the exact artifacts. The single execution and its result are recorded in §7.3. This approval does not extend to any other native test.

### Scope and expected effects

- Run only in the existing non-elevated Windows 10 Pro 22H2 build 19045 session. No elevation, privilege enabling, account changes, Service installation, or machine-wide configuration.
- Require an existing Visual Studio Developer Command Prompt with `cl.exe` available. Do not install components or modify PATH/system settings. If unavailable, stop.
- Compile only `tests/native/windows_job_probe.c`. Place the executable and object file in a new, uniquely named directory under the effective Windows temp directory returned by `[System.IO.Path]::GetTempPath()`; compilation does not modify repository files.
- If execution is later authorized, the helper creates one unnamed disposable Job Object, configures `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, creates one copy of itself as a suspended child using `PROC_THREAD_ATTRIBUTE_JOB_LIST`, verifies `IsProcessInJob` before resuming the child, and waits at most 10 seconds.
- The resumed child writes one fixed UTF-16 marker named `WDS-fixed-job-probe-<child PID>.txt` under `GetTempPathW`, flushes/closes it, and exits. The parent validates the exact contents. A completely successful run deletes the marker; a failed run preserves evidence.
- No shell, Python interpreter, plugin, user algorithm, network operation, arbitrary command, caller-supplied path, persistent account, registry setting, ACL change, quota/volume change, or Windows Service is involved.
- The probe uses the invoking user's existing token. It does not request elevation or enable privileges. The Job handle is not inherited or passed to the child.
- Incompatible parent Job restrictions, unsupported attributes, or denied process creation are blockers. There is no weaker-containment fallback.

### Phase A — read-only preflight

Run from the repository root in the existing non-elevated PowerShell session. These commands inspect state only; they do not compile or execute the helper:

~~~powershell
$ErrorActionPreference = 'Stop'

$repo = (Get-Location).Path
$source = Join-Path $repo 'tests\native\windows_job_probe.c'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
    throw "Expected source file not found: $source"
}

Write-Output '--- OS ---'
Get-CimInstance Win32_OperatingSystem |
    Select-Object Caption, Version, BuildNumber, OSArchitecture

Write-Output '--- Current identity and elevation ---'
whoami.exe
whoami.exe /groups
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'This PowerShell session is elevated; stop. Do not continue as Administrator.'
}
Write-Output '--- Effective Windows temp path and filesystem ---'
$nativeTemp = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
$tempRoot = [System.IO.Path]::GetPathRoot($nativeTemp)
$drive = [System.IO.DriveInfo]::new($tempRoot)
Write-Output "Effective temp path=$nativeTemp"
Write-Output "Temp drive=$($drive.Name); type=$($drive.DriveType); filesystem=$($drive.DriveFormat)"
if (-not $drive.IsReady -or $drive.DriveType -ne [System.IO.DriveType]::Fixed -or $drive.DriveFormat -ne 'NTFS') {
    throw 'Effective Windows temp path must be on a ready, fixed, NTFS volume; stop.'
}

Write-Output '--- Compiler availability ---'
$compiler = Get-Command cl.exe -ErrorAction Stop
Write-Output $compiler.Source
& $compiler.Source /Bv
if ($LASTEXITCODE -ne 0) {
    throw "Compiler version query failed with exit code $LASTEXITCODE"
}
~~~

**Preflight stop conditions:** source missing; OS/build differs from the reference host; PowerShell is elevated; TEMP is not on a local drive; TEMP volume is not NTFS; filesystem cannot be established; or `cl.exe` is unavailable. Do not install tools, elevate, change TEMP, or choose another storage location to work around a stop condition. Report the output for review.

### Phase B — compile only (completed under separate explicit approval)

The following is the compile command used. It directed all compiler outputs to a unique directory under the effective Windows temp path and did not launch the executable.

~~~powershell
$ErrorActionPreference = 'Stop'

$repo = (Get-Location).Path
$source = Join-Path $repo 'tests\native\windows_job_probe.c'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
    throw "Expected source file not found: $source"
}

$compiler = Get-Command cl.exe -ErrorAction Stop
$nativeTemp = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
$runId = [guid]::NewGuid().ToString('N')
$workDir = Join-Path $nativeTemp "WDS-P2-NATIVE-JOB01-$runId"
New-Item -ItemType Directory -Path $workDir | Out-Null

$exe = Join-Path $workDir 'windows_job_probe.exe'
$obj = Join-Path $workDir 'windows_job_probe.obj'

Push-Location $workDir
try {
& $compiler.Source /nologo /W4 /WX /DUNICODE /D_UNICODE /TC "/Fo$obj" "/Fe$exe" $source
    if ($LASTEXITCODE -ne 0) {
        throw "Native helper compilation failed with exit code $LASTEXITCODE. Preserve $workDir for review."
    }
}
finally {
    Pop-Location
}

if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw "Compiler returned success but executable is missing. Preserve $workDir."
}

Write-Output "WORK_DIR=$workDir"
Write-Output "EXE=$exe"
Get-FileHash -Algorithm SHA256 -LiteralPath $source
Get-FileHash -Algorithm SHA256 -LiteralPath $exe
~~~

Compilation is a separate gate from execution. A warning promoted to an error by `/WX`, a compiler/linker failure, or a missing output is a stop. Do not weaken flags or alter the C source during the run. Preserve the work directory and report compiler output. Record source and executable SHA-256 values.

### Phase C — execute once (completed under separate explicit approval)

The following exact execution was approved and performed once. The repository commit, source hash, executable hash, non-elevated session check, output, and exit code were verified/reported. No retry was performed.

~~~powershell
$ErrorActionPreference = 'Stop'

# Set this to the exact EXE path printed by the approved Phase B.
$exe = 'REPLACE_WITH_EXACT_REVIEWED_EXE_PATH'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw "Reviewed executable not found: $exe"
}

Write-Output "EXECUTABLE=$exe"
Get-FileHash -Algorithm SHA256 -LiteralPath $exe

# One invocation only. Do not automatically retry on any nonzero result.
$output = & $exe 2>&1
$probeExitCode = $LASTEXITCODE
$output | ForEach-Object { Write-Output $_ }
Write-Output "PROBE_EXIT_CODE=$probeExitCode"

if ($probeExitCode -ne 0) {
    Write-Warning "Probe failed or cleanup was not fully confirmed. Preserve the complete work directory and marker evidence. Do not retry or delete anything."
} else {
    Write-Output 'Probe returned success. Preserve the work directory until evidence review.'
}
~~~

Expected successful output includes:
- `PASS: IsProcessInJob=TRUE while primary thread is suspended`
- `PASS: fixed child ran only after Job membership verification`
- `PROBE_EXIT_CODE=0`

A nonzero exit code, timeout, missing marker, Win32 error, unexpected output, or uncertain cleanup is failed/inconclusive. Exit code 3 or any fatal cleanup message means process exit/cleanup was not fully confirmed: do not retry, kill unrelated processes, or remove the work directory. Preserve evidence and stop. Do not use `Stop-Process` or Task Manager as routine cleanup; the helper's failure path is part of the test.

### Phase D — evidence and cleanup

After the single invocation, report:
- exact repository commit (`git rev-parse HEAD`) and source SHA-256;
- OS/build/architecture, TEMP filesystem, compiler version, and executable SHA-256;
- complete compiler output and probe output/exit code;
- whether the marker was created and whether it remains;
- any timeout, Win32 error, or cleanup warning.

Do not share account names, raw user SID, access tokens, passwords, or unrelated local paths. Redact identity output while retaining whether the session was elevated and relevant token/integrity facts.

Keep the unique work directory until output review. Only after exit code 0 and explicit confirmation that no process from that exact executable remains may that exact directory be removed. On nonzero result or uncertain process state, preserve the directory and marker evidence; cleanup requires separate review. Never use wildcard deletion.

### What this one run can and cannot establish

A pass is evidence only that this fixed helper, on this exact Windows build and process environment, created its child suspended with the specified Job-list attribute, observed Job membership before resume, and completed the marker round trip. It does not establish:
- last-Job-handle-close termination of a child/grandchild tree (NATIVE-JOB-02);
- resistance to arbitrary handle duplication or all breakaway paths (NATIVE-JOB-03);
- Service crash/recovery behavior or every process-creation crash interleaving (NATIVE-JOB-04);
- SQLite durability, I/O-failure behavior, resource reconciliation, or hard quota enforcement;
- production Worker/Service safety or Windows support beyond the exact tested configuration.

A passing result changes only NATIVE-JOB-01's evidence status after review. It does not authorize the next native test or any production component.

### 7.3 T8.3-C — NATIVE-JOB-01 execution evidence (2026-12-08)

**Result: PASS — limited to the exact helper and host configuration below.**

| Evidence item | Observed value |
|---|---|
| Repository branch | `work/p2-windows-sandbox` |
| Repository commit | `b9d6ff15d317ad1502755190790f6e1c7ec1a61e` |
| Source | `tests/native/windows_job_probe.c` |
| Source SHA-256 | `0B052AD0941AB8C3BB5963C9800CAC1B38C283B0C771B86EA7820C850C33D7BF` |
| Compiler | MSVC 19.44.35228, HostX64/x64, Visual Studio 2022 Build Tools 14.44.35207 |
| Compilation | Successful with `/W4 /WX`; no warning or error reported |
| Executable SHA-256 | `933D78E919EB869FF4652C455070A24A6DDE1675B9C6A0598B159439D92CDB40` |
| Host | Windows 10 Pro 22H2, build 19045, x64 |
| Effective temp storage | User TEMP on fixed local `C:` NTFS volume |
| Session | Non-elevated PowerShell session confirmed immediately before execution |
| Job membership | `IsProcessInJob=TRUE` while primary thread was suspended |
| Resume ordering | Fixed child ran only after Job membership verification |
| Probe exit code | `0` |
| Post-run process check | No process with the exact executable path found |
| Marker check | No `WDS-fixed-job-probe-*.txt` marker remained in effective TEMP |
| Work directory | Retained; contained only `windows_job_probe.exe` and `windows_job_probe.obj` at inspection |

**Observed probe output:**

~~~text
PASS: IsProcessInJob=TRUE while primary thread is suspended
PASS: fixed child ran only after Job membership verification
PROBE_EXIT_CODE=0
~~~

The post-run source inspection found marker creation using the child PID and deletion guarded by `result == 0`. The observed absence of a matching marker, together with exit code 0 and no remaining process at the exact executable path, is consistent with the helper's successful cleanup path. The process query is a point-in-time observation, not a proof about all possible process trees or future executions.

**Interpretation and limits:** This is a successful native feasibility result for NATIVE-JOB-01 on the exact Windows 10 Pro 22H2 build 19045 x64 host and the recorded helper/compiler hashes. It supports the tested `PROC_THREAD_ATTRIBUTE_JOB_LIST` + suspended creation + pre-resume membership-check path. It does not establish NATIVE-JOB-02/03/04, SQLite durability, recovery, hard quota enforcement, cross-version support, or production Service/Worker safety.

**Cleanup:** The unique work directory was intentionally retained pending separate review/authorization. No cleanup command was run.

### 7.4 NATIVE-JOB-02 harness design and implementation (native execution not authorized)

**Status:** design and implementation approved; portable source-contract tests pass (27 passed); compile/link completed successfully for the source hash recorded below. NATIVE-JOB-02 native behavior remains NOT TESTED. Compile-only approval did not authorize native execution.

#### Preserve the NATIVE-JOB-01 evidence

Do not modify or rebuild `tests/native/windows_job_probe.c` for this test. Add a separate fixed source file, proposed path `tests/native/windows_job_tree_probe.c`, so the already-reviewed NATIVE-JOB-01 source and executable hashes remain auditable and unchanged.

The new executable must remain a repository-authored, fixed benign test program. It must not accept arbitrary executable paths, shell commands, scripts, plugin source, environment overrides, or caller-selected process arguments beyond a generated test correlation ID. It must not launch Python, a shell, or any production component.

#### Process roles and bounded topology

Use one executable with explicit internal modes, each accepting only a generated per-test correlation ID:

- **Owner:** creates and configures the disposable Job; launches the observer outside that Job; launches the root process suspended and atomically assigned through `PROC_THREAD_ATTRIBUTE_JOB_LIST`; verifies the tree; closes its sole Job handle; and collects the observer result.
- **Observer:** runs outside the test Job. It receives no Job handle and opens only synchronization handles for the three expected tree processes. It waits for those process handles after the owner closes the Job handle and writes a bounded result report.
- **Root, child, grandchild:** three fixed modes forming exactly one process chain. Root creates child, and child creates grandchild, using ordinary `CreateProcessW` calls with handle inheritance disabled and no breakaway flags. Each publishes its own PID and then waits on a per-test named event that the owner never signals during the successful path. They therefore remain alive until Job close terminates them.

The observer should be launched before the test Job is created. The owner must independently verify that the observer is not a member of the test Job. The root must be created suspended with the preconfigured Job list, and its membership must be verified before resume, reusing the NATIVE-JOB-01 creation invariant.

#### Coordination and proof of the last-handle condition

- Generate an unpredictable per-test correlation ID and create a unique directory under the effective user TEMP path. All PID records and the observer report must be created with exclusive-create semantics, fixed names, bounded contents, and no caller-supplied paths.
- Use per-test named synchronization events derived from the correlation ID. The observer and tree processes open only the specific events they need; no Job handle is placed in an event, command line, environment variable, file, or IPC message.
- Each tree process writes one fixed-format PID record and signals its readiness event only after it is fully initialized and waiting. The owner waits for all three readiness signals and opens process handles for all three exact PIDs.
- Before closing the Job, the owner independently verifies `IsProcessInJob` for root, child, and grandchild against the intended Job. It also queries `JobObjectBasicAccountingInformation` and requires exactly three active processes in the test Job. The observer must be confirmed outside the test Job.
- The observer reads the three PID records, opens and retains only `SYNCHRONIZE` process handles for those PIDs, and signals an observer-ready event only after all three handles are open. The owner waits for this acknowledgement before closing the Job.
- Create the Job handle as non-inheritable. Every process creation in this harness uses `bInheritHandles=FALSE`; no code path duplicates the Job handle, and no child or observer receives it. The owner is the sole process that ever owns the Job handle. This is a structural property of the fixed harness, not a claim that the test proves resistance to arbitrary malicious handle duplication.
- The owner calls `CloseHandle` on its sole Job handle and records the successful return before waiting for the observer. The owner may remain alive only to collect the observer's report; it must not retain or reacquire any Job handle. This makes the tested trigger the last-handle close, not owner-process exit.
- The observer waits, with a fixed timeout, until all three retained process handles are signaled. It reports each result independently. It must not attempt to query Job accounting after the last Job handle has closed, because it deliberately has no Job handle.

#### Acceptance and failure handling

A pass requires all of the following on the exact tested host:
1. The observer is outside the test Job.
2. Exactly three processes are observed active in the Job before closure; each of their process handles is independently verified as belonging to the expected Job.
3. The observer has opened and retained synchronization handles for all three expected processes before the owner closes its sole Job handle.
4. The owner's `CloseHandle(job)` succeeds.
5. The observer independently reports all three process handles signaled within the fixed timeout.
6. The observer itself exits and its complete report is readable and internally consistent.

A timeout, missing PID record, process that exits before the close trigger, unexpected active-process count, failed process open, failed Job close, observer failure, or any ambiguous state is FAIL/INCONCLUSIVE. Do not convert it into a pass based only on the owner's exit or on a process-list snapshot.

For failure cleanup, retain process handles to the exact three known tree processes. If a process survives the tested Job close, record the NATIVE-JOB-02 failure first, then use only those exact process handles for bounded emergency termination and wait confirmation. Do not hide the primary failure, retry the test, enumerate or terminate unrelated processes, or delete evidence. If exact-process cleanup cannot be confirmed, preserve all evidence and stop.

The successful path must not signal the tree's release event; Job termination is the only expected reason those three blocked processes exit. All waits must be bounded. A proposed initial bound is 10 seconds per coordination/wait phase, subject to code review before implementation.

#### Expected side effects and exclusions

If separately approved for implementation and later execution, this test would:
- compile one new fixed C source into a new unique directory under the existing effective user TEMP path;
- create one unnamed disposable Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`;
- create one observer process outside that Job and exactly three fixed test processes inside it;
- create a small fixed set of uniquely named local synchronization events and PID/report files under that unique TEMP directory;
- consume a bounded number of process handles and five processes total (owner, observer, root, child, and grandchild), with exactly three contained in the test Job, plus a small bounded amount of temporary storage;
- make no account, Service, registry, ACL, quota, volume, firewall, privilege, or machine-wide configuration changes.

The test must stop if the effective TEMP location is not the already-reviewed fixed local NTFS volume, the session is elevated, the OS/build differs from the approved host, or any prerequisite requires elevation or persistent machine changes. No cleanup is automatic. The work directory and any failure report remain until evidence review and separate cleanup approval.

This test does not prove arbitrary malicious handle-duplication resistance, every possible breakaway/escape technique, Service crash behavior, NATIVE-JOB-03/04, SQLite durability, quota enforcement, or production Worker safety. It is one narrow native feasibility test for last-Job-handle-close termination of this fixed three-process tree on the exact tested Windows configuration.

#### Implementation record — review pending

The approved design has been implemented in a separate fixed source file, `tests/native/windows_job_tree_probe.c`. The NATIVE-JOB-01 helper remains unchanged.

The implementation contains:
- one Owner mode, one Observer mode, and fixed Root/Child/Grandchild modes selected only by internal arguments and a generated GUID correlation ID;
- one unnamed Job configured with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`;
- Observer creation before the test Job and an explicit check that Observer is outside that Job;
- suspended Root creation with `PROC_THREAD_ATTRIBUTE_JOB_LIST`, followed by an `IsProcessInJob` check before resume;
- a fixed three-process chain, per-run named readiness/coordination events, exclusive-create PID records, and a fixed observer report;
- Owner-side verification of all three process memberships and exactly three active Job processes;
- Observer-side `OpenProcess(SYNCHRONIZE)` handles retained before the Owner closes its sole Job handle;
- bounded independent wait for all three process handles and report validation;
- failure cleanup restricted to the exact process handles opened by the Owner, with the Job used for bounded tree termination if it has not yet been closed;
- retention of the run directory and evidence on both success and failure; no automatic file or directory deletion.

Portable static source-contract tests were added to `tests/test_algorithm_api_sandbox_native_harness.py`. These tests inspect source text only; they do not compile or execute the C program and do not establish native behavior.

**Completed:** user-side portable source-contract tests passed (27 passed); compile/link completed successfully as recorded in §7.5. **Not performed:** native execution or cleanup. Native execution remains a separate gate requiring explicit user approval after source review, exact preflight, one-shot execution procedure, expected outputs, and cleanup boundaries are reviewed.

#### Required review gates before compile or native execution
Before native execution, review the complete source, exact Windows APIs/rights/flags, event and PID-file format, command-line construction, process and handle ownership, failure cleanup, timeouts, static source guards, portable test coverage, exact preflight command, one-shot execution command, expected outputs, and cleanup procedure. Preserve NATIVE-JOB-01 unchanged. Compile-only approval and native execution approval are separate; approval of the design, implementation, or compilation authorizes neither native execution nor production use.

## 8. Evidence format

Each native test report must include:
- test ID and exact test command;
- repository commit and test harness version;
- Windows edition, release, build, architecture;
- filesystem and volume type for disposable storage;
- effective user SID redacted to a stable non-identifying label, token type, integrity level, and relevant enabled/disabled privileges;
- API names, flags, attribute values, return values, and Win32 errors;
- process/Job observations and independent wait results;
- SQLite version, compile options, effective PRAGMA values, integrity result, and expected-vs-observed transaction states;
- exact disposable resource counts/bytes before and after;
- cleanup and evidence-preservation result;
- any deviation, timeout, or inconclusive observation.

Do not commit private user SIDs, account names, passwords, tokens, full local paths, or raw private diagnostics.

## 9. Decision gates

The following remain **NOT TESTED** until repeatable native evidence is reviewed:
- NATIVE-JOB-01: process assigned to the intended Job before initial execution — **PASS on the exact Win10 Pro 22H2 build 19045 host; see §7.3**;
- NATIVE-JOB-02: last Job-handle close terminates all descendants;
- no breakaway or leaked/inherited Job handle path in the production design;
- creator/Service termination around process creation and resume;
- SQLite process-crash consistency and durability;
- SQLite behavior under bounded I/O failures and WAL recovery;
- resource reconciliation without duplicate side effects;
- cross-version and cross-filesystem behavior.

Passing these tests on Windows 10 Pro build 19045 is evidence only for the tested build, configuration, helper, and disposable resources. Additional supported Windows versions and storage configurations require separate runs.

**T8.3-B protocol:** REVIEWED — corrections applied to suspended creation and last-Job-handle observation; user approval to implement the Test Harness received 2026-12-08
**T8.3-B implementation:** IN PROGRESS — fixed NATIVE-JOB-01 and NATIVE-JOB-02 helpers plus non-native source-contract tests added; NATIVE-JOB-02 compile/link verified for the latest cleanup-corrected source; NATIVE-JOB-03 fixed helper implemented, 48 portable source-contract tests passed at `da7e013`, and corrected source compiled/linked successfully (native execution not run); NATIVE-JOB-04 and remaining matrix not implemented
**T8.3-C NATIVE-JOB-01 execution:** PASS — one approved execution on Windows 10 Pro 22H2 build 19045
**T8.3-C NATIVE-JOB-02 execution:** PASS — bounded helper result recorded in §7.8
**NATIVE-JOB-03:** source implementation present; 48 portable source-contract tests passed at commit `da7e013`; compile/link PASS for source SHA-256 `741BB4DDDD7A9803A2F3C62E3B988F3732BD644CDD8A406DAF34AC9419ED963C`; native execution NOT RUN and requires separate explicit approval
**Other native tests:** NOT AUTHORIZED
**Production Service / production Worker / real quota configuration:** NOT AUTHORIZED


#### Source-review correction record — compile gate remains closed

A follow-up source review after the first portable-test run found that the tree-process readiness-event lookup referenced an undeclared `ready_name`. This was a compile-blocking defect that the initial text-contract tests did not detect. The implementation now selects the corresponding `ready_root`, `ready_child`, or `ready_grandchild` event directly. The same review corrected `wait_named_event` to distinguish `WAIT_TIMEOUT` from `WAIT_FAILED` without relying on stale `GetLastError()` state, initialized the PID arrays, and strengthened source guards to inspect actual process-creation calls rather than matching diagnostic strings.

These are source edits only. They have not been compiled or executed. The portable tests must be rerun against the latest branch head. The remaining source review, including bounded failure-cleanup confirmation, is still pending; compile-only approval has not been requested or granted.

#### Follow-up source-review correction — failure cleanup confirmation

A further review found that the first NATIVE-JOB-02 cleanup path issued bounded waits for known tree processes but ignored their results, and it did not explicitly wait for a Root that might still be suspended before publishing its PID. It also terminated the Observer without checking whether it had actually exited. The cleanup path now checks bounded exit confirmation for every opened tree-process handle, the Root process handle (including the pre-readiness/suspended case), and the Observer handle. An unconfirmed wait emits a fatal diagnostic and forces a nonzero result; termination failures are recorded rather than silently ignored. Portable source-contract coverage now guards these checks.

This correction is source-only and has not been compiled or executed. It does not turn a failed cleanup into a pass: any unconfirmed process exit remains FAIL/INCONCLUSIVE, and the work directory/evidence must be preserved. The portable tests must pass on the new commit before compile-only approval is considered.

A separate API-usage review also found that the Observer's ordinary `CreateProcessW` call was being given the `STARTUPINFO` base member of a `STARTUPINFOEXW` object. The Observer now has a distinct, correctly sized `STARTUPINFOW` structure; the suspended Root retains `STARTUPINFOEXW` with `EXTENDED_STARTUPINFO_PRESENT`. A portable source-contract test guards this distinction. This is another source-only correction; native compilation remains pending.


### 7.5 T8.3-C — NATIVE-JOB-02 compile-only evidence (2026-12-09)

**Result: PASS — compile and link only. The executable was not run.**

| Evidence item | Observed value |
|---|---|
| Repository branch | `work/p2-windows-sandbox` |
| Repository commit | `954baab` (`test(p2): fix Job cleanup diagnostic newline`) |
| Portable source-contract tests | `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` — 27 passed |
| Source | `tests/native/windows_job_tree_probe.c` |
| Source SHA-256 | `03656249BC265BC84A1C93744A8F235A9100E52680AC89C09FAC026FC049DEBF` |
| Compile environment | Visual Studio 2022 Build Tools `VsDevCmd.bat`, HostX64/x64 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO`; `ole32.lib` via source pragma |
| Compiler output | `windows_job_tree_probe.c`; no warning or error was shown |
| Compiler/linker exit code | `0` |
| Executable size | 161,280 bytes |
| Executable SHA-256 | `6FEE4CC867C0FA6228EB3DF2A9168A070FAC5261799031C8723CEDC65DEFC998` |
| Object size | 31,098 bytes |
| Object SHA-256 | `31AFE2E06FF7D0F8EFAD17B9F7169AFF5AA6A6897C54B9F6D387BB9367EBBB68` |
| Work directory | `%TEMP%\\WDS-P2-NATIVE-JOB-02-COMPILE-f5ad189f1a4249c685a0c50151c6faf8` |
| Native execution | **NOT RUN** |
| Cleanup | Not performed; generated files and directory retained |

The compile command invoked the Visual Studio environment script and MSVC with warnings treated as errors. Successful linking establishes that this exact source revision compiled and linked in the observed x64 toolchain environment. It does not establish process creation, Job membership, last-handle-close termination, descendant exit, cleanup behavior, or any production security property.

The work directory is intentionally retained. No process was started from the generated executable, and no cleanup command was run. Native execution remains unauthorized until a separate review and explicit approval.



### 7.6 NATIVE-JOB-02 failure-cleanup accounting correction

A follow-up review identified a coverage gap in the failure path: the Owner's cleanup waited on individually opened process handles, but a failure before all PID records and process handles were acquired could leave an unrecorded Job member outside those per-process checks. The fixed helper now performs an additional Job-level check while the Owner still holds the Job handle:

- after requesting `TerminateJobObject(job, 3)`, it repeatedly queries `JobObjectBasicAccountingInformation`;
- it requires `ActiveProcesses == 0` before treating Job-member termination as confirmed;
- polling is bounded by the existing 10-second `WAIT_MS` interval, with 50 ms sleeps between queries;
- a query failure or timeout emits a fatal diagnostic, leaves cleanup unconfirmed, and forces a nonzero result;
- only after this check does cleanup close the still-owned Job handle (which remains the configured kill-on-close fallback);
- the existing exact-process-handle waits remain in place for the known Root/Child/Grandchild and Observer processes.

This Job-level accounting check covers members not yet represented by PID records, provided the Owner still has a valid Job handle. If the normal last-handle close has already occurred, the Job handle is no longer available for querying; in that path the independent Observer report and the Owner's known process handles remain the relevant evidence. A failed or ambiguous observer path after Job closure remains FAIL/INCONCLUSIVE; no post-close Job accounting is claimed.

**Source change:** `tests/native/windows_job_tree_probe.c`
**Implementation commits:** `f26b33c` (Job-level cleanup accounting), `6975252` (explicit query-failure handling), and `78a8399` (diagnostic formatting cleanup), and `3d43dec` (newline escape correction).
**Portable test guards:** three additional source-contract tests in `tests/test_algorithm_api_sandbox_native_harness.py`, commit `e723803`. These tests have not yet been run by the user against this revision.

The earlier §7.5 compile-only evidence applies only to source SHA-256 `03656249BC265BC84A1C93744A8F235A9100E52680AC89C09FAC026FC049DEBF`. It does **not** apply to the corrected source. The corrected source has not been compiled or executed. The previously generated executable must not be used as evidence for, or executed as, the corrected source revision.

**Next gate:** review the exact one-shot NATIVE-JOB-02 native-execution preflight and command, expected outputs, bounded failure behavior, and evidence-retention procedure. Native execution still requires separate explicit user approval; compile-only approval does not authorize execution.

### 7.7 T8.3-C — NATIVE-JOB-02 latest cleanup-corrected source compile-only evidence (2026-12-09)

**Result: PASS — compile and link only. The executable was not run.** This evidence supersedes §7.5 for the current cleanup-corrected source. The older §7.5 record remains historical and applies only to its separately recorded, earlier source hash.

| Evidence item | Observed value |
|---|---|
| Repository branch | `work/p2-windows-sandbox` |
| Repository commit | `6525ffd` (`docs(p2): record final cleanup diagnostic correction`) |
| Portable source-contract tests | `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` — 30 passed |
| Repository checks | `git diff --check` passed; working tree clean after pull |
| Host | Windows 10 Pro 22H2, build 19045, x64; non-elevated PowerShell session |
| Source | `tests/native/windows_job_tree_probe.c` |
| Source SHA-256 | `7D16D021DCAD1374B3B84C6597D2841C34170BA7BA9F1ADFEB775475195CCBF2` |
| Compile environment | Visual Studio 2022 Build Tools `VsDevCmd.bat`, HostX64/x64 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO` |
| Compiler/linker exit code | `0`; no warning or error reported |
| Executable | `windows_job_tree_probe.exe`, 162,304 bytes |
| Executable SHA-256 | `9B1C395354D8DD8B08B39A0A2B1382647925AFC9D5DDD8BBC68C590AE2E635A0` |
| Object | `windows_job_tree_probe.obj`, 32,148 bytes |
| Object SHA-256 | `483DF81BADBE48E9283866B2215EF9EAC2B3C3157C5A8C3382906ADB25FC3A13` |
| Work directory | A unique directory under the user's effective `%TEMP%`; exact local path intentionally omitted |
| Native execution | **NOT RUN** |
| Cleanup | Not performed; executable, object, and work directory retained |

The compile command used the Visual Studio environment script and MSVC with warnings treated as errors. Successful compilation and linking establish only that this exact source revision built in the observed x64 toolchain. They do not establish process creation, Job membership, last-handle-close termination, descendant exit, runtime cleanup behavior, or any production security property.

The source includes the reviewed Job-level cleanup confirmation: while the Owner still holds the Job handle, it polls `JobObjectBasicAccountingInformation` until `ActiveProcesses == 0`, with a bounded 10-second interval and 50 ms polling delay. Query failure or timeout leaves cleanup unconfirmed and forces a nonzero result. This code was compiled in the source hash above; its runtime behavior remains untested.

The generated executable must not be run except under a separately reviewed, one-time native-execution procedure and a separate explicit user approval. No cleanup command has been authorized. Preserve the work directory and all evidence until a distinct cleanup review and approval.

### 7.8 T8.3-C — NATIVE-JOB-02 native execution result (2026-12-09)

**Observed result: PASS for the controlled invocation whose complete output was supplied.** The user ran the cleanup-corrected executable built and hashed in §7.7. The supplied output establishes the following:

| Evidence item | Observed value |
|---|---|
| Host preflight | `PREFLIGHT=PASS` |
| OS | Microsoft Windows 10 Pro, build 19045, 64-bit |
| TEMP volume | `C:`, local NTFS |
| Executable SHA-256 | `9B1C395354D8DD8B08B39A0A2B1382647925AFC9D5DDD8BBC68C590AE2E635A0` |
| Owner result | `PASS: owner closed its sole Job handle` |
| Independent Observer result | `PASS: observer confirmed root, child, and grandchild exited` |
| Process result | `PROBE_EXIT_CODE=0` |
| Retained evidence directory | `C:\Users\BANKJA~1\AppData\Local\Temp\WDS-P2-JOB02-{7785040C-6353-466A-AF2C-5DDE5BD2B9D4}` |
| Cleanup | Not performed; evidence directory retained |

**Invocation-count qualification:** The supplied terminal transcript shows a direct invocation of the executable before the preflight-controlled PowerShell invocation. No output or exit code for that first direct invocation was included. Consequently, this record does not assert that the helper was invoked exactly once. The complete PASS evidence above applies to the later invocation performed after the preflight checks. Preserve any evidence directory created by either invocation; do not rerun or delete artifacts to resolve this uncertainty.
**PowerShell harness qualification:** In the supplied script transcript, the body of `if ($exitCode -ne 0)` is empty. The later output checks still observed both required PASS messages and `PROBE_EXIT_CODE=0` for the recorded invocation. This script omission does not change those observed values, but the transcript is not evidence that the intended nonzero-exit guard was active.

**Interpretation and limits:** This is a successful native feasibility result for the fixed NATIVE-JOB-02 helper on the recorded Windows 10 Pro 22H2 build 19045 x64 host. It supports the tested behavior that closing the Owner's sole Job handle with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` caused the three contained tree processes to become signaled, as independently observed by the Observer holding synchronization-only process handles. It does not prove all possible process-tree escape resistance, malicious handle-duplication resistance, Service crash behavior, SQLite durability, recovery, hard quota enforcement, cross-version compatibility, or production Service/Worker safety. NATIVE-JOB-03/04 and all other native tests remain separate gates.

**Next gate:** Preserve the evidence. Before any further native test, review and approve that test's own scope and exact procedure. No cleanup, repeat execution, or broader test authorization is implied by this PASS.


### 7.9 T8.3-C — NATIVE-JOB-03 source implementation (2026-12-09)

**Historical implementation status:** this earlier revision added an exact-process termination fallback and a portable source-contract test. It was superseded by the Owner-pulls-child-handle revision; see §7.11 for the latest verification. The current revision has not been compiled or executed.

The fixed source `tests/native/windows_job_breakaway_probe.c` and portable
source-contract tests in `tests/test_algorithm_api_sandbox_native_harness.py`
implement the accepted design in `p2-native-job-03-contract.md`.

Implementation outline:

- Owner creates a unique disposable directory and an unnamed Job configured
  with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; neither breakaway limit is set.
- The Job handle is explicitly non-inheritable.
- Owner creates the fixed probe suspended using
  `PROC_THREAD_ATTRIBUTE_JOB_LIST`, disables handle inheritance, verifies
  membership in the exact Job, and only then resumes it.
- Probe confirms it is in a Job immediately before its one fixed breakaway
  attempt.
- The attempt uses `CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED` and
  `bInheritHandles=FALSE`. Only `ERROR_ACCESS_DENIED` is the expected pass.
- If creation unexpectedly succeeds, the returned child remains suspended;
  the probe checks it through the exact process handle, requests termination,
  and performs a bounded exit wait. If exit is not confirmed, it retries
  termination through that same handle and performs a second bounded wait.
  The process handle is closed only after confirmed exit; otherwise it is
  retained until Probe exit and the result remains FAIL/INCONCLUSIVE.
- A bounded, exclusive-create report is flushed to the unique evidence
  directory. Owner accepts only the exact expected report and a zero probe
  exit code.
- Failure cleanup is restricted to the disposable Job and exact probe handle;
  evidence is retained and no automatic deletion is performed.

Portable tests inspect the fixed modes, exact Job-membership-before-resume
ordering, breakaway flags, disabled handle inheritance, expected error
classification, suspended-child termination, report handling, and bounded
failure cleanup. They are source-text checks, not a C compiler or native
execution test.
**Historical portable verification (user-run, 2026-12-09):** commit `17825c7`; 44 passed in 0.31s; `git diff --check` passed. A subsequent source review identified an unused cleanup-state variable and a gap in unexpected-child cleanup after an unconfirmed first wait. The source was corrected to remove the unused variable and make a second bounded exact-handle termination attempt, retaining the process handle if exit remains unconfirmed. The later revised Owner-pulls-child implementation and its latest test result are recorded in §7.11.

**Not performed:** MSVC compilation/link, native execution, or cleanup.
NATIVE-JOB-03 remains **NOT TESTED** until the compile-only gate and separately approved native-execution gate are complete.
The existing NATIVE-JOB-02 executable and its compile evidence do not apply to
this new source.

#### NATIVE-JOB-03 compile attempt and source correction — 2026-12-09

The user's first MSVC compile/link attempt against the then-current
`windows_job_breakaway_probe.c` failed with C4457 at the `write_report`
failure branch: a local `DWORD error` shadowed the function's `error`
parameter. The command used `/W4 /WX`; the warning was correctly treated as
an error. No executable hash or successful compile/link result was produced.
The attempt did not run the helper and did not perform native execution.

The source correction renames only the local variable to `write_error` and
preserves the existing `GetLastError()` → `CloseHandle(file)` →
`SetLastError(write_error)` sequence. A portable source-contract test
guards both the absence of the shadowing declaration and that sequence.
Warning settings are not weakened and C4457 is not suppressed.

**Historical status:** the source correction was committed; portable retest was pending at the time. The later 48-test and compile/link result for that superseded revision is retained in §7.10; the current Owner-pulls-child revision is tracked in §7.11.
The corrected source has **NOT BEEN COMPILED OR EXECUTED**. The earlier failed
compile attempt does not authorize a retry; compile/link requires separate
explicit approval for the corrected source revision. Native execution and
cleanup remain separate approvals.


### 7.10 T8.3-C — historical NATIVE-JOB-03 compile/link evidence (superseded source, 2026-12-09)

**Historical result: PASS — compile and link only for the superseded source hash. This evidence does not apply to the current Owner-pulls-child source; the executable was not run.**

| Evidence item | Observed value |
|---|---|
| Repository branch | `work/p2-windows-sandbox` |
| Repository commit | `da7e013` (`docs(p2): record Job03 compile failure and fix`) |
| Portable source-contract tests | `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` — 48 passed in 1.97s |
| Repository checks | `git diff --check` passed; working tree clean |
| Host | Windows 10 Pro 22H2, build 19045; non-elevated PowerShell session |
| Source | `tests/native/windows_job_breakaway_probe.c` |
| Source SHA-256 | `741BB4DDDD7A9803A2F3C62E3B988F3732BD644CDD8A406DAF34AC9419ED963C` |
| Compile environment | Visual Studio 2022 Build Tools, HostX64/x64; compiler banner previously identified MSVC 19.44.35228 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO`, `ole32.lib` |
| Compiler/linker exit code | `0`; no warning or error reported |
| Executable | `windows_job_breakaway_probe.exe`, 154,624 bytes |
| Executable SHA-256 | `6F9D9E1FD502516581FCFD3B7C4D814990BCF380AF89F2CCF7862C0290440020` |
| Object | `windows_job_breakaway_probe.obj`, 23,744 bytes |
| Object SHA-256 | `488B1C5C5CF024299469E57D4D5D84F4D9E7A6391543B4870189CCF5883FAA65` |
| Work directory | Unique directory under effective `%TEMP%`; exact local path intentionally omitted |
| Native execution | **NOT RUN** |
| Cleanup | Not performed; executable, object, and work directory retained |

The successful build establishes only that this exact source hash compiled
and linked in the observed x64 MSVC environment with warnings treated as
errors. It does not establish runtime breakaway denial, Job membership,
handle-transfer resistance, or unexpected-child cleanup behavior.

The generated executable and object remain in the temporary work directory.
No cleanup command was run. Native execution requires a separate review of
the source, exact preflight, command, expected outcomes, and bounded failure
behavior, followed by explicit user approval. Cleanup also requires separate
review and approval. NATIVE-JOB-03 remains **NOT TESTED** until native
execution and evidence review are complete.


### NATIVE-JOB-03 Owner-pulls-child-handle implementation status (2026-12-09)

The user approved the safer Owner-pulls-child-handle direction. The current
source removes the inherited Owner-process handle and all Probe-side
`DuplicateHandle` calls. Probe receives only three explicitly inherited
coordination handles: the shared control mapping and two synchronization
events. The controlling Job remains non-inheritable and excluded from the
handle list.

If the fixed breakaway child is unexpectedly created, Probe keeps it
suspended and publishes its local process-handle value, PID, and creation
time in the shared control block. Owner uses its own exact `probe.hProcess`
handle as the source process in `DuplicateHandle`, pulling a restricted
non-inheritable child process handle into Owner. Owner validates that handle
by PID and creation time before termination and wait. The Probe-owned
emergency kill-on-close Job remains the independent fallback.

The source-contract tests were rewritten to enforce the reversed transfer
direction, absence of Owner-process access in Probe, exact three-handle
inheritance, restricted Owner-side duplication, validation, acknowledgement,
and fail-closed paths.

**Historical gate note:** At the time this implementation note was first
written, user-side portable tests were pending. The subsequent user-run
verification and source review are recorded in §7.11. This revised source has
**NOT BEEN COMPILED OR EXECUTED**. The earlier 48-test result and compile/link
evidence apply only to the superseded source hash and must not be used for
this revision. Compile/link, native execution, and cleanup remain separate
authorization gates.


### 7.11 NATIVE-JOB-03 — latest Owner-pulls-child verification and source review (2026-12-09)

**Portable verification (user-run):** On local HEAD and the displayed `origin/work/p2-windows-sandbox` ref at commit `5d8e71c`, the user ran `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` and reported **55 passed in 1.12s**. `git diff --check` passed and `git status -sb` showed a clean working tree. The attempted `git pull` failed because the host could not connect to GitHub over HTTPS; both the displayed local HEAD and remote-tracking ref were already `5d8e71c`. The test result is reported from the user's local environment.

**Static source review:** The current `tests/native/windows_job_breakaway_probe.c` was reviewed against the approved Owner-pulls-child design. The review confirmed the explicit three-handle coordination inheritance list, no inherited Owner-process handle, no Probe-side `PROCESS_DUP_HANDLE`, restricted Owner-side `DuplicateHandle` access, PID and creation-time validation, suspended unexpected-child handling, and bounded fail-closed cleanup logic. No blocking source-level defect was identified in this review. Portable source-contract tests and static review do not establish native Windows behavior or production security.

**Current gate:** the revised source has **NOT BEEN COMPILED OR EXECUTED**. Compile/link, native execution, and cleanup remain separate authorization gates; none is authorized by this verification record.


### 7.12 NATIVE-JOB-03 — current Owner-pulls-child compile/link evidence (2026-12-09)

**Result: PASS — compile/link only; executable not run.** The current source was verified locally against branch commit `65dd4a5ffe17f6a4b49c68aa1c65a420c4b6a307`, Git blob `18ba578995f81802297195fe445defe5cd5d1c10`, and SHA-256 `9AE89828C8E8876FB2D1A0B8754727C0610F118509C3AE67D67E4019EB611783`. The working tree was clean.

The user reported the following x64 MSVC environment and artifacts:

| Evidence item | Observed value |
|---|---|
| Host | Windows 10 Pro 22H2, build 19045 |
| Visual Studio | 2022 Build Tools 17.14.34 |
| Compiler | MSVC 19.44.35228, HostX64/x64 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO ole32.lib` |
| Compiler output | `windows_job_breakaway_probe.c`; no warning or error shown |
| Object | 34,083 bytes; SHA-256 `370383F317556E32D0A000398B462461A853D61600897C63138D120DC535B9A0` |
| Executable | 164,864 bytes; SHA-256 `25E23FE7427963A56CD1D59F5B3019D4BABDA897CF050AB9D9703705427643FD` |
| Work directory | `%TEMP%\\WDS-P2-NATIVE-JOB-03-COMPILE-7a9a9d4d756a4d89afd00151cf03fddd` |
| Follow-up | Both output files re-read; sizes and hashes matched; `git status -sb` clean |
| Native execution | **NOT RUN** |
| Cleanup | **NOT PERFORMED**; retain both artifacts and directory |

**Evidence qualification:** The supplied terminal transcript omitted the explicit `cmd.exe /c` invocation line and did not print the numeric compiler/linker exit code. The PowerShell nonzero-exit guard completed without throwing; the compiler output showed the source filename without a warning/error diagnostic; and the subsequent independent artifact size/hash verification passed. The exact numeric exit code is not separately recorded.

This result applies only to the exact source hash above. It does not establish runtime breakaway denial, Job membership, handle-transfer behavior, child termination, cleanup, or production security. The executable has not been launched.

**Next gate:** Prepare and review a read-only native-execution preflight for the exact binary and host. It must cover binary identity, host/token preconditions, fixed invocation and expected outcomes, process/handle bounds, timeouts, failure behavior, retained evidence, and post-run verification. Native execution requires a separate explicit approval after the exact one-time command and effects are presented. Cleanup remains a distinct, unauthorized gate.

### NATIVE-JOB-03 post-execution correction — invalid STARTUPINFO (2026-12-09)

The one separately authorized native invocation returned exit code 3.
The retained breakaway-report.txt recorded
RESULT=INCONCLUSIVE_OTHER_CREATE_ERROR, WIN32_ERROR=87,
CHILD_PID=0, CHILD_IN_ANY_JOB=NOT_CREATED, and
CHILD_EXIT_CONFIRMED=FALSE. The Owner's diagnostic confirmed that the
Probe had been assigned to the intended Job while suspended. No Probe
process remained in the subsequent process query.

Inspection of the exact source used for that run found that the unexpected
breakaway-child CreateProcessW call passed NULL as lpStartupInfo.
The source correction supplies a zero-initialized STARTUPINFOW with its
cb member set to sizeof(STARTUPINFOW). The call retains
bInheritHandles=FALSE and CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED.
A new portable source contract test guards initialization and use of this
structure.

The observed native run remains FAIL/INCONCLUSIVE; error 87 did not test
whether Windows denies breakaway with error 5. The corrected source and new test were subsequently verified by the user:
56 portable tests passed and the corrected source passed compile/link only.
The exact source and artifact hashes, sizes, toolchain, and retained work
directory are recorded in the NATIVE-JOB-03 contract, §13. The corrected
executable has NOT been run. The previous one-shot execution authorization
is consumed; a new one-time native-execution approval is required after
review of the exact preflight and invocation. Preserve all prior evidence
and artifacts; no cleanup is authorized.


### 7.13 NATIVE-JOB-03 corrected-source verification and compile/link result (2026-12-09)

The user pulled commit `8316ab1` on `work/p2-windows-sandbox` and
reported **56 passed in 0.71s** for
`pytest tests/test_algorithm_api_sandbox_native_harness.py -q`.
`git diff --check` passed and the working tree was clean and synchronized
with the remote-tracking branch.

The user separately approved compile/link only for the corrected
`tests/native/windows_job_breakaway_probe.c`. The user-reported result:

| Evidence item | Observed value |
|---|---|
| Commit | `8316ab1` |
| Source SHA-256 | `0915640D38AC18883068C6A1E58D6111871ACA7B006D2F273B5BB2EC8BEAD524` |
| Source hash before/after | Identical |
| Toolchain | Visual Studio 2022 Build Tools 17.14.34; MSVC 19.44.35228; x64 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO ole32.lib` |
| Exit code | `0` |
| Object | 34,125 bytes; SHA-256 `36D4300E6785167D23980DE41D2E75BDB2291F1904A0DD31423D3F22E65F2772` |
| Executable | 165,376 bytes; SHA-256 `22CB3DD85B91BDB093A65E7533FB70A75DA6EA750C1FF3B697D9710995B98D03` |
| Work directory | `%TEMP%\\WDS-P2-NATIVE-JOB-03-COMPILE-2c589b24d4294f269eea99436d35d5a3` |
| Native execution | **NOT RUN** |
| Cleanup | **NOT PERFORMED**; retain all artifacts |

The first PowerShell attempt stopped before compilation because it called
`.Trim()` on the null output of a clean `git status --porcelain`.
The status check was changed to an array-based check with an explicit Git
exit-code guard. The subsequent transcript recorded compile/link exit code
zero, unchanged source hash, both artifact sizes and full hashes, and a
clean final repository status.

This is compile/link evidence only. It does not resolve the prior native
FAIL/INCONCLUSIVE result (Win32 error 87), and it does not demonstrate that
the corrected breakaway call now fails with ERROR_ACCESS_DENIED (5).
The corrected executable remains unexecuted. The prior one-time execution
approval is consumed. A new exact preflight review and separate explicit
approval are mandatory before one native execution. Cleanup remains a
separate unauthorized gate.


### 7.14 T8.3-C — NATIVE-JOB-03 corrected-source native execution result (2026-12-09)

**Observed result: PASS for the bounded runtime breakaway-denial probe.** The
user approved one execution after a read-only preflight and supplied the
complete relevant runtime output.

| Evidence item | Observed value |
|---|---|
| Branch / local HEAD at preflight | `work/p2-windows-sandbox` / `8316ab1e2f64ba33d1aa1960e254d61dcfaa2614` |
| Source SHA-256 | `0915640D38AC18883068C6A1E58D6111871ACA7B006D2F273B5BB2EC8BEAD524` |
| Executable SHA-256 | `22CB3DD85B91BDB093A65E7533FB70A75DA6EA750C1FF3B697D9710995B98D03` |
| Executable size | 165,376 bytes |
| Object SHA-256 | `36D4300E6785167D23980DE41D2E75BDB2291F1904A0DD31423D3F22E65F2772` |
| Host | Windows 10 Pro, version 10.0.19045, build 19045, x64 |
| Token | Non-elevated |
| TEMP volume | C:, NTFS, Healthy; 53,828,767,744 bytes free at preflight |
| Preflight | Read-only PASS; no existing Probe process |
| Runtime diagnostics | Intended Job membership verified while suspended; breakaway creation denied with `ERROR_ACCESS_DENIED`; exactly one attempt |
| Retained report | `RESULT=EXPECTED_ACCESS_DENIED`; `WIN32_ERROR=5`; `CHILD_PID=0`; `CHILD_IN_ANY_JOB=NOT_CREATED`; `CHILD_EXIT_CONFIRMED=FALSE` |
| Exit code | `PROBE_EXIT_CODE=0` |
| Evidence directory | `%TEMP%\\WDS-P2-JOB03-{D4384198-F19D-432E-9AF1-6E2B0E8350B5}` |
| Independent post-run process query | `REMAINING_PROBE_PROCESSES=0` |
| Cleanup | Not performed; evidence and compile artifacts retained |

The false child-exit-confirmation field does not indicate a surviving child:
the same report states `CHILD_PID=0` and `CHILD_IN_ANY_JOB=NOT_CREATED`,
so no unexpected child was created. The separate post-run query found no
remaining process with the Probe executable name.

The evidence directory and report were located, but the supplied
post-execution transcript did not display a report SHA-256 value. The report
hash is therefore not recorded. No claim is made that it was verified.

**Scope:** This PASS establishes the expected denial behavior for this exact
fixed helper, binary, invocation, and Windows 10 Pro build 19045 x64 host.
It does not establish general Windows process containment, arbitrary
malicious handle-duplication resistance, cross-version compatibility,
Service crash recovery, SQLite durability, hard quota enforcement, or
production Service/Worker safety.

**Authorization:** The single native-execution approval has been consumed.
No repeat execution is authorized. Cleanup remains a separate unapproved
gate. Preserve the evidence directory and compile artifacts. No elevation,
Service installation, account/ACL/quota/volume changes, or production Worker
activity is authorized by this result.

### NATIVE-JOB-04-HANDLE-AUDIT-01 implementation record (2026-12-10)

The user approved the fixed helper and portable tests only. Initial implementation is committed on `work/p2-windows-sandbox`; after final source-review corrections, 9 parser/comparator tests and 29 source-contract tests are present (38 total):

- bounded x64 synthetic snapshot parser/comparator;
- fixed Win32-only self-auditing C helper with a ten-handle Event/Section/Process/Thread/Job fixture and HAT-01..HAT-06/HAT-10 native cases;
- PowerShell Controller for suspended, non-inheriting launch, exact handle narrowing, bounded wait, report validation, and source/executable/report sidecar hashes;
- portable parser and source-contract tests.

HAT-07..HAT-09 are parser-boundary synthetic tests only; they do not simulate a live kernel race. The helper has **not** been compiled or run. The Controller has **not** been executed. No cleanup or machine/security configuration change has occurred.

**Next action:** the user should pull the latest branch and run only the two new portable test modules plus `git diff --check`. The resulting test output and source review must be addressed before requesting compile/link approval. No native execution, Controller run, elevation, ACL change, Service installation, production Worker, or cleanup is authorized.
