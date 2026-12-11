# P2 — NATIVE-JOB-04-HANDLE-AUDIT-01: Standalone Handle-Table Audit Helper Design

**Status:** DESIGN APPROVED; source implementation and portable tests authorized 2026-12-10 and in progress. Compile/link, native execution, ACL/security-descriptor changes, and cleanup remain unauthorized.
**Target branch:** `work/p2-windows-sandbox`
**Reference host:** Windows 10 Pro 22H2, build 19045, x64
**Related contracts:**
- `p2-native-job-04-handle-audit-contract.md`
- `p2-native-job-04-duplicatehandle-contract.md`
- `p2-native-job-04-contract.md`
- `p2-native-feasibility-test-plan.md`

## 1. Purpose and decision

Build a small, independent, repository-authored native feasibility helper that validates whether the candidate handle-audit mechanism can preserve a stable pre-fixture handle inventory and identify the exact handle delta created by a fixed fixture. The pre-fixture inventory is a measurement baseline only; it is not an allowlist that certifies ambient handles safe.

This helper is deliberately separate from `windows_job04_duplicatehandle_probe.c`. It is a test of the audit mechanism itself, not a test of Event/Section access policy, Job containment, a production Worker, or Service recovery. Its result is a prerequisite for later integration of in-process audits into Creator, Recipient, Observer, Owner, or Worker. A PASS here does not prove those later process-specific manifests.

The helper must fail closed. An unknown, missing, duplicate, uninspectable, structurally invalid, or inconsistent handle is never ignored, guessed, or automatically closed. Any uncertainty yields FAIL/INCONCLUSIVE and preserves evidence.

## 2. Scope and hard boundaries

### Included

- One fixed executable, one process under audit, and a bounded, source-defined fixture.
- Unnamed disposable kernel objects only.
- Runtime-resolved `NtQuerySystemInformation(SystemExtendedHandleInformation)`, `NtQueryObject(ObjectTypeInformation)`, and `CompareObjectHandles`.
- Complete enumeration of the target PID's handles, two-snapshot pre-fixture baseline stability, exact baseline-preservation and fixture-delta comparison, exact granted-access and handle-attribute checks, object identity/type cross-checks, and Snapshot A/B consistency.
- Deterministic positive and negative audit fixtures.
- Bounded local evidence, retained for review.

### Explicitly excluded

- No Service, production Worker, Python, plugin, shell, arbitrary command, network, named kernel objects, or user-supplied executable.
- No elevation, privilege enabling, account changes, real WDS-state ACL changes, volume/quota changes, or machine-wide configuration.
- No cross-process hostile `PROCESS_DUP_HANDLE` attack simulation.
- No attempt to inspect or alter unrelated processes beyond filtering the system snapshot to the exact helper PID.
- No cleanup or deletion of evidence/artifacts.
- No compile/link or native execution authorization.

The test remains tied to the reference host. Undocumented NT information-class layouts may change; no cross-version guarantee is implied.

## 3. Roles and process model

### 3.1 Audit Helper (the target)

The helper captures a stable pre-fixture inventory, creates and owns the fixed fixture, reaches a single-threaded audit barrier, audits its own table, writes its bounded report, and exits. It compares the pre-fixture inventory for stability and preservation, then compares only the post-baseline delta with the exact fixture manifest.

No helper thread, runtime subsystem, logger, telemetry component, crash reporter, or background facility may create or close handles during the audit interval. The implementation must avoid lazy initialization after the barrier. If a runtime or library changes the target handle inventory after the baseline, the fixture must fail closed. A stable pre-existing handle is recorded as ambient baseline state only; this audit does not certify that handle as safe.

### 3.2 Controller (external launcher)

Controller launches the fixed helper suspended with handle inheritance disabled, then resumes it. It retains only a restricted process handle sufficient for synchronization and, if needed, limited process query; it must not retain `PROCESS_DUP_HANDLE` or use `DUPLICATE_CLOSE_SOURCE` against the helper during the audit. The initial broad process/thread handles returned by process creation must be narrowed and closed before the helper reaches its audit barrier.

Controller does not inspect, mutate, or repair the helper's handle table. It observes only the exact helper process handle and the bounded report. A timeout or uncertain process state is inconclusive; Controller must not guess a PID-based replacement handle or silently start another attempt.

### 3.3 No third role or child process

There is no Recipient, Worker, Service, or child process. The fixture obtains Process and Thread object handles by opening the helper's own PID and current TID twice with fixed limited rights. This avoids a child process, a second executable, inherited handles, and any process-wide duplication capability over the target. The helper itself is the only audited process.

## 4. Fixture manifest

Before implementation, freeze a table listing every fixture handle expected after fixture construction. Separately capture the helper's pre-fixture handle inventory twice. That baseline is not a safety allowlist and does not establish that ambient handles are benign; it is used only to detect changes and calculate the fixture delta. The fixture manifest is generated by fixed source logic, not inferred from the observed post-fixture snapshot.

Each manifest row must include:

- stable fixture slot name;
- creator and owning PID;
- runtime numeric handle value (recorded only after creation);
- expected object type and independently retained reference identity;
- exact expected `GrantedAccess` mask;
- exact `HANDLE_FLAG_INHERIT` and `HANDLE_FLAG_PROTECT_FROM_CLOSE` state;
- whether the handle is part of the fixed fixture delta;
- creation point, intended lifetime, and exact close point;
- whether the handle is used as an independent reference for identity comparison.

**Proposed frozen fixture: five object types, two handles per object (10 persistent handles total).** The exact slot names and symbolic access masks must be constants in source and repeated in the case manifest:

| Object type | Primary handle | Independent reference handle | Construction and expected access |
|---|---|---|---|
| Event | `event.primary` | `event.reference` | Create one unnamed Event with default non-inheritable attributes; create the reference with `DuplicateHandle(..., DUPLICATE_SAME_ACCESS)`. Both are expected to report the actual `EVENT_ALL_ACCESS` mask returned by the creation path. |
| Section | `section.primary` | `section.reference` | Create one unnamed 4 KiB page-file-backed Section with `PAGE_READWRITE`; duplicate the reference with `DUPLICATE_SAME_ACCESS`. Both are expected to report the frozen reference-build `CreateFileMapping` mask `0x000F0007` (`STANDARD_RIGHTS_REQUIRED | SECTION_QUERY | SECTION_MAP_READ | SECTION_MAP_WRITE`). This is not `SECTION_ALL_ACCESS` (`0x000F001F`), which additionally includes `SECTION_MAP_EXECUTE` and `SECTION_EXTEND_SIZE`. No view is mapped. |
| Process | `process.primary` | `process.reference` | Call `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, GetCurrentProcessId())` twice. Both masks must match that exact requested mask. |
| Thread | `thread.primary` | `thread.reference` | Call `OpenThread(THREAD_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, GetCurrentThreadId())` twice. Both masks must match that exact requested mask. |
| Job | `job.primary` | `job.reference` | Create one unnamed, unconfigured Job Object with default non-inheritable attributes; duplicate the reference with `DUPLICATE_SAME_ACCESS`. Both are expected to report the actual `JOB_OBJECT_ALL_ACCESS` mask returned by creation. No process is assigned and no limit is changed. |

The Event, Section, and Job reference duplicates are **fixture construction**, not audit duplicates. `DUPLICATE_SAME_ACCESS` is permitted only for these paired reference handles. The per-entry audit duplicate remains zero-requested-access with options zero, never `DUPLICATE_SAME_ACCESS`. The two Process and two Thread handles are opened independently. Each pair must pass `CompareObjectHandles`; each handle must independently pass type/access/attribute inspection. All ten handles must be non-inheritable and have `HANDLE_FLAG_PROTECT_FROM_CLOSE` clear. No security descriptor or ACL is modified. If the exact access mask returned by any creation/open API differs from the frozen symbolic expectation, the case is INCONCLUSIVE/FAIL; do not silently learn or update the manifest from observed values.

The inventory model must explicitly distinguish:
1. **Stable pre-fixture baseline handles**, captured in two consecutive snapshots and required to remain unchanged. Their presence is tolerated for delta measurement only; it does not certify their safety.
2. **Expected persistent fixture handles**, added after the baseline and required to match the fixed fixture manifest exactly.
3. **Temporary audit handles**, created only while inspecting entries; these must all be closed before Snapshot B and absent from it.
4. **Deliberate negative-control deltas**, such as HAT-02's extra handle and HAT-10's retained audit duplicate. These are never accepted as valid fixture inventory; they must be counted and cause the corresponding fixture validation to reject.

No wildcard fixture entries, access-mask subsets, “at least N handles” rules, or unaccounted post-baseline handles are permitted.

## 5. Snapshot and exact comparison algorithm

### 5.1 Snapshot acquisition

Resolve `NtQuerySystemInformation` dynamically from `ntdll.dll`. Query class `SystemExtendedHandleInformation` (candidate class value `0x40`). Buffer growth is bounded, integer-overflow checked, and retried only for documented buffer-size status values already specified by the handle-audit contract. Validate returned byte length, header size, entry count, architecture-dependent structure extent, and every entry boundary before dereferencing.

A successful NTSTATUS is not sufficient. Missing API, unexpected status, malformed buffer, impossible count, unknown layout, or incomplete enumeration is FAIL/INCONCLUSIVE. Do not fall back to `GetProcessHandleCount` or a different undocumented structure.

Filter entries by both the helper PID and its recorded process creation identity. For each target entry, preserve only the fields required for comparison and diagnostics. Raw kernel object pointers are transient, in-memory comparison aids only; never write them to reports or persist them.

### 5.2 Exact allowlist comparison

For the two pre-fixture snapshots, build the complete target-PID inventories and require identical handle-value sets and identical `Object`, `GrantedAccess`, `ObjectTypeIndex`, and `HandleAttributes` fields. If they differ, stop as INCONCLUSIVE before creating the fixture.

For each post-fixture snapshot:

1. Build a complete set of all entries owned by the exact helper PID and reject duplicate numeric handle values.
2. Require every baseline handle to remain present with all compared fields unchanged.
3. Require every newly observed handle to belong to the fixed fixture manifest; reject every unaccounted post-baseline handle.
4. Require the fixture delta to contain exactly the expected persistent fixture handles. A deliberate negative-control extra or missing handle must make fixture validation fail, not become an accepted exception.
5. For every matched fixture handle, compare exact granted-access mask and exact handle attributes; no subset/superset acceptance.
6. Call `GetHandleInformation` on the original in-process handle and compare inherit/protect flags with the fixture policy.
7. Verify expected object type and identity using the accepted zero-requested-access audit-duplicate method, `CompareObjectHandles`, and `NtQueryObject(ObjectTypeInformation)`. Never request `DUPLICATE_SAME_ACCESS` for an audit duplicate and never infer the original handle's access from the duplicate.
8. Close each temporary audit duplicate through checked close logic before proceeding to Snapshot B.

An unknown post-baseline handle is never closed or silently allowed. A stable baseline does not establish that pre-existing handles are safe. The helper must not “repair” a mismatch by closing it, reopening by PID, or adjusting the fixture manifest to match the observed table.

### 5.3 Two-snapshot consistency

At the declared quiescent barrier:

- Two consecutive baseline snapshots are captured before fixture construction. They must have identical target-process handle-value sets and identical relevant per-entry fields. This baseline is a delta reference only, not a safety allowlist.
- Snapshot A is captured after fixture construction and before any per-handle temporary audit duplicates are opened. The helper requires the baseline to be preserved and the post-baseline delta to equal the exact fixture manifest.
- Every expected fixture handle is inspected.
- All temporary audit handles are closed and their closure is checked.
- Snapshot B is captured after the audit handles are closed.
- Snapshot B must preserve the same baseline and exact fixture delta as Snapshot A, with identical target-process handle-value sets and identical relevant per-entry fields. HAT-10 must fail this comparison because its deliberately retained audit duplicate is an unaccounted extra handle.
- `GetProcessHandleCount` before/after is recorded only as a secondary count consistency check. It never substitutes for set comparison.

The helper must verify its own PID and creation time at both ends. Any mismatch, missing entry, duplicate, unexpected entry, inability to prove temporary-handle closure, or snapshot instability is FAIL/INCONCLUSIVE.

Two matching snapshots are a consistency check, not a mathematical proof that no external mutation occurred between observations. The design therefore also requires that no other process retain `PROCESS_DUP_HANDLE` over the helper and that the helper remain single-threaded and quiescent. This is a source-review and launch-ordering assumption, not an OS-enforced isolation guarantee.

## 6. Deterministic test cases

Each case runs in a **fresh helper process** with a fresh fixture and case-specific exact manifest. Controller runs cases serially; at most one helper is live at a time. An expected negative-control rejection is a successful test outcome and may be followed by the next case only after the exact helper process is confirmed signaled and its report is validated. Any unexpected result, timeout, uninspectable process, or evidence ambiguity stops the entire sequence; no retry or next case is allowed.

| Case | Deliberate condition | Required audit result |
|---|---|---|
| HAT-01 | Normal exact fixture | PASS; stable baseline preserved and exact ten-handle fixture delta accepted |
| HAT-02 | One extra unlisted handle | REJECT |
| HAT-03 | One expected handle has less granted access than the frozen policy expectation | REJECT |
| HAT-04 | Wrong object type in an expected slot | REJECT |
| HAT-05 | Inherit flag set where manifest requires non-inheritable | REJECT |
| HAT-06 | One expected handle absent | REJECT |
| HAT-07 | Duplicate/ambiguous matching snapshot entry, if safely injectable at parser boundary | REJECT/INCONCLUSIVE |
| HAT-08 | Snapshot buffer malformed, truncated, or count exceeds returned extent through a deterministic parser fixture | REJECT |
| HAT-09 | Pre/post snapshot differs | REJECT/INCONCLUSIVE |
| HAT-10 | Temporary audit duplicate remains open at final snapshot | REJECT |

Negative cases must be deterministic and local to the helper's own fixture or pure parser test inputs. Do not mutate unrelated processes or system state to induce a race. If an OS-level inconsistent snapshot cannot be safely and deterministically induced, test the comparison/parser boundary with fixed synthetic buffers and explicitly state that this does not simulate a kernel race.

The helper must not continue to later cases after a process, handle, or evidence state becomes ambiguous. Each case's outcome and reason must be explicit.

## 7. Evidence and reporting

The bounded helper report must include:

- test ID, case ID, result, phase, and fixed helper version;
- OS version/build/architecture and process architecture;
- PID and process creation time;
- API-resolution results and NTSTATUS/Win32 errors;
- snapshot buffer capacities, returned lengths, entry counts, retry count, and target-process entry counts;
- baseline handle count, expected fixture-delta count, and observed total counts;
- for each manifest slot: numeric handle value, expected/observed type, exact access mask, inherit/protect flags, identity comparison result, and outcome;
- explicit counts and bounded identifiers for unexpected, missing, duplicate, and mismatched entries;
- pre/post set and field-consistency result;
- temporary audit-handle create/close results;
- each positive/negative case result;
- the helper's **planned** exit code and result classification. The helper cannot truthfully report its actual final exit code or the SHA-256 of the complete report file containing that hash. Controller records the observed exit code from the exact signaled process handle and computes the report SHA-256 after helper exit in a separate Controller-owned sidecar/transcript. Source and executable hashes are likewise captured by external read-only preflight.

Never log raw kernel object pointers, unrelated process handles, unrelated process command lines, credentials, or secret data. Source and executable SHA-256 values must be captured by the external read-only preflight against the exact repository revision and binary; the helper must not self-assert these values as trusted provenance. Controller creates a unique evidence directory before launch. The helper opens its report file only **after Snapshot B**, using exclusive creation, writes a bounded report, calls `FlushFileBuffers`, and closes it. This report-file handle is deliberately outside the audited interval; it must not be represented as part of the Snapshot A/B allowlist. Controller waits on the exact restricted process handle, confirms it signaled, obtains the actual exit code, hashes the closed report, and writes the external sidecar. If report writing, flush, close, Controller hashing, or sidecar writing fails, the case cannot pass. All evidence is retained.

## 8. Result classification

**PASS** only when:
- all required APIs resolve and all structures are validated on the reference host;
- the two pre-fixture baseline snapshots are stable, every baseline handle is preserved unchanged, and the post-baseline fixture delta exactly equals the frozen fixture manifest;
- every expected handle's exact access, type, identity, and attributes are verified;
- every temporary audit handle is closed and absent from the final table;
- pre/post snapshots match on all required fields;
- every positive control passes and every negative control is rejected;
- evidence is complete, bounded, and internally consistent.

**FAIL** when a deterministic test demonstrates that an invalid inventory is accepted, a required property mismatches, or a temporary audit handle remains.

**INCONCLUSIVE** when APIs/layouts are unavailable or ambiguous, enumeration is incomplete, access is denied, evidence is incomplete, or a race/consistency condition cannot be resolved.

For JOB-04 integration, FAIL and INCONCLUSIVE both mean the minimal-table property remains unproven. Neither permits weakening the manifest or substituting source review/count-only checks.

## 9. Implementation sequence and separate gates

Source implementation and portable-test work are authorized. Proceed in this order; compile/link, native execution, and cleanup remain separate approval gates:

1. Add the design contract and test matrix to repository documentation.
2. Implement a pure, bounded parser/comparator for captured snapshot buffers, with synthetic malformed-buffer tests.
3. Implement the fixed native helper and exact manifest fixture.
4. Add portable source-contract tests for API resolution, bounds checks, allowlist comparison, temporary-handle closure, pre/post comparison, fail-closed behavior, and forbidden operations.
5. Review source and tests; resolve every finding before any compile request.
6. Request separate compile/link approval for an exact source commit and command.
7. If compile/link passes, review exact binary hash and read-only preflight; request separate one-time native execution approval.
8. Review retained evidence. Cleanup remains a separate approval.

No step above is implicitly authorized by approval of this design or by source-implementation approval.

## 10. Relationship to existing JOB-04 helper

The existing `tests/native/windows_job04_duplicatehandle_probe.c` remains a selected-handle access-right probe. It must not be described as a complete handle-table audit. This standalone feasibility helper is a prerequisite, not a replacement, for later integration. After a successful standalone audit, a separate implementation and test change must integrate the audit at each exact JOB-04 process barrier and define the complete per-role allowlist, including unavoidable runtime and evidence handles.

## 11. Open design constraints

The source-level design review questions below are resolved by the accepted decisions in §12. Any newly discovered conflict must be documented and reviewed before it is treated as settled:

- exact minimal fixture handle inventory and exact access masks for the reference build;
- whether a fixed child process is necessary to cover Process/Thread object types or whether those types should be covered in a separately scoped fixture;
- how the helper avoids CRT/runtime lazy handle creation after the barrier;
- exact handling of object type-index resolution and same-snapshot identity comparisons without persisting kernel pointers;
- deterministic parser injection interfaces for malformed and inconsistent snapshots;
- exact evidence format, byte limits, and hash procedure;
- exact Controller launch and restricted-handle narrowing sequence.

If any of these cannot be resolved without broadening privileges, introducing a process-wide duplication capability, or changing machine state, stop and revise the design before implementation.


## 12. Design review resolution — frozen details (2026-12-10)

This section resolves the open design questions in §11. The user reviewed and accepted this revision on 2026-12-10. That acceptance is design approval; implementation authorization is recorded separately.

### 12.1 Minimal fixture and process topology

Adopt the five-type, ten-handle fixture in §4: paired Event, Section, Process, Thread, and Job handles in one helper process. No child process is required. The Process and Thread pairs refer to the helper's own PID and current TID; the Event, Section, and Job pairs each refer to one unnamed object. The Job remains unconfigured and empty. The Section is 4 KiB and page-file-backed; no view is mapped. No ACL, DACL, token, volume, or machine setting is changed.

The exact masks are the symbolic masks in §4. Event and Job creation APIs return broad creation handles; this is acceptable only inside this isolated helper and no such handle is transferred to another process. The Section handle is created through the Win32 `CreateFileMapping(PAGE_READWRITE)` path and uses the frozen reference-build granted-access mask `0x000F0007`; do not label it `SECTION_ALL_ACCESS` or infer execute/extend-size rights. This numeric expectation is specific to the reviewed Windows 10 build 19045 x64 reference host and must fail closed if it differs on that host. Process/Thread masks are the exact limited masks specified in §4. The runtime audit must compare the measured original-handle GrantedAccess with these frozen expectations, not with the requested value alone.

### 12.2 Reference identity and audit duplicates

Every object has exactly two persistent handles. The pair is an independently retained identity reference. `CompareObjectHandles(primary, reference)` must return true for each pair. The type name from `NtQueryObject(ObjectTypeInformation)` must match the expected type string. The snapshot's `ObjectTypeIndex` is treated as an opaque, build/runtime-local cross-check only; it is not a stable identifier across boots or Windows versions.

For each of the ten persistent handles, create a temporary audit duplicate with `DuplicateHandle`, `dwDesiredAccess=0`, `bInheritHandle=FALSE`, and `dwOptions=0`. Do not use `DUPLICATE_SAME_ACCESS` for these audit duplicates. Compare the temporary duplicate with the pair's other persistent handle using `CompareObjectHandles`, query its object type, then close it and verify closure before Snapshot B. The duplicate's access is not used to infer the original handle's GrantedAccess.

### 12.3 Runtime and startup handle control

Use a Win32-only helper with no console subsystem, no standard I/O, no CRT startup, no logging/telemetry/crash-reporting library, no worker threads, and no lazy DLL loading after the audit barrier. Prefer a custom process entry point and direct Kernel32/NTDLL calls. Resolve `NtQuerySystemInformation` and `NtQueryObject` from the already-loaded `ntdll.dll`, and resolve `CompareObjectHandles` from the already-loaded `KernelBase.dll` before fixture creation; do not load a DLL after the audit barrier. Memory allocation uses the process heap; no file is opened until after Snapshot B. Before creating the fixture, verify that the sole helper thread is not impersonating and that the required privilege state is unchanged; close any temporary token handle before fixture creation. The implementation must source-review every import and every API that can create a kernel handle. Any handles already present before fixture construction are captured in the stable baseline and remain explicitly unclassified by this probe; their stability must not be presented as proof of safety. Every handle created after the baseline must be attributable to the fixed fixture, or the helper must fail closed. No blanket post-baseline “runtime handles” allowance is permitted.

The helper remains single-threaded from baseline capture through Snapshot B. It records PID and process creation time before the baseline and validates identity after Snapshot B. The Process pair remains part of the ten-handle fixture. It records the current TID and verifies it has not changed. Stable baseline handles are tolerated only as pre-existing state for delta comparison; their security properties are outside this probe's claim.

### 12.4 Negative-control realization

- HAT-01: stable pre-fixture baseline plus exactly ten fixture handles; accept only the exact fixture delta.
- HAT-02: add one extra unnamed Event handle after the manifest is frozen; reject the unlisted numeric handle.
- HAT-03: retain the frozen `EVENT_ALL_ACCESS` policy expectation but replace the designated primary handle with a same-object duplicate restricted to `SYNCHRONIZE`; reject the observed GrantedAccess mismatch. The expected policy value is never changed to match the negative fixture. This is a negative fixture, not a production access policy.
- HAT-04: populate the designated Event slot with a Section handle while the manifest expects type Event; reject the type mismatch.
- HAT-05: create the designated Event handle with `SECURITY_ATTRIBUTES.bInheritHandle=TRUE`; reject the inherit-flag mismatch. This is confined to the helper and no child inherits it.
- HAT-06: create the expected handle and close it before Snapshot A; reject the missing slot.
- HAT-07 and HAT-08: feed synthetic, bounded snapshot buffers to the pure parser/comparator; reject duplicate entries, malformed lengths, overflowed counts, and truncated entries. Do not attempt to corrupt a live kernel snapshot.
- HAT-09: feed two individually valid synthetic snapshots with one changed field or handle set; reject pre/post inconsistency. This tests comparator behavior, not a kernel race.
- HAT-10: deliberately retain one audit duplicate through Snapshot B; reject the extra handle. This case must be isolated in its own helper process and must not proceed to later cases.

A negative fixture changes only the one named property under test. Every other field remains exactly as declared for that case. The expected case result is REJECT; if the audit accepts it, the test suite fails.

### 12.5 Controller launch and evidence boundary

Controller launches the fixed helper suspended with `bInheritHandles=FALSE` and a command line containing only the fixed case identifier (`HAT-01` through `HAT-10`) and the Controller-created evidence-directory path. The helper accepts only those ten case identifiers and a validated absolute evidence path; it does not interpret commands or arbitrary input. Controller duplicates the broad `CreateProcessW` process handle into a second local handle with only `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`, closes the original broad process handle, and uses only the restricted handle for waiting, process identity, and exit-code retrieval. It duplicates the primary-thread handle into a local `THREAD_SUSPEND_RESUME` handle, closes the original broad thread handle, calls `ResumeThread` exactly once (accepting only the expected prior suspend count), and closes the thread handle. Controller never holds `PROCESS_DUP_HANDLE` or `PROCESS_TERMINATE` access to the helper after launch. Controller waits in bounded slices and enforces a 60-second total per-case deadline. If the helper remains unresolved, Controller does not terminate it or start another case; it retains every still-open exact process/thread handle in a PowerShell-session global registry and stops. The PowerShell session must remain open while the unresolved process is being reconciled. Closing that host releases its handles; it does not terminate the helper, and a later run must independently preflight for a surviving same-basename process.

The helper writes its report only after Snapshot B. Controller observes exact process termination through the restricted process handle, then computes the report SHA-256 and records the actual exit code and hash in a separate sidecar/transcript. The helper report contains only the planned exit code. The sidecar is outside the helper's audited handle table.

### 12.6 Snapshot identity and limits

The global snapshot is filtered to the helper PID. Before fixture creation, two consecutive snapshots must establish a stable baseline. Process creation time is captured before that baseline and checked after Snapshot B to guard PID ambiguity. Each post-fixture snapshot must preserve every baseline handle unchanged and contain exactly the declared fixture delta; Snapshot A and B must match on the full target handle-value set and compared fields except for the deliberate HAT-10 leak, which must be detected and rejected. If the Object pointer field is nonzero and stable for every target entry, it is compared in memory as additional evidence; it is never persisted. Object pointer availability is not assumed to be a portable contract. Object identity is established primarily by the paired reference handles and `CompareObjectHandles`.

The snapshot's ObjectTypeIndex is not interpreted using a hard-coded global table and is never compared across Windows builds. The actual type name is obtained from `NtQueryObject(ObjectTypeInformation)` and compared with the fixed expected type string. Any unknown layout, zero/ambiguous identity result, incomplete enumeration, or unexpected startup handle is INCONCLUSIVE/FAIL.

### 12.7 Exact limits and stop conditions

- Maximum concurrent test processes: Controller + one fixed helper.
- Maximum persistent fixture handles: 10 in normal cases; one additional handle only in HAT-02; one deliberate audit duplicate retained only in HAT-10.
- Maximum Section size: 4 KiB.
- Maximum snapshot buffer: 64 MiB. Start at 1 MiB; permit at most seven query attempts, doubling the buffer (or growing to the validated returned required length when larger) without exceeding 64 MiB. If the cap is insufficient, return INCONCLUSIVE; never allocate from an unchecked ReturnLength or grow without a fixed bound.
- Maximum helper report: 16 KiB; Controller sidecar/transcript: 16 KiB, excluding the separately captured console transcript.
- Per-case helper wait: 60 seconds maximum total, measured from immediately after successful process creation. Controller polls in waits of at most 10 seconds. `WAIT_OBJECT_0` confirms termination; `WAIT_TIMEOUT` continues only while the total deadline remains; `WAIT_FAILED` or any other status is an immediate fail-stop condition. If the deadline expires or process termination cannot be established, Controller preserves all still-open exact process/thread handles in `$global:WdsP2HandleAuditRetainedHandles`, emits a warning, and stops without starting another case, terminating the helper, or performing cleanup. The PowerShell session must remain open to keep those handles alive. Closing the PowerShell host releases its handles but does not terminate a still-running helper; the next attempt must first detect and reconcile any surviving helper process. The same bounded retention path applies to failures before `ResumeThread`, including a helper that remains suspended. Snapshot query retry count and buffer growth are independently bounded in source.
- Controller runs each case once in a fresh helper process. An unexpected result or uncertainty stops the sequence; no automatic retry.
- Evidence directory and all compile artifacts remain retained; no cleanup is authorized.



### 12.8 API and platform qualification

- Microsoft documents `CompareObjectHandles` as comparing whether two handles refer to the same underlying kernel object without requiring object-specific access rights. It is supported on Windows 10 desktop and later; the reference Windows 10 Pro build 19045 is within that stated support range. The function is exported by `KernelBase.dll`; resolve it before the audit barrier and fail closed if unavailable. See [Microsoft CompareObjectHandles](https://learn.microsoft.com/en-us/windows/win32/api/handleapi/nf-handleapi-compareobjecthandles).
- Microsoft documents `THREAD_QUERY_LIMITED_INFORMATION` and `SYNCHRONIZE` as thread access rights, and `OpenThread` accepts an explicit desired-access mask and inheritance flag. See [Thread Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/procthread/thread-security-and-access-rights) and [OpenThread](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-openthread). Process limited-query and synchronization rights are likewise documented in [Process Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/procthread/process-security-and-access-rights).
- Microsoft explicitly warns that `NtQuerySystemInformation` may be altered or unavailable in future Windows versions. The specific `SystemExtendedHandleInformation` information class and its entry layout are not a supported stable Win32 contract. This helper is therefore a **build-specific feasibility probe**, not a production portability or security guarantee. See [NtQuerySystemInformation](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntquerysysteminformation) and the documented status note for the extended handle-entry layout in the [technical structure reference](https://geoffchappell.com/studies/windows/km/ntoskrnl/api/ex/sysinfo/handle_table_entry_ex.htm).
- A PASS establishes only that the chosen audit method produced the required evidence on the tested Windows 10 Pro 22H2 build 19045 x64 host. It does not convert an undocumented system-information class into a supported API contract, and it does not authorize relying on it in the production Worker without a separate platform-support and fallback decision.



## 13. Source implementation record (2026-12-10)

The fixed helper, portable parser, and source-contract tests were implemented on the original work branch. The first authorized native run stopped at HAT-01 because the original absolute ten-handle allowlist incorrectly rejected ambient handles already present in the helper process. That run did not establish a handle-audit PASS; only HAT-01 ran, and HAT-02 through HAT-10 did not execute.

## 14. Baseline/delta correction (2026-12-10)

The correction is implemented on the isolated branch fix/p2-handle-audit-baseline, created from the exact pre-correction commit 54f2d5092f01d6fb3ab9e775539b58a269dd4e82. The original work/p2-windows-sandbox branch is not modified by these commits.

The corrected model is:

1. After API resolution, impersonation check, and process-identity capture, take two consecutive snapshots before fixture construction.
2. Require the two baseline snapshots to have identical target-PID handle sets and identical compared fields. An unstable baseline stops as INCONCLUSIVE before fixture creation.
3. Preserve the first baseline snapshot in memory.
4. Create the fixture and capture Snapshot A. Require every baseline handle to remain unchanged and require the post-baseline delta to equal the exact ten-handle fixture manifest.
5. Inspect the fixture, close temporary audit duplicates except for the deliberate HAT-10 negative control, then capture Snapshot B.
6. Require Snapshot B to preserve the baseline and exact fixture delta. Any unaccounted extra, missing fixture handle, changed baseline handle, access mismatch, type mismatch, or attribute mismatch is rejected.
7. HAT-02's extra handle and HAT-10's retained audit duplicate are counted as unexpected post-baseline handles; neither is silently allowlisted.
8. HAT-03 keeps the frozen EVENT_ALL_ACCESS expectation and substitutes a same-object duplicate restricted to SYNCHRONIZE. HAT-04 keeps the Event policy expectation while substituting a Section object. Negative fixtures do not rewrite their expected policy to match the observed mismatch.

The pure Python comparator now separates stable-baseline comparison, baseline-preservation/fixture-delta comparison, and pre/post comparison. Portable tests cover baseline instability, baseline changes/removals, fixture extras/missing handles, and access/type/attribute mismatches. Native source-contract tests assert the corrected source structure and negative-fixture semantics.

**Important limitation:** a stable baseline is not proof that ambient handles are benign, safe, or authorized. It only establishes a stable starting inventory and permits exact measurement of changes caused by this fixed fixture. This probe does not classify the security meaning of ambient handles.

**Validation status:** GitHub source edits and commit creation have completed. The portable tests have not been executed in this environment; the user must run them locally and report the results. No C compile/link, PowerShell Controller execution, native helper execution, ACL/security-descriptor change, elevation, machine configuration, or cleanup has been performed as part of this correction. Compile/link, native execution, and cleanup remain separate approval gates.

## 15. Section granted-access mask correction (2026-12-10)

The corrected HAT-01 run established a stable 52-handle baseline and an exact ten-handle fixture delta. Identity and type checks passed, but both Section handles reported `0x000F0007` while the source expected `0x000F001F`. The two values are not interchangeable: `0x000F001F` is `SECTION_ALL_ACCESS` and includes `SECTION_MAP_EXECUTE` and `SECTION_EXTEND_SIZE`; the fixed Win32 `CreateFileMapping(PAGE_READWRITE)` fixture on the reference Windows 10 build 19045 x64 host produced `0x000F0007`, comprising `STANDARD_RIGHTS_REQUIRED | SECTION_QUERY | SECTION_MAP_READ | SECTION_MAP_WRITE`.

The source expectation is corrected to the observed, explicitly frozen reference-build mask. Exact GrantedAccess comparison remains unchanged; no subset/superset relaxation or runtime learning is introduced. This is a build-specific feasibility expectation, not a claim that the numeric mask is a universal Win32 contract across Windows versions. If it differs on the reference host in a future run, the helper must fail closed and the discrepancy must be reviewed.

No native rerun, compile/link, Controller execution, ACL/security-descriptor change, elevation, machine configuration, Service/Worker execution, or cleanup is authorized or performed by this source correction.


## 16. Controller bounded-wait correction (2026-12-11)

The initial Controller used an unbounded wait loop after the first 10-second wait slice. Its `finally` path also waited indefinitely when process termination could not be confirmed. This could prevent the operator from regaining the PowerShell prompt and made the claimed bounded/fail-stop behavior incomplete.

The Controller now applies a **60-second total per-case deadline**, measured from immediately after process creation. It polls with waits no longer than 10 seconds. `WAIT_OBJECT_0` establishes process termination; `WAIT_TIMEOUT` is retried only while time remains; `WAIT_FAILED` and every other unexpected wait status stop the case immediately. The `finally` path uses the same deadline, so errors before or during resume cannot re-enter an unbounded wait.

If process termination remains unresolved at the deadline, Controller does not call `TerminateProcess`, does not launch a later case, and does not close any still-open process/thread handles. It records the exact handle values, case, PID, and evidence directory in the PowerShell-session global list `$global:WdsP2HandleAuditRetainedHandles` and emits explicit warnings. The operator must keep that PowerShell session open while independently reconciling the process. Closing the PowerShell host releases its handles but does not terminate a still-running helper; any subsequent attempt must first perform a fresh process preflight and reconcile any surviving helper. No cleanup, ACL change, elevation, or system configuration is performed.

Portable source-contract tests now assert the total deadline, bounded wait slices, recognized timeout status, fail-stop behavior, and retention-before-close ordering. These are source/test/documentation changes only. They do not authorize or perform Controller execution, native helper execution, compile/link, ACL/security-descriptor changes, elevation, machine configuration, Service/Worker execution, or cleanup.
