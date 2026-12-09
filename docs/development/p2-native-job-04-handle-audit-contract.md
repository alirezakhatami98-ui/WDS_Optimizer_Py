# P2 — NATIVE-JOB-04-HANDLE-AUDIT-01 Contract: Effective Handle-Table Audit Feasibility

**Status:** DESIGN DOCUMENTED ONLY; implementation, portable tests, compile/link, native execution, and cleanup NOT AUTHORIZED
**Date:** 2026-12-09
**Branch:** `work/p2-windows-sandbox`
**Parent:** `p2-native-job-04-contract.md`, Observer and Worker handle-table audit requirements
**Plan:** `p2-native-feasibility-test-plan.md`, §4.4

## 1. Purpose and decision to be made

This bounded feasibility test asks whether a fixed, benign user-mode helper on the reference Windows 10 Pro 22H2 x64 build 19045 can produce a sufficiently complete and internally consistent audit of its effective handle table to validate the JOB-04 Observer and Worker manifests.

The audit must distinguish every open handle in the target process and verify, for each expected handle:

- process identity and numeric handle value;
- object type;
- object identity against a known, independently retained reference to the expected object;
- exact granted access mask;
- handle attributes, including inheritability;
- absence of every unlisted handle.

A handle count, source-code inventory, or successful API call is not by itself an effective-table audit. If any required property cannot be established reliably, the result is FAIL/INCONCLUSIVE and JOB-04 remains unproven. This test must not weaken the JOB-04 manifest.

This contract is a design and test specification only. It does not authorize implementation, portable tests, compilation, native execution, cleanup, Service installation, elevation, account/ACL/volume/quota changes, or production Worker activity.

## 2. Scope and fixed test boundary

The helper is a repository-authored, fixed-purpose native executable. It must not load Python, plugins, scripts, shells, arbitrary commands, network clients, or production components.

The first feasibility implementation, if separately authorized, is limited to:

1. creating a fixed set of known kernel objects and handles in the helper process;
2. retaining independent reference handles for identity comparisons;
3. creating a deliberately specified handle inventory with known access masks and inheritance flags;
4. reaching a quiescent audit barrier;
5. collecting and validating the helper's own handle-table snapshot;
6. exercising fixed positive and negative audit fixtures;
7. writing bounded evidence and exiting.

No Job object is required for the initial audit-only helper. No Service, real Worker, plugin, user account, ACL, volume, quota, or persistent machine setting may be created or modified. A later test of remote-process auditing would require a separate design and approval; this contract does not silently authorize it.

The test is tied to Windows 10 Pro 22H2 build 19045 x64. It makes no cross-version or production compatibility claim.

## 3. Candidate audit mechanism — explicitly experimental

### 3.1 Candidate data source

The leading candidate is runtime-resolved `NtQuerySystemInformation` with information class `SystemExtendedHandleInformation` (commonly identified as class `0x40`). The returned extended handle-table entries are expected to expose, for each system handle, fields corresponding to:

- object pointer (opaque kernel address);
- owning process ID;
- handle value;
- granted access mask;
- object type index;
- handle attributes.

**This information class and its returned structures are not a stable documented Win32 contract.** Microsoft states that `NtQuerySystemInformation` and its returned structures are internal and subject to change or removal. It must be resolved dynamically from `ntdll.dll`; missing entry point, unsupported class, unexpected structure layout, malformed lengths, or inconsistent results are not recoverable conditions.

The implementation must not rely on a copied structure definition without validating architecture, alignment, returned buffer lengths, entry count, and bounds on the exact reference build. It must not use a fixed maximum buffer that can silently truncate the table. Buffer growth must be bounded, checked for integer overflow, and terminate with FAIL/INCONCLUSIVE if a complete result cannot be obtained.

Raw kernel object-pointer values must never be treated as durable identifiers, persisted as security evidence, or exposed in ordinary logs. They may only be used transiently, if at all, within one validated snapshot. The audit must not assume pointer values remain stable across snapshots or reboots.

### 3.2 Per-handle inspection

For every expected handle value in the helper's own process:

1. Locate exactly one matching entry for the helper PID and numeric handle value in the extended system snapshot.
2. Compare the returned granted-access mask against the exact expected mask; no subset/superset acceptance.
3. Resolve the entry's object type index against known controlled reference handles of the expected types. Type indices are runtime values, not hard-coded constants.
4. Duplicate the expected handle into the same helper process as a non-inheritable audit handle with **zero requested access** (do not use `DUPLICATE_SAME_ACCESS`). This avoids creating a second handle with the original handle's potentially broad rights. Compare the zero-access duplicate with the independently retained reference using `CompareObjectHandles` where supported, and query the duplicate with `NtQueryObject(ObjectTypeInformation)` to cross-check its object type.
5. Treat the `GrantedAccess` field from the validated `SystemExtendedHandleInformation` snapshot as the source for the **original handle's** exact granted-access mask; compare it exactly with the expected manifest. Do not compare `NtQueryObject(ObjectBasicInformation)` on the zero-access duplicate with the original handle's access mask: that query describes the duplicate, not the original. If the zero-access duplicate cannot be queried for type or compared for identity on the reference build, classify the result as INCONCLUSIVE rather than requesting broader duplicate rights.
6. Call `GetHandleInformation` on the original in-process handle and require `HANDLE_FLAG_INHERIT` and `HANDLE_FLAG_PROTECT_FROM_CLOSE` to match the expected attributes. Do not infer the original handle's inheritance state from a newly duplicated, non-inheritable audit handle.

The duplication and query operations themselves create temporary audit handles. Their exact creation, rights, lifetime, and closure must be included in the audit procedure. The helper must take its baseline snapshot before opening temporary audit duplicates and must close every temporary duplicate before the final post-audit snapshot. The final snapshot must contain no audit-created handle.

`NtQueryObject` is also dynamically resolved and treated as a candidate with explicit failure handling. The implementation must not assume that a successful query alone proves the original handle's identity or inheritance state. `CompareObjectHandles` is a documented Win32 function on supported systems, but availability must be checked at runtime; if unavailable on the reference build, object-identity verification is not silently skipped.

### 3.3 Cross-checks and what they do not prove

The candidate audit output must be cross-checked against:

- the helper's fixed source-level create/duplicate/close inventory;
- independently retained reference handles for each expected object;
- `GetProcessHandleCount` as a secondary count consistency check only;
- `GetHandleInformation` for original in-process handle flags;
- repeated complete snapshots taken at the declared quiescent barrier.

No one cross-check substitutes for another. In particular:

- `GetProcessHandleCount` does not identify handles, object types, access masks, or object identity.
- `GetHandleInformation` reports only selected handle flags; it does not report object type, identity, or granted access.
- `NtQueryObject(ObjectBasicInformation)` on a duplicate reports information about that duplicate; it does not by itself establish the original handle's inheritability or prove the complete table contains no other handles.
- Source review cannot detect a runtime-created or unexpectedly retained handle.
- A matching count cannot establish a matching inventory.

## 4. Quiescence and snapshot consistency

The audit helper must use a single-threaded, fixed control flow during inventory construction and audit. It must reach a barrier at which no helper thread creates, duplicates, closes, or changes handles. The helper must not start logging, diagnostics, telemetry, crash reporting, file I/O, or other facilities that create handles after the barrier, except for the explicitly declared evidence channel.

The audit procedure must:

1. record the current PID and process creation time;
2. verify that the helper is at the expected audit phase;
3. obtain a complete system handle snapshot;
4. filter entries for the exact helper PID;
5. validate uniqueness and completeness of the target handle values;
6. perform the fixed per-handle inspections;
7. close every temporary inspection handle;
8. obtain a second complete snapshot;
9. require the target process's handle set and all relevant fields to remain identical between the two snapshots.

A repeated identical snapshot is a consistency check, not a mathematical guarantee against all external races. For the standalone audit fixture, no other test process may retain a process-wide `PROCESS_DUP_HANDLE` capability over the helper during the audit. JOB-04 Observer baseline is an explicit trusted-harness exception: Controller temporarily retains `hObserverDupSource`, a handle to the Observer process object carrying `PROCESS_DUP_HANDLE`, so Controller could technically mutate Observer's table. Controller is trusted and must be quiescent throughout the baseline audit: it must not call `DuplicateHandle` with `hObserverDupSource` as `hSourceProcessHandle`, use `DUPLICATE_CLOSE_SOURCE` against Observer, or otherwise cause any handle-table mutation in Observer until the baseline audit and result publication complete. This is an assumption enforced by fixed Controller source review and execution ordering, not by the audit module or Windows. Consequently, the baseline audit does not establish resistance to a compromised or concurrently mutating Controller. If Controller's quiescence cannot be established, if another actor can mutate the table, if snapshots disagree, or if the audit cannot establish a sufficiently quiescent interval, classify the result as FAIL/INCONCLUSIVE. Do not claim that two matching snapshots eliminate every possible kernel interleaving.

The helper must not attempt to suspend arbitrary system processes, enumerate and terminate unrelated processes, or use PID-based reopen as a recovery mechanism.

## 5. Fixed fixture inventory

The test fixture must define a manifest before implementation. At minimum it must include controlled examples of:

- Event handles with distinct expected access masks;
- Section/file-mapping handles with distinct expected access masks;
- Process handles to a fixed benign helper process;
- Thread handles to a fixed benign helper thread;
- one Job handle owned only by the audit fixture, if needed to validate type identification (not used as a production containment Job);
- non-inheritable and deliberately inheritable handle variants for types that support the flag.

For every fixture handle, the manifest must state the creator, numeric handle value as observed at runtime, expected object type, independently retained reference, exact granted access, inheritability, expected close point, and whether it is permitted in the final table.

The final expected table must be exact. Any unexpected handle, duplicate slot, missing expected handle, duplicate numeric value, invalid owner PID, unknown type index, access-mask mismatch, object-identity mismatch, or inheritability mismatch is a failure. No unknown handle may be closed by guessing its value.

The helper must include negative controls in which the audit is expected to reject:
- one extra unlisted handle;
- one handle with a deliberately excessive access mask;
- one handle with the wrong object type in an expected slot;
- one inheritable handle where non-inheritable is required;
- one missing expected handle;
- an unstable or inconsistent snapshot condition, where safely inducible.

Negative controls must be deterministic and confined to the helper's own fixture. They must not mutate unrelated process tables or machine configuration.

## 6. Required evidence

The bounded report must include:

- exact OS version/build/architecture and process architecture;
- helper source and executable SHA-256 values;
- process PID and creation time;
- API resolution status and NTSTATUS/Win32 error values;
- snapshot buffer sizes, returned lengths, entry counts, and retry count;
- expected and observed handle counts;
- for each expected handle: numeric value, type name, granted access, inheritability, protect-from-close flag, identity-comparison result, and fixture slot;
- explicit list/count of unexpected, missing, duplicate, or mismatched entries;
- pre/post snapshot consistency result;
- each positive and negative control result;
- final exit code and evidence-file hash.

Do not record raw kernel object pointers, secrets, unrelated process command lines, or unrelated system handle details. Evidence must be bounded, local to the unique test directory, and retained unless a separate cleanup approval is granted.

## 7. PASS / FAIL / INCONCLUSIVE

**PASS** only if all of the following hold:

- the candidate APIs resolve and return structurally valid, complete results on the exact reference build;
- every expected handle is found exactly once;
- every expected type, identity, exact access mask, and inheritance/protect flag is verified;
- no unlisted handle exists in the final target table;
- all temporary audit handles are closed and absent from the final snapshot;
- pre/post snapshots agree at the quiescent barrier;
- all positive controls pass and every negative control is correctly rejected;
- evidence is complete, bounded, and internally consistent.

**FAIL** if a deterministic fixture violates an expected property or the audit accepts a deliberately invalid inventory.

**INCONCLUSIVE** if an API/class is unavailable, access is denied, returned layout cannot be validated, buffer enumeration is incomplete, a race or inconsistent snapshot occurs, object identity cannot be verified, a required property cannot be queried, or evidence is incomplete.

For JOB-04 acceptance, FAIL and INCONCLUSIVE both mean the minimal-table property is unproven. Neither permits substituting count-only checks, source review, assumed structure layouts, or a weakened handle manifest.

## 8. JOB-04 integration boundary — in-process audits only

The standalone helper specified in §§2–7 validates whether the candidate audit mechanism can inspect its own controlled handle table on the reference build. A PASS for that helper does **not** by itself prove the Observer or Worker manifests, and it does not authorize an external process to inspect either table.

If the standalone feasibility gate passes and JOB-04 implementation is separately approved, the same reviewed audit module must be integrated into each fixed test process that relies on a minimal-table assertion:

1. **Observer baseline:** Controller creates Owner and Observer suspended, resumes Observer alone, and keeps Owner suspended. Observer audits its own table after initialization, writes the bounded result to the startup-only unnamed baseline record section, unmaps its writable view, closes that section handle, and only then signals the one-shot manual-reset baseline event. Controller validates/copies the result and closes its reader/waiter handles. Only after a valid baseline PASS does Controller provision the process-wide `PROCESS_DUP_HANDLE` handle to the still-suspended Owner and then resume Owner. Of the startup-only baseline channel, Observer retains the already-signaled spent event handle; no later wait or protocol decision depends on its state.
2. **Worker final table:** Worker audits its own table after all fixed descendants reach their declared hold gates, after its writable record view and child-specific event-source handles are closed, and immediately before it signals `WORKER_TREE_READY`. The exact expected table is the Worker manifest in the JOB-04 contract.
3. **Observer final table:** After all phase-specific Worker/child handles have been received and the temporary second Worker handle has been closed, Owner closes its process-wide `PROCESS_DUP_HANDLE` handle to Observer. Owner then publishes the pre-created, phase-bound capability-closed record and signals its notification event. Observer validates the notification, audits its own final table, and publishes the final-audit acknowledgement. Owner must validate that acknowledgement before the selected F1/F2/F3 checkpoint. This ordering prevents a concurrent Owner-side remote handle insertion during Observer's final audit.
4. **Owner table:** Owner also audits its own table at each quiescent checkpoint where the JOB-04 design relies on its table containing only enumerated handles. The Owner manifest must explicitly include its controlling Job handle, both temporary process-wide duplication handles (`hObserver` over Observer and the F3-only `hWorkerDupSource` over Worker), process/thread handles, channels, and any unavoidable runtime handles.

The capability-closed notification and final-audit acknowledgement are pre-created unnamed protocol objects, not dynamically added after the audit starts. Their handles, exact access masks, record ownership, sequence binding, wait bounds, and failure behavior must be included in the JOB-04 Owner and Observer manifests. Any DACL is defense in depth only; when Owner and Observer share a SID, their separation must come from the exact restricted handle lists and per-handle access masks, not a same-SID DACL. A missing or invalid closure notification, audit failure, final-acknowledgement failure, or timeout is FAIL/INCONCLUSIVE; Owner must not enter the fault checkpoint. The Observer audit acknowledgement is not proof of Worker exit or Job containment; those remain separate JOB-04 observations.

The JOB-04 IPC inventory is defined in `p2-native-job-04-contract.md`: Controller creates unnamed sections/events, launches Owner and Observer suspended with exact `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` values, and supplies only restricted non-inheritable handles after launch. Owner passes the three explicitly enumerated Worker-to-Observer/F3 handles to Worker through its own exact restricted launch list. This audit contract does not authorize named-object lookup, generic inheritance, or a DACL-only isolation claim. The standalone fixture must still include both inheritable and non-inheritable controls so the audit's ability to detect `HANDLE_FLAG_INHERIT` is tested.

No process is granted a new `PROCESS_DUP_HANDLE` capability to perform auditing. Controller's `hObserverDupSource` is a temporary bootstrap-source capability, not an audit capability, and is closed immediately after the restricted Observer process handle is duplicated into Owner. The Observer baseline audit is ordered before Owner receives `hObserver`. During this baseline only, Controller's retained `hObserverDupSource` is the documented trusted-harness exception to §4.3's no-external-duplicator rule; Controller must remain quiescent and must not mutate Observer's handle table. This does not claim protection against a compromised Controller. The audit module runs inside the process whose table is being checked. The standalone helper remains a feasibility test only; a separately approved integration implementation and portable tests must validate that the module is invoked at the correct barriers and that its own temporary handles are closed before the final snapshot. The audit's reliance on a system-wide handle snapshot does not authorize logging or retaining information about unrelated processes; only the target process's validated entries may be reported.

## 9. Implementation review gates (not granted)

If the design is later approved for implementation, source review must specifically check:

- dynamic resolution and exact function signatures;
- architecture-correct structure layouts and strict bounds checks;
- bounded buffer growth and NTSTATUS handling;
- no hard-coded object type indices;
- no raw kernel pointer logging;
- no accidental broad rights during duplicate/query;
- no audit-created handle left open;
- no hidden CRT/runtime/diagnostic handles;
- no concurrent table mutation during the declared barrier;
- exact cleanup of only handles created by this helper;
- failure paths preserve evidence and never guess or close unknown handles.

The implementation must not be used to audit a production Worker or Service until this standalone feasibility gate passes and the JOB-04 design is separately reviewed.

## 10. Authorization sequence and exclusions

The authorization stages remain separate:

1. design/documentation approval;
2. implementation and portable source-contract test approval;
3. source review and compile/link approval for the exact source hash;
4. read-only native preflight;
5. explicit approval for each exact native execution;
6. separate cleanup approval.

The user's current approval covers preparation and recording of this test design only. Implementation, portable-test changes, compilation, native execution, cleanup, production Worker activity, Service installation, elevation, account/ACL/volume/quota changes, and any unsandboxed fallback remain **NOT AUTHORIZED**.

## 11. References

- Microsoft, `NtQuerySystemInformation`: explicitly warns that the function and returned structures are internal and subject to change or removal.
- Microsoft, `NtQueryObject`: `ObjectTypeInformation` (TypeName) is used only to cross-check the zero-access audit duplicate. `ObjectBasicInformation` describes that duplicate's access, not the original handle's; it is not used as the source for the original handle's granted-access mask.
- Microsoft, `GetHandleInformation`: documents `HANDLE_FLAG_INHERIT` and `HANDLE_FLAG_PROTECT_FROM_CLOSE`.
- Microsoft, `CompareObjectHandles`: documented comparison of whether two handles refer to the same underlying kernel object.
- Microsoft, `GetProcessHandleCount`: count-only cross-check; not a complete handle inventory.
