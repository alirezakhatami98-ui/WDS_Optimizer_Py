# P2 Snapshot Data Plane Contract

**Status:** T8.2-C1 design accepted; implementation and native verification not started. Authentication wording aligned with the 2026-12-17 user/logon-session client decision.  
**Branch:** `work/p2-windows-sandbox`  
**Scope:** Host-to-Service transfer of one already-approved plugin snapshot. This document does not authorize implementation, Service installation, Worker execution, or production activation.

## 1. Purpose and security boundary

The management protocol in `p2-ipc-protocol-v1.md` deliberately accepts only a plugin snapshot SHA-256 in `CreateRun`. It does not accept source bytes or caller-selected paths. This contract defines a separate, bounded data plane for transferring the exact snapshot bytes from Host to Service-controlled staging.

The data plane is not a general file-transfer API. It must not accept arbitrary paths, filenames, destination locations, commands, environment variables, ACLs, identities, or caller-selected storage locations.

The Service treats every transferred byte as untrusted input. A matching SHA-256 proves byte identity with the digest registered for the Run; it does not make the Python code safe. The sandbox remains mandatory.

The Host's consent decision remains bound to the exact snapshot SHA-256 and consent policy version. The Service does not accept a caller-supplied `consent=true` or attempt to infer that UI consent occurred. The Service independently enforces the sandbox regardless of Host consent.

## 2. Accepted design decisions

The following decisions were accepted by the user on 2026-12-07 and are binding unless explicitly revisited.

| ID | Accepted decision |
|---|---|
| C1-01 | Transfer snapshot bytes over a dedicated Named Pipe data plane, separate from the management IPC protocol. |
| C1-02 | The Host supplies no source path, destination path, or destination filename. The Service selects and controls all staging paths. |
| C1-03 | The total source limit remains 1 MiB, matching the existing Host snapshot limit. The declared transfer size is validated before accepting body data. |
| C1-04 | Transfer is chunked; each data chunk is at most 64 KiB. A maximum-size source therefore requires at most 16 data chunks. |
| C1-05 | At most one transfer may be active for a Run. Chunks must be received sequentially; parallel or out-of-order chunks are rejected. |
| C1-06 | If a connection is interrupted, the incomplete transfer is aborted and its partial data is deleted when safe. A retry starts from byte zero; ambiguous resume is not supported. |
| C1-07 | After receiving the complete body, the Service independently verifies the actual byte count and SHA-256 against the Run's registered digest. Only an exact match may be published. |
| C1-08 | Publication of the final snapshot is atomic. An incomplete or unverified file is never exposed to the Worker. |
| C1-09 | The Worker receives read-only access to the final snapshot. It must not be able to modify, replace, or delete it. |
| C1-10 | Transfer staging, partial files, and the final snapshot must all be charged to the hard quota for the same Run. Service ownership must not make these bytes escape the Run's quota accounting. |

## 3. Proposed transfer sequence

1. Host has already acquired and verified its immutable per-run snapshot. The Host's consent decision, if required, is associated with that exact digest and policy version.
2. Host calls management `CreateRun` with the digest. The Service creates a bounded Run record in `PROVISIONING`; this does not authorize Worker start.
3. Host connects to the dedicated data-plane pipe. The Service authenticates the connection using the accepted IPC-A rules and binds the transfer to an existing Run belonging to that authenticated principal/session.
4. Host sends a transfer header containing the opaque Run ID and declared source length, followed by sequential chunks. The header does not contain a path or destination.
5. Service creates a unique staging object under a Service-controlled per-Run location, enforces the 1 MiB limit before body acceptance, and writes only the received bytes.
6. On end-of-transfer, Service flushes and closes the staging object, verifies exact length and SHA-256, and atomically publishes the final immutable snapshot.
7. Service records snapshot verification as complete. The Run cannot become `PREPARED` until every other mandatory security gate is also satisfied.
8. Host may then request `StartRun` through the management protocol. The Service must re-check the snapshot identity and required storage/security state before Worker resume.

The exact binary framing, transfer-header encoding, pipe names, creation flags, security descriptor, timeout values, and native API sequence remain implementation prerequisites. They are not silently fixed by this high-level sequence.

## 4. Validation and failure behavior

- Reject an unknown, expired, released, or caller-inaccessible Run ID without revealing another principal's Run state.
- Reject a second concurrent transfer for the same Run.
- Reject declared lengths of zero or greater than 1 MiB, invalid framing, truncated headers, truncated bodies, excess bytes, duplicate completion, and out-of-order chunks.
- Enforce a cumulative byte counter in the Service; do not rely on the Host's declared length or client-side checks.
- Do not publish until the connection has completed normally and both actual length and SHA-256 match the Run record.
- A digest mismatch, malformed frame, disconnect, timeout, or write failure must never leave a usable final snapshot.
- On interruption, abort the transfer. Remove partial data only when the Service can prove it owns that object and no active operation references it. If cleanup is uncertain, retain it as cleanup-pending and fail closed.
- A retry starts a new transfer from offset zero. The Service must not append to an old partial file or infer a safe resume offset.
- Never send raw exception details, filesystem paths, SIDs, handles, or internal storage identifiers to the Host.

## 5. Storage ownership, quota, and immutability

The Service controls the staging root, per-Run directory names, file creation, publication, and cleanup. The Host cannot choose or address arbitrary filesystem objects through the data plane.

The final snapshot must be immutable from the Worker security context: Worker access is read-only and does not include rights to write data, append, delete, rename, replace, change attributes, or change the DACL/owner. The Service retains lifecycle control.

**Hard-quota condition:** C1-10 is a release-blocking security gate, not an assumption. Native tests must prove that every byte allocated for transfer staging, partial content, and final snapshot is charged to the unique Run identity's hard NTFS quota, even where the Service performs the writes. If Service-owned files are charged to the Service identity instead, the design fails this requirement and must be revised; periodic monitoring or a soft quota is not an acceptable fallback.

Atomic publication must remain on the same quota-controlled storage volume and must not create an unaccounted second copy. Native tests must inspect actual allocation/accounting behavior rather than infer it from logical file size or ownership metadata alone.

The aggregate storage cap and host/system free-space reserve remain mandatory T8 requirements. Per-Run quota alone does not satisfy aggregate protection.

## 6. Isolation and authorization

- The data-plane pipe is distinct from the management pipe and exposes only the fixed snapshot-transfer operation.
- Apply explicit Service-owned pipe security; do not rely on a default DACL.
- Reject remote clients, Worker/AppContainer clients, unauthorized users/sessions, and impersonation/token-inspection failures.
- Derive the caller identity from the OS connection token, not from caller-supplied identity fields. Bind owner authorization to user SID, logon SID, AuthenticationId LUID, and TokenSessionId; these identify the user/logon-session context, not the Host executable.
- A hostile process in the same authenticated session may connect, but must be restricted to its own owner tuple and Service-enforced per-session and aggregate limits.
- Bind every transfer to the authenticated principal/session and an existing Service-generated Run ID.
- The Worker must not receive the data-plane pipe handle, pipe name as an authorization secret, Service credentials, or privileged Service handles.
- A pipe name, PID, executable path, or caller-provided identity string is not authentication.
- Same-user processes in an authorized session may be able to request bounded transfers; Service-side per-session and aggregate capacity limits remain mandatory.

## 7. Crash recovery dependency

The Service must journal transfer lifecycle and ownership before relying on automatic cleanup after a crash. T8.2-C2 must define durable records for transfer allocation, partial write, verification, atomic publication, abort, and cleanup.

Until that journal and recovery contract is complete, the Service must not assume that an unrecognized staging object is stale or safe to delete. Unknown or uncertain artifacts are preserved and the affected Run remains unavailable for Worker start.

A Service restart must not convert a partial or unverified transfer into a completed snapshot. A completed snapshot may be reused only after recovery independently verifies its ownership, Run binding, size, digest, and storage/quota state.

## 8. Required verification before implementation acceptance

All items below are **NOT TESTED** until supported by repeatable native tests:

1. Data-plane pipe creation, explicit DACL, remote-client rejection, first-instance/pipe-squatting defense, and separation from management IPC.
2. Token authentication and rejection of unauthorized users, sessions, AppContainer clients, and impersonation failures.
3. Strict framing, declared-size validation, cumulative byte enforcement, sequential chunk ordering, and maximum 1 MiB behavior.
4. Disconnect, timeout, truncated transfer, excess data, duplicate transfer, and retry-from-zero behavior.
5. Independent SHA-256 and length verification, including tampered and mismatched input.
6. Atomic publication with no observable partial final file.
7. Worker read-only access and denial of write, append, delete, rename, replace, and security-descriptor modification.
8. Hard quota accounting for every temporary and final byte, including Service-created files under the Run identity's quota.
9. Aggregate storage cap and host/system reserve under concurrent transfers and failed cleanup.
10. Crash/restart behavior integrated with the T8.2-C2 durable journal.
11. Supported Windows-version and filesystem matrix.
12. Same-user non-Host client, separate logon-session, token-impersonation/reversion, and per-owner isolation tests under the accepted T8.2-A threat posture.

## 9. Explicit non-goals

This contract does not authorize:
- Implementation of the data-plane server or client.
- Service installation or elevation.
- Production Worker creation, resume, or plugin execution.
- Arbitrary file upload/download or general-purpose IPC.
- Caller-selected paths, filenames, identities, quotas, ACLs, mounts, or volumes.
- Resumable or parallel chunk transfer.
- Weakening the 1 MiB limit or falling back to soft quota/periodic monitoring.
- Cleanup of uncertain artifacts.
- Treating a matching digest as proof that plugin code is safe.
- Treating Host UI consent as independently authenticated by the Service.

T8.2-C1 is a design contract only. Implementation requires a separately approved scope after T8.2-C2 and the native feasibility gates are resolved. Production Service/Worker activation remains prohibited until all P2 security gates pass and the user explicitly authorizes activation.


## 10. Run-reservation handshake dependency

The durable Store currently reserves a Run in REQUESTED, whereas the original C1 sequence describes a PROVISIONING Run before data-plane transfer. The Service must use a guarded REQUESTED-to-PROVISIONING transition before accepting source bytes. Because CreateRun wire success remains PREPARED only, the Host needs a non-terminal way to learn the Service-generated Run ID and open the data pipe. The proposed protocol-v2 progress-frame approach is recorded in `p2-sandbox-create-run-progress-handshake-proposal.md`; it is not yet adopted. Protocol v1 and its ok/error response schema remain unchanged until an explicit decision.
