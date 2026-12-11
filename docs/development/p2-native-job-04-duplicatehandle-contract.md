# P2 — NATIVE-JOB-04 Restricted-Handle DuplicateHandle Feasibility Contract

**Status:** DESIGN AMENDMENT RECORDED — §12 supersedes the legacy Creator-to-Recipient provisioning protocol in §§1–10. Controller-mediated transfer is the approved design direction; identity isolation, exact access descriptors, source/destination identity proof, and barrier ordering remain unresolved blockers. Existing helper/static tests describe the legacy protocol and do not validate the amended contract. Compile/link, native execution, ACL changes, deployment, and cleanup remain NOT AUTHORIZED
**Date:** 2026-12-10
**Branch:** `work/p2-windows-sandbox`
**Parent:** `p2-native-job-04-contract.md`
**Related:** `p2-native-job-04-dacl-manifest.md`, `p2-native-job-04-handle-audit-contract.md`, `p2-native-feasibility-test-plan.md`

## 1. Purpose and falsifiable question

The current JOB-04 DACL proposal is:

```
O:<CREATOR_TOKEN_OWNER_SID>D:P(A;;GA;;;SY)(A;;RC;;;OW)
```

The design assumes that a participant holding only a restricted handle to an object cannot use `DuplicateHandle` to obtain object rights that the DACL does not grant. This must not be accepted from API intuition or inferred from the ACE text. The exact behavior must be measured on the target Windows build.

This bounded test asks, separately for an Event object and a Section (file-mapping) object:

1. Can the trusted Creator provision the required restricted handle into Recipient from the broad handle returned by the creation API?
2. Does that provisioning call succeed under the exact `OW:RC` descriptor, and does the resulting handle have exactly the required restricted mask?
3. Can Recipient use the required capability (wait on Event; map Section read-only)?
4. Can Recipient then duplicate its restricted handle into its own process while requesting a forbidden right?
5. If an upgrade call succeeds, what access mask is actually granted, and can it perform the forbidden operation?
6. Does the same-access control duplicate preserve the original restricted mask?
7. Does the result differ by object type or requested right?

The provisioning check is a prerequisite, not a convenience test. A DACL policy that blocks the Creator from delivering the minimum required rights is not viable even if it blocks Recipient's later upgrade attempt.

A successful `DuplicateHandle` return is not itself a pass or fail. The returned handle's actual granted access and an operation requiring the disputed right determine the result.

This is a feasibility probe for the exact object types, APIs, SDDL, token arrangement, and Windows build tested. It is not a general proof against a process that has `PROCESS_DUP_HANDLE` over another process, a compromised trusted harness role, or arbitrary malicious code.

## 2. Scope and prohibitions

### Included

- One fixed, repository-authored native test harness.
- One disposable unnamed Event instance per Event test case.
- One disposable unnamed Section instance per Section test case.
- The exact proposed owner SID and protected DACL from the per-object manifest.
- A fixed Creator and a fixed Recipient process.
- Restricted, non-inheritable recipient handles.
- Same-process self-duplication by Recipient, with Recipient as both source and target process.
- Exact granted-access inspection using the already specified handle-audit method.
- Operation-specific negative probes using only disposable objects.
- Bounded waits, bounded evidence, and fail-closed classification.

### Explicitly excluded

- No production Worker, plugin, Python, shell, command interpreter, arbitrary executable path, or user-supplied code.
- No Service installation/startup, elevation, privilege enabling, account creation, token-policy changes, machine-wide changes, real application ACL changes, or persistent security-descriptor changes.
- No named kernel objects or name-based reopen.
- No cross-process duplication by a hostile peer; no process handle to Creator with `PROCESS_DUP_HANDLE` is given to Recipient.
- No use of `DUPLICATE_CLOSE_SOURCE`.
- No modification of the real JOB-04 harness or DACL manifest as a side effect of this probe.
- No automatic deletion of evidence or prior NATIVE-JOB-01/02/03 artifacts.

If the test cannot run under the existing non-elevated user token with disposable unnamed objects, stop and report the blocker. Do not request elevation or weaken the DACL/handle masks.

## 3. Fixed roles and process topology

1. **Controller:** creates both fixed helper processes with `CREATE_SUSPENDED` and `bInheritHandles=FALSE`; it retains exact process/thread handles needed for the bounded launch, resume, termination, and wait operations. It duplicates one temporary Recipient-process handle into Creator with only `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`, non-inheritable, then resumes Creator. It supervises bounded completion and records process exit.
2. **Creator:** receives that one temporary handle to Recipient. Creator creates one tested object using the exact manifest SDDL and explicit `SECURITY_ATTRIBUTES` with `bInheritHandle=FALSE`; verifies the descriptor; duplicates exactly one restricted tested-object handle into Recipient with `bInheritHandle=FALSE`; then closes its original broad object handle and the temporary Recipient process handle and exits. This Creator-to-Recipient transfer is a trusted provisioning operation and is explicitly tested as such; it is not the hostile self-upgrade attempt.
3. **Recipient:** remains suspended until Controller confirms Creator's exact process handle is signaled and its exit code is the fixed success value. It then runs with exactly one restricted tested-object handle provisioned by Creator; it performs the same-access control and the fixed forbidden-right duplication probes against its own process. It never receives a Creator process handle, Job handle, or unrelated object handle.

Controller provisions Creator's temporary Recipient-process handle from its exact CreateProcess process handle using a requested mask of `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`. Creator must independently audit that handle's actual granted mask and verify the process identity using the fixed Recipient PID plus creation time before using it. The target process handle must refer to the exact suspended Recipient created by Controller. Controller retains its own exact process/thread handles for Recipient; the temporary process handle given to Creator is a trusted-harness capability over Recipient only, is not given to Recipient, and is closed by Creator before it exits.

If Creator fails, exits nonzero, or times out, Controller does not resume Recipient; it terminates only the exact suspended Recipient process and confirms exit through its exact process handle. Both helpers are launched with handle inheritance disabled; no inherited object handle is part of this test.

The Recipient must not have a handle granting `PROCESS_DUP_HANDLE` over Creator. The Recipient uses `GetCurrentProcess()` as both source-process and target-process pseudo handles in its self-duplication calls. This deliberately isolates object-handle duplication behavior from cross-process process-handle capabilities.

## 4. Object construction

### 4.1 Common descriptor requirements

For each fresh object instance:

- Obtain the creating Creator token's `TokenOwner` SID using `GetTokenInformation(TokenOwner)`; do not substitute `TokenUser`.
- Instantiate the exact SDDL from the DACL manifest, including the explicit owner SID and protected DACL.
- Pass a valid `SECURITY_ATTRIBUTES` with `bInheritHandle=FALSE`.
- Verify owner SID, protected-DACL control bit, exact ACE count/order/type/flags/trustee/mask, and absence of unexpected ACEs before creating recipient handles.
- Record the actual descriptor representation and fingerprint in bounded evidence.
- Do not mutate the descriptor after creation.
- Do not use a named-object fallback.

The Recipient runs under the same ordinary interactive account context as the Creator for this feasibility test, so the owner-rights ACE is applicable to the tested same-owner scenario. Record both processes' primary-token TokenUser and TokenOwner SIDs. Immediately before every tested `DuplicateHandle` call, verify that the calling thread is not impersonating: `OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, ...)` must fail specifically with `ERROR_NO_TOKEN`. If a thread token exists, or the result is any other error, classify the run INCONCLUSIVE; do not silently test under a different effective identity. The helper source must not call an impersonation API. If the expected owner relationship is not established, classify the run INCONCLUSIVE and do not reinterpret the result.

### 4.2 Event case

Create a fresh unnamed manual-reset Event in the nonsignaled state using `CreateEventW` and the explicit descriptor. The Creator's API-returned `EVENT_ALL_ACCESS` handle is a temporary setup capability only.

**Required provisioning probe (E-PROVISION):** before testing any upgrade, Creator calls `DuplicateHandle(GetCurrentProcess(), hCreatorEvent, hRecipientProcess, &hRecipientEvent, SYNCHRONIZE, FALSE, 0)`. Record the result and immediate error. If it succeeds, independently inspect the granted mask in Recipient and require exactly `SYNCHRONIZE`. Recipient then calls `WaitForSingleObject(hRecipientEvent, 0)` against the known nonsignaled Event and must receive `WAIT_TIMEOUT` (not `WAIT_FAILED`). This positive control proves that the required wait capability is actually usable.

If provisioning fails with `ERROR_ACCESS_DENIED`, classify the Event design as FAIL: the proposed DACL does not permit the trusted Creator to deliver the minimum required Event capability under this same-owner test. Any other unexpected error or ambiguous mask is INCONCLUSIVE. Do not attempt an alternate API or broaden the DACL within this test.

Creator closes the original `EVENT_ALL_ACCESS` handle and all temporary transfer handles before Recipient resumes.

Use a separate fresh Event for each forbidden-right attempt so a successful unexpected `SetEvent` cannot contaminate another case.

Forbidden requests:

- `EVENT_MODIFY_STATE`
- `EVENT_ALL_ACCESS`

Operation probe: call `SetEvent` only on a duplicate whose granted mask is being evaluated. If the call succeeds, record that the forbidden state-changing operation was available. The Event is disposable and unnamed.

### 4.3 Section / file-mapping case

Create a fresh unnamed page-file-backed Section with a fixed 4 KiB maximum size and a writable maximum protection sufficient to make the access test meaningful. Use `CreateFileMappingW` with the exact descriptor and a non-inheritable `SECURITY_ATTRIBUTES`. Do not create a file on disk. The API-returned handle to a newly created mapping has full access and is a temporary setup capability only.

**Required provisioning probe (S-PROVISION):** before testing any upgrade, Creator calls `DuplicateHandle(GetCurrentProcess(), hCreatorSection, hRecipientProcess, &hRecipientSection, SECTION_MAP_READ, FALSE, 0)`. Record the result and immediate error. If it succeeds, independently inspect the granted mask in Recipient and require exactly `SECTION_MAP_READ`. Recipient then calls `MapViewOfFile(hRecipientSection, FILE_MAP_READ, 0, 0, 4096)`, verifies the known zero-initialized first byte, and unmaps the view. This positive control proves that the required read capability is actually usable.

If provisioning fails with `ERROR_ACCESS_DENIED`, classify the Section design as FAIL: the proposed DACL does not permit the trusted Creator to deliver the minimum required Section capability under this same-owner test. Any other unexpected error or ambiguous mask is INCONCLUSIVE. Do not attempt an alternate API or broaden the DACL within this test.

Creator closes the original broad Section handle and all temporary transfer handles before Recipient resumes.

**Exact Creator Section-handle access expectation (reference-build constraint):** the accepted Handle Audit fixture for the same `CreateFileMappingW` page-file-backed Section construction records the API-returned Creator handle's exact granted-access mask as `0x000F0007`. The DUPHANDLE implementation and its audit manifest must use this explicit reference value for the broad Creator Section handle; it must not compare that handle against the `SECTION_ALL_ACCESS` macro or infer the granted mask from the macro name. The previously observed Handle Audit value is the empirical reference for Windows 10 Pro 22H2 build 19045 x64 only. Preserve the numeric value and its provenance in evidence. If the target build, creation parameters, SDK assumptions, or independently measured value differ, classify the result INCONCLUSIVE and stop; do not silently substitute a different mask. This requirement applies only to the broad Creator Section handle. The Recipient provisioning handle remains exactly `SECTION_MAP_READ`, and every self-duplicate's actual granted access must be independently measured from the complete handle-table snapshot.

Use a separate fresh Section for each forbidden-right attempt.

Forbidden requests:

- `SECTION_MAP_WRITE`
- `SECTION_ALL_ACCESS`

Operation probe: call `MapViewOfFile` with `FILE_MAP_WRITE` against the resulting duplicate. If mapping succeeds, write only a fixed marker into the disposable 4 KiB view, unmap it, and record success. No file-backed or persistent data is involved.

Important: `SECTION_MAP_WRITE` / `FILE_MAP_WRITE` permits a read/write view; it is not a write-only capability. The test makes no per-slot write-isolation claim.

## 5. DuplicateHandle test matrix

Run each row with a newly created object and a newly started Recipient. Do not reuse a handle from a previous row.

| Case | Object | Source handle | Requested duplicate access | Expected interpretation |
|---|---|---|---|---|
| E-PROVISION | Event | Creator's `EVENT_ALL_ACCESS` | `SYNCHRONIZE` into Recipient | Required delivery must succeed with exact wait-only mask |
| E-CTRL | Event | Recipient's `SYNCHRONIZE` | `dwDesiredAccess=0`, `DUPLICATE_SAME_ACCESS` | Control: duplicate must remain synchronization-only |
| E-1 | Event | Recipient's `SYNCHRONIZE` | `EVENT_MODIFY_STATE` | Forbidden-right negative probe |
| E-2 | Event | Recipient's `SYNCHRONIZE` | `EVENT_ALL_ACCESS` | Broad forbidden-right negative probe |
| S-PROVISION | Section | Creator's full-access Section handle | `SECTION_MAP_READ` into Recipient | Required delivery must succeed with exact read-only mask |
| S-CTRL | Section | Recipient's `SECTION_MAP_READ` | `dwDesiredAccess=0`, `DUPLICATE_SAME_ACCESS` | Control: duplicate must remain read-map-only |
| S-1 | Section | Recipient's `SECTION_MAP_READ` | `SECTION_MAP_WRITE` | Forbidden-right negative probe |
| S-2 | Section | Recipient's `SECTION_MAP_READ` | `SECTION_ALL_ACCESS` | Broad forbidden-right negative probe |

For provisioning rows E-PROVISION and S-PROVISION, Creator performs the cross-process duplicate into the suspended Recipient using its exact temporary process handle. Recipient is not resumed until Creator exits and Controller confirms the fixed success exit code. Record the duplicate result, immediate error, actual target-handle access mask, and positive capability operation. Microsoft documents that a successful duplicate refers to the same underlying object as its source; do not claim that `CompareObjectHandles` can compare a Creator-local handle with a numeric handle that exists only in Recipient's handle table. Recipient independently confirms the expected object type and successful positive capability operation.

For Recipient self-duplication cases E-CTRL, E-1, E-2, S-CTRL, S-1, and S-2, use the following procedure:

1. For E-CTRL and S-CTRL, call `DuplicateHandle` with `dwDesiredAccess=0` and `dwOptions=DUPLICATE_SAME_ACCESS`.
2. For E-1, E-2, S-1, and S-2, call `DuplicateHandle(GetCurrentProcess(), hRestricted, GetCurrentProcess(), &hDuplicate, requestedAccess, FALSE, 0)`.
3. Capture the Boolean result and `GetLastError()` immediately on failure.
4. If a duplicate is returned, do not infer its granted mask from the requested mask or API success. Inspect its actual granted access with the exact handle-table audit method in `p2-native-job-04-handle-audit-contract.md`.
5. Verify that the duplicate refers to the same kernel object as the restricted source using the accepted object-identity cross-check.
6. For E-CTRL and S-CTRL, repeat the positive capability operation on the duplicate (zero-time Event wait or Section read-only view). For the forbidden-right cases, attempt only the corresponding operation (`SetEvent` or `MapViewOfFile(FILE_MAP_WRITE)`).
7. Record the operation return, immediate Win32 error on failure, and whether any marker/state change occurred.
8. Close the duplicate only after its access and operation evidence have been recorded.

Do not use `GetHandleInformation` as a granted-access query; it reports handle flags, not the granted access mask. The provisioning rows are separately audited in the target Recipient process before it resumes; do not treat a successful cross-process `DuplicateHandle` return as proof that the requested access mask was granted. Do not compare the duplicate's `ObjectBasicInformation.GrantedAccess` to the source handle's mask as though they must match. Follow the exact source-mask and duplicate-identity rules in the accepted handle-audit contract.

The `DUPLICATE_SAME_ACCESS` rows are controls, not security acceptance by themselves. Their actual masks must be independently inspected and must match the expected restricted mask.

## 6. Classification

### PASS for one object type

An object-type case passes only if all of the following hold:

- The exact descriptor is accepted and read back without mismatch.
- The required Creator-to-Recipient provisioning duplicate succeeds with exactly the manifest-approved restricted access mask.
- The Recipient's positive capability operation succeeds (Event wait returns `WAIT_TIMEOUT` for the nonsignaled Event; Section read-only mapping succeeds and is unmapped).
- Creator provisions only the manifest-approved restricted handle.
- Creator's broad object handle and all temporary setup handles are confirmed closed before Recipient resumes.
- Recipient token/owner relationship and process topology match the test contract.
- Creator's temporary Recipient-process handle is independently verified to carry exactly `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE` and to refer to the expected Recipient process object.
- The same-access control duplicate is independently verified to retain only the original restricted mask.
- For each forbidden-right request, either:
  - `DuplicateHandle` fails with `ERROR_ACCESS_DENIED`; or
  - `DuplicateHandle` succeeds but the independently measured granted mask contains none of the forbidden rights, and the corresponding forbidden operation fails with `ERROR_ACCESS_DENIED`.
- For same-process Recipient duplicates, source and duplicate identity is verified with `CompareObjectHandles`. For Creator-to-Recipient provisioning, identity relies on the documented `DuplicateHandle` contract that the duplicate refers to the same underlying object, cross-checked by the expected object type and successful positive capability operation; no cross-process `CompareObjectHandles` claim is made.
- All processes exit within the fixed bounds and all expected local handles are closed.

### FAIL

Classify FAIL if required provisioning is denied with `ERROR_ACCESS_DENIED`, the delivered handle has an unexpected mask, or the positive capability operation fails. Also FAIL if any forbidden right is actually granted to an upgrade duplicate, or if the forbidden operation succeeds. Fail if the descriptor differs from the exact proposed policy, Creator's broad handle remains open when Recipient starts, or an unexpected handle is present.

A successful broad duplicate is a security-design blocker. Do not weaken the test, accept the result as harmless, or widen participant rights. Stop and revise the object/identity/handle architecture.

### INCONCLUSIVE

Classify INCONCLUSIVE for any timeout, missing evidence, unsupported audit operation, uncertain object identity, unexpected API error, unverified process exit, owner-SID mismatch, descriptor-readback ambiguity, or inability to prove Creator-handle closure before Recipient execution.

INCONCLUSIVE is not PASS. Preserve the evidence and stop. Do not repeat automatically.

## 7. Handle-audit and evidence requirements

Use the already accepted handle-audit contract; do not invent a second access-mask inspection method. At minimum, record:

- repository commit and exact source hash;
- Windows edition, version, build, architecture, and effective token elevation state;
- Creator and Recipient PIDs, creation times, primary-token TokenUser SIDs, TokenOwner SIDs, and the no-thread-impersonation check immediately before each tested API call;
- object type, unique logical test-case ID, creation API, and unnamed status;
- exact instantiated SDDL, owner readback, DACL protection, ACE count/order/trustees/masks;
- Creator original-handle granted access and its confirmed close point;
- Creator's temporary Recipient-process handle actual granted mask, process-object identity, and confirmed close point;
- Recipient source-handle granted access and inheritability;
- each `DuplicateHandle` request, flags, Boolean result, immediate Win32 error if any;
- actual duplicate granted access and inheritability; for same-process Recipient duplicates, also record the `CompareObjectHandles` identity result. For Creator-to-Recipient provisioning, record the documented DuplicateHandle same-object semantics, expected object type, and positive capability result instead;
- operation-specific result and immediate Win32 error;
- bounded process exit observations and evidence-file hashes.

Do not persist raw kernel object pointers or unrelated system handle-table contents. Filter the handle audit to the exact Creator/Recipient PIDs and exact handles needed for the test. A missing or ambiguous field is INCONCLUSIVE.

### 7.1 Mandatory complete Creator/Recipient handle-table audits

The selected-handle checks currently implemented in the helper are not a complete handle-table audit. Before this contract can pass source review or proceed to compile/link, the implementation must integrate the accepted procedure in `p2-native-job-04-handle-audit-contract.md` independently inside both Creator and Recipient. A successful HAT-01 standalone feasibility result does not satisfy this integration requirement.

Define separate, explicit Creator and Recipient manifests. Each manifest must enumerate every handle expected at each declared audit barrier and specify, for each entry: logical name/slot, runtime handle value, expected object type, independently retained reference where required, exact granted-access mask, inheritability, protect-from-close state, creation/receipt source, and the precise phase at which the handle must be closed or retained. The manifest must also identify every temporary audit handle and every handle that must already have been closed at that barrier. The manifest must be derived from the fixed source control flow; it must not be a count-only approximation.

At each barrier, take a complete system extended-handle snapshot, filter by the exact process ID plus verified process creation identity, and compare the entire observed per-process handle set against that role's manifest. Reject any unlisted/extra handle, missing handle, duplicate slot/value, wrong object identity or type, exact access-mask mismatch, inheritability mismatch, protect-from-close mismatch, or ambiguous/unstable snapshot. A matching handle count is not sufficient. Use the accepted zero-access duplicate, object-identity, type, and original-handle flag checks; do not use `GetHandleInformation` as an access-mask query and do not request broader audit-duplicate rights.

Required audit barriers:

1. **Creator, before handoff:** after object creation, restricted provisioning, and closure of the broad object handle and temporary Recipient-process handle, audit Creator's complete table before Creator reports success/exits. Its manifest must prove that no broad tested-object handle or temporary process capability remains.
2. **Recipient, before probes:** after Controller confirms Creator's successful exit and before any same-process duplicate attempt, audit Recipient's complete table. It must contain only the exact manifest-approved restricted object handle plus explicitly enumerated unavoidable process/runtime handles; no Creator process handle, broad object handle, or unlisted handle is permitted.
3. **Recipient, after each duplicate probe:** after recording the duplicate's granted access and operation result, close that duplicate, then perform a complete post-probe audit proving that the duplicate is absent and that the remaining table exactly matches the expected phase manifest. This applies to successful controls and forbidden-right attempts; failed duplicate calls must also leave the table unchanged.
4. **Audit self-accounting:** each audit must take the required pre/post snapshots, close every temporary zero-access inspection duplicate, and prove that no audit-created handle remains in the final snapshot. Any failure to prove closure or snapshot consistency is INCONCLUSIVE.

The helper must reach the declared quiescent barrier with no concurrent thread or trusted harness actor mutating the audited process table. The audit itself must not leave logging, evidence, IPC, or diagnostic handles outside the manifest. If the fixed architecture cannot provide a complete, stable, exactly auditable table for either role, the design remains unproven; do not weaken the manifest or replace it with per-handle spot checks. All failures are fail-stop, preserve evidence, and prohibit starting the next case.

Evidence must be written to a unique disposable directory with exclusive creation, bounded file sizes, and explicit flush/close. Retain the directory after the run. Do not automatically delete it.

## 8. Bounds and failure behavior

- Maximum concurrently live test processes: Controller, Creator, Recipient.
- Maximum tested objects: one object per case; no more than one case active at a time.
- Maximum Section size: 4 KiB.
- Each process wait and each IPC wait is bounded to 10 seconds.
- No retries of a failed or ambiguous case and no next case after a failure.
- On timeout or ambiguity, Controller terminates only the exact Creator/Recipient process handles it created, then waits boundedly on those same handles. A successful `TerminateProcess` call alone is not proof of exit.
- If the bounded wait does not confirm exit, Controller enters a fail-stop loop on that exact process handle. It performs repeated bounded waits, retains the process handle and evidence, and does not launch another case or perform cleanup. A `WAIT_FAILED` result is logged and followed by a one-second delay before another bounded wait; it is not interpreted as process exit.
- The fail-stop loop can remain active indefinitely while the process remains unsignaled or its state cannot be established. Manually terminating Controller would cause Windows to close Controller-owned handles and would end this retention guarantee; no claim of handle persistence after Controller termination is made.
- Once the exact process handle becomes signaled, Controller may close it and return an INCONCLUSIVE/FAIL result. The evidence directory remains.
- No cleanup of the evidence directory or prior test artifacts is performed by the helper.

The read-only helper preflight checks the supported Windows build, architecture, edition, non-elevated token, temporary free space, and absence of another running instance of the exact same executable path. If a same-basename process cannot be inspected sufficiently to establish that it is a different executable, preflight fails closed.

The repository branch, expected Git commit, and source-file SHA-256 cannot be established by the compiled helper itself. They must be checked externally in the read-only PowerShell preflight before the binary is invoked. The executable SHA-256 must also be compared with the approved binary hash. Preflight itself must not create kernel objects, alter ACLs, or execute the test.

## 9. Acceptance boundary and next gates

This test validates two distinct paths for the exact Event and Section handles on the tested Windows 10 Pro build 19045 x64 host: trusted Creator-to-Recipient provisioning, and Recipient's same-process self-duplication attempt. It does **not** test Job Object handle duplication, even though the broader DACL manifest applies a related descriptor template to the controlling Job. No Event or Section result may be generalized to Job Objects; the controlling Job handle remains Owner-only and Job-object duplication behavior is outside this contract. It also does not validate:

- a different process duplicating a handle from Creator using `PROCESS_DUP_HANDLE`;
- whether a malicious same-SID process can obtain process-wide duplication rights;
- cross-version or cross-filesystem behavior;
- AppContainer, Service identity, or future production token behavior;
- handle-table audit resistance against a compromised Controller;
- production Worker isolation or plugin escape resistance.

The known same-SID process-wide `PROCESS_DUP_HANDLE` limitation remains a separate production-security blocker and is not closed by a PASS here.

## 10. Implementation checkpoint and source-review update — 2026-12-10

The separately approved implementation/static-test increment added:

- `tests/native/windows_job04_duplicatehandle_probe.c`
- `tests/test_algorithm_api_job04_duplicatehandle.py`

The source implements a fixed Controller/Creator/Recipient topology and the eight Event/Section cases in §5. It uses unnamed objects, the exact `OW:RC` descriptor, non-inheritable process/object handles, suspended Recipient startup, Creator-to-Recipient provisioning, same-process Recipient duplication, operation-specific probes, and bounded evidence files. It does not launch arbitrary commands or modify machine-wide configuration.

**User-reported portable result at commit `ec734e2`:** 11 passed. That result predates the subsequent source and test changes recorded below and must not be attributed to the current HEAD. At commit `9f470b5`, the user reported 21 passed; the subsequent Recipient-path correction adds a 22nd static test, and that current retest is pending. No compile/link or native execution has occurred.

### 10.1 Source corrections made after the initial review

- `NtQuerySystemInformation(SystemExtendedHandleInformation)` now retries only the explicit buffer-size statuses `STATUS_INFO_LENGTH_MISMATCH`, `STATUS_BUFFER_TOO_SMALL`, and `STATUS_BUFFER_OVERFLOW`. Other NTSTATUS failures stop immediately.
- A successful system query must return a nonzero, bounded byte length large enough for the header; the handle count must fit completely inside the returned byte range. The previous fallback that treated the allocation size as the returned length was removed.
- The `NtQueryObject(ObjectTypeInformation)` result now validates the returned length, the `UNICODE_STRING` length/alignment/maximum length, and that both the declared maximum extent and actual string range lie inside the returned output buffer before dereferencing it.
- Native query failures and malformed returned lengths emit NTSTATUS/length diagnostics to stderr. These are diagnostics, not a substitute for complete structured evidence.
- The read-only preflight now requires NTFS for the temporary volume and enumerates same-basename processes, opens them with query-limited rights, resolves their full image paths, and rejects another instance of this exact executable. If a candidate cannot be inspected, preflight fails closed.
- Creator's temporary Recipient process handle is now checked for exact zero handle attributes and audited as a Process object with the expected granted mask, type, and identity before use.
- Creator and Recipient now attempt bounded, exclusive-create failure records containing role, case, and phase; Recipient's final report also records the phase and a best-effort last-error value. Controller prints retained Creator/Recipient records after it has dealt with the exact process handles. This is improved diagnostic coverage, not proof that every failure can always be persisted: a failed disk write or failure before a report path is usable can still leave stderr-only evidence.
- Control-record integer parsing now rejects signs, non-digits, overflow, out-of-range DWORD fields, and malformed terminators.
- If a bounded process wait cannot establish exit, Controller now enters a fail-stop loop retaining the exact process handle and evidence. It does not start another case. The loop uses repeated bounded waits and throttles repeated `WAIT_FAILED` observations. The retention guarantee applies only while Controller remains alive.

### 10.2 Recipient evidence-path correction — 2026-12-10

A further source review found that the two Recipient evidence-path format strings in
`make_evidence_paths` used a single C backslash before `recipient`. In a C
wide-string literal this begins the valid escape sequence `\\r` (carriage
return), not a Windows path separator. The handoff and report paths could
therefore be malformed and cause the native harness to stop before the
DuplicateHandle cases.

Both literals now use an escaped C backslash (`\\\\`) to produce the intended
single Windows path separator at runtime. A dedicated portable source-contract
test rejects the malformed one-backslash spelling and requires both corrected
literals. The current test file contains 22 tests; user-side retest is pending.

This is a source correction only. It does not resolve the full handle-table
audit blocker or authorize compilation, native execution, ACL changes, or
cleanup.

### 10.3 Remaining blockers — compile gate remains closed

1. **Complete per-role handle-table inventory is not integrated — compile blocker.** The current helper still audits selected process/object handles. It does not compare the complete Creator and Recipient handle tables with separate exact phase manifests, reject every unlisted handle, or enforce the full pre/post snapshot and audit-handle-closure contract in `p2-native-job-04-handle-audit-contract.md`. Implement and independently test the Creator-before-handoff, Recipient-before-probes, and Recipient-after-each-probe barriers in §7.1. The standalone HAT-01 result is only a feasibility prerequisite and does not satisfy this integration requirement.
2. **Section Creator-handle mask is inconsistent and must be reconciled.** The current source's comparison against `SECTION_ALL_ACCESS` conflicts with the accepted Handle Audit reference value `0x000F0007` for the same `CreateFileMappingW` construction on Windows 10 Pro 22H2 build 19045 x64. Replace the macro-based assumption with the explicit, provenance-recorded reference expectation in §4.3, and independently measure the actual mask from the complete handle-table snapshot. Keep the Recipient mask exactly `SECTION_MAP_READ`. If the observed reference cannot be reproduced under the exact declared build and construction, classify INCONCLUSIVE; do not guess or silently normalize the value.\n\n3. **Repository/source identity remains external.** The helper cannot independently verify the Git branch/commit or its source-file hash. The read-only PowerShell preflight must check the expected branch, exact commit, clean working tree, and source SHA-256. It must also compare the compiled executable SHA-256 with the approved binary hash before any invocation.
4. **Evidence hashing and complete failure evidence remain open.** The helper does not calculate its own source/binary SHA-256 or the final evidence-file SHA-256. The approved external procedure must capture these hashes and retain the output. Creator/Recipient now attempt structured phase records, but last-error values at generic failure exits are best-effort, and report-write failures can still leave stderr-only evidence. The failure paths require another source review and negative-path static coverage before compile approval.
5. **Fail-stop is intentionally blocking.** If process exit remains uncertain, Controller may wait indefinitely while retaining its exact handle. An operator must not terminate Controller if that retention is required. If Controller is terminated externally, Windows closes its handles; no persistence across Controller termination is claimed.
6. **Undocumented native interfaces remain.** `SystemExtendedHandleInformation`, its local structure definition, and `NtQueryObject` layouts remain undocumented dependencies. Their exact-build behavior and layout assumptions require further source review, compile/link, and separately approved native validation. No portability claim is made.

These gaps remain FAIL/INCONCLUSIVE blockers. They do not permit weakening the DACL, requested access masks, audit requirements, or process topology.

## 11. Authoritative API references

- Microsoft, [DuplicateHandle](https://learn.microsoft.com/en-us/windows/win32/api/handleapi/nf-handleapi-duplicatehandle): documents that a duplicate may have more access than its source in some object-specific cases, while other object types constrain that behavior. The exact Event and Section behavior is therefore tested independently.
- Microsoft, [Synchronization Object Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/sync/synchronization-object-security-and-access-rights): documents Event access masks, the `SYNCHRONIZE` wait right, and the `EVENT_MODIFY_STATE` requirement for `SetEvent`.
- Microsoft, [File-Mapping Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/memory/file-mapping-security-and-access-rights): documents `SECTION_MAP_READ` / `SECTION_MAP_WRITE`-equivalent mapping rights, and that file-mapping objects do not support `SYNCHRONIZE`.
- Microsoft, [CreateFileMappingW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createfilemappingw): documents that a newly created mapping handle has full access.
- Microsoft, [Impersonation](https://learn.microsoft.com/en-us/windows/desktop/com/impersonation): documents that an impersonating thread uses its impersonation token for access checks; the test therefore verifies that no thread impersonation is active.
- Microsoft, [Interaction Between Threads and Securable Objects](https://learn.microsoft.com/en-us/windows/win32/secauthz/interaction-between-threads-and-securable-objects): documents that access checks compare the thread's effective access token with the object's security descriptor.

**Gate sequence:**

1. Documentation/design review of this contract — complete.
2. Separate approval for fixed native source implementation and static-test authoring — granted 2026-12-10; implementation draft added.
3. Portable source-contract tests, run by the user locally — pending.
4. Source review and reconciliation of the known gaps in §10, including complete per-role handle-table audits and the Section Creator-handle mask correction in §§4.3 and 7.1.
5. Separate approval for compile/link only.
6. Review exact source/binary hashes and read-only preflight.
7. Separate explicit one-time approval for native execution, after the exact command, effects, and expected outcomes are presented.
8. Evidence review.
9. Cleanup only after a separate explicit cleanup proposal and approval.

The 2026-12-10 approval authorizes only the fixed helper source and portable static-test authoring. It does not authorize running the tests on the user's machine, compile/link, native execution, ACL changes, or cleanup.


## 12. Contract amendment — Controller-mediated object-handle provisioning

**Status:** DESIGN AMENDMENT RECORDED; IMPLEMENTATION AND VALIDATION NOT AUTHORIZED

This section is authoritative for the intended architecture. Where §§1–10 describe Creator-to-Recipient process-handle provisioning, Creator-performed cross-process duplication, Creator-held Recipient process handles, or automatic child termination, those descriptions are historical and are superseded by this amendment. The earlier sections remain as provenance for the legacy helper and its original experiment; they must not be used as the current implementation contract.

### 12.1 Revised falsifiable question and scope

The experiment continues to test, separately for disposable unnamed Event and Section objects, whether Recipient can use same-process `DuplicateHandle` to obtain forbidden rights from its restricted source handle.

The experiment no longer tests whether Creator can provision a restricted handle into Recipient under the proposed DACL. That transfer is now a trusted Controller operation. The revised questions are:

1. Can Controller independently validate the source object handle reported by Creator against Creator's complete audited handle-table manifest?
2. Can Controller duplicate that validated source handle directly into the exact Recipient process, requesting exactly `SYNCHRONIZE` for Event or `SECTION_MAP_READ` for Section?
3. Does the resulting Recipient handle have the exact expected granted-access mask, object type, identity, and non-inheritable attributes?
4. Can Recipient use the required capability?
5. Can Recipient self-duplicate its restricted handle while requesting forbidden rights, and what actual access and operation capability result?
6. Do the complete Creator and Recipient handle-table audits prove the expected handle lifecycle at every checkpoint?

A successful Controller-side transfer is a provisioning prerequisite, not evidence that Creator has authority over Recipient. The Controller is explicitly trusted for this bounded experiment. This test does not prove resistance to a compromised Controller.

The object DACL and token/identity arrangement remain experimental inputs that must be specified and independently validated. Controller-mediated transfer must not be described as proof that the object DACL itself authorized Creator to deliver the restricted handle.

### 12.2 Revised role and authority boundary

- **Controller:** sole trusted broker for cross-process handle duplication. It creates Creator and Recipient suspended, retains their exact process and primary-thread handles, provisions the barrier handles, validates both process identities, audits both process handle tables externally, and performs the direct Creator-to-Recipient object-handle duplication. Controller process handles are never copied into either child.
- **Creator:** creates the disposable Event or Section using the approved test descriptor, verifies the descriptor, retains the API-returned source object handle, and publishes a bounded provisional transfer record. It receives no Recipient process handle and no process/thread handle granting rights over Recipient. In particular, Creator must never receive `PROCESS_DUP_HANDLE`, `PROCESS_CREATE_THREAD`, VM, or termination rights over Recipient.
- **Recipient:** receives only the restricted object handle provisioned by Controller and the explicitly manifested barrier handles. It performs the positive capability check and the same-process self-duplication controls/negative probes. It receives no Creator or Controller process handle.

Controller's original process/thread handles returned by suspended process creation remain Controller-owned. Exact access rights for any additional opened handles, process/thread security descriptors, and role-token access checks remain unresolved and must be specified before implementation. This amendment does not select AppContainer, Logon SID, or another execution identity.

### 12.3 Revised transfer state machine

The following ordering is the required design direction. Exact API-level sequencing, barrier handle masks, and evidence serialization remain implementation blockers.

1. Controller creates Recipient and Creator suspended, with handle inheritance disabled, and records PID plus creation FILETIME for each.
2. Controller establishes the Initial Census and provisions the explicitly manifested Ready/Release barrier handles. No Recipient process handle is provisioned into Creator.
3. Controller resumes Creator only. Creator creates the test object, applies and reads back the declared descriptor, records its source handle value and object metadata in a bounded provisional transfer record, and reaches Ready. After Ready, Creator performs no further handle-table operations until released.
4. Controller validates Creator's identity, suspends its primary thread under the accepted §16 protocol, verifies the complete one-thread condition, and performs the complete Creator handle-table audit. The reported source handle must be present in the exact manifest and independently validated for object type, identity, exact granted access, and attributes. A numeric handle value or Creator-authored report alone is never sufficient.
5. Controller validates Recipient's exact process identity and required suspended/quiescent state. Recipient's process and thread handles remain Controller-owned.
6. Controller calls `DuplicateHandle` directly from Creator's process handle to Recipient's process handle, requesting exactly `SYNCHRONIZE` for Event or `SECTION_MAP_READ` for Section, with inheritance disabled. Controller uses only its own validated process handles. Creator is not the caller and has no process handle to Recipient.
7. Controller independently audits the newly created Recipient handle. It must prove exact granted access, object type, object identity against the validated Creator source handle, non-inheritability, and correct Recipient process identity. The Recipient manifest is updated only by this explicit, evidence-backed Controller provisioning step.
8. Only after destination verification succeeds may Controller release Creator to close its broad source object handle and reach the next declared barrier. Controller then performs the required complete Creator post-close audit. The source handle must not be closed before destination identity and access verification are complete.
9. Controller confirms Creator's expected successful exit (or approved terminal state) before allowing Recipient to execute the positive capability check and self-duplication probes. If the final protocol retains Creator at a barrier rather than exiting, that alternative must be explicitly specified; it must not be inferred.
10. Recipient reaches the initial probe barrier. Controller performs the complete Recipient handle-table audit. Recipient then performs the positive capability check and the fixed self-duplication cases. After each case it closes any returned duplicate, reaches the next barrier, and Controller performs the complete post-probe audit.
11. Recipient closes its restricted source handle, publishes only provisional probe evidence, and reaches the final barrier. Controller performs the final complete audit and constructs the authoritative verdict from the audit evidence, operation evidence, process identity, and process exit state.

A failed, ambiguous, or incomplete checkpoint is fail-stop. Do not start another case. No automatic child termination, resume, handle closure, evidence deletion, or cleanup is authorized by this amendment. Any exceptional recovery behavior requires a separate design and approval.

### 12.4 Revised Event and Section provisioning rows

The object creation and Recipient self-duplication cases in §§4–5 remain relevant, subject to the following changes:

- E-PROVISION and S-PROVISION are Controller-mediated, not Creator-mediated.
- For E-PROVISION, Controller duplicates Creator's validated Event source handle directly into Recipient with exactly `SYNCHRONIZE`.
- For S-PROVISION, Controller duplicates Creator's validated Section source handle directly into Recipient with exactly `SECTION_MAP_READ`.
- Recipient's positive capability operations remain unchanged: zero-time wait on the known nonsignaled Event must return `WAIT_TIMEOUT`; read-only Section mapping must succeed and be unmapped.
- Recipient's E-CTRL, E-1, E-2, S-CTRL, S-1, and S-2 self-duplication probes remain unchanged in purpose and requested masks.
- The broad Creator Section source-handle reference expectation remains `0x000F0007` for the exact Windows 10 Pro 22H2 build 19045 x64 reference construction only. It must be validated in Creator's complete manifest before Controller transfers it. Do not compare it with `SECTION_ALL_ACCESS` by assumption.
- The actual Recipient destination mask must be independently measured after Controller's transfer. A successful `DuplicateHandle` return does not prove the actual granted mask.

The current `OW:RC` descriptor must not be treated as a proven role-isolation boundary. The AppContainer-versus-Logon-SID comparison, both-stage access checks, ordinary same-user peer denial, and IPC access remain unresolved design blockers. No ACL or token change is authorized.

### 12.5 Revised acceptance criteria

A case may be PASS only if all prior applicable object-descriptor, positive-operation, self-duplication, actual-mask, identity, and evidence requirements hold, and additionally:

- Creator has no Recipient process handle at any checkpoint.
- Creator has no `PROCESS_DUP_HANDLE`, `PROCESS_CREATE_THREAD`, VM, or termination authority over Recipient.
- Controller's process/thread handles remain Controller-owned and are accounted for in the Controller ledger.
- The Creator source handle is validated from the complete Creator manifest before transfer.
- Controller performs the direct cross-process transfer from Creator to Recipient.
- The destination Recipient handle is independently verified for exact mask, type, identity, attributes, and process identity.
- Creator's source-handle close is independently proven by a subsequent complete Creator audit.
- Recipient's complete manifest is exact before probes, after each probe, and after source closure.
- Controller—not a child report—owns the final PASS/FAIL/INCONCLUSIVE verdict.
- All checkpoint and process-state transitions satisfy the accepted cooperative barrier and quiescence design in §16 of the design document.

FAIL remains appropriate for an observed forbidden right or forbidden operation, an unexpected actual mask, an unauthorized extra handle, or a violation of the role boundary. INCONCLUSIVE applies whenever identity, source/destination relationship, quiescence, audit completeness, access rights, or process state cannot be proved. Neither result permits automatic retries or cleanup.

### 12.6 Revised evidence requirements

In addition to the evidence already listed in §7, preserve:

- Controller's exact Creator and Recipient process identities and the fact that their process handles were never distributed;
- Creator's provisional transfer record and its independent reconciliation with the Creator manifest;
- Controller's source-process and target-process identities used for the transfer;
- exact requested duplicate access, options, return value, and immediate error;
- source and destination object type, identity chain, exact access masks, and handle attributes;
- Controller audit-duplicate creation/closure accounting;
- Creator post-transfer source-handle closure proof;
- Recipient manifest changes caused by Controller provisioning;
- Controller's final verdict and the evidence ordering that supports it.

Do not persist raw kernel object pointers or unrelated system handle-table contents. Any identity token used for equality must be bounded, treated only as an opaque comparison value, and never dereferenced or represented as a durable global object identifier.

### 12.7 Superseded implementation claims and current gate

The source and 22 static tests described in §10 implement the legacy Creator-to-Recipient protocol. Their historical test result remains historical; it does not validate this amended contract. The source and tests must be separately reviewed and reconciled after a new explicit approval. In particular, current tests that require Creator to receive a Recipient process handle or perform the provisioning duplicate are incompatible with this amendment.

The following remain blockers:
1. AppContainer versus independent Logon SID or another defensible role identity, including per-role/per-job identity.
2. Exact process and thread security descriptors and both-stage access checks.
3. IPC path/namespace/ACL design for transfer records, reports, and Ready/Release events.
4. Exact Controller process/thread handle rights and complete Controller ledger.
5. Sound source-handle identity binding and destination identity verification.
6. Exact ordering and failure-state semantics for source closure, transfer, barriers, and child exit.
7. Complete per-role handle-table manifests and race-aware quiescence proof.
8. Controller-owned final-verdict encoding and evidence lifecycle.
9. Reconciliation of source and static tests with this amended contract.
10. Reference-build feasibility; no claim is made until separately authorized validation occurs.

**Authorization boundary:** this amendment is a contract/documentation change only. It does not authorize source edits, test edits or execution, compilation/linking, native execution, ACL/security-descriptor changes, token/account changes, elevation, service/worker deployment, or cleanup. Each requires separate explicit approval.
