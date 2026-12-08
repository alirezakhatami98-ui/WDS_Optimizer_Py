# P2 — NATIVE-JOB-03 Contract: Breakaway and Job-Handle Transfer

**Status:** IMPLEMENTED; portable source-contract tests passed (48); MSVC compile/link PASS for the recorded source hash; native execution and cleanup NOT RUN / NOT AUTHORIZED  
**Date:** 2026-12-09  
**Branch:** `work/p2-windows-sandbox`  
**Parent plan:** `p2-native-feasibility-test-plan.md`, §4.3  
**Related source:** `tests/native/windows_job_tree_probe.c`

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
- **Unexpected creation success:** Do not resume the returned primary thread. While it remains suspended, query `IsProcessInJob` for the exact returned process handle and record the result. Request termination through that exact handle and wait boundedly. If the wait does not confirm exit, make one further termination request through the same handle and perform a second bounded wait. Close the process handle only after a signaled wait. If exit remains unconfirmed, emit a fatal diagnostic, retain the handle until Probe exit, preserve evidence, and return nonzero. This is bounded best-effort cleanup, not proof that the child was terminated; the test is FAIL/INCONCLUSIVE regardless of whether the child is reported inside or outside the expected Job.
- **Any other creation error, failed membership query, failed exit confirmation, or ambiguous state:** classify as FAIL/INCONCLUSIVE, preserve evidence, and stop. Do not retry process creation with different flags or use an uncontained fallback.

The probe must confirm that the caller making the breakaway request is itself in the intended Job immediately before the attempt. A failed precondition invalidates the test; it is not evidence that breakaway was denied.

### 2.3 Bounds

Use a single fixed attempt, a unique disposable correlation directory, bounded process and file counts, and explicit timeouts. Do not enumerate or terminate unrelated processes. Preserve logs and artifacts on failure or uncertainty. Cleanup requires its own review and approval.

## 3. Part B — Structural Job-handle transfer review

The implementation review and portable source-contract tests must establish the following for every process-creation path in the fixed harness:

- The controlling Job handle is created non-inheritable and remains owned by the designated Owner process.
- Every ordinary `CreateProcessW` call uses `bInheritHandles=FALSE`.
- Any use of `STARTUPINFOEX` with `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` is limited to explicitly required non-Job report/coordination handles. The Job handle must never appear in that list.
- No `DuplicateHandle` call, handle-broker path, or other explicit Job-handle transfer exists.
- Neither breakaway limit is enabled; no child-creation fallback removes the required Job assignment.
- The Job handle is not placed in command-line arguments, environment variables, files, named-pipe messages, or any other IPC payload.
- The observer receives only the exact process synchronization rights needed for observation and never receives a Job handle.
- Every observed process is checked for expected Job membership where the test design requires it; ordinary child/grandchild creation is checked independently of the breakaway attempt.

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

This document records design approval only. The following require separate explicit approvals after review of exact source, commands, expected effects, and cleanup:

1. Implement the fixed NATIVE-JOB-03 helper and source-contract tests.
2. Compile/link the exact reviewed source.
3. Execute the exact compiled binary once under a reviewed preflight and bounded procedure.
4. Clean up retained artifacts and disposable resources.

Approval of any earlier stage does not authorize a later stage.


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
