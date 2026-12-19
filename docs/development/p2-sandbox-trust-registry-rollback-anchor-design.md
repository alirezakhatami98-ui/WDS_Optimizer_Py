# P4 — Trust Registry Rollback-Resistant Revision Anchor

**Status:** Proposed architecture; no TPM command, NV index, key, registry, Service, or machine state has been created or changed  
**Branch:** `work/p2-windows-sandbox`  
**Logical registry:** `WDS_SANDBOX_PROVIDER_REGISTRY_V1`  
**Depends on:** `p2-sandbox-service-identity-trust-provisioning-design.md`

> This document is a design decision for the next feasibility stage. It does not authorize TPM provisioning/clearing, TPM NV definition, hierarchy authorization changes, registry writes, elevated installation, Service activation, or production trust.

## 1. Decision and threat boundary

A revision file, registry value, database row, alternate filename, backup, or hash stored in the same local backup/snapshot domain as the provider registry is not an independent anti-rollback anchor. An attacker able to restore both objects can restore a mutually consistent old state. ACLs protect against the stated unprivileged local attacker, but do not make a same-domain backup-resistant monotonic value.

The selected feasibility candidate is a **TPM 2.0 NV counter**, paired with a TPM-bound device identity key and a separately signed registry package. The TPM counter supplies a monotonic generation; the signed registry supplies the content and policy. The Service accepts a registry only when its signed generation equals the independently read TPM counter and its signature/content digest validate.

This is a candidate, not an approved production implementation. It is intended to resist rollback by an unprivileged local user/Host/Worker who cannot administer the machine, authorize TPM NV administration, clear/reprovision the TPM, or replace trusted Service code. Local Administrator, SYSTEM, firmware compromise, physical TPM replacement, and malicious platform-owner actions remain outside the current trust boundary. Do not claim protection against them.

The TPM counter alone does not authenticate registry contents, provider keys, the Service, or the machine. The device identity key alone does not provide monotonicity. Both are required, with the existing protected path and Service identity gates.

## 2. Candidate anchor semantics

- TPM family/profile: TPM 2.0 only.
- Anchor type: one dedicated 8-octet NV counter index, with `TPM_NT_COUNTER` semantics; increment only through `TPM2_NV_Increment`.
- Counter meaning: the single active provider-registry generation for this device and trust-policy lineage.
- Registry binding: the canonical signed registry package includes the device identity-key identifier, registry logical ID, trust-policy version, generation, canonical content digest, and package-signing key ID.
- Acceptance rule: signed package generation MUST equal the current TPM counter value. Lower is rollback; higher is an interrupted/uncommitted update; both are unavailable/rejected until the explicit recovery protocol completes. No automatic fallback to an older generation.
- The anchor is read independently from the TPM on every trust-store open/reload boundary. A cached counter value is not authoritative across Service restart or registry replacement.
- The TPM NV index handle, public area, attributes, authorization policy, hierarchy, and device identity-key public identity are pinned in a separately reviewed provisioning manifest. An index handle alone is not an identity.

TCG specifies that an NV counter is 8 octets and may only be modified by the increment command. Its anti-redefinition behavior is designed so deleting and recreating a counter with the same Name cannot reset it to a lower historical value over the lifetime of that TPM. This does **not** establish survival across TPM clear, replacement, firmware service, or every vendor implementation; those cases require explicit qualification and re-enrollment.

## 3. Registry package authentication

The provider registry must be authenticated as a complete package independently of the provider evidence signatures it contains.

- The package is signed by a product provisioning/release authority whose verification key is pinned in the protected Service trust boundary. It is not signed by a provider key contained only inside the registry being authenticated.
- The signature covers the canonical registry bytes and the logical registry ID, device identity, generation, policy version, and content digest using a domain-separated encoding.
- Provider public keys remain data inside the signed registry. They do not gain authority to sign or replace the registry package.
- Package signature validity does not establish that an individual provider's proposition is true; resource-specific evidence verification remains separate.
- Key rotation and revocation of the package-signing authority require an explicit signed transition and recovery design. No self-signed registry, trust-on-first-use, or bundle-carried root is allowed.

The existing ECDSA P-256/SHA-256 CNG profile is a possible implementation building block, but its use for registry-package signatures is not yet frozen. Domain separation, canonical encoding, device binding, key custody, and rotation require a dedicated review.

## 4. Crash-safe generation update protocol

Let the TPM counter be (g). The only normal next registry generation is (g+1). Provisioning is an explicit elevated operation; the Service is a read-only counter and registry consumer.

1. Read and validate the current TPM NV public area, device identity, and counter. Require a known provisioned lineage and a supported TPM profile.
2. Validate the complete candidate package, provisioning signature, device binding, policy transition, exact next generation (g+1), provider records, and content digest before changing active state.
3. Write the candidate to a new file in the protected registry directory. Apply/read back the final file security descriptor and identity. Flush the file contents using a documented native durability sequence.
4. Atomically replace the active registry on the same qualified volume. Flush/verify the containing directory and replacement semantics using a Windows-specific implementation proven on the supported filesystem/OS matrix. If durable directory-entry semantics cannot be demonstrated, this protocol is not production-qualified.
5. Issue exactly one TPM NV increment and inspect both the TBS transport result and TPM response code. Read the counter back and require exactly (g+1).
6. Re-open the active registry through the protected same-handle path, verify owner/DACL/file identity, package signature, device binding, generation, canonical bytes, and digest. Only then may the provisioning operation report success.
7. Service startup/reload independently reads the TPM counter and the exact active file snapshot. It accepts only a complete signature-valid package whose generation equals the counter.

Crash and uncertain-result handling:

- Before active replacement: the previous active registry at generation (g) remains consistent; an uncommitted temporary file is never trusted.
- After replacement but before a confirmed counter increment: active file is (g+1), counter is (g); Service fails closed. Elevated recovery may validate the still-present signed (g+1) package and complete the single increment. It must not infer permission from an unsigned file.
- After counter increment but before acknowledgement: read the counter again. If it is exactly (g+1), verify the active signed package and accept only if all bindings match. If it remains (g), recovery may retry only after proving the active candidate is exact and valid. Any other value is an incident/unavailable state.
- If the counter is (g+1) but the active registry is (g), missing, malformed, or has another digest, reject it. Never roll the TPM counter back or restore an older registry automatically.
- If the TPM command transport reports an error or timeout, the outcome is indeterminate until a fresh TPM read establishes the actual counter. Do not blindly issue a second increment.
- If the TPM counter is greater than the only available signed registry generation, no local file repair can lower it. Require a newly authorized package at the exact current generation or explicit device re-enrollment under a separately approved recovery process.

The update ordering deliberately prefers temporary unavailability over accepting stale trust. Filesystem atomic replacement and durable flush behavior remain native qualification gates; a successful API return alone is not proof of power-loss durability.

## 5. Windows access path and implementation boundary

Microsoft documents TPM Base Services (TBS) as the Windows interface for submitting TPM commands. `Tbsip_Submit_Command` submits a command buffer, but TBS is not a high-level NV-counter API. The caller must marshal TPM 2.0 commands, handle authorization sessions, validate the TPM response code separately from the TBS return value, and respect command blocking. The Windows documentation encourages higher-level Key Storage APIs for key-storage operations; that does not replace the NV-counter command path.

Candidate native boundary:

- Use the documented TBS context and command submission APIs; do not open the TPM device directly or bypass TBS.
- Keep TPM wire-format marshalling/parsing in a small audited adapter with exact command allowlist: required NV read/public-area operations and the provisioner-only define/increment operations.
- The Service runtime may read the counter but must not define, undefine, increment, clear, or reconfigure it.
- The elevated provisioning component is separate from the Service and must not expose a generic TPM command interface.
- Treat TBS success and TPM command success as distinct results. Parse and validate both.
- Do not call `Tbsi_Get_OwnerAuth`, store owner/hierarchy authorization in application files, change TPM ownership, or modify TBS command-blocking policy as a workaround.
- Exact NV authorization attributes/policy, hierarchy ownership, index allocation, command availability, TBS access under the actual restricted Service token, and coexistence with BitLocker/Windows security components are unresolved feasibility gates.

No TPM command or TBS call has been implemented or executed in this project.

## 6. Device identity and TPM lifecycle

A separate non-exportable TPM-backed device identity key is required to bind the registry lineage and detect an unexpected TPM/key replacement. Its public identity is enrolled by the trusted provisioning authority. Key creation, CNG Platform Crypto Provider behavior, key ACLs, key policy, and proof of possession require a separate native design and disposable-VM tests.

The following events invalidate the prior local trust lineage and must not silently recreate it:

- TPM clear, reset, ownership/hierarchy transition, or loss of the NV index;
- TPM or motherboard replacement;
- device identity-key loss or mismatch;
- unsupported TPM firmware/profile or NV index behavior;
- counter read failure, rollback/inconsistent public area, or unexpected generation;
- OS reinstall/restore where the protected Service and device binding cannot be re-established.

Recovery requires explicit administrative re-enrollment using an authenticated provisioning authority and a new device lineage. A local backup of the old registry, key, counter value, or manifest is not sufficient. If no trusted re-enrollment authority is available, protected provider trust remains unavailable.

This design does not promise resistance to a local administrator who can clear the TPM, alter platform configuration, replace Service binaries, or control the provisioning authority. TPM clear invalidates TPM-protected application keys; Microsoft explicitly warns that clearing loses keys created and used by applications.

## 7. Alternatives rejected or limited

| Candidate | Decision | Reason |
|---|---|---|
| Adjacent anchor file / second JSON / SQLite row | Reject as anti-rollback root | Same filesystem and snapshot domain; can be restored with registry. |
| Separate Registry key on same machine | Reject as anti-rollback root | Same administrator/backup domain; ACL is not monotonic hardware state. |
| DPAPI-protected blob or CNG non-exportable key alone | Insufficient | Can protect confidentiality/key use, but does not inherently provide a non-decreasing revision counter. |
| TPM-sealed key without NV counter | Insufficient | Device binding/key protection is not itself monotonic state. |
| TPM 2.0 NV counter | Selected for feasibility | Hardware-enforced increment-only state; availability, authorization, lifecycle, and Windows qualification remain open. |
| Remote signed monotonic authority | Valid future alternative | Strong independent administrative domain, but requires network/service availability, identity, outage, privacy, and operational design. Not selected for the current offline desktop baseline. |
| File-only degraded mode | Reject | Would silently remove the anti-rollback property while presenting the same trust result. |

## 8. Resource, operational, and compatibility constraints

- NV storage and index availability are finite and TPM-vendor-dependent. A dedicated counter consumes NV resources; do not assume every TPM exposes a usable index or identical provisioning behavior.
- Registry updates should be infrequent. Do not increment for ordinary evidence verification, application launch, or per-run activity.
- The counter is 64-bit; exhaustion is practically remote for infrequent registry updates but must still be handled as terminal provisioning failure, never wraparound.
- NV increment latency, endurance, concurrency, firmware bugs, sleep/resume, hibernation, power loss, and TBS scheduling require tests on supported hardware.
- TBS may block TPM commands. Do not alter system policy to force a command through.
- A virtual TPM, firmware TPM, discrete TPM, and physical TPM may have different operational characteristics. Supported device classes must be explicitly listed after testing.
- If the product cannot support the TPM profile on a target machine, protected registry trust is unavailable unless a separately reviewed remote monotonic authority is implemented. No automatic file/Registry fallback.

## 9. Required qualification gates

1. Confirm supported TPM 2.0 profile and Windows versions; enumerate NV capacity/attributes and relevant TBS command availability without provisioning or changing state.
2. Design the exact NV public area, authorization policy, hierarchy, index naming, device identity key, and lifecycle/clear behavior; obtain independent security review.
3. Verify read-only counter access using a disposable VM and a real restricted LocalService/restricted-Service-SID token.
4. Verify the provisioning-only define/increment path under a separately elevated disposable-VM installer, with no generic TPM command endpoint.
5. Test TPM transport error versus TPM response error, timeouts, uncertain increment acknowledgement, concurrent updates, sleep/resume, hibernation, restart, and power interruption.
6. Test delete/redefine behavior on each supported TPM implementation and verify the documented same-TPM monotonic semantics. Test clear/replacement as lineage loss, not as recoverable rollback.
7. Test registry update crash points and durable replacement semantics on every supported filesystem/Windows build.
8. Test signed package replay, old registry restore, registry/counter mismatch in both directions, device-key mismatch, policy downgrade, key rotation, revocation, and recovery.
9. Confirm no TPM clear, ownership change, TBS policy modification, or machine-wide security mutation is performed by normal app/Service operation.
10. Independent review of the complete trust chain before connecting the protected reader to the evidence backend.

## 10. Current disposition

**Decision:** TPM 2.0 NV counter + TPM-bound device identity + separately signed registry package is the sole local anti-rollback feasibility candidate. It is not implemented, provisioned, or qualified.

**Blocked:** exact NV authorization policy, provisioning authority, device key custody, TBS command profile, supported TPM/Windows matrix, native restricted-token tests, power-failure durability, clear/re-enrollment procedure, and independent review.

Until every relevant gate passes, the protected-store result remains unavailable/candidate-only; no evidence obligation or quarantine state may be cleared. This work does not resolve the disk quota, P3 migration, Service ingress authentication, native parent ACL proof, or Stage 3 readiness.


## 11. Read-only NV-handle discovery wire-format stage

The first command-level feasibility slice is limited to one TPM2_GetCapability request with TPM_CAP_HANDLES, starting at the TPM_HT_NV_INDEX range. The request uses TPM_ST_NO_SESSIONS, the documented TPM_CC_GetCapability command code, and a bounded property count. It requests only public NV handle identifiers; it does not issue NV_ReadPublic, NV_Read, NV_Increment, NV_DefineSpace, or any hierarchy command.

The implementation is split deliberately:

- A platform-neutral encoder builds the exact 22-byte command and validates the NV handle range and request bound.
- A strict parser validates the response tag, declared size, TPM response code, capability selector, moreData bit, bounded count, exact payload length, handle type, uniqueness, and ordering.
- A response with moreData=YES is explicitly incomplete. It must not be used as a complete inventory or as proof that a candidate anchor exists.
- A TBS transport success is not TPM command success. The TPM response code is parsed separately; nonzero TPM response codes are surfaced distinctly from malformed wire data.
- The first native adapter, when added, will use normal TBS priority and locality zero, with a bounded response buffer and an explicit opt-in diagnostic only. TBS submission remains synchronous and has no documented completion deadline; it must not run at app startup or in a latency-sensitive path.

This stage only establishes deterministic wire-format handling. It does not establish TBS command access, NV index public-area attributes, authorization, counter contents, counter monotonicity, restricted Service-token access, TPM identity, or rollback resistance. No TPM command is submitted by the pure encoder/parser tests.


## 12. Native read-only NV public-area inspection

The opt-in Windows TBS diagnostic was extended to issue one `TPM2_NV_ReadPublic` request for each handle returned by the preceding bounded NV-handle discovery query. The user ran this diagnostic on the development machine after updating to commit `52c5c3f`.

Observed discovery result:

- TBS submission result: zero.
- TPM response: successful; five handles returned; `moreData=false`.
- Handles, in the returned order: `0x01410001`, `0x01410002`, `0x01410004`, `0x01880001`, and `0x01880011`.
- Each of the five `TPM2_NV_ReadPublic` requests returned a parsed public area; each TBS context was created and closed successfully.
- All five public areas used name algorithm `0x000B` (SHA-256). The parser validated each returned Name against the exact public area.

Observed public-area summary (attributes are shown as the raw 32-bit TPMA_NV value):

| NV handle | TPMA_NV attributes | TPM_NT | dataSize | authPolicy |
|---|---:|---|---:|---|
| `0x01410001` | `0x26040014` | COUNTER (1) | 8 | empty |
| `0x01410002` | `0x22040014` | COUNTER (1) | 8 | empty |
| `0x01410004` | `0x22020002` | ORDINARY (0) | 8 | empty |
| `0x01880001` | `0x20061028` | BITS (2) | 8 | 32-byte policy digest |
| `0x01880011` | `0x20060006` | ORDINARY (0) | 32 | empty |

The two counter indices both advertise `AUTHWRITE`, `AUTHREAD`, and `NO_DA`; neither public area exposes an authorization secret. The first counter additionally has `ORDERLY` set, while the second does not. The second counter is therefore the more interesting *metadata-only durability candidate* for further standards and platform analysis, but it is not a WDS-owned or provisioned index. Its existence does not establish that WDS can authenticate to it, that its authorization is available to the product, or that its lifecycle/monotonic behavior is acceptable.

The other three indices are not counter indices: one is `ORDINARY`, one is `BITS` (with a non-empty policy digest and `POLICYWRITE`), and one is `ORDINARY`. They are not candidates for the selected increment-only counter design.

Important interpretation limits:

- `TPM2_NV_ReadPublic` reveals public metadata only. It does not read NV contents, prove index ownership, identify the creating application, reveal `authValue`, prove authorization under the restricted Service token, or establish a trusted WDS device lineage.
- The observed handles are pre-existing TPM state. They must not be adopted, incremented, redefined, undefined, or otherwise modified by WDS.
- The diagnostic performed only public-area reads. No NV contents were read and no TPM state was changed.
- The result is hardware-specific feasibility evidence, not a supported TPM profile or production qualification. Other devices may expose different indices and attributes.
- The earlier discovery handle values must be recorded using the exact hexadecimal values derived from the native decimal results above; do not treat an index handle as a stable cross-device identity.

Disposition: discovery and public-area inspection are successful. No existing NV index is approved for WDS use. The next design work must assess the non-`ORDERLY` counter's exact TPM semantics and authorization model, and define a dedicated index provisioning/identity strategy in a disposable VM before any state-changing TPM operation is considered.

## 13. Counter durability, authorization, and first-use semantics

The observed counter public areas permit a more precise standards-based distinction.

### 13.1 ORDERLY versus non-ORDERLY

For `0x01410001`, `TPMA_NV_ORDERLY` is SET (`0x04000000`). For `0x01410002`, it is CLEAR. TCG defines the distinction as follows:

- With `ORDERLY` CLEAR, an NV update is required to be persistent after the update command completes successfully; the NV update is synchronous with the command.
- With `ORDERLY` SET, the counter may maintain a volatile/RAM portion and periodically persist its NV portion. Persistence occurs on orderly shutdown and when the implementation-defined `MAX_ORDERLY_COUNT` threshold is reached.
- On a non-orderly startup, the TPM must ensure that an orderly counter is not reported below a previously reported value. The specification describes advancing/reconstructing the effective value using the non-volatile value and `MAX_ORDERLY_COUNT`; implementations may use a hybrid volatile/non-volatile representation.

Therefore, an `ORDERLY` counter must **not** be described as simply losing increments or rolling back after power loss. Its monotonicity is designed to avoid a lower reported value, but a non-orderly restart can cause a forward discontinuity. That is a poor fit for the current exact-equality registry rule: a forward jump beyond the only signed registry generation leaves the store unavailable until an authorized package is produced at the exact current counter value.

The observed non-`ORDERLY` counter (`0x01410002`) has the stronger *specified update-persistence semantics* for this use case: once `TPM2_NV_Increment` completes successfully, the updated NV value is required to be persistent. This makes it the more relevant candidate for a future disposable-VM experiment. It remains an existing, unowned/unprovisioned index and is not approved for adoption.

### 13.2 Authorization flags

Both observed counter public areas have attributes `0x22040014` and advertise:

- `TPMA_NV_AUTHWRITE` (bit 2): write-class authorization, including counter increment, uses the NV index `authValue`.
- `TPMA_NV_AUTHREAD` (bit 18): reading the counter value uses the NV index `authValue`.
- `TPMA_NV_NO_DA` (bit 25): failed authorization attempts for this index do not contribute to dictionary-attack lockout accounting.
- `TPMA_NV_WRITTEN` (bit 29): the index is already marked written.

The public areas have an empty `authPolicy`. The observed authorization flags do not expose the `authValue`; `TPM2_NV_ReadPublic` cannot establish that WDS knows it, that a trusted authority can provision it, or that a restricted Service token can use it. The public metadata also does not identify the creator or owner of either index. No attempt to authenticate to either index is authorized by this feasibility stage.

### 13.3 First-use initialization of a newly defined counter

A future dedicated counter must not be assumed to start at zero. TCG specifies special initialization semantics for a newly created NV counter: on its first increment, the TPM initializes its 8-octet value using a value greater than any count value held by any NV counter on that TPM since manufacture, then performs the increment. The resulting initial generation is therefore TPM-specific and may not be `1`.

A disposable-VM provisioning experiment must explicitly establish and record the counter's first reported value and define the registry generation baseline from that value. The package format and recovery protocol must support a nonzero starting generation. The first increment is a state-changing operation and is prohibited on the user's normal development TPM under this project plan.

### 13.4 Revised feasibility disposition

1. Do not use either pre-existing counter on the development machine.
2. Retain `0x01410002` only as evidence that this TPM exposes at least one public counter profile with `ORDERLY` CLEAR; do not treat its handle or authorization as reusable.
3. Prefer a dedicated, newly defined counter with `TPMA_NV_ORDERLY` CLEAR for a disposable-VM prototype, subject to exact authorization, hierarchy, platform/owner lifecycle, and TBS access review.
4. Before implementing `TPM2_NV_Increment`, specify the nonzero first-use baseline protocol and the recovery behavior for uncertain command acknowledgement.
5. Continue to keep the Service runtime read-only. Definition and increment remain confined to a separately reviewed provisioning component and disposable test environment.

These findings refine the candidate profile; they do not authorize TPM state changes, NV definition, counter reads, counter increments, key creation, or machine provisioning.


## 14. Authorization-policy architecture: separate read and increment authorities

The shared AUTHREAD + AUTHWRITE model observed on the two pre-existing counters is rejected for a WDS-owned counter. A single NV authValue would authorize both reading and incrementing. Giving that value to the Service would therefore also give the Service the ability to increment, while withholding it would prevent ordinary Service reads.

### 14.1 Selected design candidate: command-scoped signed policy branches

For a dedicated WDS counter, use policy authorization for both operation classes and do not enable password/HMAC authorization through the NV index authValue:

- Set TPMA_NV_POLICYREAD and TPMA_NV_POLICYWRITE.
- Clear TPMA_NV_AUTHREAD, TPMA_NV_AUTHWRITE, TPMA_NV_OWNERREAD, TPMA_NV_OWNERWRITE, TPMA_NV_PPREAD, and TPMA_NV_PPWRITE.
- Keep the counter type TPM_NT_COUNTER, data size 8, TPMA_NV_ORDERLY CLEAR, and the selected name algorithm.
- Construct one authPolicy as a TPM2_PolicyOR over exactly two independently constrained policy branches.

Branch A — Service read:
1. TPM2_PolicyCommandCode(TPM_CC_NV_Read).
2. TPM2_PolicySigned() using a dedicated Service-read public key Name.
3. The signed authorization is bound to the current nonceTPM, the exact cpHashA for the intended TPM2_NV_Read command (including the target NV handle, size, and offset), a WDS-specific non-empty policyRef, and a short finite expiration.
4. The branch is combined through TPM2_PolicyOR.

Branch B — Provisioner increment:
1. TPM2_PolicyCommandCode(TPM_CC_NV_Increment).
2. TPM2_PolicySigned() using a different Provisioner-only public key Name.
3. The signed authorization is bound to the current nonceTPM, the exact cpHashA for the intended TPM2_NV_Increment command (including the target NV handle), a distinct WDS-specific non-empty policyRef, and a short finite expiration.
4. The branch is combined through the same TPM2_PolicyOR.

The exact policy digest must be computed and independently checked against a TPM trial policy session and TPM2_PolicyGetDigest() before it is accepted for provisioning. The public key Names, policy references, branch ordering, policy hash algorithm, and all command parameter encodings must be frozen in a versioned provisioning manifest. Any change requires a new policy version and a separately reviewed migration/re-enrollment path.

This structure is based on the TPM policy model: TPMA_NV_POLICYREAD and TPMA_NV_POLICYWRITE select policy authorization for their respective operations; policy branches can distinguish commands with TPM2_PolicyCommandCode() and can be combined with TPM2_PolicyOR(); TPM2_PolicySigned() binds a branch to a signing-key Name and can bind the authorization to a session nonce and command-parameter hash. The TPM checks the final policy digest and command-code restriction when authorizing the NV operation.

### 14.2 Key custody and Windows identity binding

The policy itself does not understand Windows SIDs, Service SIDs, or process tokens. The TPM verifies cryptographic authorization, not the identity of the Windows process that submitted the command. Separation therefore depends on two distinct signing authorities and independently verified Windows key-use controls:

- Service-read key: a non-exportable TPM-backed signing key whose private-key use is granted only to the actual restricted Service identity. Its public key is pinned in the NV policy. A compromised Service may be able to authorize reads, but the TPM command-code branch must still prevent that key from authorizing NV_Increment.
- Provisioner key: a different signing key whose private-key use is unavailable to the Service identity. Prefer an external or separately protected provisioning authority; do not place its private key in Service-readable files, environment variables, registry values, or IPC payloads. Its public key is pinned in the NV policy. The Provisioner branch is limited to NV_Increment.
- The private keys must not be interchangeable, derived from a shared secret, or accessible through a generic signing broker that accepts arbitrary caller-supplied digests.
- Windows CNG/TPM key ACLs, key provider behavior, key usage restrictions, service-token access, and proof that a normal user cannot invoke the Service-read key must be demonstrated on the supported Windows/TPM matrix. A successful CNG key-open call under an administrator token is not evidence of restricted Service access.
- The provisioning authority must authenticate and validate the complete candidate registry transition before producing the one-command increment authorization. It must not expose an arbitrary PolicySigned signing oracle.

TPM2_PolicySigned() does not require authorization to use the public verification key; possession and protection of the corresponding private signing key are therefore the critical authority boundary. The public keys and their Names are not secrets. A key ACL or non-exportability claim must be validated independently and is not inferred from a TPM key's existence.

### 14.3.1 Normative digest and expiration details

The reference calculator follows the TCG PolicyUpdate rule for TPM2_PolicySigned: first extend the prior digest with TPM_CC_PolicySigned and the authObject Name, then perform a second hash extension with policyRef. This is intentionally two hash operations; TPM2B size fields are not included. The authorization signature is a separate calculation over nonceTPM, the signed 32-bit expiration value, cpHashA, and policyRef; those qualifiers do not become additional inputs to the policyDigest. The policy calculator does not generate or verify signatures.

For the selected one-operation authorization profile, expiration is a positive, bounded number of seconds measured from generation of the fresh nonceTPM. The signature must include that exact expiration value. Negative expiration values are excluded because they request a non-NULL authorization ticket path and introduce additional ticket/timeout lifecycle that this design does not need. Zero expiration is excluded because it would remove the finite lifetime bound. The actual bound must be selected against measured TBS/TPM command latency and the supported platform matrix, then frozen in the policy version. A fresh session and nonce are still mandatory; expiration is not a substitute for nonce binding or cpHashA.

### 14.3 Replay, command binding, and policy-session lifecycle

- Never use an empty nonceTPM, empty cpHashA, or unbounded authorization for either branch.
- Compute cpHashA from the exact target TPM command, its command code, handles, and parameters using the policy session's hash algorithm. Reject a mismatch before submitting the final NV command.
- Use a fresh policy session and nonce for each authorization. Apply a short finite expiry; do not cache signed authorization blobs or policy sessions across operations.
- Keep the signed policyRef branch-specific and domain-separated (for example, distinct fixed identifiers for Service-read and Provisioner-increment). The exact byte encoding is part of the policy version.
- After the authorized NV operation, flush the policy session and any transient public-key object. If cleanup cannot be confirmed, discard the TBS context and report the operation outcome according to the command's independent TPM result; do not silently reuse a possibly live session.
- A policy session is single-operation by design in this adapter. No session handle or signature is accepted from Host, Worker, plugin code, or untrusted IPC.

### 14.4 TBS and command-adapter boundary

The Windows TBS layer is a command transport/resource-virtualization boundary, not the authorization policy. TBS virtualizes authorization-session handles within a context; session state may be invalidated or need recreation. The adapter must therefore own the complete session lifecycle and must not accept caller-supplied TPM handles.

The future Service adapter's allowlist is limited to the read path and the TPM policy/session commands strictly needed to authorize it. The separate Provisioner adapter has a distinct allowlist that additionally permits exactly one TPM2_NV_Increment after validating a signed next-generation package. No generic raw-command API is exposed. TPM2_NV_DefineSpace, TPM2_NV_UndefineSpace, hierarchy authorization changes, TPM2_Clear, and TBS command-blocking changes are outside normal Service operation.

A policy authorization is not a substitute for index-lifecycle protection. The Service must not possess owner/platform hierarchy authorization or any ability to redefine/delete the counter. The protected provisioning and recovery design must separately prevent unauthorized NV index replacement and must treat index disappearance, Name change, policy change, or hierarchy lifecycle change as lineage loss.

### 14.5 Required implementation and qualification sequence

1. **Completed:** implement a pure-Python reference calculator for the selected policy branches, TPM2_PolicyOR, NV_Read/NV_Increment cpHashA, and PolicySigned aHash, with strict fixed-width inputs and no native calls.
2. **Completed:** add deterministic known-answer and rejection tests for command-code updates, signed-branch digest updates, TPM2_PolicyOR, branch ordering, key Names, command hashes, authorization qualifiers, and malformed inputs. The user's local run on commit `be02144` reported 41 passed.
3. **Next, design-only until separately approved:** independently reproduce both branch digests and the final authPolicy using TPM trial sessions and TPM2_PolicyGetDigest() on a disposable VM. The trial-session command sequence and its limitations are specified in section 15. No NV index is defined, read, or incremented.
4. Implement a read-only native policy-session diagnostic, gated by an explicit opt-in, and verify it under the actual restricted Service token. It may read public metadata and a purpose-built disposable test fixture only after that fixture has been separately approved and provisioned.
5. In a disposable VM only, provision a dedicated test counter with the reviewed policy and distinct test keys. Verify that the Service-read key succeeds for NV_Read and fails for NV_Increment, and that the Provisioner key succeeds for NV_Increment but fails for NV_Read. Verify wrong-key, wrong-command, replayed nonce, expired authorization, wrong cpHashA, and wrong policyRef all fail closed.
6. Verify that ordinary users cannot invoke the Service-read private key and that the Service cannot invoke the Provisioner private key or obtain increment authorization through IPC, CNG, or TBS.
7. Independently review the policy digest, key custody, TBS context lifecycle, index lifecycle, and native Windows token tests before any production integration.

### 14.6 Current disposition

Selected as the reference-policy candidate: two PolicyCommandCode + PolicySigned branches combined by TPM2_PolicyOR, with policy-only NV read/write authorization and separate read/increment signing keys.

The pure reference calculator and its deterministic tests are implemented. The local test run on `be02144` reported 41 passed. The calculated cpHashA and aHash values are software known-answer results; they have not yet been independently reproduced by a TPM.

Not yet frozen or provisioned: exact key templates and names, signing algorithms, authorization lifetime, CNG provider/ACL design, restricted-token behavior, TBS session command profile, index lifecycle protection, and independent security review.

The existing development TPM remains read-only. The next permitted implementation stage is a separately reviewed, opt-in trial-session diagnostic on a disposable VM. It must use only transient session/public-object resources and must not access NV contents or issue NV mutation commands. Native policy sessions, NV definition, and all increment experiments remain separate later stages.


## 15. Trial-session cross-check design — non-persistent feasibility stage

### 15.1 Purpose and boundary

The software reference calculator is now covered by deterministic known-answer tests. The next independent check is to ask a TPM to calculate the same policy digests using a **trial policy session**, then compare the returned values from `TPM2_PolicyGetDigest` with the software reference.

This is a digest cross-check only. It is not an NV authorization test, an access-control test, a counter read, or evidence that either Windows identity can use a signing key. It must run only in a disposable VM whose TPM/vTPM state is dedicated to this experiment. The user's normal development TPM remains untouched.

The experiment is limited to transient resources and these TPM commands:

- `TPM2_StartAuthSession` with `sessionType = TPM_SE_TRIAL`;
- `TPM2_LoadExternal` for fixed public-only test keys, if required to establish the exact key Names used by `TPM2_PolicySigned`;
- `TPM2_PolicyCommandCode`;
- `TPM2_PolicySigned` in trial mode;
- `TPM2_PolicyGetDigest`;
- `TPM2_PolicyOR`;
- `TPM2_FlushContext` for explicit cleanup.

No `TPM2_NV_Read`, `TPM2_NV_Increment`, `TPM2_NV_DefineSpace`, `TPM2_NV_UndefineSpace`, hierarchy command, key-persistence command, TPM clear, or provisioning action is in scope. No pre-existing NV handle is passed to this sequence. Public-only test keys are transient objects, not persistent keys; no private key or signing operation is required.

### 15.2 Expected command sequence

Run the sequence independently for the Service-read branch and the Provisioner-increment branch, using the corresponding fixed public test key and policyRef:

1. Create a fresh TBS context and start a trial policy session using SHA-256. The session and all subsequent TPM handles must remain within that same TBS context; do not assume session or object handles survive context closure or are portable between contexts.
2. Load the fixed public-only test key as a transient external object and obtain/verify its TPM Name. The Name must byte-for-byte equal the Name supplied to the software reference calculator. A mismatch aborts the experiment before policy evaluation.
3. Issue `TPM2_PolicyCommandCode` with exactly `TPM_CC_NV_Read` for the read branch or `TPM_CC_NV_Increment` for the increment branch.
4. Issue `TPM2_PolicySigned` with that transient public object, the branch-specific policyRef, and structurally valid command parameters. In trial mode the TPM does not validate the signature and does not produce an authorization ticket; it updates the policy digest as if a valid signed authorization had been supplied. Therefore this step must not be mistaken for proof that a signature is valid or that a private key is available.
5. Call `TPM2_PolicyGetDigest` and compare the result with the corresponding software branch digest. A mismatch is a hard failure; do not continue to the PolicyOR comparison.
6. Issue `TPM2_PolicyOR` with the two software-computed branch digests in the exact frozen order: Service-read first, Provisioner-increment second.
7. Call `TPM2_PolicyGetDigest` again and compare the result with the software-computed final `authPolicy`.
8. Flush the trial session and transient external public object, then close the TBS context. If explicit cleanup fails, discard the context and report cleanup failure; never reuse uncertain handles.

Repeat with the other branch as the active trial-session path. Both independent paths must produce their expected branch digest and the same final PolicyOR digest.

### 15.2.1 Fixed command-marshalling profile to validate before implementation

The following is the proposed bounded wire profile, not yet implemented or approved for native execution. All integer fields are big-endian TPM wire values; every command must have an exact computed `commandSize`, exact handle count, and no trailing bytes.

| Command | Code | Fixed profile |
|---|---:|---|
| `TPM2_StartAuthSession` | `0x00000176` | `tpmKey=TPM_RH_NULL`, `bind=TPM_RH_NULL`, 32-byte caller nonce, empty encryptedSalt, `TPM_SE_TRIAL=0x03`, `TPM_ALG_NULL` symmetric definition, `TPM_ALG_SHA256=0x000B`. Parse both returned session handle and TPM nonce; reject malformed or unexpected nonce length. |
| `TPM2_LoadExternal` | `0x00000167` | Empty `TPM2B_SENSITIVE`, one fixed public-only ECDSA P-256/SHA-256 signing public area, hierarchy `TPM_RH_NULL`. Parse transient object handle and returned Name; compare the complete Name byte-for-byte with the software-calculated Name. |
| `TPM2_PolicyCommandCode` | `0x0000016C` | One policy-session handle and exactly `TPM_CC_NV_Read` or `TPM_CC_NV_Increment`, according to the branch under test. |
| `TPM2_PolicySigned` | `0x00000160` | Handles are the loaded public-key object and trial-session handle. Supply the actual returned `nonceTPM`, empty `cpHashA` (not under test here), the exact branch `policyRef`, expiration zero, and a **structurally valid dummy** ECDSA/SHA-256 `TPMT_SIGNATURE` (not produced by a signing operation and never usable as signature evidence) with R and S each encoded as a 32-byte unsigned value of one (`0020 || 31*00 || 01`). The signature field is mandatory in the command encoding even though trial mode does not cryptographically validate it. |
| `TPM2_PolicyGetDigest` | `0x00000189` | One policy-session handle. Parse one bounded `TPM2B_DIGEST`; require exactly 32 digest bytes. |
| `TPM2_PolicyOR` | `0x00000171` | One policy-session handle and a `TPML_DIGEST` containing exactly the two 32-byte branch digests in the frozen order. |
| `TPM2_FlushContext` | `0x00000165` | One transient handle at a time; flush the policy session and loaded external public object before closing the TBS context. |

### 15.2.2 Fixed public-only P-256 test-key templates and Names

The trial fixture uses two distinct, deterministic, public-only P-256 points. They are generated solely to provide stable TPM Names for the two trial branches; this is not a production key-generation profile and no private scalar, private key, CNG key, or signing operation is created.

For reproducibility, each fixture point is derived from a fixed ASCII domain label and a 32-bit big-endian counter:

1. Compute `x = OS2IP(SHA256(label || UINT32_BE(counter))) mod p`, where `p = FFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF`.
2. Compute `rhs = x^3 - 3x + b mod p`, where `b = 5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B`.
3. Select the first counter for which `rhs` is a quadratic residue; choose the even square root for `y`.
4. Encode `x` and `y` as exactly 32-byte unsigned big-endian values.

This is a deterministic test-fixture point construction, not a standardized hash-to-curve algorithm. It does not calculate or retain a private scalar. The public points are never trust anchors and must never be reused in a real policy session or production key registry.

The fixed public-area template for both keys is:

| Field | Value | Wire encoding |
|---|---|---|
| `TPMT_PUBLIC.type` | `TPM_ALG_ECC` | `0023` |
| `nameAlg` | `TPM_ALG_SHA256` | `000B` |
| `objectAttributes` | `TPMA_OBJECT.sign` only; all other bits clear | `00040000` |
| `authPolicy` | empty | `0000` |
| ECC symmetric | `TPM_ALG_NULL` | `0010` |
| ECC scheme | `TPM_ALG_ECDSA`, hash `TPM_ALG_SHA256` | `0018 000B` |
| curve | `TPM_ECC_NIST_P256` | `0003` |
| KDF | `TPM_ALG_NULL` | `0010` |
| unique X/Y | two `TPM2B_ECC_PARAMETER` values, 32 bytes each | `0020 || X || 0020 || Y` |

The exact 88-byte `TPMT_PUBLIC` values (the `TPM2B_PUBLIC` size prefix is not included in these blocks) are:

**Service-read test public area**

- Domain label: `WDS TPM trial Service-read public-only key v1`
- First accepted counter: `0`
- X: `F58FF419CF26ACDCC210BDA4522ACF1D6B5994E81BC0A94EC9EBE8A0DDFAD9AE`
- Y: `D47A2C488CC43A324BA5FC531012F7A7739A8BC226B99D23216EE3DD162A74DE`
- `TPMT_PUBLIC` bytes:

```text
0023000b00040000000000100018000b000300100020f58ff419cf26acdcc210bda4522acf1d6b5994e81bc0a94ec9ebe8a0ddfad9ae0020d47a2c488cc43a324ba5fc531012f7a7739a8bc226b99d23216ee3dd162a74de
```

- Expected Name value (the two-byte name algorithm followed by SHA-256 of the exact 88-byte `TPMT_PUBLIC`): `000b2ea8d9398261d1792b63563a61f359f6ae8436863b891941fecb6ac094689223`

**Provisioner-increment test public area**

- Domain label: `WDS TPM trial Provisioner-increment public-only key v1`
- First accepted counter: `1`
- X: `E28664823EDA98ED12AC097943ED295A9E74B63B5DEEBBDCE7DEBFB2B0F45249B`
- Y: `F9F1522CD04CC361C157EB8370D3F148E71E2E860D2524765A4D0B68BBABA4F2`
- `TPMT_PUBLIC` bytes:

```text
0023000b00040000000000100018000b000300100020e28664823eda98ed12ac097943ed295a9e74b63b5deebbdce7debfb2b0f45249b0020f9f1522cd04cc361c157eb8370d3f148e71e2e860d2524765a4d0b68bbaba4f2
```

- Expected Name value: `000b1c9d798733a42801f6559834adeefac793e782e3dd1643111d3342bdc0854bfa`

For `TPM2_LoadExternal`, marshal `inPrivate` as the empty `TPM2B_SENSITIVE` (`0000`), `inPublic` as `0058 || TPMT_PUBLIC[88]`, and `hierarchy` as `TPM_RH_NULL` (`40000007`). The returned `TPM2B_NAME` must have size `0022` and its 34-byte Name value must exactly match the branch fixture above. The Name hash covers the `TPMT_PUBLIC` bytes only; it excludes the outer `TPM2B_PUBLIC` size prefix.

The expected values above are software reference fixtures, not accepted TPM evidence. Before any Windows TBS implementation, an independent disposable software TPM/emulator run must accept both public areas, return the exact Names, and execute the complete trial sequence. Any parser or Name mismatch aborts the test.

The trial-mode `PolicySigned` signature is **not** an empty or NULL signature structure: `TPMT_SIGNATURE` is a required command parameter. Use a deterministic dummy ECDSA structure with the correct scheme/hash identifiers and fixed-width R/S encodings; it is only a wire-format placeholder and is safe only because the session is explicitly `TPM_SE_TRIAL`; it must never be treated as a valid signature. A real `TPM_SE_POLICY` session must never use this dummy signature. The exact signature unmarshalling and both public-key templates/Names must first be validated against the normative TPM structures and a disposable software TPM/emulator before any Windows TBS implementation.

The trial digest is independent of `nonceTPM`, `cpHashA`, and expiration; those fields are nevertheless marshalled explicitly to exercise the command structure. This experiment does not cross-check the `aHash` signature calculation or the future NV command cpHashA. The software unit tests remain the only evidence for those helper calculations until a separately designed real authorization test is approved.

TBS submission remains on locality zero and normal priority (`200`) as in the existing adapter, with the existing fixed response cap. Every command is submitted once. A TBS success code and a TPM success response are separate required checks; TBS can report success while the TPM returns a command error.

### 15.3 Interpretation limits of trial mode

TCG specifies that policy commands in a trial session update the policy digest without performing the validations that would be performed in a real policy session. In particular, `TPM2_PolicySigned` does not validate the signature in trial mode. `TPM2_PolicyOR` also assumes that the current digest matches one of the supplied branch digests in trial mode; it does not prove branch-membership enforcement. The experiment therefore validates TPM-side digest calculation and command marshalling only.

It does **not** validate:

- the validity or freshness of a PolicySigned signature;
- nonce replay resistance, expiration enforcement, or cpHashA enforcement;
- the real-session PolicyOR branch-membership check;
- NV index authorization, counter value, or counter durability;
- CNG key ACLs, private-key custody, Service SID restrictions, or Provisioner separation;
- TBS access under the actual restricted Service token;
- any production TPM profile or hardware compatibility.

Those require later, separately scoped tests. A successful trial-session result must not be described as authorization success or production readiness.

### 15.4 TBS lifecycle and failure handling

The diagnostic must own the complete TBS context, transient public-object handles, and trial-session handle. It must use a fixed command allowlist, bounded command/response buffers, strict TPM response parsing, and one submission per command. TBS transport status and TPM response code must be reported independently.

No automatic retry is permitted for a failed or uncertain command. If a command response is malformed, the TPM response is nonzero, a context operation fails, or cleanup cannot be confirmed, stop the sequence, discard the TBS context, and report the exact stage as unavailable. Since the experiment contains no NV mutation command, it must not attempt recovery by issuing a second command.

The diagnostic must be explicitly opt-in and must not run at application startup or in a latency-sensitive path. The TBS context/session lifecycle, command marshalling, public-key Name construction, and disposable-VM reset/reprovision procedure require code review before implementation. A trial session is non-persistent policy state, but it still consumes TPM/TBS transient resources and therefore requires bounded lifetime and cleanup.

### 15.5 Acceptance criteria

The trial-session stage is accepted only when all of the following hold on the disposable VM:

- both public test-key Names exactly match the software inputs;
- the read-branch digest returned by the TPM matches the software read-branch digest;
- the increment-branch digest returned by the TPM matches the software increment-branch digest;
- the TPM-computed PolicyOR digest matches the software final authPolicy from both branch paths;
- TBS return values and TPM response codes are independently successful for every command;
- all transient resources are explicitly flushed or the TBS context is discarded;
- no NV index is read, defined, incremented, or otherwise changed.

A pass establishes only independent TPM agreement for this fixed digest profile. It does not close key-custody, authorization, Service identity, protected-path, TPM lifecycle, or production qualification gates.

### 15.6 Standards references

- TCG, TPM 2.0 Library Specification, Part 3: Commands, v1.84, §§11, 12, 23, 25: `StartAuthSession`, `LoadExternal`, trial-session behavior, `PolicySigned`, `PolicyOR`, `PolicyGetDigest`, and `FlushContext`: https://medias.cdn.trustedcomputinggroup.org/production/Trusted_Platform_Module_2_0_Library_Part_3_Version_184_pub_2337d80b91.pdf
- TCG, TPM 2.0 Library Specification, Part 3: Commands, v1.85 (published 2026-03-12), current command specification baseline: https://cdn.trustedcomputinggroup.org/production/Trusted_Platform_Module_2_0_Library_Part_3_Commands_Version_185_pub_87a5c10230.pdf
- Microsoft, `Tbsip_Submit_Command`: TBS command submission interface, locality/priority, and distinction between TBS return status and TPM response code: https://learn.microsoft.com/en-us/windows/win32/api/tbs/nf-tbs-tbsip_submit_command
- Microsoft, `Using TBS`: context-scoped resource management and cleanup on context close: https://learn.microsoft.com/en-us/windows/win32/tbs/using-tbs
