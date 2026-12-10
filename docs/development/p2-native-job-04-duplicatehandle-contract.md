# P2 — NATIVE-JOB-04 Restricted-Handle DuplicateHandle Feasibility Contract

**Status:** IMPLEMENTATION DRAFT — fixed C helper and Python static source-contract tests added; local static-test execution pending. Compile/link, native execution, ACL changes, and cleanup remain NOT AUTHORIZED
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

Evidence must be written to a unique disposable directory with exclusive creation, bounded file sizes, and explicit flush/close. Retain the directory after the run. Do not automatically delete it.

## 8. Bounds and failure behavior

- Maximum concurrently live test processes: Controller, Creator, Recipient.
- Maximum tested objects: one object per case; no more than one case active at a time.
- Maximum Section size: 4 KiB.
- Each process wait and each IPC wait: 10 seconds.
- No retries of a failed or ambiguous case.
- On timeout or ambiguity, Controller terminates only the exact Creator/Recipient process handles it created, waits boundedly on those same handles, and preserves evidence. A successful `TerminateProcess` call alone is not proof of exit.
- If exit cannot be confirmed, retain handles/evidence and report INCONCLUSIVE. Do not launch another case.
- No cleanup of the evidence directory or prior test artifacts is performed by the helper.

The exact implementation must also include a read-only preflight that confirms the expected branch/source identity, non-elevated token, supported Windows build, absence of prior instances of this exact helper, and sufficient temporary-directory availability. Preflight itself must not create kernel objects, alter ACLs, or execute the test.

## 9. Acceptance boundary and next gates

This test validates two distinct paths for the exact Event and Section handles on the tested Windows 10 Pro build 19045 x64 host: trusted Creator-to-Recipient provisioning, and Recipient's same-process self-duplication attempt. It does **not** test Job Object handle duplication, even though the broader DACL manifest applies a related descriptor template to the controlling Job. No Event or Section result may be generalized to Job Objects; the controlling Job handle remains Owner-only and Job-object duplication behavior is outside this contract. It also does not validate:

- a different process duplicating a handle from Creator using `PROCESS_DUP_HANDLE`;
- whether a malicious same-SID process can obtain process-wide duplication rights;
- cross-version or cross-filesystem behavior;
- AppContainer, Service identity, or future production token behavior;
- handle-table audit resistance against a compromised Controller;
- production Worker isolation or plugin escape resistance.

The known same-SID process-wide `PROCESS_DUP_HANDLE` limitation remains a separate production-security blocker and is not closed by a PASS here.

## 10. Implementation checkpoint — 2026-12-10

The separately approved implementation/static-test increment has added:

- `tests/native/windows_job04_duplicatehandle_probe.c`
- `tests/test_algorithm_api_job04_duplicatehandle.py`

The source implements a fixed Controller/Creator/Recipient topology and the eight Event/Section cases in §5. It uses unnamed objects, the exact `OW:RC` descriptor, non-inheritable process/object handles, suspended Recipient startup, Creator-to-Recipient provisioning, same-process Recipient duplication, operation-specific probes, and bounded evidence files. It does not launch arbitrary commands or modify machine-wide configuration.

**This is an implementation draft, not a compile-ready or accepted result.** The portable tests have been authored but have not been run in the user's environment. No compile/link or native execution has occurred.

Known gaps that must be resolved during source review before compile/link approval:

1. The current audit code validates the selected process/object handles, their granted masks, type, identity, and inheritance attributes. It does not yet integrate the complete exact-table inventory, unexpected-handle rejection, and full pre/post inventory consistency controls from `p2-native-job-04-handle-audit-contract.md`.
2. The helper's read-only preflight checks Windows 10 Pro build 19045 x64, non-elevation, and temporary free space. It does not independently verify the repository branch/source hash or absence of another running instance of the same helper; those remain external preflight checks or implementation work.
3. Runtime evidence includes the instantiated SDDL, token SIDs, process creation times, access masks, operation results, and close points, but source/binary SHA-256 and evidence-file SHA-256 must be captured externally. Creator-side failure paths also need review to ensure enough diagnostic evidence is retained for every failure.
4. If termination of a helper process cannot be confirmed within the bounded wait, the Controller avoids explicitly closing that process handle and stops the test. The behavior and evidence-retention boundary for a still-live process must be reviewed; it is not a successful cleanup result.
5. The native `SystemExtendedHandleInformation` and `NtQueryObject` layouts remain undocumented implementation dependencies and require exact-build compile/source review and native validation. No portability claim is made.

These gaps are FAIL/INCONCLUSIVE blockers, not permissions to weaken the DACL, requested access masks, audit requirements, or process topology.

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
4. Source review and reconciliation of the known gaps in §10.
5. Separate approval for compile/link only.
5. Review exact source/binary hashes and read-only preflight.
6. Separate explicit one-time approval for native execution, after the exact command, effects, and expected outcomes are presented.
7. Evidence review.
8. Cleanup only after a separate explicit cleanup proposal and approval.

The 2026-12-10 approval authorizes only the fixed helper source and portable static-test authoring. It does not authorize running the tests on the user's machine, compile/link, native execution, ACL changes, or cleanup.
