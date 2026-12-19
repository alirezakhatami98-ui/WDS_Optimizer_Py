# P4 — Windows Service Identity and Trust Provisioning Design

**Status:** Proposed security design; no Service implementation or installation authorized
**Branch:** `work/p2-windows-sandbox`
**Depends on:** `p2-sandbox-service-contract.md`, `p2-sandbox-quarantine-reconciliation-design.md`

> This document authorizes no elevated installation, SCM changes, machine-wide ACL changes, private-key provisioning, registry creation, active database changes, native resource cleanup, Service activation, or Worker execution.

## 1. Purpose and threat boundary

The evidence verifier cannot trust a public key merely because it appears in an evidence bundle or a file under the project directory. A trust registry is meaningful only if its installation, owner, write permissions, update path, and consuming process identity are independently established.

This design defines a candidate Service identity and a protected provisioning boundary for the future provider registry. Protected assets include the Service executable/configuration, provider trust registry, evidence-signing key material, challenge/replay state, and Service-owned durable state.

The primary local threat is an unprivileged interactive user, Host process, plugin, or Worker attempting to replace trusted configuration, impersonate a provider, or obtain Service authority. Local Administrator and SYSTEM compromise are outside this boundary: a local administrator can reconfigure services and protected machine state. The design must not claim protection against a hostile local administrator.

## 2. Candidate SCM identity

The selected candidate for native feasibility testing is:

- SCM service name: `WDSOptimizerSandboxService`.
- Logon account: `NT AUTHORITY\LocalService`.
- Service SID: `NT SERVICE\WDSOptimizerSandboxService`.
- Service SID configuration: `SERVICE_SID_TYPE_RESTRICTED`.
- Service process type: one dedicated own-process service; do not share the process with unrelated services.

This is a least-privilege candidate, not an accepted native configuration. LocalService avoids LocalSystem as the default. The dedicated restricted service SID gives the Service a distinct ACL identity and adds the SID to the token's restricting SID set. Windows documents that restricted service SID behavior also adds the service logon SID and write-restricted SID to the restricted SID list; access checks must therefore be tested with the actual token and DACL rather than inferred from the SID string alone.

No additional privilege is to be enabled by default. Each privilege required by a specific operation must be named, justified, minimized, and verified in the running token. Do not add debugging, TCB, or broad impersonation privileges as a convenience. If a required operation cannot work with the candidate token, stop and review the architecture rather than silently switching to LocalSystem.

The Service must verify its own identity at startup using independent sources:
1. Query SCM service configuration and confirm the exact service account, service name, image path, and restricted service SID type.
2. Inspect the running process token's user SID, enabled groups, restricted SIDs, and privileges.
3. Require the expected service SID to be present with the expected attributes and in the restricted SID set.
4. Verify the executable path resolves to the installed product directory and that the image/configuration are not user-writable.
5. Reject missing, ambiguous, unsupported, or inconsistent identity evidence before opening the trust registry or accepting privileged requests.

The existing token identity adapter reads the current process owner and logon SID only. It does not yet inspect the complete group/restricted-SID/privilege set, query SCM configuration, or authenticate a connecting client. A separate reviewed native adapter and opt-in tests are required.

## 3. Installation and executable integrity

Installation is a separate, explicit, elevated operation. The desktop application must not self-elevate, silently create or reconfigure the Service, or change machine-wide security settings during ordinary startup.

Candidate installation contract:

- Install the Service binary and fixed dependencies under a product-owned directory below `%ProgramFiles%\WDS Optimizer\`.
- Protect the directory and all parent components against modification by standard users. Standard users may receive read/execute only where required; the Service SID receives read/execute, not write.
- Protect SCM configuration so only SYSTEM and Administrators can change service configuration, binary path, account, SID type, or startup mode.
- Use an absolute, correctly quoted image path. Reject user-writable working directories, DLL search paths, configuration paths, and executable dependencies.
- Verify Authenticode/package provenance and installed file identity as part of the installer/startup acceptance design. A filename, path, version string, or self-reported hash is not sufficient by itself.
- Do not load provider modules, Python packages, plugins, or configuration-selected code from user-writable directories inside the Service.
- Keep the Service process separate from the interactive GUI and from Worker processes.

Installer elevation and service registration require explicit user/admin approval at a later implementation stage. No such operation is performed by this design commit.

## 4. Protected provider trust registry

### 4.1 Storage boundary

Candidate machine-wide location:

`%ProgramData%\WDSOptimizer\Service\Trust\provider-registry.v1.json`

The exact path is provisional and must be fixed in the installer contract. It must not be configurable by the Host, Worker, plugin, environment variable, current working directory, or evidence bundle.

Required effective security properties:

- The directory tree and registry file are owned by SYSTEM.
- The DACL is protected from inheritance and contains only the explicitly reviewed principals.
- SYSTEM and Administrators may administer the registry as trusted machine administrators.
- The dedicated Service SID receives read-only access.
- Standard Users, Authenticated Users, Interactive Users, and the Host/Worker identities receive no write, delete, ownership, or DACL-modification rights.
- The Service itself cannot create, replace, rewrite, or delete its trust registry.
- The Service reads back and validates the effective owner and DACL for every relevant directory component and the file. An ACL configuration call without readback is not evidence.
- Reparse points, unexpected hard-link/file identity, path substitution, inherited ACEs, extra ACEs, owner drift, and writable parent directories fail closed.

Because the Service SID is restricted, ACL acceptance must be tested with a real token carrying the expected restricted SID set. A DACL that appears to grant the service SID read access may still fail the restricted-token access check if the relevant restricting SID conditions are not met. Do not weaken the token or grant broad write access to make the registry readable.

### 4.2 Registry content and trust semantics

Each immutable registry record binds:

- exact `provider_id`, `key_id`, and trust-policy version;
- SEC1 public key bytes and SHA-256 thumbprint;
- signature profile ID, fixed to `WDS-ECDSA-P256-SHA256-CNG-P1363-LOW-S-V1` for evidence v1;
- allowed evidence classes, resource types, Service instance scope, and capability IDs;
- provider implementation/build identity and supported proposition/verifier policy;
- activation time, retirement time, state, and registry revision.

The evidence envelope may select a record by `provider_id`, `key_id`, and trust-policy version; it may never add a record, supply a trust anchor, change a capability, or select a different registry path. Unknown, duplicate, overlapping, retired, revoked, stale, or unsupported records fail closed. Key IDs are never reused. Revocation is terminal for acceptance.

Trust is provisioned out-of-band by an elevated, reviewed installer/administrative package. No trust-on-first-use, self-registration, remote key download, bundle-carried public key, or automatic acceptance of a newly observed provider is allowed.

Registry reads use one immutable snapshot. The Service validates the complete registry structure, policy version, revision, duplicate identities, key encoding/thumbprints, scope, validity windows, and revocation state before resolving a key. Any change during read or a mismatch between the active registry revision and its protected revision anchor fails closed.

### 4.3 Updates, rotation, and rollback

The Service is a read-only consumer of trust configuration. Only the trusted elevated provisioning path may install a new registry revision.

The update protocol must be crash-safe:
1. Validate the candidate package and registry completely before changing the active registry.
2. Write the candidate into a new file in the protected directory; apply and read back its final owner/DACL.
3. Flush candidate contents and metadata using a documented durable-write sequence.
4. Atomically replace the active registry on the same volume.
5. Advance a protected machine-level registry revision anchor.
6. Re-open and verify the active registry, owner/DACL, content digest, and revision before reporting success.

A crash that leaves the active file and protected revision anchor inconsistent causes the Service to reject the registry and remain unavailable until an elevated recovery/update operation repairs it. The Service must never fall back to an older registry automatically. Revision rollback, key-ID reuse, ambiguous key overlap, or revocation rollback is rejected.

The machine-level anchor protects against accidental rollback and interrupted updates within the stated unprivileged-user threat model. It is not a defense against local Administrator or SYSTEM, which remain trusted authorities in this design.

## 5. Provider execution and ingress boundary

For the first Service implementation, evidence providers must be fixed, product-owned code compiled into or installed beside the protected Service binary. The Service invokes them through a closed internal provider registry. It must not import Python plugins, load arbitrary modules, or execute a provider path supplied by Host/Worker/evidence data.

A provider ID is a logical identity assigned by the protected Service build and registry; it is not authenticated merely because a caller sends that string. The provider implementation/build identity, allowed evidence classes, and capability map must be fixed by the trusted Service deployment. The evidence signature attests to the Service-controlled evidence envelope and exact provider invocation; it does not independently prove the truth of the proposition. Resource-specific semantic verification remains a separate required gate.

No general-purpose external provider IPC is included in this first design. If a later provider must run out-of-process, it requires a separate fixed-child design with a distinct restricted identity, protected executable, authenticated channel, exact client-token inspection, challenge/replay binding, and independent native tests. The P4.2 PID-bound pipe prototype is not authenticated IPC and cannot satisfy this requirement.

The Host-to-Service client authentication path is also separate. A Named Pipe DACL, PID match, process path, parent PID, or username alone does not authenticate the genuine Host against another process running as the same user. The Service must inspect and authorize the connected client's token under a reviewed impersonation/revert protocol before any privileged operation. The current native endpoint prototype does not implement this.

## 6. Evidence-signing key custody

The verifier's public-key registry and the signer's private-key custody are separate assets.

The future Service may use a machine-scoped CNG key container whose private-key ACL grants use only to the dedicated Service SID and SYSTEM. The key must not be embedded in source, packaged as a plaintext private-key file, exposed to Host/Worker, or exported by the evidence API. Key creation, provider/KSP selection, export policy, ACL readback, rotation, backup/recovery, and uninstall behavior require a separate native feasibility/security review.

No TPM, hardware-backed storage, non-exportability, or FIPS validation is claimed by this candidate. The existing CNG adapter verifies public-key signatures only; it does not sign evidence or provision private keys.

## 7. Startup, access, and failure policy

Before serving any request, the Service must verify:
- SCM configuration and running token identity;
- installed image/configuration integrity and protected path ACLs;
- trust registry owner, DACL, file identity, complete schema, revision anchor, and key records;
- CNG algorithm/profile availability;
- durable challenge/replay state and revocation inputs;
- provider build/capability registry consistency.

Any failed or unavailable check prevents the Service from accepting privileged requests or returning an evidence result that can satisfy an obligation. No in-memory default registry, project-local fallback, environment override, stale cache fallback, or "temporary" permissive ACL is allowed.

The Service must re-check security-sensitive registry state on a defined update/reload boundary. A reload is atomic: readers use either one fully verified revision or no usable registry. Partial or mixed snapshots are never accepted.

## 8. Required native acceptance matrix

No production trust decision may be enabled until all of these are tested on every supported Windows build:

1. Install in a disposable VM with explicit elevation; inspect exact SCM account, service SID type, service DACL, image path, and startup configuration.
2. Inspect the real process token's user, enabled groups, restricted SIDs, and privileges; prove the dedicated service SID is present and restricted.
3. Prove a standard user, Host, and Worker cannot modify/replace/delete the Service binary, SCM configuration, registry directory/file, revision anchor, or signing-key ACL.
4. Prove the Service can read the registry but cannot write, replace, or delete it.
5. Verify effective owner/DACL for every parent directory and file; reject extra ACEs, inherited ACEs, reparse points, hard-link/path substitution, and ACL drift.
6. Exercise registry update crash points before/after candidate flush, atomic replacement, and revision-anchor update; every ambiguous state must fail closed.
7. Test duplicate keys, unknown provider/capability, invalid point/thumbprint, overlapping validity, retirement, revocation, stale policy version, rollback, and key-ID reuse.
8. Test Service restart, user logoff, system restart, failed update recovery, and unavailable CNG/provider dependencies.
9. Separately test Host-to-Service client-token authentication and guaranteed revert; provider registry protection does not solve client authentication.
10. Independently review installer, Service binary, registry, key custody, provider code, and threat assumptions before any production integration.

## 9. Explicit non-goals and gates

This design does not implement or authorize SCM Service creation/start/stop/reconfiguration or elevated installation; machine-wide ACL, registry, certificate-store, or CNG key-container changes; provider key generation, private-key import/export, signing, or trust provisioning; a production registry reader or evidence backend; Host client authentication, token impersonation, or authorization; evidence challenge/replay service, semantic resource providers, or lifecycle integration; active database migration, reconciliation event writes, native cleanup, Worker activation, or arbitrary user-code execution.

The hard disk quota remains unresolved. `STORAGE_POLICY` cannot be reconciled until actual per-run and aggregate storage enforcement is independently demonstrated. `SERVICE_IDENTITY` remains blocked until its dedicated evidence provider and authorization review pass. No Stage 3 or production readiness claim is made.

## 10. Decision status and next implementation order

The candidate identity and trust-storage model is now specified for independent review. It does not override the earlier Service contract's requirement that the exact account, SID type, privileges, and install behavior be justified by native feasibility evidence.

The next safe sequence is:
1. Independent review of this identity/trust boundary against the existing Service IPC and persistence contracts.
2. Pure-Python registry schema/parser/semantic validator with no filesystem access and no default trusted keys.
3. Injected protected-registry reader contract whose production implementation remains unavailable until the Service identity and ACL tests exist.
4. Native identity/ACL probe design and disposable-VM test plan; no installation on the user's machine.
5. Only after native gates and independent review, implement protected provisioning and connect the registry to the evidence backend.

Until those gates pass, `verify_evidence_bundle` without a trusted backend remains `UNAVAILABLE`, and no reconciliation event may clear quarantine.


## 11. Pure registry parser and candidate-matching slice

The first implementation slice is deliberately platform-neutral and performs no filesystem access:

- Parse only canonical UTF-8 JSON with duplicate-key rejection, exact closed field sets, bounded document/record counts, and deterministic record ordering.
- Bind every record to one provider/key/trust-policy identity, the frozen CNG signature profile, one provider build, exact evidence/resource/service/capability allowlists, a validated P-256 SEC1 public key, and its exact SHA-256 thumbprint.
- Require the caller to supply the expected registry revision and trust-policy version from a separate protected source. The registry document cannot establish its own rollback anchor.
- Validate canonical UTC activation/retirement/revocation times, explicit ACTIVE/RETIRED/REVOKED state, and bounded snapshot freshness.
- Reject duplicate identities, public-key material reuse, unknown fields, unsupported algorithms, wildcard scopes, malformed key points, policy drift, stale snapshots, and revision mismatch.
- Candidate selection checks exact provider/build/service/evidence/resource/capability scope and the entire signed collection interval. Revoked keys never produce a candidate. Retired keys are candidate-only for historical evidence wholly inside their validity interval and only when the record explicitly permits historical verification.

The output is named `ProviderKeyCandidate` and its `trusted` property is permanently false. The parser does not read or authenticate the protected registry path, validate its owner/DACL, verify the revision anchor's provenance, authenticate a provider, verify a signature, authorize an actor, validate proposition semantics, or establish native resource truth. A candidate is not an evidence-verification result and cannot satisfy an obligation.

No default keys or test trust anchors are embedded in production code. Tests use the public P-256 generator point solely as a public test vector. The next separate gate is an injected protected-store read contract whose production implementation remains unavailable until native Service identity, ACL readback, file identity, and monotonic revision-anchor tests pass.


## 12. Registry validator test correction

The first Windows test run exposed two test-ordering issues, not a production acceptance bypass:

- Canonical record ordering was checked after duplicate public-key reuse, so an intentionally out-of-order fixture with the same test key reported the key-reuse violation first. The validator now reports noncanonical record ordering before key-material reuse; both conditions remain rejected.
- The collection-interval test supplied an end time after the caller's `now_utc`, which is independently invalid. The fixture now advances `now_utc` beyond that end time so it specifically tests that evidence collection cannot extend beyond the key's `not_after_utc`.

No trust semantics changed. Candidate results remain permanently untrusted.


## 13. Injected protected-registry read contract

Added a platform-neutral read contract in `service_action_v3_legacy_quarantine_protected_store.py`. It defines one immutable read result and a closed attestation shape for the future native adapter. The contract binds the registry bytes to:

- the fixed logical registry path identifier, SYSTEM ownership, and one reviewed read-only DACL policy identifier;
- the exact expected running Service SID, independently verified Service identity, restricted-SID state, Service read permission, and explicit write denial for the Service and standard users;
- protected DACL/readback and parent-chain checks, no unexpected ACEs, no reparse points, one hard link, read-only open, and stable volume/file identity across the read;
- a separately authenticated revision-anchor source, exact monotonic revision and policy version, and SHA-256 of the bytes actually returned.

Any missing, malformed, mismatched, or negative claim rejects the snapshot. Reader absence or read failure is UNAVAILABLE. A complete observation is still only `CANDIDATE_ONLY`; `trusted` is permanently false. The attestation is an assertion from the future native adapter, not self-authenticating evidence. There is no filesystem/Win32 reader, protected anchor, Service identity, ACL provisioning, or trust decision in this implementation. A fake reader exists only in unit tests.

The next gate is to design and independently review a disposable-VM native probe for the actual Service token, SCM configuration, owner/DACL readback, parent components, reparse/hard-link resistance, read-only access, and revision-anchor provenance. Do not install a Service or change machine ACLs on the user's workstation.


### Protected-store contract — Service SID syntax hardening

The injected reader contract now requires a canonical Windows service SID shape (`S-1-5-80-` plus exactly five unsigned 32-bit subauthorities, without leading-zero aliases). Both the expected running identity and the native attestation are checked before identity comparison. This prevents a generic token string or malformed SID from being treated as the Service identity. Tests cover malformed shape, leading zeros, wrong SID authority, and subauthority overflow.


## 12. Protected registry native-reader implementation constraints

The injected Python attestation is only a data contract; it is not evidence that Windows performed the checks. The native reader must be a fixed-path, read-only component owned by the future Service and must not accept a path, expected SID, anchor location, or trust policy from Host/Worker/evidence input.

- Open the registry once with read-only access and sharing that denies concurrent write/delete opens; reject directories, reparse points, unexpected attributes, oversized files, multiple hard links, and any unstable identity/metadata observation. Read a bounded snapshot from that same handle; do not close and reopen by path between metadata and content reads.
- Obtain identity from `GetFileInformationByHandleEx(FileIdInfo)` and preserve the full `FILE_ID_INFO` pair: 64-bit volume serial plus the 128-bit `FILE_ID_128`. The Python contract therefore compares a `(volume_serial, 16-byte file_id)` tuple, not a truncated 64-bit file index.
- Read owner and DACL from the opened handle using `GetSecurityInfo`; inspect `SE_DACL_PROTECTED`, exact ACE set/order/masks/flags, owner SID, and effective rights. Check the directory components as well as the file. A boolean claim or a digest over a self-selected ACL representation is not a substitute for parsing the OS-returned security descriptor.
- Verify the actual current process token with `GetTokenInformation` for user, groups, restricted SIDs, and privileges; the expected service SID string alone is not identity proof. Confirm the dedicated SID is present in the required token sets and test read access under the real restricted token. Any missing or ambiguous token state is unavailable.
- The separately protected revision anchor must bind `(revision, trust_policy_version, registry_sha256)`. The SHA-256 in the anchor must equal the digest of the exact bytes read from the opened registry handle. A revision/policy match without the content digest would permit a same-revision content substitution to pass the Python-level comparison.
- The anchor's owner, DACL, parent chain, file/registry identity, and monotonic update behavior require their own readback. The Service may read it but cannot update it. Only the elevated provisioning path may advance it. Anchor rollback or mismatch makes the registry unavailable; no fallback to a previous revision is permitted.
- Path traversal must not rely on a final-component-only reparse check. The implementation must establish every parent component from a trusted root, retain handles during validation, and prove no component is a reparse point or user-writable. If handle-relative native opens are used, validate the exact flags and behavior on every supported Windows build; if that cannot be established, fail closed rather than silently reverting to ordinary path traversal.
- The probe is read-only and runs only in a disposable VM with a test directory and test identity. It must not create or alter a Windows Service, machine ACL, ProgramData registry, revision anchor, certificate store, or CNG key container on the user's workstation.

The implementation review must account for the exact semantics of `GetSecurityInfo`, `GetFileInformationByHandleEx/FileIdInfo`, `GetTokenInformation/TokenRestrictedSids`, and `NtCreateFile/RootDirectory`. Relative-open and reparse behavior must be validated on the target Windows matrix before adoption.


## 14. Bounded opened-file-handle reader slice

Added a low-level Windows handle reader that accepts an already-open handle and reads a bounded file snapshot. It queries `GetFileType`, `GetFileInformationByHandleEx(FileIdInfo)`, `FileStandardInfo`, and `FileAttributeTagInfo`; rejects non-disk handles, directories, reparse-point files, delete-pending files, multiple hard links, malformed 128-bit file identities, and files outside the size limit; reads the exact reported byte count with bounded synchronous `ReadFile` calls; checks EOF; then re-reads metadata and requires an unchanged identity and metadata tuple.

This is deliberately not the Protected Registry Reader. It does not open a path, prove the handle's requested access/share flags, inspect owner/DACL, inspect the process token, validate parent directories, read a revision anchor, or issue a trust attestation. The caller must supply a handle already opened under the separately reviewed fixed-path/read-only/no-write-share policy. The adapter does not close or own that handle. Mock tests exercise its bounded read and rejection behavior; native tests must run only in a disposable VM.


## 15. Handle-relative protected-path walk contract

Added a platform-neutral traversal coordinator that starts from a borrowed, already trusted directory handle and opens one validated component at a time relative to the preceding directory handle. It rejects path separators, drive/stream syntax, dot components, reserved DOS device names, trailing dot/space aliases, non-ASCII names, and overlong paths before any open call.

The injected native API contract requires each component to be opened as a single relative name with RootDirectory set to the retained parent handle, FILE_OPEN_REPARSE_POINT, the appropriate directory/non-directory option, read-only access, and FILE_SHARE_READ only. Every opened directory is inspected for disk type, directory/reparse/delete-pending state, full file identity, and volume consistency. The final file is passed through the bounded same-handle snapshot reader. All child directory and file handles remain open together while the snapshot is consumed; the root handle remains borrowed.

Open failures close acquired child handles in reverse order. A close failure quarantines the uncertain handle and is never retried. The traversal coordinator is not a native opener: there is no NtCreateFile implementation, no owner/DACL or token inspection, no parent ACL verification, no revision-anchor verification, and no trusted registry result. The trusted root handle's provenance remains an external prerequisite. Native relative-open semantics and the exact access/share flags require disposable-VM verification before adoption.

## 16. NtCreateFile relative-open profile and documented limits

The initial traversal Protocol described FILE_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT for directory components and FILE_NON_DIRECTORY_FILE | FILE_OPEN_REPARSE_POINT for the leaf. That was too strong: Microsoft's published user-mode and WDK compatibility lists do not establish the directory combination as supported. The profile is corrected to omit both type-enforcement flags. Each component is opened with FILE_OPEN, FILE_OPEN_REPARSE_POINT, FILE_SYNCHRONOUS_IO_NONALERT, OBJ_CASE_INSENSITIVE, and FILE_SHARE_READ; the returned handle is classified from FILE_STANDARD_INFO and FILE_ATTRIBUTE_TAG_INFO. Directory opens request FILE_TRAVERSE | FILE_READ_ATTRIBUTES | SYNCHRONIZE; the registry file requests FILE_READ_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE. No write, delete, create, or security-descriptor mutation access is requested.

The published NtCreateFile contract documents relative names through OBJECT_ATTRIBUTES.RootDirectory, the meaning of FILE_OPEN_REPARSE_POINT, and reuse of a directory handle as the next root. A Microsoft Q&A moderator's explanation of the user-mode contract recommends omitting FILE_DIRECTORY_FILE for this combination and checking the opened handle's directory attributes before reuse. The same answer explicitly says the public documentation does not provide a single guarantee covering every Windows version, filesystem, and filter driver. Therefore this profile is a bounded candidate for native qualification, not a universal Windows guarantee.

A second concurrency boundary remains: RootDirectory does not, in published documentation, promise an atomic object/effect boundary against a concurrent conversion of the parent directory into a reparse point. FILE_SHARE_READ does not prove that no pre-existing writer handle exists. The deployment must protect every parent directory's ACL so untrusted principals cannot write attributes, delete/replace the directory, or set a reparse point. If parent protection cannot be independently established, the path walk is unavailable and must fail closed. Post-open identity checks are diagnostic/consistency checks, not a substitute for this ACL requirement.

The native adapter must keep these exact access/share/create flags, reject any non-FILE_OPENED result, inspect each returned handle before using it as RootDirectory, and reject all reparse points. Native tests must be run only in a disposable VM and recorded per supported Windows build, filesystem, and filter configuration. No claim of universal support, race-free behavior against privileged writers, or production trust is made.


## 17. Exact filesystem-object DACL comparison primitive

A pure verifier now accepts an OS-derived SecurityDescriptorSnapshot and a caller-supplied role policy. It requires a non-defaulted owner with the exact expected SID; descriptor revision 1; a present, non-defaulted, protected DACL; ACL revision 2; and an exact ordered ACE list. Each ACE must be a basic ACCESS_ALLOWED_ACE, have zero inheritance/audit flags, and match the expected trustee SID and access mask exactly. Deny, audit, object-specific, callback, mandatory-label, inherited, extra, reordered, and unknown ACEs are rejected.

This intentionally does not embed a universal owner or trustee list. The final policy must be role-specific for every ancestor directory, the private registry directory, and the registry file. It must account for the actual deployment root and supported Windows filesystem behavior. A test vector is not a production ACL recommendation.

The policy comparison is necessary but not sufficient: it does not calculate effective access under the real restricted Service token, establish the provenance of the root handle, inspect all ancestors, prove the caller's open flags, or protect against privileged administrators/SYSTEM. Native qualification remains read-only in a disposable VM. No ACL provisioning, Service installation, or native relative open is authorized by this verifier.


## 18. Role-separated ACL policy and complete ancestor-chain acceptance contract

The exact DACL comparison primitive is now available, but no production trustee list or access mask is approved. Do not turn sample test ACEs into deployment policy. The policy must be selected against the fixed installation layout and the actual restricted Service token, then independently reviewed before a native opener is implemented.

### 18.1 Path roles and chain coverage

The native reader must validate a complete, fixed local-volume chain from a trusted volume-root handle to the registry file. The chain is not limited to the final registry directory:

1. volume root / bootstrap anchor;
2. each fixed ancestor directory between the volume root and the product-owned data root;
3. product-owned Service data directory;
4. private trust-registry directory;
5. the registry file itself.

The exact number and names of components are product-installation constants, not caller input. Reject UNC/network paths, device paths, alternate data streams, relative paths supplied by Host/Worker, and runtime-configurable registry locations. The root handle must itself be opened and verified by the fixed Service bootstrap; an arbitrary borrowed handle or a path string is not root provenance.

Every directory handle remains open until all descendants, DACLs, file identity, and bounded registry bytes have been checked. For each component record the full volume serial and 128-bit file ID, metadata, owner, DACL control bits, and exact ACE sequence. Require same-volume identity, one directory link, non-reparse state, no delete-pending state, and the already-defined relative-open profile. The file must have one hard link and be read from the same handle whose metadata and DACL were checked.

### 18.2 Separate policy profiles; no universal ACL

Define distinct immutable policy identifiers for at least:

- `VOLUME_ROOT_ANCESTOR`: platform-owned bootstrap ancestor; validation must be compatible with the supported Windows installation baseline and must prove that untrusted principals cannot replace or redirect the next component.
- `PLATFORM_DATA_ANCESTOR`: platform-owned shared ancestor such as the system ProgramData directory; do not assume its DACL is identical to the private product directory.
- `PRODUCT_DATA_ANCESTOR`: product-owned directory that contains the Service data root; untrusted principals must not create, delete, rename, or replace protected descendants.
- `SERVICE_DATA_DIRECTORY`: product-owned private directory; the Service receives only the traversal/attribute rights required by the relative-open contract.
- `TRUST_REGISTRY_DIRECTORY`: private parent of the registry; the Service can traverse/read as required but cannot create, replace, rename, or change its security descriptor.
- `TRUST_REGISTRY_FILE`: immutable-at-runtime registry object; the Service receives only bounded read access and cannot write, append, delete, replace, change owner, or change its DACL.

Each profile must pin: expected owner SID; protected/non-defaulted DACL requirements; exact ACE type, order, flags, trustee SID, and mask; inheritance policy; and the corresponding policy version. No wildcard trustee, generic caller-provided SID, inherited ACE, unknown ACE type, or mask superset is accepted. The current exact verifier can enforce a supplied exact list, but policy construction and version governance are a separate reviewed artifact.

Do not assume SYSTEM ownership and a SYSTEM-only DACL are automatically sufficient: the future Service must be able to traverse/read under its actual restricted token, while untrusted principals must not be able to mutate any ancestor. Conversely, do not grant the Service write/delete/WRITE_DAC/WRITE_OWNER/FILE_ADD_FILE/FILE_ADD_SUBDIRECTORY/DELETE_CHILD or reparse-related mutation rights merely to simplify traversal. The exact minimum masks must be derived from the chosen Windows APIs and validated on the target OS/filesystem matrix.

### 18.3 Parent replacement and effective-access proof

A protected child DACL does not protect the child name from a parent that grants an untrusted principal DELETE_CHILD or equivalent rename/replacement capability. For every directory in the chain, the review must prove that no untrusted principal can:

- create a competing child or replace/rename/delete the protected child;
- set or clear reparse attributes or otherwise mutate directory attributes;
- write the DACL, change owner, or obtain equivalent rights through group/restricted-SID membership;
- hold an already-open conflicting write/delete handle that invalidates the assumed sharing boundary.

The raw DACL comparison is only a structural gate. It is not an effective-access calculation. The native acceptance design must separately evaluate the actual Service token, including user SID, enabled/deny-only groups, restricted SIDs, privileges, and the exact desired access, using a reviewed AccessCheck path or an equivalently strong target-Windows test. It must also test access under the real restricted Service token. A Service SID string supplied by configuration is not a substitute for token inspection.

The future implementation must not silently treat absence of an ACE as proof of denial when token privileges, owner rights, parent DELETE_CHILD, restricted-token semantics, or pre-existing handles can change the result. Any unsupported ACE, ambiguous token state, inaccessible ancestor, unsupported filesystem/filter behavior, or inability to prove parent replacement denial makes the protected registry unavailable.

### 18.4 Provisioning and validation separation

Provisioning and runtime verification are separate operations:

- An elevated installer/provisioner may create the fixed directories and apply reviewed ACLs. That operation is not implemented or authorized by this contract.
- The Service runtime is read-only: it opens the fixed path, reads back the effective owner/DACL and file identity, verifies the complete ancestor chain, checks its actual token/effective access, and reads the registry bytes.
- Runtime must never repair, normalize, or rewrite a bad ACL. Mismatch means fail closed and require a separately authorized repair/reinstall path.
- The revision anchor has its own complete ancestor-chain and file/registry ACL profile. It is not protected merely because the registry file is protected.
- Administrator/SYSTEM compromise remains outside the ordinary unprivileged-user boundary and must be stated as a residual trust assumption, not described as prevented by the DACL.

### 18.5 Exit gates before native relative open

Before adding a native `NtCreateFile` adapter, complete and review:

1. fixed installation path and every logical ancestor role;
2. role-specific owner/ACE/mask policy with versioned identifiers and no sample-mask reuse;
3. AccessCheck/effective-access design for the actual restricted Service token;
4. root-handle bootstrap provenance and complete chain-retention contract;
5. independent proof that untrusted users cannot replace descendants through parent rights;
6. disposable-VM tests for positive/negative DACLs, parent DELETE_CHILD, reparse/rename races, pre-existing handles, and supported Windows/filesystem/filter combinations.

Until all six gates are reviewed, the native relative opener remains deferred. No ACL changes, Service installation, ProgramData mutation, trust provisioning, or production trust are authorized.


## 19. Fixed logical trust-registry path and bootstrap resolution contract

The proposed logical registry location is already named in this design:

`%ProgramData%\\WDSOptimizer\\Service\\Trust\\provider-registry.v1.json`

The percent-delimited environment variable is documentation shorthand only. It is not an accepted runtime input and must never be expanded from Host/Worker environment, a user profile, command-line argument, registry record, or mutable application configuration.

### 19.1 Logical identity and role mapping

The fixed logical path identifier is `WDS_SANDBOX_PROVIDER_REGISTRY_V1`. Its path suffix is product-owned and immutable for this policy version:

- Known Folder: machine-wide Common AppData (`FOLDERID_ProgramData`);
- product directory: `WDSOptimizer`;
- Service directory: `Service`;
- trust directory: `Trust`;
- leaf: `provider-registry.v1.json`.

The expected logical role sequence is:

| Component | Role |
|---|---|
| Local volume root | `VOLUME_ROOT_ANCESTOR` |
| Common AppData directory | `PLATFORM_DATA_ANCESTOR` |
| `WDSOptimizer` | `PRODUCT_DATA_ANCESTOR` |
| `Service` | `SERVICE_DATA_DIRECTORY` |
| `Trust` | `TRUST_REGISTRY_DIRECTORY` |
| `provider-registry.v1.json` | `TRUST_REGISTRY_FILE` |

The actual component count may include volume-specific mount/namespace components. Those must be enumerated from the opened object chain, not silently skipped. A mount point, volume boundary, remote filesystem, or unsupported namespace transition is rejected unless separately specified and qualified by a new policy version.

### 19.2 Trusted resolution and path grammar

The Service obtains Common AppData using the documented Windows Known Folder mechanism under its own process identity. It must not use `%ProgramData%`, `USERPROFILE`, current directory, Python path helpers that consult user environment, or caller-supplied absolute paths as authority.

The returned path is only a bootstrap locator. It does not establish trust. The implementation must:

1. validate the returned string as an absolute local DOS-volume path in the supported canonical form;
2. reject UNC, device namespace, volume-GUID path unless explicitly supported, relative, drive-relative, alternate-stream, embedded-NUL, and ambiguous separator/dot-component forms;
3. derive the volume identity and acquire a root handle through a separately reviewed bootstrap operation;
4. walk each component relative to the retained parent handle using the approved native open profile;
5. inspect the returned handle metadata and security descriptor before using it as the next RootDirectory;
6. require all retained components to remain on the expected volume and match the fixed component sequence;
7. compare the final opened file identity and content snapshot to the same handle whose DACL and metadata were inspected.

No string canonicalization, prefix comparison, or post-open file-ID check alone closes a reparse/rename race. Parent ACL protection and retained handles remain mandatory. Any path form or filesystem behavior outside the qualified matrix is unavailable, not a fallback opportunity.

### 19.3 Policy versioning and unresolved decisions

The logical path identifier, component-role sequence, Known Folder resolution method, and accepted path grammar are part of the registry trust-policy version. Changing the directory names, Known Folder source, volume policy, or supported namespace requires a new reviewed policy version and migration/provisioning plan.

This section does not choose production owner SIDs, ACE order, masks, or inheritance settings. In particular, it does not assume the platform's Common AppData default DACL is acceptable for this Service. Exact role policies must be derived from the supported Windows baseline, actual restricted Service token, installer ownership model, and effective-access tests. No sample ACL is promoted to production.

The revision/rollback anchor path is still undecided. It must not be placed beside the registry and assumed independent merely because it has a different filename. Its storage, trust boundary, monotonicity mechanism, full ancestor chain, and read-only Service access require a separate design. Until then, registry candidates remain untrusted and the protected-store result is unavailable.


## 13. Revision-anchor design decision — superseding clarification

The earlier generic phrase “machine-level revision anchor” does not authorize treating a second file, registry value, database row, DPAPI blob, or adjacent backup as an independent anti-rollback root. Any anchor in the same local snapshot/backup domain as the provider registry is rollbackable together with it.

The current feasibility candidate is specified in `p2-sandbox-trust-registry-rollback-anchor-design.md`: a TPM 2.0 NV counter, a TPM-bound device identity key, and a separately signed registry package. This remains design-only. No TPM command, NV index, key, registry, provisioning, or Service operation has been implemented.

A registry is acceptable only when its signed generation exactly equals the independently read TPM counter. Mismatch in either direction is unavailable/rejected; no old-registry fallback is permitted. TPM clear/replacement/key loss requires explicit re-enrollment and invalidates the old trust lineage. The design does not claim resistance to local Administrator/SYSTEM or platform-owner compromise.

The candidate depends on exact NV authorization and lifecycle policy, TBS/TPM native qualification, crash/power-loss tests, protected path/ACL gates, and independent review. Until then, the protected-store result remains unavailable/candidate-only.


## 14. Read-only TPM/TBS feasibility probe — first native boundary

Added a deliberately narrow, opt-in Windows probe using only `Tbsi_GetDeviceInfo`, `Tbsi_Context_Create`, and `Tbsip_Context_Close`.

- The probe reports TPM 2.0 metadata and whether the current process can create and close a TPM 2.0 TBS context.
- It submits no TPM command and does not enumerate, read, define, increment, undefine, clear, or reconfigure NV indices or any TPM object.
- It does not retrieve owner authorization, change TBS command-blocking policy, start/configure the product Service, or change machine security state.
- It uses the returned `tpmVersion` field only. The public `TPM_DEVICE_INFO.structVersion` wording conflicts with the Windows SDK header's `structVersion = 1` comment; reserved fields are not interpreted.
- A successful result means only `TBS_TPM20_CONTEXT_AVAILABLE`. It does not prove command submission, NV enumeration, NV read authorization, NV capacity, existence of a TPM counter, or anti-rollback behavior.
- TBS APIs are synchronous and the published API contract does not provide a completion deadline. The native probe is therefore opt-in and must not run on application startup or a latency-sensitive path.
- The adapter is injected/testable and fails closed on API errors, malformed outputs, missing context handles, or context-close failure.

Native execution is gated by `WDS_RUN_WINDOWS_TBS_READ_ONLY_PROBE=1` and is intended for an explicit local diagnostic. The current workstation run is still required. This is not a Service-token test; actual restricted-Service-SID access remains a later disposable-VM gate.
