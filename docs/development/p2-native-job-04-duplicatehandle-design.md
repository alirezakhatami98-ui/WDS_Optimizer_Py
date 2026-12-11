# P2 — NATIVE-JOB-04-DUPHANDLE-01 Complete Handle-Audit Design

**Status:** DESIGN APPROVED — DOCUMENTED; IMPLEMENTATION NOT AUTHORIZED  
**Date:** 2026-12-11  
**Branch:** `work/p2-windows-sandbox`  
**Related contract:** `p2-native-job-04-duplicatehandle-contract.md`  
**Related evidence/design:** `p2-native-job-04-handle-audit-contract.md`, `p2-native-job-04-handle-audit-native-results-2026-12-11.md`, `p2-native-job-04-contract.md`, `p2-native-feasibility-test-plan.md`

## 1. Purpose and scope

This document records the design needed to close the two mandatory blockers in DUPHANDLE-01:

1. Complete, independent handle-table auditing for Creator and Recipient, using explicit per-role and per-stage manifests.
2. Reconcile the broad Creator Section-handle access with the frozen reference-build evidence rather than assuming it equals `SECTION_ALL_ACCESS`.

This is a design document only. It does not authorize source or test changes, compilation/linking, native execution, ACL or security-descriptor changes on the host, elevation, service/worker deployment, or cleanup. Those activities require separate explicit approvals.

The existing Controller / Creator / Recipient architecture and bounded Event/Section test cases are retained unless a later approved design review identifies a specific incompatibility.

## 2. Normative principles

- Every real handle in a process handle table at an audit checkpoint must be accounted for by that checkpoint's approved manifest.
- An initial snapshot is an **Initial Census**, not an allowlist. Observing a handle does not establish that it is legitimate or safe.
- Creator and Recipient have separate manifests. A handle value is process-local and must never be treated as a cross-process identity.
- A manifest entry identifies the expected process, handle value, object type, object identity, granted access, handle attributes, origin, purpose, and lifetime/stage.
- Unknown, extra, missing, unstable, unidentifiable, or mismatched handles cause rejection or `INCONCLUSIVE` as specified below; they are never silently accepted.
- A successful `DuplicateHandle` return is not proof that the resulting access is acceptable. The actual granted access and the attempted operation must be checked independently.
- Audit-created duplicate handles are themselves temporary table entries. Their creation and closure must be explicitly accounted for, and a subsequent snapshot must establish that no audit residue remains.
- `GetHandleInformation` is used only for handle flags such as inheritability and protect-from-close. It is not a granted-access query.
- `GetProcessHandleCount` or a count-only comparison is not a substitute for enumerating and validating every handle.
- Any uncertainty or unexpected error is fail-stop. No blind retry, automatic cleanup, or silent normalization is permitted.

## 3. Census, process identity, and manifest construction

### 3.1 Initial Census is not an allowlist

For each process, the design must obtain an initial full handle-table census and record all entries observed for that process. The census is evidence for classification, not permission to retain those entries.

Each observed entry must be classified as one of:
- required runtime/OS startup handle, with its source and purpose established;
- explicitly provisioned test/control handle;
- temporary handle with a defined close point; or
- unknown/unjustified, which blocks acceptance.

No unclassified entry may be promoted into the approved manifest merely because it was present in the first snapshot.

### 3.2 CRT / entry-point blocker

The current helper uses `wmain`, so code in `wmain` runs after CRT startup. The current source also uses CRT facilities (including wide-character output/allocation and related runtime behavior). Therefore a census taken at the beginning of `wmain` cannot be described as a pre-CRT census.

A controlled entry strategy must be investigated before implementation. Options must be evaluated against the current CRT dependencies and the requirement to capture the earliest defensible process handle state. A custom entry point must not be introduced as a one-line linker change while existing CRT-dependent code remains unaccounted for.

The design does not assume that `bInheritHandles=FALSE` proves that a child begins with no handles. It establishes only that ordinary inheritable handles are not intentionally inherited through that CreateProcess call. Nor does it assume that standard-handle pseudo-values are valid table entries or absent: actual snapshot evidence is required.

**Acceptance blocker:** the reference-build Initial Census must be reproducible, and every startup handle must be identified and justified before an implementation manifest can be frozen.

### 3.3 Process identity

Every census and manifest comparison is bound to the target process identity, not PID alone. The process identity includes PID and process creation FILETIME obtained from the Controller's validated process handle. The process must remain alive during the relevant census/audit sequence. PID reuse, identity mismatch, or inability to bind a snapshot row to the intended live process makes the result invalid or `INCONCLUSIVE`.

## 4. Manifest record and validation requirements

Each manifest entry must contain, at minimum:

| Field | Requirement |
|---|---|
| Process identity | PID plus creation FILETIME |
| Handle value | Exact value in the owning process |
| Object type | Verified type, not inferred from the handle's purpose |
| Object identity | Independently verified identity |
| Granted access | Exact granted-access mask from the accepted handle-table query |
| Attributes | Exact inherit/protect-from-close expectations |
| Origin | Creator, Controller provisioning, OS/runtime, or named helper operation |
| Purpose | Why the handle must exist |
| Lifetime | Persistent for this stage, or temporary with a defined close point |
| Checkpoint | The stage(s) at which the entry is expected to exist |

Validation must compare the complete set of actual process handles against the approved set for that checkpoint. It must detect:
- unexpected/extra handles;
- missing expected handles;
- duplicate or ambiguous handle values in the manifest;
- wrong object type or identity;
- wrong granted access;
- wrong handle attributes;
- unstable observations across the required snapshots; and
- audit-created handles that remain open after the audit phase.

The accepted identity/type method from the Handle Audit work may be reused: a zero-access, non-inheritable audit duplicate, object identity comparison, and object-type query. The exact implementation must ensure the audit duplicate does not contaminate the snapshot being validated. The audit procedure must account for its own temporary handles and prove their closure with a later snapshot.

## 5. Creator manifest and checkpoints

The following is a lifecycle inventory, not yet a frozen allowlist. Startup/runtime handles remain unclassified until the Census blocker in §3 is resolved.

| Stage | Handle / resource | Expected state |
|---|---|---|
| Process start | OS/runtime startup handles | Census and classify individually; no automatic trust |
| Read Control | Control file handle from `read_small_text()` | Temporary; closed before subsequent checkpoint |
| Validate Recipient | Duplicated Recipient process handle | Exact requested access; identity verified; closed before final Creator checkpoint |
| Create object | Creator Event or Section handle | Temporary broad handle; exact access and identity verified; closed before final Creator checkpoint |
| Audit | Per-handle audit duplicates | Temporary; all closed and absence verified |
| Provision | Restricted object handle in Recipient | Exists in Recipient table only; Creator must not count it as a local handle |
| Publish Handoff | Handoff file handle from `write_new_text()` | Temporary; closed before final Creator checkpoint |
| Final Creator checkpoint | All remaining real handles | Exact match with the approved Creator final-stage manifest |

### 5.1 Creator ordering

The intended ordering is:
1. Read and validate Control; temporary file handle closes inside the read helper.
2. Validate Recipient identity and the process handle supplied by the Controller.
3. Create and validate the test object and its DACL.
4. Provision the restricted handle into Recipient and verify the remote handle's actual access and identity.
5. Close the broad Creator object handle and the local Recipient process handle; close/free all other temporary resources.
6. Publish Handoff and ensure its file handle is closed.
7. Perform the complete Creator final-stage audit.
8. Exit successfully only if the final audit passes.

The Controller must not resume Recipient for test execution until Creator has completed and exited successfully and the handoff is accepted. A Creator audit failure must not be represented as a successful handoff.

## 6. Recipient manifest and checkpoints

As with Creator, this table is a lifecycle inventory, not a frozen allowlist until startup handles are classified.

| Stage | Handle / resource | Expected state |
|---|---|---|
| Process start | OS/runtime startup handles | Census and classify individually; no automatic trust |
| Read Handoff | Handoff file handle from `read_small_text()` | Temporary; closed before subsequent checkpoint |
| Receive object | Event or Section handle provisioned by Creator | Exact restricted access: `SYNCHRONIZE` or `SECTION_MAP_READ` |
| Initial audit | Per-handle audit duplicates | Temporary; all closed and absence verified |
| Self-duplication probe | Resulting duplicate, if created | Temporary; inspect actual access/identity/type/attributes, probe operation, then close |
| Report | Report file handle from `write_new_text()` | Temporary; closed before final Recipient checkpoint |
| Final Recipient checkpoint | All remaining real handles | Exact match with approved final-stage manifest |

`GetCurrentProcess()` is a pseudo-handle and is not a real entry in the Recipient handle table. It must not be added to the manifest as a real handle.

### 6.1 Recipient ordering

The intended ordering is:
1. Read Handoff; close its file handle.
2. Validate process/token identity and the restricted source handle.
3. Perform a complete Recipient checkpoint before any duplication probe.
4. For each probe, perform the specified DuplicateHandle attempt; if a duplicate is created, inspect it, perform the operation probe, and close it.
5. After each probe, perform a complete checkpoint proving that no unexpected or residual duplicate remains while the source handle is still present.
6. Close the source handle and all other temporary resources.
7. Write a provisional report and close its file handle.
8. Perform the final Recipient audit.
9. Exit successfully only if the final audit passes.

A checkpoint after a probe must not be replaced by a simple handle-count check.

## 7. Full handle-table audit procedure

For each role and checkpoint:

1. Confirm the live process identity (PID and creation FILETIME).
2. Obtain a full system extended-handle snapshot and select every row belonging to that process.
3. Compare the complete observed set with the exact checkpoint manifest; do not filter only for known handle values and ignore the rest.
4. For each expected handle, verify granted access and handle attributes from the accepted snapshot mechanism.
5. Verify object type and identity using the accepted Handle Audit identity/type procedure.
6. Reject any extra, missing, duplicated, unknown, unstable, or mismatched entry.
7. Close every audit-created duplicate and check every close result.
8. Obtain a subsequent full snapshot and prove that audit-created handles are absent and that the remaining process table matches the checkpoint manifest.
9. If the process handle table changes unexpectedly during the audit, or if quiescence cannot be established, return `INCONCLUSIVE` and fail-stop.

The audit design must explicitly address the fact that creating audit duplicates changes the very handle table being inspected. A snapshot taken while audit duplicates are open must not be compared naively with a manifest that excludes those duplicates.

## 8. Quiescence and snapshot stability

The process must not have concurrent actors that can create, close, or replace handles during a checkpoint. The implementation plan must identify all threads and operations capable of mutating the handle table and establish a defensible quiescent interval.

Repeated snapshots can detect some instability but do not, by themselves, prove that no transient mutation occurred between snapshots. If the design cannot establish quiescence or a stable audit window, the result is `INCONCLUSIVE`; it must not be upgraded to PASS based only on equal counts or matching endpoints.

## 9. Section access reconciliation

The broad Creator Section-handle check must use the frozen Handle Audit reference value for the reference environment, not `SECTION_ALL_ACCESS` by assumption.

| Handle | Expected access |
|---|---|
| Creator Section handle | `0x000F0007` on Windows 10 Pro 22H2, build 19045, x64 reference environment |
| Recipient Section handle | Exactly `SECTION_MAP_READ` |
| Creator Event handle | Frozen `EVENT_ACCESS_EXPECTED` reference value |
| Recipient Event handle | Exactly `SYNCHRONIZE` |

The `0x000F0007` value is the observed/frozen reference-build mask for the page-file-backed Section created by the existing helper. It is not asserted to be equal to the SDK `SECTION_ALL_ACCESS` macro and must not be generalized to untested Windows builds.

The actual access of every duplicate must be measured independently. A mismatch against the relevant reference expectation, an unsupported platform/build, or an unexplained difference is `INCONCLUSIVE`, not PASS.

## 10. Report finalization and Controller acceptance

A report written before the final audit cannot be treated as a final PASS. Otherwise the report could claim PASS even though the audit performed afterward failed.

The report protocol must distinguish:
- **provisional case result**: the individual DuplicateHandle/operation probe result, not a final process verdict;
- **final audit result**: whether the complete final process handle table passed its manifest; and
- **process exit result**: the helper's final exit code after the final audit.

The intended protocol is:
1. Recipient writes a provisional report using the existing bounded file mechanism and closes the report file handle.
2. Recipient performs the final full-table audit after the report handle has closed.
3. Recipient exits with success only if both the case result and final audit pass.
4. Controller accepts PASS only when the report is structurally valid, the process identity and exit evidence match, and the Recipient exits successfully after the final audit.
5. A provisional PASS combined with nonzero exit, missing final evidence, timeout, or audit failure is not PASS.

The exact encoding of the final audit result must be designed so the Controller can distinguish a provisional report from an accepted final result without requiring an unaccounted persistent handle. A separate final marker/file or an equivalent protocol may be considered, but its own file-handle lifecycle and failure semantics must be included in the manifest. No choice is frozen by this document.

The existing Controller failure path, including any termination and handle-closing behavior, must be reconciled with the overarching fail-stop contract before implementation. This document does not authorize changing or executing that path.

## 11. Fail-stop and INCONCLUSIVE conditions

At minimum, return failure or `INCONCLUSIVE` and do not continue to the next case when:
- process identity cannot be established;
- Initial Census cannot be captured at the approved stage;
- any startup handle remains unclassified;
- any handle is extra, missing, unknown, unstable, or mismatched;
- object type or identity cannot be verified;
- granted access or attributes cannot be measured exactly;
- an audit duplicate cannot be closed or its absence cannot be verified;
- snapshot quiescence/stability cannot be established;
- Section access differs from the frozen reference expectation;
- report finalization and process exit evidence disagree; or
- an unexpected API/error state prevents a definitive conclusion.

No blind retries, implicit acceptance, automatic cleanup, or continuation to later cases is permitted after an unresolved failure.

## 12. Design acceptance criteria

Implementation design is not ready until all of the following are resolved:
- [ ] A defensible earliest Census point is specified despite current `wmain`/CRT use.
- [ ] Every reference-build startup handle is identified, justified, and assigned a lifecycle.
- [ ] Creator and Recipient have separate, exact manifests for every audit checkpoint.
- [ ] Full-table enumeration and exact-set comparison are specified.
- [ ] Identity, type, access, and attributes are verified for every manifest entry.
- [ ] Audit-created handles are accounted for and proven closed.
- [ ] Quiescence and snapshot stability requirements are satisfied.
- [ ] Creator and Recipient audit ordering is reconciled with Control, Handoff, and Report file I/O.
- [ ] Provisional report and final audit/exit protocol is fully specified.
- [ ] Existing Controller failure behavior is reconciled with fail-stop semantics.
- [ ] Section Creator access uses the reference mask with its explicit platform limitation.
- [ ] All failure and `INCONCLUSIVE` outcomes preserve evidence and stop progression.

## 13. Explicitly unresolved blockers

This document intentionally does not claim the following are solved:

1. **Pre-CRT Census:** how to capture the earliest reliable handle table while preserving or safely replacing current CRT startup dependencies.
2. **Startup-handle classification:** exact identity, origin, access, and purpose of every initial handle on the reference build.
3. **Quiescence:** how to guarantee a stable handle table throughout each full audit.
4. **Report protocol:** exact durable final-verdict encoding after the report file handle is closed and final audit completes.
5. **Controller fail-stop reconciliation:** how current failure-path termination/closing behavior aligns with the contract.

These are design blockers, not implementation details to be guessed during coding.

## 14. Authorization boundary

This document records design only. It does not authorize:
- edits to `windows_job04_duplicatehandle_probe.c` or any other source;
- edits to static tests or running tests;
- compile or link;
- native helper execution;
- ACL/security-descriptor changes on the host;
- elevation or system changes;
- Service/Worker installation or deployment; or
- cleanup/deletion of any evidence or artifacts.

Each such stage requires its own explicit approval.


## 15. Design revision — Controller-owned Census and external audits

**Status:** PROPOSED ARCHITECTURE ACCEPTED FOR DESIGN REVISION; IMPLEMENTATION NOT AUTHORIZED

The approved direction is to retain the Controller / Creator / Recipient topology and move complete handle-table enumeration and manifest comparison to the Controller wherever technically valid. This section refines the earlier in-process audit proposal. It does not claim that the external audit protocol has been implemented or experimentally validated.

### 15.1 Pre-CRT Initial Census through suspended creation

The current `launch_fixed()` creates Creator and Recipient with `CREATE_SUSPENDED` and `bInheritHandles=FALSE`. This provides a potential pre-user-code census point without changing the current `wmain`/CRT entry strategy:

1. Create Recipient suspended.
2. Before resuming its primary thread, capture a full system extended-handle snapshot and extract every row for Recipient's PID.
3. Create Creator suspended.
4. Before resuming its primary thread, capture the corresponding full snapshot for Creator.
5. Bind each census to the PID and creation FILETIME obtained through the Controller's process handle.
6. Classify every observed handle; no observed entry is automatically trusted.

The exact census point must be documented relative to any Controller-side `DuplicateHandle` provisioning into Creator. In the current flow, Creator receives the remote Recipient process handle while still suspended. The Creator census must therefore occur after that provisioning if the intended initial manifest is to include that handle. Recipient's census should occur before any later handle is provisioned into it.

This approach avoids assuming that `bInheritHandles=FALSE` means the child has no handles. It also avoids a custom entry point solely for census capture. It remains subject to reference-build validation: the returned snapshot must be complete, process identity must match, and every initial handle must be classified.

### 15.2 Controller-owned full-table enumeration

At each approved checkpoint, the Controller is the proposed owner of the full-table snapshot and exact-set comparison:

1. Obtain a fresh full system extended-handle snapshot.
2. Select all entries for the target PID, not merely known numeric handle values.
3. Verify the target PID still refers to the process identity recorded by the Controller (PID plus creation FILETIME, while the process handle remains valid).
4. Compare the complete target handle set against the role-and-checkpoint Manifest.
5. Compare every entry's handle value, granted access, object type index, object token, and handle attributes against the expected record.
6. Reject extra, missing, duplicated, unstable, or mismatched entries.
7. Repeat snapshots at the specified boundaries and require exact stability where the protocol requires it.

The object pointer/token in a system extended-handle snapshot is treated as an opaque equality token only for the bounded comparison it supports; it is not dereferenced, exposed as a user-mode pointer, or treated as a durable global object identifier. Handle reuse and object lifetime must be controlled by keeping the relevant process and object handles alive across the comparison. If the identity cannot be bound unambiguously, the result is INCONCLUSIVE.

### 15.3 Object identity and type verification

The existing per-handle audit method uses a zero-access duplicate, `CompareObjectHandles`, and `NtQueryObject(ObjectTypeInformation)`. Moving audit ownership to Controller changes the process in which audit duplicates are created.

The design must not assume that a duplicate created in Controller proves identity by itself. For each target handle requiring independent verification, the Controller must:
- duplicate the target handle into its own table with the minimum permitted access (zero desired access where supported), non-inheritable;
- verify the duplicate's object type;
- compare it against an independently established reference for the expected object when such a reference exists; and
- close the Controller-side duplicate and verify closure.

For objects without an independently held reference, the design must state exactly which evidence binds the target handle to its expected identity (for example, a previously recorded opaque object token while the target handle remained continuously open). If that chain cannot be established, mark the identity check INCONCLUSIVE. Do not claim that `CompareObjectHandles(target-duplicate, duplicate)` alone establishes the expected identity: those two handles are duplicates of the same source by construction.

The Controller's own temporary duplicates do not alter the Creator or Recipient handle tables. Their lifecycle must nevertheless be tracked in a Controller-side audit ledger, and all must be closed before the Controller proceeds.

### 15.4 Quiescence protocol — unresolved implementation detail

A process waiting at a defined protocol barrier is not, by itself, proof that its entire handle table is quiescent. The implementation design must account for every thread that could create, close, or replace handles.

The preferred direction is for each child to reach a fixed barrier and perform no further handle operations until Controller authorization. The design must then establish whether the process has any other live threads capable of mutating the table and how those threads are prevented from doing so. Suspending only the primary thread is insufficient if another thread can run. A process-wide suspension or equivalent mechanism may be evaluated, but its API semantics, races, error handling, and interaction with the barrier must be specified before implementation.

Repeated equal snapshots are useful stability evidence but do not prove that no transient mutation occurred between them. If quiescence cannot be established, return INCONCLUSIVE.

### 15.5 Proposed external checkpoint sequence

**Creator**
1. Controller creates Recipient suspended and captures its Initial Census.
2. Controller creates Creator suspended, provisions the Recipient process handle into Creator, writes the Control record, and captures Creator's Initial Census at the explicitly selected point.
3. Controller resumes Creator.
4. Creator validates inputs, creates the object, verifies its DACL and restricted remote handle, closes broad/local temporary handles, publishes Handoff, then reaches a barrier without exiting.
5. Controller performs the complete Creator checkpoint audit while Creator is quiescent.
6. Only after PASS does Controller authorize Creator to exit. Creator's process exit is then independently confirmed.

**Recipient**
1. Recipient remains suspended until Creator's checkpoint has passed and Creator's successful exit is confirmed.
2. Controller resumes Recipient.
3. Recipient reads Handoff, validates identity and source handle, then reaches the initial audit barrier before any duplication probe.
4. Controller audits the complete Recipient table.
5. Controller authorizes the fixed probe. After each probe, Recipient closes any duplicate and reaches the next barrier; Controller repeats the complete audit while the source handle remains present.
6. Recipient closes the source handle, publishes a provisional report, closes the report file handle, and reaches the final barrier.
7. Controller performs the final complete audit. Only after PASS does Controller authorize Recipient to exit.
8. Controller accepts the case only when the provisional report, final audit result, process identity, and successful process exit all agree.

The exact barrier signaling mechanism and its own handles must be included in the relevant manifests. A barrier must not be implemented by silently introducing untracked events, pipes, or other handles.

### 15.6 Provisional evidence and final verdict

The child report is evidence of the probe operation only; it is not the authoritative final verdict. The Controller owns the final verdict after the external final audit and successful child exit.

The protocol must preserve evidence for all of the following independently:
- probe result and operation error;
- exact checkpoint Manifest comparison;
- object identity/type verification result;
- closure of Controller-side audit duplicates;
- child process identity and exit code; and
- Controller's final accepted/rejected/inconclusive verdict.

A provisional PASS followed by audit failure, timeout, missing evidence, or nonzero exit is never PASS. The durable encoding and file lifecycle of the Controller's final verdict remain to be specified; no final marker format is frozen here.

### 15.7 Controller fail-stop reconciliation

The current Controller failure path can call `TerminateProcess` on Creator and Recipient. That behavior conflicts with the approved fail-stop direction unless a separately justified exception is designed and approved.

The revised design must define, for each failure point:
- whether a child is suspended, running, at a barrier, or exited;
- which process/thread handles and evidence are retained;
- whether any child is allowed to continue;
- how the Controller prevents progression to the next case; and
- what independent evidence is required before any retained handle may be closed.

No automatic termination, cleanup, or evidence deletion is authorized by this design revision. Existing failure-path behavior must not be treated as approved merely because it exists in the current source.

### 15.8 Updated unresolved blockers

The following remain unresolved and block implementation:
1. Exact pre-Resume Census timing for both roles, including Creator's remote Recipient process handle provisioning.
2. Classification of every startup/initial handle on the reference build.
3. A complete, race-aware quiescence mechanism covering all threads in each child process.
4. A sound identity-binding method for every Manifest object, including cases without an independently held reference.
5. Exact barrier signaling and accounting for barrier handles.
6. Durable Controller-owned final verdict format and evidence ordering.
7. Reconciliation of all Controller failure paths with fail-stop behavior and retained evidence.
8. Validation of Controller-side duplicate permissions and closure accounting.

### 15.9 Authorization boundary

This revision is design documentation only. It does not authorize source or test edits, test execution, compilation/linking, native execution, ACL/security changes, elevation, service/worker deployment, or cleanup. Each stage requires separate explicit approval.


## 16. Design revision — cooperative barrier and single-thread quiescence protocol

**Status:** PROTOCOL ACCEPTED AS THE DESIGN DIRECTION; VALIDATION AND IMPLEMENTATION NOT AUTHORIZED

The approved design direction is a cooperative child barrier followed by Controller suspension of the child's primary thread and an external verification that the target process has exactly one live thread before the Controller audits its handle table. This section narrows the earlier broad "process-wide suspension or equivalent" question. It does not claim that the protocol has been implemented or proven on the reference host.

### 16.1 Barrier protocol

Each child checkpoint uses two explicitly provisioned synchronization handles:
- a **Ready** event, signaled by the child after it has completed the checkpoint's prescribed work and closed all stage-local temporary handles; and
- a **Release** event, on which the child's primary thread waits until the Controller has completed the external audit and authorizes continuation.

The events must be created and provisioned by the Controller while the child is suspended, with exact access rights and non-inheritable attributes. Their remote handle values, object identities, types, granted access, origin, and lifetime must appear in that child's checkpoint Manifest. The Controller's local event handles are tracked separately in its own handle ledger. No event, pipe, or other synchronization handle may be introduced implicitly or omitted from either ledger.

The child must not perform handle-table operations after signaling Ready, other than entering the prescribed wait on Release. The implementation must ensure the Ready signal and wait sequence cannot be bypassed or reordered. The Controller must not interpret Ready alone as proof of quiescence.

### 16.2 Controller suspension and thread census

After observing Ready, the Controller:
1. verifies the child PID and creation FILETIME against the recorded process identity;
2. opens or uses a validated handle to the child's primary thread;
3. calls `SuspendThread` on that thread and checks the returned previous suspend count against the protocol's exact expected value;
4. obtains a system thread snapshot and counts every live thread belonging to the child PID;
5. requires exactly one thread, matching the recorded primary thread identity;
6. repeats the thread census at the required stability boundary and rejects any added, missing, or mismatched thread; and
7. only then begins the Controller-owned full handle-table audit.

The child is considered quiescent only if the primary thread is confirmed suspended and the complete thread census establishes that no other live thread in the process can mutate its handle table. If any additional thread exists, if the primary thread cannot be identified, if suspend-count behavior is unexpected, or if the census is incomplete/unstable, the result is INCONCLUSIVE and the Controller must fail-stop without proceeding.

### 16.3 Required proof obligations and limitations

This protocol is conditional on all of the following being established before implementation:
- the fixed helper and its CRT/runtime dependencies do not create any additional live threads before or during the checkpoint;
- no external process other than the Controller has rights that permit it to create threads in the child or mutate the child handle table through process-handle duplication;
- the Controller's own process/thread handles have only the minimum rights required and are included in its own accounting;
- the thread enumeration method is complete for the target process and reference Windows build;
- the Ready/Release event protocol cannot race with the suspension and census sequence;
- no thread can be created between the final thread census and completion of the handle-table audit; and
- the Controller's own audit procedure does not require resuming the child.

The design must explicitly assess whether the Controller's process access rights, any Creator-held Recipient process handle, and any other process handle distributed during setup permit external mutation during each checkpoint. In particular, Creator must not retain a Recipient process handle with `PROCESS_DUP_HANDLE` or `PROCESS_CREATE_THREAD` rights during Recipient's audit window.

A single-thread count is not, by itself, a universal proof against kernel activity or privileged external interference. The claim is limited to the fixed helper, the validated access-rights boundary, and the reference environment. If those assumptions cannot be demonstrated, the checkpoint is INCONCLUSIVE.

### 16.4 Resume and fail-stop rules

After a successful audit, the Controller may authorize continuation only through the defined Release event protocol and a checked resume of the primary thread. The implementation design must define exact ordering and verify the relevant API results; it must not signal Release while leaving the thread indefinitely suspended or resume an unexpected suspend count.

On any failure after suspension, the Controller retains the relevant process/thread handles and evidence and stops. It must not automatically call `TerminateProcess`, resume the child, close retained handles, or delete evidence. Any exceptional recovery action requires a separate design decision and explicit authorization.

### 16.5 Acceptance criteria added

Before implementation, the design review must additionally resolve:
- [ ] Exact Ready/Release event provisioning, rights, identities, and per-checkpoint Manifest entries.
- [ ] Exact primary-thread identity binding and expected `SuspendThread` return/suspend-count semantics.
- [ ] Complete, stable thread enumeration on the reference build.
- [ ] Evidence that no additional runtime/helper threads are created.
- [ ] Proof that no non-Controller process can create threads in, duplicate handles into, or otherwise mutate the target process during an audit window.
- [ ] Proof that no thread-creation race remains between final thread census and audit completion.
- [ ] Exact checked Release/resume ordering and fail-stop behavior.

No source, test, build, native execution, ACL/security change, deployment, or cleanup is authorized by this design revision.


## 17. Design revision — Controller-owned cross-process handle provisioning

**Status:** ARCHITECTURE DIRECTION APPROVED FOR DESIGN DOCUMENTATION; CONTRACT ALIGNMENT AND VALIDATION NOT AUTHORIZED

The approved design direction is to remove the Recipient process handle from Creator and make the Controller the sole broker for transferring the test object handle from Creator to Recipient. This addresses the excessive authority associated with giving Creator `PROCESS_DUP_HANDLE` access to Recipient. It is a design direction only; it has not been implemented or validated.

### 17.1 Security rationale

The current source provisions a Recipient process handle into Creator with `PROCESS_DUP_HANDLE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE`. The `PROCESS_DUP_HANDLE` right is not a narrowly scoped permission to transfer only the intended Event or Section handle. A process holding that right over another process can use the duplication mechanism to obtain handles with broader access, subject to the source handle and applicable API semantics.

Accordingly:
- Creator must not receive or retain a Recipient process handle with `PROCESS_DUP_HANDLE`.
- Creator must not receive `PROCESS_CREATE_THREAD` or other process/thread mutation rights over Recipient.
- The Controller remains the trusted broker and retains its own process handles returned by suspended process creation.
- The Controller's process handles must never be copied into Creator or Recipient.
- This design does not claim resistance to compromise of the trusted Controller itself.

### 17.2 Proposed transfer sequence

1. Controller creates Recipient suspended and retains its process and primary-thread handles in the Controller only.
2. Controller creates Creator suspended and retains its process and primary-thread handles in the Controller only.
3. Controller captures the approved Initial Censuses and provisions only the required Ready/Release barrier handles according to the manifests in §16. No Recipient process handle is provisioned into Creator.
4. Controller resumes Creator.
5. Creator creates the Event or Section, applies and verifies the intended object security descriptor, and retains its source object handle.
6. Creator publishes a bounded provisional transfer record containing the source handle value, object kind, case identifier, and the minimum metadata needed by Controller. The record is untrusted input until independently validated. Creator then reaches its Ready barrier and performs no further handle-table operations.
7. Controller suspends Creator's primary thread and completes the thread census and full Creator handle-table audit required by §16. The audit must independently validate the reported source handle's process identity, object type, object identity, granted access, and attributes. A reported numeric handle value alone is never sufficient.
8. Controller validates the Recipient process identity and confirms that Recipient is at the required suspended/barrier state.
9. Controller calls `DuplicateHandle` with Creator's process as the source process and Recipient's process as the target process, requesting exactly `SYNCHRONIZE` for Event or `SECTION_MAP_READ` for Section, with inheritance disabled. The Controller uses its own validated process handles; the required process-duplication authority remains Controller-side.
10. Controller independently audits the newly created Recipient handle: exact granted access, object type, object identity against the validated Creator source object, and handle attributes. The Recipient checkpoint manifest is updated only through this explicit Controller provisioning step.
11. Controller closes or retains the Creator source handle according to the approved lifecycle. Any close must be checked and followed by the required Creator manifest audit. The source must not be closed before the destination identity/access verification is complete.
12. Controller authorizes Creator to continue/exit and later releases Recipient to execute the fixed probe only after the required audits and process-state checks pass.
13. Recipient performs the existing self-duplication probes against its own restricted handle. Controller remains responsible for external full-table audits at the defined barriers and for the final verdict.

The precise order of Creator source-handle closure, Creator Release/exit, Recipient provisioning, and each audit checkpoint must be reconciled with the final barrier protocol before implementation. The numbered sequence above defines the intended ownership boundary, not a frozen executable state machine.

### 17.3 Access-rights boundary

The design target is:

| Holder | Target process | Required authority |
|---|---|---|
| Controller | Creator | Controller-held process handle sufficient for census coordination and `DuplicateHandle` source access |
| Controller | Recipient | Controller-held process handle sufficient for census coordination and `DuplicateHandle` target access |
| Creator | Recipient | No process handle; specifically no `PROCESS_DUP_HANDLE`, `PROCESS_CREATE_THREAD`, VM, or termination rights |
| Recipient | Creator | No process handle |
| Ordinary same-user process | Creator / Recipient | No role-specific process or thread access |
| Controller | Child primary thread | Minimum rights needed for checked suspension/resume and synchronization |

The process handles returned directly by `CreateProcessW` are retained by Controller and are not redistributed. Exact requested rights for any subsequently opened handles, process and thread DACLs, and the ability of each restricted execution identity to pass both applicable access checks remain to be specified and validated. This table is a target boundary, not a final DACL.

### 17.4 Controller-side transfer audit

The Controller must treat the Creator's transfer record as untrusted. Before duplication it must:
- bind the source handle value to the exact live Creator process identity (PID plus creation FILETIME);
- prove the handle exists in Creator's complete audited manifest;
- independently establish object type and identity, using the accepted Handle Audit method and a valid reference/identity chain;
- verify the source handle's exact granted access and attributes;
- verify that the intended case and object kind match the fixed test definition; and
- reject missing, extra, ambiguous, stale, reused, or mismatched values.

After duplication, the Controller must:
- verify the destination handle belongs to the exact Recipient process identity;
- verify exact requested and actual granted access;
- verify object type and identity against the validated source;
- verify non-inheritability and other required attributes;
- account for the new Recipient handle in the manifest; and
- account for and close every Controller-side temporary audit duplicate.

A successful `DuplicateHandle` return is not acceptance. Any unexpected mask, identity mismatch, API error, or inability to prove the source/destination relationship is failure or INCONCLUSIVE and stops progression.

### 17.5 Consequences for the existing experiment

This change alters the experiment's trust boundary and the meaning of its provisioning phase:
- The experiment no longer tests Creator-to-Recipient cross-process provisioning.
- It tests Controller-mediated provisioning followed by Recipient self-duplication resistance.
- Creator's manifest no longer contains a Recipient process handle.
- Controller's ledger must contain both process handles and every temporary duplicate used for validation.
- The Creator report/Handoff protocol must be revised so the Controller receives a provisional source-handle record without trusting it.
- The existing DUPHANDLE contract currently describes Creator-to-Recipient provisioning. That contract is not silently changed by this design-document approval and must be reconciled through a separate explicit contract-review/approval step before implementation or testing.

### 17.6 Remaining blockers

The following remain unresolved:
1. AppContainer versus independent Logon SID strategy, including per-role/per-job identity and the two-stage access-check requirements.
2. Exact process and thread security descriptors and the access matrix for Controller, Creator, Recipient, SYSTEM, and ordinary same-user processes.
3. IPC access and namespace design for Control, transfer record, Handoff, Report, and Ready/Release events under the selected execution identity.
4. Exact Controller process-handle rights and proof that no process handle with dangerous rights is redistributed.
5. Complete source-handle identity binding and destination-handle verification using the accepted audit method.
6. Exact ordering of source closure, Controller duplication, barrier release, and Creator/Recipient checkpoints.
7. Revised provisional report and Controller-owned final-verdict protocol.
8. Reconciliation of the current contract and static tests with Controller-mediated rather than Creator-mediated provisioning.
9. Reference-build feasibility and race analysis for all external audits and thread barriers.

### 17.7 Authorization boundary

This section is a design-document update only. It does not authorize contract changes, source edits, test edits or execution, compilation/linking, native execution, ACL/security-descriptor changes, elevation, service/worker deployment, or cleanup. Each requires separate explicit approval.
