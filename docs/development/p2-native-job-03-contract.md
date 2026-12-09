# P2 — NATIVE-JOB-03 Contract: Breakaway and Job-Handle Transfer

**Status:** OWNER-PULLS-CHILD-HANDLE IMPLEMENTED; 56 portable source-contract tests PASS; corrected source COMPILE/LINK PASS; corrected-source NATIVE-JOB-03 runtime breakaway-denial probe PASS on Windows 10 Pro 22H2 build 19045 (2026-12-09); cleanup NOT AUTHORIZED  
**Date:** 2026-12-09  
**Branch:** `work/p2-windows-sandbox`  
**Parent plan:** `p2-native-feasibility-test-plan.md`, §4.3  
**Related source:** `tests/native/windows_job_breakaway_probe.c`

## 1. Purpose

NATIVE-JOB-03 is a bounded feasibility test of two distinct containment properties:

1. A process already assigned to a Job cannot create a breakaway child when the Job has neither breakaway limit enabled.
2. The fixed test harness does not transfer or inherit the controlling Job handle into its observer or test processes.

The test uses repository-authored fixed benign code only. It must not execute Python, plugins, user algorithms, shell commands, or caller-selected executables. It is not a production Worker or Service test.

## 2. Part A — Runtime breakaway-denial probe

### 2.1 Setup and caller

- Create one disposable Job with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`.
- Do not set `JOB_OBJECT_LIMIT_BREAKAWAY_OK` or `JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK`.
- Create the fixed probe process suspended using the approved pre-assignment mechanism (`STARTUPINFOEX` and `PROC_THREAD_ATTRIBUTE_JOB_LIST`).
- Verify `IsProcessInJob(probe, expectedJob)` while the primary thread remains suspended; resume only after the check passes.
- The in-Job probe process itself makes one fixed `CreateProcessW` attempt to launch the same repository-authored executable in its dedicated breakaway-test mode. The executable path is fixed by the harness; no arbitrary path or command is accepted.
- The attempt uses `CREATE_BREAKAWAY_FROM_JOB | CREATE_SUSPENDED`, a minimal fixed argument set, and `bInheritHandles=FALSE`. No Job handle or other handle is passed to the child.

### 2.2 Expected and unexpected outcomes

- **Expected denial:** `CreateProcessW` fails with `ERROR_ACCESS_DENIED`. Record the exact return state and error immediately. This is the only passing result for the breakaway attempt.
- **Unexpected creation success:** Do not resume the returned primary thread. The Probe must first create a separate emergency Job configured with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, with no breakaway limits and a non-inheritable handle. It attempts to assign the still-suspended child to that Job and verifies membership through the exact process handle. The emergency Job handle remains owned only by the Probe; its last-handle close on Probe termination is an independent termination fallback.
- The Owner pre-creates a fixed shared-memory control block and two synchronization events. It passes exactly those three coordination handles through an explicit `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`. The controlling Job handle is non-inheritable and must not appear in that list. This is the sole reviewed exception to `bInheritHandles=FALSE` for the Owner-to-Probe launch. No Owner-process handle is inherited or otherwise passed to Probe.
- If the breakaway child is unexpectedly created, the Probe keeps it suspended and publishes only its **local** process-handle value, PID, and process creation time into the shared control block. It signals the ready event and waits boundedly for Owner acknowledgement. It does not call `DuplicateHandle` and receives no `PROCESS_DUP_HANDLE` right to the Owner.
- The Owner uses the exact Probe process handle returned by its own `CreateProcessW` call as the source-process handle to `DuplicateHandle`. It pulls the published child handle from the Probe handle table into the Owner with only `PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`, non-inheritable. The Owner validates the resulting local handle by checking PID and process creation time against the shared record. It then independently requests termination and waits on that exact local handle. The Owner acknowledges only after its bounded independent attempt. No termination operation may target a PID.
- The Probe retains its local child process handle and emergency Job until the Owner acknowledgement or bounded timeout. The Owner waits for Probe exit and performs a final bounded check through its own duplicated child handle before closing it.
- **Transfer/handshake failure:** If the emergency Job assignment succeeds but Owner-side duplication or publication fails, the Probe's emergency Job remains the fallback; the Owner records FAIL/INCONCLUSIVE because it cannot independently verify the child. If emergency Job assignment fails but Owner-side duplication succeeds, the Owner's exact local child process handle is the independent cleanup path. If both containment assignment and duplication fail, the Owner releases the Probe acknowledgement and gives Probe a bounded cleanup window for its own exact-handle termination attempts before using the containing Job as a final fallback. If exit cannot be confirmed, the result is FAIL/INCONCLUSIVE, any still-valid process handle is retained, and the report explicitly records that a suspended child may remain. No PASS or cleanup-success claim is permitted.
- Any failed membership query, invalid remote handle, PID/creation-time mismatch, event failure, timeout, failed exit confirmation, or ambiguous state is FAIL/INCONCLUSIVE. Do not retry process creation with different flags or use an uncontained fallback.

### 2.3 Bounds

Use a single fixed attempt, a unique disposable correlation directory, bounded process and file counts, and explicit timeouts. The implementation uses a 10-second base wait, a 20-second Probe acknowledgement wait, and a 25-second Owner grace period for Probe's own exact-handle cleanup before the Owner uses the containing Job as a final fallback; subsequent Job/Probe waits are bounded to 10 seconds each. Do not enumerate or terminate unrelated processes. Preserve logs and artifacts on failure or uncertainty. Cleanup requires its own review and approval.

## 3. Part B — Structural Job-handle transfer review

The implementation review and portable source-contract tests must establish:

- The controlling Job handle is created non-inheritable and remains owned by the designated Owner process.
- The Owner-to-Probe launch uses `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` with exactly three handles: the shared-memory mapping, the child-ready event, and the Owner-ack event. No Owner-process handle and no Job handle is in the list.
- `bInheritHandles=TRUE` is used only for that one Owner-to-Probe launch because Windows requires inheritance for the explicit handle list. The controlling Job handle is non-inheritable and absent from the list. The three coordination handles are the only explicitly inherited handles. The attribute list is deleted on the bounded cleanup path.
- Every other `CreateProcessW` call uses `bInheritHandles=FALSE`, including the unexpected breakaway-child attempt.
- The Probe's emergency Job is non-inheritable, configured only with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, and is never transferred to the Owner or child.
- The normal Owner handoff and its bounded cleanup-recovery call site use `DuplicateHandle` only to transfer the suspended unexpected child's process handle into the Owner, with exactly `PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION` access and a non-inheritable destination handle. Neither call duplicates the controlling or emergency Job handle.
- The Owner validates the remote process handle against both the reported PID and process creation time before using it. Termination and exit confirmation use that exact process handle, never a PID-based termination API.
- Shared-memory state is published before signaling the ready event. The Owner checks the state again if the Probe exits before the event is observed, so event notification is a wake-up mechanism rather than the sole record of publication.
- Neither breakaway limit is enabled; no child-creation fallback removes the required Job assignment.
- No Job handle is placed in command-line arguments, environment variables, files, named-pipe messages, or any other IPC payload.
- The report and shared control block are bounded and fixed-layout. The Owner accepts only the exact expected-denial report and a zero Probe exit code. Any unexpected child creation is FAIL/INCONCLUSIVE even if cleanup succeeds.

The review must inspect actual API call sites and their flags/arguments, not rely only on comments or diagnostic strings. Portable tests are source-contract guards; they do not prove native Windows behavior.
## 4. Explicit limits on claims

This test does **not** inspect undocumented process handle tables and must not use undocumented `NtQuerySystemInformation` handle enumeration. Such inspection is not necessary to establish the fixed harness's explicit transfer/inheritance contract and would not prove resistance to arbitrary malicious duplication.

The test does not prove that a malicious process with rights to the Owner process, or code executing inside the Owner, could never duplicate a handle. It does not prove every Windows escape technique, nested-Job edge case, Service crash behavior, cross-version compatibility, or production Worker safety.

The production architecture must enforce the boundary structurally:

- the Worker never receives the controlling Job handle or rights to the Service process that owns it;
- the Service never exposes the Job handle through IPC;
- only the Service owns the controlling Job handle;
- the Service uses a fixed, reviewed process-creation path and does not provide a generic handle-transfer or command-execution interface.

If the implementation cannot maintain these conditions, the candidate architecture remains unproven and must fail closed.

## 5. Acceptance criteria

NATIVE-JOB-03 may be marked PASS only when all of the following are true on the exact recorded host:

1. The breakaway caller is independently verified in the intended Job immediately before its one attempt.
2. The one `CREATE_BREAKAWAY_FROM_JOB` attempt fails specifically with `ERROR_ACCESS_DENIED`.
3. No unexpected child is resumed; any unexpectedly created child is terminated through its exact handle and its exit is independently confirmed within the bound.
4. Static review confirms the Job handle is non-inheritable, never explicitly transferred, never placed in an inherited handle list or IPC/data payload, and all relevant process-creation calls disable handle inheritance unless a separately reviewed explicit non-Job handle list is necessary.
5. The Job has neither breakaway limit enabled and no uncontained fallback exists.
6. Portable source-contract tests, repository checks, and the separately approved native compile/execution gates pass.
7. Evidence is retained and independently reviewed; cleanup is not implied by PASS.

Any other result is FAIL/INCONCLUSIVE. No result authorizes production Service installation, production Worker execution, elevation, account/ACL/quota/volume changes, or a soft containment fallback.

## 6. Authorization sequence

Implementation and portable source-contract testing were separately approved and completed. The following later stages still require separate explicit approvals after review of the exact source revision, commands, expected effects, and cleanup:

1. **Compile/link — COMPLETE (2026-12-09)** for the exact source hash recorded in §11. The generated object and executable are retained.
2. Execute the exact compiled binary once under a reviewed preflight and bounded procedure; this remains a separate approval gate and is not authorized.
3. Clean up retained artifacts and disposable resources; this remains a separate approval gate and is not authorized.

Approval of design, implementation, testing, or any earlier stage does not authorize a later stage.


## 7. Implementation record

**Source:** `tests/native/windows_job_breakaway_probe.c`  
**Portable tests:** `tests/test_algorithm_api_sandbox_native_harness.py`  
**Implementation commits:** `3d03cad20eaa64d7149b5f0c2004d32eea3c3c72` (initial helper), `94543ef4b80e609f4e0520e84d846ed8fa653563`, `df21343e8f7695cf7f7b5731f8e1ca6c9f3f3c08`, and `7c216e9769c75367eec5055cc855ff68c617d6d1` (report-state, membership-result, and unconditional exit-wait corrections)  
**Source-contract test commits:** `daeafed811d6967a68276eaf99b3a66c5704963a` (initial guards), `d72184a22e75f62a38f00753e627a660e7f097bc` (per-call inheritance and report-state guards), `44a82952a6aa2b769f908446a1ade2f3f51fbac1` (unconditional exit-wait guard)

The implementation uses a separate fixed executable. The Owner creates an
unnamed Job with kill-on-close and no breakaway limits, marks the Job handle
non-inheritable, creates the probe suspended with the Job-list process
attribute, verifies membership in that exact Job, and resumes only after
verification. The probe verifies it is in a Job immediately before its one
fixed breakaway attempt.

The breakaway attempt uses `CREATE_BREAKAWAY_FROM_JOB |
CREATE_SUSPENDED` with handle inheritance disabled. Only
`ERROR_ACCESS_DENIED` produces the expected-denial report. Any unexpected
child remains suspended; the probe checks its membership through the exact
process handle, requests termination through that handle, and performs a
bounded wait. If the first wait does not confirm exit, it makes one further
termination attempt through the same exact handle and performs a second bounded
wait. The process handle is closed only after a signaled wait; if exit remains
unconfirmed, the result is FAIL, the handle is retained until Probe exit, and a
fatal diagnostic is emitted. This is bounded best-effort cleanup, not a claim
that an unconfirmed child has been terminated. The Owner accepts only the exact
expected report and a zero exit code.
Evidence is retained; no automatic cleanup exists.

**Prior portable verification (2026-12-09):** The cleanup-hardening revision at commit `17825c7` passed the user's source-contract tests: 44 passed in 0.31s; `git diff --check` passed and the working tree was clean. A subsequent source review identified a remaining failure-path gap: Job termination or its bounded wait could fail without an independent exact-process termination attempt.

**Current source correction:** Two cleanup gaps were corrected. First, Owner failure cleanup no longer stores an unused `job_termination_requested` variable; it directly checks the `TerminateJobObject` result and still performs bounded exit confirmation. Second, if the unexpectedly created suspended breakaway child does not become signaled after the first exact-handle `TerminateProcess` attempt and bounded wait, Probe makes one additional `TerminateProcess` attempt through the same `unexpected.hProcess` handle and performs a second bounded wait. It closes the process handle only if a wait confirms exit. Otherwise it reports a fatal unconfirmed-exit condition, returns nonzero, and retains the process handle until Probe exit. This is best-effort bounded cleanup: if both attempts fail to establish exit, the helper cannot claim the escaped child was terminated. Portable source-contract tests guard the order and conditional close. The correction has not yet been user-tested, compiled, or executed.

**Portable verification (user-run, 2026-12-09):** On commit `da7e013`, `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` reported **48 passed in 1.97s**; `git diff --check` passed; the working tree was clean. The user then explicitly approved compile/link only for the corrected source. The first attempt to inspect the compiler banner stopped the PowerShell script before compilation; the subsequent compile-only command completed successfully.

### Compile-only correction — C4457 shadowing diagnostic (2026-12-09)

The first actual MSVC compile/link attempt for NATIVE-JOB-03 failed under
`/W4 /WX`: C4457 reported that a local `DWORD error` in the
`write_report` failure branch hid the function parameter `error`.
The source now names that local value `write_error`, preserving the existing
error-capture sequence: capture `GetLastError()`, close the file handle,
restore the captured error with `SetLastError(write_error)`, and return
failure. Warning level and warning-as-error settings are unchanged; no warning
is suppressed.

A portable source-contract test guards the non-shadowing name and the
error-preservation order. The corrected source subsequently passed the
user-run portable tests and compile/link gate recorded below. The failed
attempt is retained as historical evidence and is not execution evidence.

### Compile/link evidence — corrected NATIVE-JOB-03 source (2026-12-09)

**Result: PASS — compile and link only. The executable was not run.**

| Evidence item | Observed value |
|---|---|
| Repository branch | `work/p2-windows-sandbox` |
| Repository commit | `da7e013` (`docs(p2): record Job03 compile failure and fix`) |
| Portable source-contract tests | `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` — 48 passed in 1.97s |
| Repository checks | `git diff --check` passed; working tree clean |
| Source | `tests/native/windows_job_breakaway_probe.c` |
| Source SHA-256 | `741BB4DDDD7A9803A2F3C62E3B988F3732BD644CDD8A406DAF34AC9419ED963C` |
| Compile environment | Visual Studio 2022 Build Tools, HostX64/x64; compiler banner previously identified MSVC 19.44.35228 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO`, `ole32.lib` |
| Compiler/linker exit code | `0`; no warning or error reported |
| Executable | `windows_job_breakaway_probe.exe`, 154,624 bytes |
| Executable SHA-256 | `6F9D9E1FD502516581FCFD3B7C4D814990BCF380AF89F2CCF7862C0290440020` |
| Object | `windows_job_breakaway_probe.obj`, 23,744 bytes |
| Object SHA-256 | `488B1C5C5CF024299469E57D4D5D84F4D9E7A6391543B4870189CCF5883FAA65` |
| Work directory | A unique directory under the user's effective `%TEMP%`; exact local path intentionally omitted |
| Native execution | **NOT RUN** |
| Cleanup | Not performed; executable, object, and work directory retained |

The successful build establishes only that this exact source hash compiled
and linked in the observed x64 MSVC environment with warnings treated as
errors. It does not establish that the breakaway request is denied at runtime,
that the caller is in the intended Job, that the Job handle cannot be
transferred by other means, or that unexpected-child cleanup works.

The generated executable and object remain in the recorded temporary work
directory. No cleanup command was run. Native execution requires a separate
source review, exact preflight and command review, and explicit user approval.
Cleanup also requires a separate review and explicit approval. NATIVE-JOB-03
remains **NOT TESTED** until the separately approved native test and evidence
review are complete.


## 8. Revised design approval and implementation gate (2026-12-09)

The user explicitly approved the revised NATIVE-JOB-03 design. This approval
covers implementation and portable source-contract tests only.

The revised implementation must include the emergency Job fallback, explicit
three-handle coordination list, shared-memory publication and acknowledgement,
remote process-handle validation by PID and creation time, Owner-side exact
handle termination/exit confirmation, and fail-closed reporting for every
partial or ambiguous path. The earlier source implementation, its 48 portable
test results, and its compile/link evidence are historical and do not apply to
the revised source.

**Current authorization:** implementation and portable tests only.
MSVC compile/link, native execution, and cleanup each remain separately gated
by source review and explicit user approval. No native binary may be run under
this approval.


## 9. Approved Owner-pulls-child-handle direction

The user approved this replacement on 2026-12-09. It reverses the handle
transfer direction to keep the Owner's handle table inaccessible to Probe.

The source implementation now:
- removes the inherited Owner-process handle and all Probe-side
  `DuplicateHandle` calls;
- gives Probe only the shared mapping and two synchronization events through
  the explicit three-handle inheritance list;
- publishes the Probe-local suspended-child handle value, PID, and creation
  time in shared memory;
- has Owner use its own exact `probe.hProcess` handle as the source process
  in `DuplicateHandle`, pulling a restricted non-inheritable child handle
  into Owner;
- validates that local handle by PID and creation time before termination
  and wait; and
- retains the independent Probe-owned emergency kill-on-close Job fallback.

**Security invariant:** Probe receives no process handle to Owner, no
`PROCESS_DUP_HANDLE` right to Owner, and no controlling Job handle. The
controlling Job remains non-inheritable and excluded from the explicit handle
list.

The revised source and portable source-contract tests are committed. The
user ran `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` on
commit `5d8e71c` and reported **55 passed in 1.12s**; `git diff --check`
passed and the working tree was clean. This revised source has **NOT BEEN
COMPILED OR EXECUTED**. Prior 48-test and compile/link evidence belongs to
the superseded source hash and does not apply. Compile/link, native execution,
and cleanup remain separate authorization gates.


## 10. Current source review and portable verification (2026-12-09)

**Portable verification (user-run):** On local HEAD and the displayed `origin/work/p2-windows-sandbox` ref at commit `5d8e71c`, `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` reported **55 passed in 1.12s**. `git diff --check` passed and `git status -sb` showed a clean working tree. The attempted `git pull` could not connect to GitHub over HTTPS; the displayed local HEAD and remote tracking ref were already both `5d8e71c`. This is a user-reported local test result, not a test executed by the assistant.

**Static source review:** The current Owner-pulls-child source was reviewed against the approved handle-transfer design and the relevant source-contract guards. The review confirmed the three-handle explicit inheritance list, absence of an inherited Owner-process handle and Probe-side `PROCESS_DUP_HANDLE`, Owner-side restricted child-handle duplication, PID/creation-time validation before use, suspended unexpected-child handling, and bounded fail-closed cleanup paths. No blocking source-level defect was identified in this review. This is not a native behavior test, formal verification, or a claim of production security.

**Current authorization:** compile/link for the exact current source is complete and recorded in §11. Native execution and cleanup remain unauthorized and separately gated.


## 11. Current NATIVE-JOB-03 compile/link evidence and next gate (2026-12-09)

**Result: PASS — compile and link only. The generated executable was not run.**

| Evidence item | Observed value |
|---|---|
| Repository branch | `work/p2-windows-sandbox` |
| Repository commit | `65dd4a5ffe17f6a4b49c68aa1c65a420c4b6a307` |
| Source path | `tests/native/windows_job_breakaway_probe.c` |
| Source Git blob | `18ba578995f81802297195fe445defe5cd5d1c10` |
| Source SHA-256 | `9AE89828C8E8876FB2D1A0B8754727C0610F118509C3AE67D67E4019EB611783` |
| Host | Windows 10 Pro 22H2, build 19045; PowerShell session, no elevation reported |
| Toolchain | Visual Studio 2022 Build Tools 17.14.34; MSVC 19.44.35228; HostX64/x64 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO ole32.lib` |
| Compiler output | `windows_job_breakaway_probe.c`; no warning or error shown |
| Compiler/linker exit status | Output files were produced; command transcript omitted the explicit `cmd.exe` invocation and explicit exit-code capture, so the exact process exit code is not independently recorded. The follow-up verified both output files and hashes. |
| Object | `windows_job_breakaway_probe.obj`, 34,083 bytes |
| Object SHA-256 | `370383F317556E32D0A000398B462461A853D61600897C63138D120DC535B9A0` |
| Executable | `windows_job_breakaway_probe.exe`, 164,864 bytes |
| Executable SHA-256 | `25E23FE7427963A56CD1D59F5B3019D4BABDA897CF050AB9D9703705427643FD` |
| Work directory | `%TEMP%\\WDS-P2-NATIVE-JOB-03-COMPILE-7a9a9d4d756a4d89afd00151cf03fddd` |
| Follow-up verification | Both files existed with the recorded sizes and hashes; `git status -sb` showed a clean branch |
| Native execution | **NOT RUN** |
| Cleanup | **NOT PERFORMED**; preserve the work directory and files |

The user explicitly approved compile/link only after the repository commit, source blob, and source SHA-256 were verified. The source hash matches the current Owner-pulls-child implementation reviewed in §10. The compile output contained no warning or error, and the subsequent independent file check confirmed the expected object and executable sizes and hashes.

**Evidence qualification:** The supplied terminal transcript omitted the explicit `cmd.exe /c ...` invocation line and did not print the numeric compiler/linker exit code. The PowerShell nonzero-exit guard completed without throwing, and the compiler output showed the source filename without a warning/error diagnostic. The subsequent independent artifact/hash verification also passed. The exact numeric exit code is therefore not separately recorded. The executable has not been launched.

**Scope and limits:** This proves only that the recorded source produced the recorded x64 object and executable artifacts in the observed MSVC environment. It does not prove runtime Job membership, breakaway denial, handle transfer behavior, process termination, cleanup, or production security. It does not authorize another compile, execution, or cleanup.

**Next gate — native execution preflight:** The next work item is a read-only review of the exact source/binary identity, host/token preconditions, fixed invocation shape, expected Win32 outcomes, process and handle bounds, timeout behavior, failure/evidence retention, and post-run verification commands. No execution command is authorized or should be run until that preflight is presented and the user separately approves the exact one-time invocation. The generated executable and object must remain untouched in the recorded work directory. Cleanup requires its own separate review and explicit approval.

## 12. NATIVE-JOB-03 runtime finding: invalid child startup information (2026-12-09)

The first separately authorized one-shot native execution used the exact
executable recorded in §11. The Owner successfully reported that the Probe
was assigned to the intended Job while suspended. The Probe then attempted
its single fixed breakaway child creation, but Windows returned
ERROR_INVALID_PARAMETER (Win32 error 87), not the required
ERROR_ACCESS_DENIED (error 5). The retained report recorded
RESULT=INCONCLUSIVE_OTHER_CREATE_ERROR, CHILD_PID=0,
CHILD_IN_ANY_JOB=NOT_CREATED, and CHILD_EXIT_CONFIRMED=FALSE. The
process query after execution showed no remaining process named
windows_job_breakaway_probe.exe.

Source inspection identified the direct invalid parameter: the breakaway
child CreateProcessW call supplied NULL for lpStartupInfo. The
implementation correction introduces a zero-initialized STARTUPINFOW,
sets cb = sizeof(STARTUPINFOW), and passes its address to that call.
The child remains created with CREATE_BREAKAWAY_FROM_JOB |
CREATE_SUSPENDED; handle inheritance remains disabled. No breakaway
Job limit is enabled, and no other behavior is intentionally changed.

A portable source-contract test now requires the initialized standard
startup structure and its use at the breakaway child call site. The previous
native result remains FAIL/INCONCLUSIVE and is not retroactively changed by
this source correction. The corrected source has not yet been user-tested,
compiled, or executed. Compile/link and any further native execution each
require their own review and explicit authorization. The previous one-shot
execution approval is consumed and does not authorize another run. Retain
the prior execution evidence and compile artifacts; cleanup remains
separately unauthorized.


## 13. Corrected-source portable verification and compile/link evidence (2026-12-09)

**Portable verification (user-run):** On branch `work/p2-windows-sandbox`,
commit `8316ab1`, the user reported:

- `pytest tests/test_algorithm_api_sandbox_native_harness.py -q` —
  **56 passed in 0.71s**.
- `git diff --check` — passed.
- `git status -sb` — clean and synchronized with
  `origin/work/p2-windows-sandbox`.

**Compile/link result: PASS — compile and link only; executable not run.**
The user explicitly approved this compile/link stage for commit `8316ab1`.
The supplied PowerShell transcript establishes:

| Evidence item | Observed value |
|---|---|
| Branch / commit | `work/p2-windows-sandbox` / `8316ab1` |
| Source | `tests/native/windows_job_breakaway_probe.c` |
| Source SHA-256 | `0915640D38AC18883068C6A1E58D6111871ACA7B006D2F273B5BB2EC8BEAD524` |
| Source before/after compile | Identical SHA-256 |
| Toolchain | Visual Studio 2022 Build Tools 17.14.34; MSVC 19.44.35228; x64 |
| Compile/link options | `/nologo /W4 /WX /DUNICODE /D_UNICODE /TC`; link `/INCREMENTAL:NO ole32.lib` |
| Compiler/linker exit code | `0` |
| Compiler output | Source filename shown; no warning or error diagnostic shown |
| Object | `windows_job_breakaway_probe.obj`, 34,125 bytes |
| Object SHA-256 | `36D4300E6785167D23980DE41D2E75BDB2291F1904A0DD31423D3F22E65F2772` |
| Executable | `windows_job_breakaway_probe.exe`, 165,376 bytes |
| Executable SHA-256 | `22CB3DD85B91BDB093A65E7533FB70A75DA6EA750C1FF3B697D9710995B98D03` |
| Work directory | `%TEMP%\\WDS-P2-NATIVE-JOB-03-COMPILE-2c589b24d4294f269eea99436d35d5a3` |
| Final repository status | Clean; `work/p2-windows-sandbox...origin/work/p2-windows-sandbox` |
| Native execution | **NOT RUN** |
| Cleanup | **NOT PERFORMED**; preserve the object, executable, and work directory |

The first PowerShell attempt stopped before compilation because the clean
`git status --porcelain` output was null and the script called `.Trim()`
on it. The status check was corrected to use an array and check Git's exit
code. The successful subsequent transcript explicitly records
`COMPILE_EXIT_CODE=0`, verifies both artifacts, records their sizes and
full SHA-256 hashes, and confirms that the source hash did not change.
No executable invocation appears in the supplied transcript.

**Interpretation:** This is a successful compile/link result for the exact
corrected source hash and recorded x64 toolchain. It supersedes neither the
earlier runtime FAIL/INCONCLUSIVE result nor its evidence. In particular,
the earlier error 87 did not establish the required runtime breakaway
denial with ERROR_ACCESS_DENIED (5). The corrected executable's runtime
behavior remains **NOT TESTED**.

**Next authorization gate:** A read-only native-execution preflight and
review of the exact binary, host/token conditions, fixed invocation, bounded
effects, timeout/failure handling, evidence retention, and post-run checks
must precede any execution. The previous one-time execution approval is
consumed. A new, separate explicit approval is required for one execution
of this exact binary. No rerun, cleanup, elevation, Service installation,
or production Worker activity is authorized by this compile/link result.


### 14. NATIVE-JOB-03 corrected-source native execution result (2026-12-09)

**Result: PASS for the bounded runtime breakaway-denial probe on the recorded host.** The user explicitly approved one execution of the corrected executable after the read-only preflight. The executable identity was revalidated immediately before launch.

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
| Runtime output | Job membership verified while suspended; breakaway creation denied with `ERROR_ACCESS_DENIED`; exactly one breakaway attempt reported |
| Report | `RESULT=EXPECTED_ACCESS_DENIED`; `WIN32_ERROR=5`; `CHILD_PID=0`; `CHILD_IN_ANY_JOB=NOT_CREATED`; `CHILD_EXIT_CONFIRMED=FALSE` |
| Probe exit code | `0` |
| Evidence directory | `%TEMP%\\WDS-P2-JOB03-{D4384198-F19D-432E-9AF1-6E2B0E8350B5}` |
| Post-run process check | `REMAINING_PROBE_PROCESSES=0` |
| Cleanup | **NOT PERFORMED**; evidence directory and compile artifacts retained |

The supplied runtime output establishes that the probe was assigned to the
intended Job while suspended and that its single fixed breakaway creation
attempt failed specifically with Win32 error 5 (`ERROR_ACCESS_DENIED`).
The helper emitted its expected PASS diagnostics and returned exit code zero.
The report's `CHILD_EXIT_CONFIRMED=FALSE` is consistent with
`CHILD_PID=0` and `CHILD_IN_ANY_JOB=NOT_CREATED`: no unexpected child
was created, so there was no child whose exit could be confirmed.

A separate read-only process query returned
`REMAINING_PROBE_PROCESSES=0`. The evidence directory was found and its
metadata was displayed. The attempted report-hash command did not produce a
SHA-256 value in the supplied transcript; therefore the report's own hash is
**not recorded**. This does not change the observed runtime result, but the
report hash must not be claimed as verified.

**Interpretation and limits:** NATIVE-JOB-03 Part A's expected runtime
breakaway-denial behavior is PASS for this exact helper, binary, invocation,
and Windows 10 Pro build 19045 x64 host. This does not prove arbitrary
malicious handle-duplication resistance, every Windows escape technique,
cross-version behavior, Service crash behavior, SQLite durability/recovery,
hard quota enforcement, or production Service/Worker safety. Part B remains
a bounded structural review of the fixed harness, not a general proof against
compromise of the Owner process.

**Authorization state:** The one-time native execution authorization is
consumed. No repeat execution is authorized. Cleanup remains a separate,
unapproved gate; preserve the evidence directory, executable, object, and
work directory. No elevation, Service installation, account/ACL/quota/volume
changes, or production Worker activity is authorized by this PASS.
