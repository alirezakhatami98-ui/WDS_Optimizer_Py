# P2 — Session Authentication and Immutable Source Ingress Design

**Status:** Design proposal; no native implementation, Service installation, or Windows security changes authorized  
**Date:** 2026-12-17  
**Branch:** work/p2-windows-sandbox  
**Related:** p2-sandbox-client-authentication-decision.md, p2-sandbox-service-ipc-contract.md, p2-sandbox-create-run-preparation-contract.md, p2-snapshot-data-plane-contract.md

> This document turns the accepted user/logon-session threat posture into a reviewable native design. It is not evidence that any Windows API, pipe ACL, token check, quota, or immutable-storage control has been implemented or verified. All mutation operations remain disabled.

## 1. Scope and security claim

The Service accepts requests from an approved local Windows user/logon-session client. It does not authenticate the exact WDS Host executable. A hostile process running as the same user in the same logon session is an in-scope caller.

The Service must remain a constrained broker when that caller is hostile:
- derive owner identity from the OS-authenticated client token, never from request fields;
- isolate Runs and source snapshots by the Service-derived owner;
- enforce per-session and machine-wide admission, concurrency, rate, and storage limits;
- expose no arbitrary path, executable, command, account, SID, ACL, or native handle authority;
- accept only bounded source bytes and place them in Service-controlled storage;
- never let a client choose a Worker executable, import path, workspace, or resource policy.

The design does not protect against local administrators, kernel compromise, compromise of the protected Service process, or compromise of the trusted build/signing pipeline. Those are outside the accepted threat model and require separate review.

## 2. Plane separation

The architecture has two distinct channels with different payload and authorization rules.

### 2.1 Control plane

The existing versioned control protocol remains metadata-only. Its provisional 65,536-byte frame ceiling is not a source-transfer allowance. Control messages may carry protocol/request identifiers, fixed operation enums, Service-generated Run and upload identifiers, fixed profile identifiers, bounded declared source length, and an optional client-claimed digest.

Control messages must not carry source bytes, credentials, tokens, security descriptors, arbitrary paths, or file contents. CreateRun references a Service-registered immutable snapshot; it does not upload source.

### 2.2 Source data plane

Source bytes travel over the dedicated, one-upload, Service-created local Named Pipe already specified by the accepted T8.2-C1 contract in p2-snapshot-data-plane-contract.md. C1 is binding and is not superseded here: one transfer per existing Run; one source file; maximum source size 1 MiB; chunks no larger than 64 KiB; sequential chunks only; no parallel or resumable transfer; disconnect aborts the partial transfer and retry starts at byte zero; Service verifies exact length and SHA-256; publication is atomic; Worker access is read-only; staging, partial, and final bytes must all be charged to the hard quota for that same Run. The 1 MiB and 64 KiB values are accepted design limits, not values to be reselected.

The existing C1 sequence binds transfer to a Service-generated Run. The current Store reservation starts in REQUESTED, while the older C1 sequence describes PROVISIONING. Before implementation, the lifecycle must explicitly perform a guarded REQUESTED-to-PROVISIONING transition before accepting the transfer. The protocol also needs a reviewed handshake that lets the Host learn the Run ID and connect to the data pipe without falsely returning CreateRun success: the existing CreateRun success response remains PREPARED only. Do not invent a new BeginSourceUpload operation or return REQUESTED as CreateRun success; the exact two-phase wire handshake remains an open protocol amendment.

The data endpoint has its own explicit DACL, rejects remote clients, and repeats OS-token authentication. It must bind the data connection to the same Service-derived owner/session and the specific pending Run. A pipe name, Run ID, random capability, or possession of a handle is not sufficient authentication. A capability may narrow a pending operation, but cannot replace token checks or owner authorization.

A separate data endpoint preserves the control protocol's strict metadata-only framing. It accepts exactly one bounded transfer, then closes. It has no read-from-arbitrary-path, write-to-arbitrary-path, directory-listing, or general-purpose filesystem operation.

## 3. Native client authentication

### 3.1 Pipe creation and connection

The Service creates each pipe instance. The implementation must use:
- a Service-owned endpoint name generated from a cryptographically secure random source;
- an explicit reviewed security descriptor/DACL, not a permissive default descriptor;
- local-client-only behavior, including the platform's remote-client rejection flag;
- first-instance/name-collision handling where applicable, so a pre-existing endpoint cannot silently be adopted;
- explicitly selected message/byte mode and bounded I/O behavior;
- finite connection, read, write, and idle deadlines;
- bounded concurrent instances and pending handshakes.

The Service must not treat a difficult-to-guess pipe name as a security boundary. The DACL and post-connect token inspection are mandatory. The exact allowed principals and ACE inheritance policy must be documented before native implementation.

### 3.2 Token inspection procedure

After a client connects, the Service may obtain OS-reported client process/session information for diagnostics and race analysis. PID, image path, command line, parent PID, executable hash reported by the client, and client-held secrets are not authorization roots.

The Service authenticates through the pipe impersonation mechanism. While impersonating the connected client, it opens and queries the effective thread token. The reviewed implementation must inspect, at minimum:
- TokenUser: the user SID;
- TokenGroups: the logon SID, identified by the logon-session SID attribute;
- TokenStatistics.AuthenticationId: the logon authentication LUID;
- TokenSessionId: the Windows interactive/session identifier;
- TokenType and effective impersonation level;
- TokenIsAppContainer: reject AppContainer clients on management and data endpoints;
- TokenIntegrityLevel and relevant restricted/elevation state, according to the final client policy.

The owner/session key is a Service-defined canonical tuple derived from the validated token, at minimum combining user SID, logon SID, AuthenticationId LUID, and TokenSessionId. The Windows session ID alone is not a unique logon-session identity; a user SID alone merges distinct logons. The exact serialization and persistence format must be versioned and must not expose raw SIDs/LUIDs to the Host.

The Service rejects missing, malformed, contradictory, unavailable, or unexpected token information. It never falls back to caller-supplied identity fields.

### 3.3 Impersonation lifetime and privileged work

Impersonation is used only to inspect the connected client's security context and perform explicitly approved client-context checks. It is not a mechanism for running Service provisioning under the client's identity.

The implementation must:
1. enter impersonation only after a successful pipe connection;
2. acquire/query the effective thread token and copy required identity facts into an immutable in-memory authentication result;
3. close token handles and revert impersonation in a guaranteed cleanup path;
4. verify successful reversion before executing any Service-identity operation;
5. reject the connection if impersonation, token query, or reversion fails.

If reversion fails, the affected thread must perform no further work. Because it may still be impersonating the client, the failure policy must be fail-stop for the Service process rather than returning the thread to a privileged work pool. The exact termination/reporting mechanism is a native implementation review item.

Do not retain a client impersonation token as a reusable authorization credential. Do not pass it to the Worker. Do not perform database writes, filesystem provisioning, process creation, or privileged resource operations until the Service has positively reverted to its own identity.

### 3.4 Connection and owner lifecycle

- The Service issues a fresh connection ID only after authentication and policy checks succeed.
- Every new control or data connection is independently authenticated.
- Reconnect creates a new connection identity; it does not inherit authority from an old pipe handle.
- Disconnect, logoff, session change, token-policy change, Service restart, and stale connection state invalidate the connection.
- Run ownership persists as the Service-derived owner tuple captured at admission; a later connection must authenticate to the same tuple before accessing that Run.
- Status queries return only Runs owned by the authenticated tuple and do not reveal whether another owner's Run exists.
- Per-session limits use the complete owner tuple; machine-wide limits aggregate across all owners.
- The Service rechecks authorization for each operation; connection authentication is not blanket permission for every operation.

### 3.5 Same-session hostile-client behavior

A second process under the same user/logon session may pass the same OS identity checks. This is expected under the accepted threat model, not an authentication bypass.

Such a process may only create and inspect Runs owned by its authenticated owner tuple, submit source bytes within the same Service-enforced format/byte/rate/concurrency/retention/aggregate limits, and invoke only the fixed operation registry and lifecycle transitions allowed to that owner.

It must not access another owner's Runs, uploads, snapshots, or workspaces; choose or modify Service paths, Worker paths, command lines, environment blocks, account identities, ACLs, quotas, or resource handles; exceed per-owner or machine-wide limits; or use the Service as a privileged filesystem/process broker.

Host UI consent remains a product UX boundary and is not independently proven to the Service by this design.

## 4. Immutable source-ingress lifecycle

### 4.1 Source-format policy

The repository's current source-acquisition implementation already establishes the initial format: exactly one regular .py file, strict UTF-8 with optional UTF-8 BOM, and a hard 1 MiB maximum. plugin_metadata.py parses the single literal ALGORITHM_META assignment through AST/literal evaluation without importing or executing the module. The first Service ingress version must preserve this narrow format; ZIP archives, directories, multi-file packages, arbitrary import paths, and archive extraction are out of scope.

plugin_snapshot.py currently reads and hashes the Host-selected file, then PluginSnapshotStore creates a per-execution Host-side snapshot. That store is not a Service ingress implementation: on Windows it inherits the parent directory DACL and explicitly does not modify or certify that ACL. It must not be treated as protected Service storage or as proof of Worker read-only access.

The Service accepts the exact single-file bytes over T8.2-C1, treats them as untrusted, independently verifies the registered digest, and never imports or executes source during ingress.

### 4.2 Begin upload and reserve capacity

The existing Run-bound data-plane handshake carries only the Service-generated Run ID and declared source length before the body. The expected SHA-256 is already bound to the Run by the authenticated control-plane request. Do not add a separate BeginSourceUpload operation unless the control-protocol amendment explicitly adopts it.

The Service enforces the accepted C1 limits before and during transfer: declared size is greater than zero and no more than 1 MiB; each chunk is no more than 64 KiB; chunks are strictly sequential; at most one transfer is active for a Run; and cumulative bytes may never exceed the declared length or 1 MiB. The maximum source therefore requires at most 16 full-size chunks, with a possibly smaller final chunk. The Service also enforces finite connection, total-transfer, and idle deadlines plus per-session and machine-wide concurrency/rate limits.

The staging, partial, and final files must be charged to the same Run's hard quota, and aggregate storage plus host/system reserve remain mandatory. Logical counters are not a substitute for hard filesystem/volume enforcement. If hard per-Run and aggregate storage limits cannot be positively enforced, upload admission remains disabled.

### 4.3 Stream into private staging

The Service creates the staging object itself inside a protected Service-owned directory on the intended volume. The client never supplies a path or filename.

The writer must create a new object without following reparse points or overwriting an existing object; use a server-generated opaque name; enforce the 1 MiB total and 64 KiB per-chunk limits, sequential chunk order, one-transfer-per-Run rule, exact declared length, total/idle deadlines, and cumulative byte count; hash bytes incrementally inside the Service; reject early EOF, excess bytes, duplicate/out-of-order chunks, malformed framing, and digest mismatch; avoid loading the complete source into memory; close and flush the file through the platform's documented durability path before finalization; and keep the staging object inaccessible to the interactive user and Worker.

A client disconnect, timeout, malformed chunk, Service restart, or quota failure leaves an incomplete upload that is never resolvable as a valid source snapshot. It must be quarantined or reclaimed only through a separately verified, idempotent recovery process. Do not silently reuse a partial staging object.

### 4.4 Finalize and publish the snapshot

After the data stream ends, a separate control-plane finalize request references only the Service-issued upload ID. The Service verifies that the authenticated owner/session matches the upload owner, the upload is pending and unexpired, exact byte count and manifest are valid, Service-computed SHA-256 is available, any optional client-claimed digest matches, and source-format policy/capacity remain valid.

On success, the Service flushes and closes the staging writer; publishes the object using a same-volume atomic namespace operation; applies and validates the final protected ACL/no-client-write policy; records immutable snapshot metadata transactionally; binds snapshot ID, digest, byte length, format version, owner tuple, and creation metadata; marks the upload finalized; and releases pending-upload accounting exactly once.

The authoritative digest is computed by the Service. A client digest is only a comparison value. The Host receives an opaque snapshot identifier and digest, not a path or storage handle.

Immutable means no client, Worker, or ordinary Host process can modify the published bytes; the Service exposes no mutation API and treats the object as write-once. A read-only file attribute alone is not a security control. Storage ACL, Service code boundary, file identity, and recovery journal must jointly preserve this property.

### 4.5 Bind snapshot to CreateRun

CreateRun references a registered Service snapshot, not a Host path or mutable Host-side file. Before reserving the Run, the Service resolves the snapshot ID under the authenticated owner, verifies digest/metadata/retention state, and binds the exact snapshot identity to the semantic idempotency digest.

A digest string alone is not proof that bytes exist. The Service verifies the snapshot record and storage object. A retry with a different snapshot, owner, format, or profile must conflict under semantic idempotency rules.

The Service retains the protected master snapshot for the defined retention period. If a Worker requires a per-Run copy in its workspace, the Service creates that copy itself, verifies its digest, and grants only the minimum read access needed. The protected master remains outside the Worker-writable workspace. Workspace and copy storage must be covered by the same per-owner, aggregate, and hard-volume quota policy.

### 4.6 Retention and deletion

The following policies are product decisions and must be fixed before implementation: maximum retention for unused snapshots; retention while a Run is active, failed, quarantined, or under recovery review; behavior when a user disconnects/logs off; cross-owner deduplication (default proposal: no cross-owner deduplication, avoiding ownership/information side channels); deletion authorization/audit/recovery after uncertain deletion; and privacy/consent messaging after a completed Run.

No snapshot is deleted merely because a timestamp expired or a client disconnected. Deletion requires a durable owner/lifecycle decision, verified absence of dependent Runs, and a separately authorized cleanup path. Until native deletion evidence exists, preserve ownership and quarantine ambiguity.

## 5. Resource accounting and fail-closed admission

The Service enforces per-owner/session and machine-wide ceilings for concurrent connections and pending handshakes; pending uploads and bytes; finalized snapshot count and bytes; Run concurrency and total allocated resources; upload/operation rate and CPU/time budgets; and retained staging/abandoned partials.

Admission requires the durable Run reservation and a guarded transition to PROVISIONING before accepting bytes. Reservation, transfer completion, publication, and capacity release must be idempotent. A crash or uncertain commit is resolved by reopening durable state and inspecting the exact Run/transfer/snapshot record; never infer that capacity is free from a lost response.

Logical accounting must reconcile with observed on-disk usage. It does not replace hard volume/VHD quota enforcement. If the Service cannot prove the staging and snapshot volumes are bounded, ingress remains unavailable. No soft-quota fallback is permitted.

## 6. Required durable state model

Use explicit versioned records, not directory contents as implicit state. At minimum model upload ID and owner/session reference; source-format version and declared/received byte counts; Service-computed digest when complete; staging object identity (opaque internal identifier, volume/file identity); upload state (RESERVED, RECEIVING, FINALIZING, FINALIZED, ABORTED, QUARANTINED); created/updated/deadline timestamps; capacity reservation/release journal; final snapshot ID and exact storage-object identity; idempotency key and semantic request digest.

All transitions are guarded, versioned, and auditable. FINALIZED is committed only after the published object and required metadata have been verified. A partially written or ambiguously published object is not a snapshot.

The active Service store is schema v2; schema v3 remains isolated. This document does not select a schema migration or authorize new persistence writes. Upload records and transaction boundaries must be designed for the selected schema explicitly after the v2/v3 migration-readiness work reaches its cutover decision.

## 7. Adversarial verification plan

### Authentication and Named Pipe
- remote client connection rejected;
- unauthorized SID and unexpected logon SID rejected;
- same user in a different logon session cannot access the first session's Runs;
- same-session non-Host client is constrained to its own owner allocation;
- Worker and AppContainer tokens rejected;
- missing token, wrong token type, insufficient impersonation level, and token-query failures rejected;
- impersonation reversion always occurs before Service-identity work;
- injected reversion failure causes fail-stop behavior and no subsequent privileged operation;
- pipe squatting, first-instance collision, handle transfer, endpoint substitution, and stale endpoint cases fail closed;
- disconnect, reconnect, logoff, session change, and Service restart invalidate old connection authority;
- sequence replay and duplicate requests do not create duplicate state or capacity reservations.

### Source ingress
- zero length, declared length above policy, overflow, excess chunks, oversized chunks, malformed framing, early EOF, and extra bytes rejected;
- duplicate, skipped, reordered, and replayed chunk sequence rejected;
- claimed digest mismatch rejected; Service digest is authoritative;
- traversal, absolute paths, drive/UNC paths, ADS, device names, reparse points, symlinks, hard links, and archive expansion rejected if package support is later introduced;
- disk full, quota reached, write/flush/rename/ACL failure, and database commit uncertainty preserve a non-finalized/quarantined state;
- client disconnect and Service crash at every upload transition never expose partial content as a snapshot;
- cross-owner snapshot lookup and Run binding denied without disclosing existence;
- finalized bytes cannot be modified by Host, another same-session process, or Worker;
- abandoned-upload cleanup and retention cannot release capacity before storage postconditions are independently verified.

Tests require deterministic fault injection and target-Windows native evidence. Mocked token APIs, synthetic evidence, or pure-Python protocol tests do not satisfy native gates.

## 8. Implementation sequence and explicit blockers

1. Review the existing single-file loader/source path end to end; retain the current .py/UTF-8/1 MiB contract and AST-only metadata extraction. Do not introduce package/archive support.
2. Review exact pipe ACL principals and token policy, including user SID, logon SID, AuthenticationId, TokenSessionId, token type/level, AppContainer rejection, and fail-stop reversion handling.
3. Reconcile the Run reservation handshake with the existing CreateRun PREPARED-only success contract and the REQUESTED-to-PROVISIONING lifecycle transition before implementation.
4. Complete storage threat review: Service-private directory ACLs, reparse-safe creation, volume identity, atomic publication, per-Run hard quota, aggregate cap, crash recovery, and Worker read-only projection.
5. Define durable transfer/snapshot records and transaction boundaries against the selected active schema; do not silently introduce v3 writes while v2 is active.
6. Implement pure state-machine and byte-stream tests first, without installing a Service or changing machine security.
7. Only after explicit user approval, prepare a separate target-Windows native verification plan for pipe/token behavior. Service installation, account/ACL changes, quota/VHD changes, and privileged/destructive operations require separate explicit approval.
8. Keep CreateRun, StartRun, CancelRun, ReleaseRun, Worker resume, and arbitrary algorithm execution disabled until every independent gate is verified.

## 9. Decisions still required

Unresolved: exact allowed client principals and DACL ACE set; whether control and data endpoints share a Service instance/security-descriptor template; token policy for elevation/restricted tokens/integrity/impersonation level; exact two-phase Run-reservation/data-pipe wire handshake; finite timeout/concurrency/rate/retention policy; whether snapshot storage has a dedicated quota-controlled volume; durable upload/snapshot schema and v2/v3 migration placement; user-facing consent, retention, and deletion policy.

No item above may be silently guessed during implementation.

## 10. Definition of done for this design

This design phase is complete only after the actual loader/source format is inventoried; token/pipe policy is reviewed against the accepted same-session threat model; source limits and storage accounting are tied to a real hard-quota design; upload state and snapshot publication/recovery are mapped to the selected durable schema; and adversarial tests/target-Windows evidence plans have explicit acceptance criteria.

Until then, native authentication, source ingress, immutable snapshots, and hard-storage enforcement remain NOT IMPLEMENTED / NOT VERIFIED. All mutating Service routes and arbitrary Worker execution remain disabled.
