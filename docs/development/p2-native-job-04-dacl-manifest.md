# P2 — NATIVE-JOB-04 Per-Object DACL Manifest

**Status:** DESIGN REVISED — delegated technical revision recorded; documentation only. The prior `OW:GA` proposal is superseded by `OW:RC`. Native validation is required before implementation. No implementation, portable tests, compile/link, native execution, ACL changes, or cleanup is authorized
**Branch:** work/p2-windows-sandbox
**Parent:** p2-native-job-04-contract.md
**Related:** p2-native-job-04-handle-audit-contract.md; p2-native-job-04-duplicatehandle-contract.md

## 1. Decision and security boundary

Use one protected-DACL template for every unnamed IPC section/event created by Controller, and the same template instantiated from the creating token for the unnamed controlling Job and Worker-created child-coordination events.

The DACL is defense in depth, **not** the Owner/Observer/Worker isolation boundary. These test processes may share an account SID. The effective JOB-04 boundary remains: unnamed objects; no name-based reopen; exact per-process handles; exact DuplicateHandle desired-access masks; restricted PROC_THREAD_ATTRIBUTE_HANDLE_LIST inheritance; and separate directional section objects. The revised owner ACE deliberately grants only READ_CONTROL, not Generic All. This is intended to prevent a restricted same-owner object handle from being upgraded through DuplicateHandle, but must be verified on the exact Windows build. It does not prevent a same-SID process that obtains PROCESS_DUP_HANDLE over another process from duplicating that process's already-open creator handles; process-object access is a separate boundary.

No object name, namespace alias, or fallback named-object lookup is permitted.

The restricted-handle feasibility gate is defined in
`p2-native-job-04-duplicatehandle-contract.md`. It must establish both
successful Creator-to-recipient provisioning of the minimum required rights
and denial of recipient self-upgrade for Event and Section objects before
this template can be considered viable for those object types. That probe
does not test Job Object duplication; the controlling Job remains Owner-only,
and no Event/Section result is evidence about Job Object behavior. No
implementation may rely on an untested object-type extrapolation.

## 2. Canonical descriptor template

For each object, obtain the creating process token's **TokenOwner SID** with GetTokenInformation(TokenOwner); do not assume it equals TokenUser, the logon SID, an AppContainer SID, or a future Service SID. Convert that exact SID to its canonical SID string and record it in the manifest. Set the security descriptor owner explicitly to that SID.

Instantiate this SDDL for the object, replacing <CREATOR_TOKEN_OWNER_SID> with the captured SID string:

    O:<CREATOR_TOKEN_OWNER_SID>D:P(A;;GA;;;SY)(A;;RC;;;OW)

Meaning:

- O:<SID>: explicit owner is the creating token's captured TokenOwner SID.
- D:P: an explicit DACL with SE_DACL_PROTECTED; do not inherit ACEs from a containing namespace/container.
- (A;;GA;;;SY): Local System receives Generic All.
- (A;;RC;;;OW): the object owner receives only READ_CONTROL through the OWNER RIGHTS SID. The presence of this ACE makes owner rights explicit and suppresses the owner's implicit READ_CONTROL and WRITE_DAC grants; only READ_CONTROL is re-granted.
- No ACE inheritance flags are set. No other allow/deny ACE is present.

The creator still receives the API-defined creation handle (often broad) as a temporary trusted setup capability. It must verify the descriptor, create only the exact restricted recipient duplicates, and close the creator handle before the recipient can run. A recipient that has only a restricted handle must not be assumed unable to request a broader duplicate solely from API intuition: the exact DuplicateHandle/DACL interaction is a mandatory native negative test. OW:RC does not protect a creator handle from a same-SID process that separately obtains PROCESS_DUP_HANDLE over the creator process. That process-object capability is outside this object DACL and remains a production-security blocker.

**Creation requirements:** construct a self-relative or absolute security descriptor with the explicit owner and protected DACL; pass it through a valid SECURITY_ATTRIBUTES whose bInheritHandle=FALSE. Do not rely on the process default DACL. Handle inheritability is a separate handle attribute: only the explicitly documented temporary duplicates used in a restricted handle list may be inheritable, and they must be closed after process creation and attribute-list deletion.

**Fail closed** if TokenOwner cannot be read, SID conversion fails, the descriptor cannot be built, the owner SID read back from the object differs, the DACL is not protected, the ACE list/order/masks differ, or any unexpected ACE appears. Do not silently substitute TokenUser, the default DACL, a broader package/capability ACE, or a named object.

## 3. Exact per-object manifest

The following rows cover every unnamed section/event in the JOB-04 object inventory. Each instance gets its own runtime record containing the actual owner SID, fully instantiated SDDL, object type, creator PID/creation time, creation API, creation result, and verification result.

| Object / instances | Creator | Owner SID source | Protected DACL | Creator's temporary access | Permitted recipient handles |
|---|---|---|---|---|---|
| Bootstrap record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Owner: SECTION_MAP_READ; Controller retains writer only until publication |
| Observer baseline-audit record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Observer: SECTION_MAP_WRITE; Controller: SECTION_MAP_READ |
| Owner release record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Owner: SECTION_MAP_READ; Controller: SECTION_MAP_WRITE |
| Owner checkpoint record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Owner: SECTION_MAP_WRITE; Controller: SECTION_MAP_READ |
| Owner→Observer transfer record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Owner: SECTION_MAP_WRITE; Observer: SECTION_MAP_READ |
| Observer→Owner receipt-ack section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Observer: SECTION_MAP_WRITE; Owner: SECTION_MAP_READ |
| Owner→Observer capability-closed record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Owner: SECTION_MAP_WRITE; Observer: SECTION_MAP_READ |
| Observer→Owner final-audit record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Observer: SECTION_MAP_WRITE; Owner: SECTION_MAP_READ |
| Worker→Observer record section | Controller | Controller TokenOwner | Canonical template | CreateFileMappingW returns an API-defined broad creator handle; do not distribute it. First perform the one permitted read-only descriptor verification, then duplicate only the listed recipient masks and close the original | Worker (passed by Owner): SECTION_MAP_WRITE; Observer: SECTION_MAP_READ |
| Observer baseline-audit event | Controller | Controller TokenOwner | Canonical template | EVENT_ALL_ACCESS (temporary CreateEventW creator handle; close after verification/duplication) | Observer: EVENT_MODIFY_STATE; Controller: SYNCHRONIZE |
| Owner release event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Controller: EVENT_MODIFY_STATE; Owner: SYNCHRONIZE |
| Owner checkpoint-ready event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Owner: EVENT_MODIFY_STATE; Controller: SYNCHRONIZE |
| Owner→Observer transfer-ready event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Owner: EVENT_MODIFY_STATE; Observer: SYNCHRONIZE |
| Observer→Owner receipt-ack event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Observer: EVENT_MODIFY_STATE; Owner: SYNCHRONIZE |
| Owner→Observer capability-closed event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Owner: EVENT_MODIFY_STATE; Observer: SYNCHRONIZE |
| Observer→Owner final-audit event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Observer: EVENT_MODIFY_STATE; Owner: SYNCHRONIZE |
| Worker→Observer record-ready event | Controller | Controller TokenOwner | Canonical template | EVENT_MODIFY_STATE + SYNCHRONIZE + READ_CONTROL | Worker (passed by Owner): EVENT_MODIFY_STATE; Observer: SYNCHRONIZE |
| F3 Worker hold event | Controller | Controller TokenOwner | Canonical template | EVENT_ALL_ACCESS (temporary CreateEventW creator handle; no modify-capable recipient handle) | Owner and Worker: SYNCHRONIZE only |
| Per-child readiness event (one per fixed child) | Worker | Worker TokenOwner | Canonical template, instantiated from Worker token | SYNCHRONIZE + EVENT_MODIFY_STATE + READ_CONTROL | Child: EVENT_MODIFY_STATE; Worker waits with SYNCHRONIZE |
| Per-child hold event (one per fixed child) | Worker | Worker TokenOwner | Canonical template, instantiated from Worker token | SYNCHRONIZE + READ_CONTROL | Child: SYNCHRONIZE; no participant receives modify access |

All section creator handles are temporary except the exact Controller roles retained in the parent contract. CreateFileMappingW does not accept a desired-access parameter and returns a broad creator handle; treat that handle as setup-only, never inherit or distribute it, perform the one permitted read-only descriptor verification, then create the exact restricted recipient duplicates and close the original before launching/resuming a recipient. Do not retain SECTION_ALL_ACCESS after provisioning. For events, use CreateEventW with explicit SECURITY_ATTRIBUTES containing the manifest descriptor and bInheritHandle=FALSE. Microsoft documents that the returned handle has EVENT_ALL_ACCESS; treat it as a temporary trusted creator handle, verify the descriptor through it, duplicate only the exact recipient masks, then close it before launching/resuming any recipient. Do not use CreateEventEx with a reduced creator mask under this OW:RC proposal unless a separately reviewed API-specific access-check analysis and native test proves the required creation/verification sequence. If an API cannot produce and verify the required restricted recipient handles, stop and revise the design; do not request broader participant rights as a workaround. Recipient rights remain exactly those in the parent handle inventory.

For sections, SECTION_MAP_WRITE / FILE_MAP_WRITE semantics are read/write-capable, not write-only. Directional sections contain only records owned by the designated writer. No per-slot OS-enforced write isolation is claimed.

## 4. Unnamed controlling Job

The unnamed Job object is created by Owner with an explicit descriptor using the same template instantiated from Owner's TokenOwner SID. Its creation handle is non-inheritable. The DACL is not used to authorize Worker access: Worker and descendants receive no Job handle.

`CreateJobObjectW` has no desired-access parameter and returns `JOB_OBJECT_ALL_ACCESS`; this is the accepted JOB-04 trusted-Owner exception already specified in the parent contract. Create the unnamed Job with the explicit descriptor and `SECURITY_ATTRIBUTES.bInheritHandle=FALSE`, verify its owner/DACL through the returned handle (which includes `READ_CONTROL`), and retain that non-inheritable `JOB_OBJECT_ALL_ACCESS` handle only in Owner. Do not claim that the creation API returns a reduced mask, and do not duplicate or distribute the Job handle to Worker, Observer, Controller, or any other process. The broad access is a deliberate trust-boundary exception for the fixed benign Owner, not a least-privilege result or a production Service design. `JOB_OBJECT_ASSIGN_PROCESS`, `JOB_OBJECT_SET_ATTRIBUTES`, and `JOB_OBJECT_QUERY` are required for the corresponding documented operations; the exact public minimum for `PROC_THREAD_ATTRIBUTE_JOB_LIST` remains unspecified. No additional handle rights or access path may be inferred from this exception.

## 5. Object classes outside this IPC DACL manifest

Process and thread objects returned by CreateProcessW are governed by the already-approved lpProcessAttributes=NULL / lpThreadAttributes=NULL creation decision and their creator token's default process-object security descriptor. They are not shared IPC objects. Their process/thread **handle** rights and narrowing sequence remain governed by the parent process-handle manifest; this document does not silently change those accepted launch arguments.

The per-child readiness/hold events are included because they are unnamed coordination objects created by Worker and passed through the restricted child handle list. No file, directory, registry, named-pipe, network, token, or Service IPC object is introduced by this manifest.

## 6. Inheritance, protection, and descriptor mutation policy

For every section/event/Job object:

- Object name: absent; no named-object fallback.
- Object DACL: protected; exactly the canonical two-ACE DACL; no inherited ACEs.
- Object owner: exact creator TokenOwner SID captured at creation.
- Object/handle inheritance: object DACL inheritance is disabled; the original creator handle is non-inheritable. Only separately duplicated handles explicitly named in a process's PROC_THREAD_ATTRIBUTE_HANDLE_LIST may temporarily carry HANDLE_FLAG_INHERIT.
- Handle protection: HANDLE_FLAG_PROTECT_FROM_CLOSE is not used. Required close points are explicit in the parent lifecycle.
- Post-creation security-descriptor operations: one read-only verification by the creator before recipient handles are distributed is permitted. No SetSecurityInfo, SetKernelObjectSecurity, owner replacement, DACL replacement, ACE addition/removal, or later security-descriptor mutation is permitted. No participant needs to query or mutate the descriptor after provisioning.
- Verification: read back owner and DACL with a documented security query; compare owner SID, protected-DACL control bit, exact ACE count/order/type/flags/SID/mask; reject null/absent DACL, unprotected DACL, unexpected ACE, or owner mismatch. Record the descriptor fingerprint and exact runtime SDDL in bounded test evidence. Do not record unrelated security descriptors or unrelated system object data.

The one permitted read-only verification must occur before any restricted recipient handle is distributed. If the API cannot verify the descriptor without requiring a broader retained handle, fail closed rather than widening a participant's rights.

## 7. Required per-instance evidence

Before implementation, the manifest schema must be represented in source-level constants/types and portable source-contract tests. At runtime, record for each object:

1. stable logical object ID and per-attempt ID;
2. object type and creation API;
3. creator PID, creation time, and captured TokenOwner SID;
4. owner SID read back from the object;
5. exact instantiated SDDL or canonical ACE representation;
6. DACL-protected status, ACE count/order, ACE flags, trustee SID, and access mask;
7. creator-handle requested/granted access and inheritability;
8. every recipient's exact granted handle access and post-launch inheritability;
9. descriptor verification result and timestamp/phase;
10. exact close points for creator and temporary inheritable handles.

Do not persist raw kernel object pointers. A missing field, descriptor mismatch, unexpected ACE, uncertain creator identity, or unverifiable handle mask is FAIL/INCONCLUSIVE.

## 8. Acceptance and limitations

The revised protected two-ACE DACL (SYSTEM:GA, OWNER RIGHTS:RC) and this per-object manifest are the current design recommendation, replacing the earlier OWNER RIGHTS:GA proposal. They are not yet implementation-ready. Before implementation, a separate technical reconciliation and native validation on Windows 10 Pro build 19045 x64 must prove: (1) the exact SDDL is accepted by each creation API; (2) the creator can perform required descriptor verification and provisioning; (3) a recipient holding each restricted handle cannot use DuplicateHandle to obtain disallowed object rights; and (4) creator handles are closed before recipient execution. Failure or ambiguity means FAIL/INCONCLUSIVE and requires redesign, not broader recipient rights.

The DACL does not isolate processes that share an owner SID, does not defend against a compromised trusted Controller/Owner/Observer, and does not prevent a same-SID process with PROCESS_DUP_HANDLE over a creator process from duplicating that process's broad creator handles. The latter requires a separate process-identity/access-control boundary for any malicious-code threat model; OW:RC is not a substitute. It also does not replace exact handle-table audits. No Service identity, AppContainer identity, cross-version behavior, production Worker, elevation, persistent ACL change, account/volume/quota change, or machine-wide security change is covered.

**Gate:** documentation/design only. Implementation, portable tests, compile/link, native execution, ACL changes, and cleanup each require their own explicit review and approval.
