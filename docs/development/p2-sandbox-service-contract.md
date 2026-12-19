# P2 — Windows Sandbox Service Security Contract

**Status:** Architecture contract accepted; implementation and native feasibility are not started  
**Accepted:** 2026-12-07  
**Scope:** A narrowly privileged Windows service proposed to provision and manage isolated user-algorithm Worker runs  
**Branch:** `work/p2-windows-sandbox`

## 1. Purpose and decision boundary

This document records the accepted architectural direction for a Windows Sandbox Service that may be needed to enforce hard, independent disk limits for untrusted algorithm Workers.

The Service is a **restricted privileged resource broker**, not a general-purpose command runner, system administration API, or plugin execution service.

Acceptance of this architecture does not establish that the design is feasible on every supported Windows edition, does not authorize implementation of privileged operations, and does not authorize installation, activation, or use of a production Service or Worker.

The hard workspace quota remains a mandatory production gate. Soft monitoring, periodic cleanup, or an unsandboxed fallback are not acceptable substitutes.

## 2. Security objectives

The proposed design must eventually demonstrate all of the following:

1. A hard, OS/filesystem-enforced storage limit for each independent Worker run.
2. A hard aggregate ceiling for all concurrent Worker storage.
3. Coverage of every Worker-writable location, including Workspace, TEMP, TMP, LOCALAPPDATA, working directories, runtime-generated files, and any other writable path.
4. Fail-closed behavior if any required hard limit or isolation control is unavailable.
5. No exposure of Service administrative tokens, credentials, or privileged resource handles to Host or Worker.
6. Reliable lifecycle cleanup and crash recovery without releasing resources while a Worker or descendant may still be using them.

The proposed candidate combines a dedicated fixed-capacity NTFS volume, a distinct Windows identity per run, and NTFS hard quotas per identity. This remains a candidate architecture, not a verified solution. Alternative designs may be reconsidered if native feasibility tests disprove any required property.

## 3. Component responsibilities

### 3.1 WDS Host

The Host may:

- Request creation of a run using a bounded, versioned request contract.
- Request start of a previously prepared run.
- Query a run's limited public status.
- Request cancellation.
- Request release after termination.

The Host must not receive:

- A privileged Service token or impersonation token.
- Worker account passwords or reusable credentials.
- Handles that permit arbitrary Volume, account, ACL, quota, or Service administration.
- Arbitrary filesystem paths or arbitrary executable/command selection authority.

The Host remains responsible for user consent, plugin snapshot identity, and application-level run orchestration. The Service must not independently authorize plugin source or bypass consent.

### 3.2 WDS Sandbox Service

The Service is the sole broker for the privileged resource operations explicitly approved in its implementation contract. It owns the internal run-resource mapping and lifecycle state.

The Service must use fixed, product-owned executable paths, fixed resource roots, strict input validation, bounded message sizes, and explicit per-operation authorization. Host-supplied values must never become arbitrary command lines, executable paths, account names, SIDs, ACLs, or Volume paths.

The Service must not execute PowerShell, Python, user scripts, plugin code, or arbitrary commands on behalf of the Host.

### 3.3 Worker

Each Worker:

- Runs in a separate OS process for one algorithm execution.
- Uses a distinct per-run Windows identity and an AppContainer boundary, if the combination passes native feasibility tests.
- Is assigned the approved Job Object restrictions before it is resumed.
- Can write only to storage explicitly provisioned for that run.
- Cannot access the Service management IPC endpoint or Service-owned private state.
- Receives no Service token, credential, or privileged handle.

No Worker reuse across independent algorithm runs is permitted.

## 4. Host-to-Service IPC contract

### 4.1 Candidate transport

The accepted transport direction is a local Windows Named Pipe with an explicit security descriptor and client authentication. The exact pipe name, DACL, authentication sequence, impersonation behavior, and network-access denial mechanism remain to be designed and verified.

The implementation must not assume that allowing the interactive user's SID proves that a request originated from the genuine WDS Host. Same-user processes may share that SID. Client identity and authorization must therefore be designed and tested explicitly.

The Worker must not be granted access to the management pipe. The Service must not blindly impersonate a client or continue privileged work under a client token after an authentication failure.

### 4.2 Allowed operations

The initial operation set is deliberately small:

| Operation | Purpose | Required constraints |
|---|---|---|
| `CreateRun` | Provision resources for one run | Bounded schema; Service chooses all identities, paths, quotas, and executable configuration |
| `StartRun` | Start a prepared Worker | Only a valid Service-owned prepared run may start |
| `GetRunStatus` | Return limited run state | No secrets, tokens, credentials, or privileged handles |
| `CancelRun` | Terminate a run | Service controls graceful/forced termination and verifies process-tree exit |
| `ReleaseRun` | Release resources | Allowed only after termination and descendant absence are confirmed |
| `GetServiceStatus` | Return health/capacity state | No privileged implementation details or sensitive identifiers |

All requests and responses require a versioned schema, strict field allowlists, bounded lengths/counts, validation of state transitions, and fail-closed handling of malformed, duplicate, truncated, oversized, or unknown messages.

### 4.3 Explicitly forbidden operations

The Service API must not provide:

- Arbitrary command, shell, PowerShell, Python, or executable execution.
- Arbitrary file read/write, copy, delete, or path-based operations.
- Host-selected account names, SIDs, passwords, ACL entries, or security descriptors.
- Host-selected Volume paths, mount points, VHD/VHDX paths, or arbitrary disk operations.
- Arbitrary quota values or unrestricted quota modification.
- Generic process creation or arbitrary process termination by PID.
- Access to the Service's own token, credentials, handles, or internal storage.
- A generic RPC method that dispatches arbitrary method names or arguments.

The Service must derive resource identities from its own validated run records, not trust a caller-supplied PID, SID, path, or resource identifier as authority.

## 5. Per-run resource record

The Service maintains an internal record for each run. Candidate fields include:

- Unpredictable Service-generated `run_id`.
- Service-generated Windows identity SID.
- AppContainer package SID.
- Service-generated workspace/storage identifier.
- Approved hard quota in bytes.
- Worker process identity and Job Object association.
- Approved plugin snapshot SHA-256.
- Current lifecycle state and timestamps needed for recovery.

This record is Service-owned. Host-visible status must expose only the minimum fields needed for orchestration. Secrets and privileged handles must never be serialized into Host responses or persisted in a Host-writable location.

The plugin snapshot hash is an identity/reference only; the Service does not replace the Host's consent and source-validation responsibilities.

## 6. Run lifecycle

The proposed state machine is:

1. **REQUESTED** — a request has been authenticated and schema-validated.
2. **PROVISIONING** — the Service creates the per-run identity and storage resources and configures required restrictions.
3. **PREPARED** — the Worker process is created suspended; all required identity, AppContainer, Job Object, filesystem, quota, and handle restrictions have been applied and independently checked.
4. **RUNNING** — the Service has resumed the Worker and supervises its lifecycle.
5. **TERMINATING** — cancellation or termination is in progress.
6. **CLEANUP_PENDING** — Worker and descendants must be confirmed exited before resource release.
7. **RELEASED** — all approved per-run resources have been safely released and verified.

Any failed or ambiguous provisioning step must prevent transition to PREPARED or RUNNING. A failed state transition must not trigger an unsandboxed fallback.

If process exit, descendant termination, mount state, resource ownership, or cleanup completion cannot be established, the Service must preserve the affected resources and record a recoverable failure. It must not delete or recycle resources merely because a timeout elapsed.

## 7. Privilege and installation principles

- The Service must run under a dedicated service identity, not automatically under LocalSystem.
- A service SID and restricted-service configuration should be evaluated.
- Only privileges proven necessary for the approved operations may be enabled.
- Host and Worker must never run under the Service identity.
- No Service credential or privileged token may be returned to Host or Worker.
- Installation requiring elevation must be explicit, transparent, documented, and separately approved by the user.
- No hidden elevation, privilege escalation, machine-wide policy weakening, or silent security configuration changes are allowed.
- If the required operations cannot be safely delegated to a narrowly scoped Service identity, the architecture must be redesigned or rejected.

The candidate account/SID model and trust-provisioning boundary are now specified in `p2-sandbox-service-identity-trust-provisioning-design.md`: LocalService plus a dedicated restricted service SID, own-process Service, protected Program Files image, and read-only ProgramData trust registry. This resolves the design candidate only. The exact account, service SID type, required privileges, logon rights, ACL behavior, provisioning/deprovisioning, and upgrade/uninstall behavior remain **unverified** and require native evidence before implementation is accepted.

## 8. Aggregate storage and quota requirements

The current candidate is:

- A dedicated fixed-capacity NTFS volume to impose a hard aggregate ceiling.
- A distinct Windows SID for each run.
- NTFS hard quota enforcement per SID on that volume.
- All Worker-writable paths redirected into or strictly confined to the provisioned storage boundary.

This design is not accepted as implemented or verified. In particular:

- A dynamic VHDX backing file may consume host-volume free space as it grows and must not be mistaken for a host-space reservation.
- A fixed-size VHDX reserves its capacity but has installation, free-space, lifecycle, and recovery costs.
- The Service must prevent concurrent provisioning from exceeding the approved aggregate capacity.
- The design must preserve a documented host/system free-space reserve or otherwise prove that Worker storage cannot exhaust the Host's required storage.
- The actual AppContainer LOCALAPPDATA path and all runtime-generated writable locations must be included in the storage coverage proof.
- Quota accounting semantics, ownership, enforcement state, and behavior at the limit must be tested on every supported Windows/filesystem configuration.

No per-run or aggregate hard quota is currently claimed as enforced.

## 9. Failure and recovery requirements

The Service must safely handle:

- Host termination or crash during provisioning, execution, cancellation, or release.
- Worker crash, forced termination, or unresponsive descendants.
- Service crash or system restart.
- Partial identity, Volume, mount, directory, quota, Job Object, or process creation.
- Duplicate, replayed, stale, malformed, or unauthorized IPC requests.
- Resource records that are missing, corrupt, inconsistent, or tampered with.
- Cleanup failures and uncertain resource ownership.

Recovery must be idempotent and conservative. It may release a resource only when the Service can prove that the resource belongs to WDS, is not active, and is safe to remove. Unknown or ambiguous resources must be preserved for diagnosis rather than deleted.

## 10. Required feasibility and acceptance gates

The architecture cannot be considered production-ready until all gates pass:

| Gate | Required evidence | Current status |
|---|---|---|
| Identity proof | A distinct per-run SID can be provisioned and used by a Worker in the intended AppContainer configuration | NOT TESTED |
| Process/token proof | Native test demonstrates correct token composition, restricted identity, and Job Object assignment before resume | NOT TESTED |
| Quota proof | NTFS hard quota positively blocks additional writes at the configured per-run limit | NOT TESTED |
| Aggregate storage proof | Concurrent runs cannot exceed the hard aggregate storage ceiling or consume the protected Host reserve | NOT TESTED |
| Storage coverage proof | Every Worker-writable path is covered; no writable escape path remains | NOT TESTED |
| IPC proof | Unauthorized same-user process, Worker, remote client, malformed messages, and replay attempts are rejected | NOT TESTED |
| Lifecycle proof | Cancellation, process-tree exit, Service/Host crash, restart, and cleanup are safely handled | NOT TESTED |
| Cross-version proof | Required evidence exists for each supported Windows edition/build and filesystem configuration | NOT TESTED |

A test passing on one Windows 10 Pro build is evidence only for that tested configuration. It does not establish general Windows 10/11 support.

## 11. Relationship to existing P2 gates

This contract does not change or waive any previously accepted P2 protection.

In particular:

- T1's Host/Worker process boundary remains required before user plugin code is imported or executed.
- T1.3-C evidence remains limited to the tested Windows 10 Pro build 19045 and disposable fixture; it is not proof that the real consent ledger is protected.
- The AppContainer Worker remains prohibited from accessing Host-owned private state.
- The hard workspace quota remains mandatory and unresolved.
- The production Worker must remain suspended/inactive until every mandatory security gate is complete and the user explicitly authorizes activation.
- No real Ledger ACL changes, production consent activation, production Worker launch, or privileged machine configuration changes are authorized by this document.

## 12. Accepted decisions

The user approved the following architectural decisions on 2026-12-07:

| ID | Accepted decision |
|---|---|
| SVC-01 | The Service owns the complete Worker resource lifecycle. |
| SVC-02 | Host communication uses a local, access-controlled IPC channel; Named Pipe is the accepted candidate transport. |
| SVC-03 | The Service exposes only fixed, bounded operations; no arbitrary commands, paths, or executables. |
| SVC-04 | Worker credentials, privileged tokens, and Service handles are never returned to Host. |
| SVC-05 | Worker cannot access the Service management IPC endpoint. |
| SVC-06 | Resources are not released until Worker and descendant termination are positively confirmed. |
| SVC-07 | The Service uses the least privilege that is proven sufficient; its identity and privilege set remain subject to feasibility review. |
| SVC-08 | Every operation is authenticated, validated, state-constrained, bounded, and fail-closed. |
| SVC-09 | The Service enforces an aggregate concurrency/resource ceiling. |
| SVC-10 | No unsandboxed fallback or soft-quota downgrade is allowed. |

These are architecture decisions, not implementation or verification claims.

## 13. IPC protocol design artifact

The versioned protocol and authorization design is recorded in
`p2-sandbox-service-ipc-contract.md`. It defines the provisional frame
format, exact operation registry and payloads, response schemas, error
taxonomy, sequencing, replay/idempotency behavior, lifecycle constraints,
and the public status boundary.

**Important unresolved gate:** the protocol document does not solve
authentication of the genuine Host against a hostile process running as the
same interactive user. A Named Pipe DACL, PID, process path, command line,
parent PID, or user-profile secret alone is not accepted as sufficient proof.
The same-user authentication design and native evidence remain mandatory
before any privileged Service implementation.

The next implementation slice, after review of the protocol contract, is a
pure-Python codec/schema/state-machine module with deterministic tests and no
Windows API calls. Native identity/AppContainer/Job Object and NTFS quota
feasibility remain separate gated experiments. No production Service
implementation or Worker activation is authorized by this design artifact.


## 14. Durable state and restart recovery

Durable run records, atomic idempotency reservation, transition journaling,
resource-operation intent journaling, and conservative Service restart
reconciliation are specified separately in
`p2-sandbox-service-persistence-recovery-contract.md`. The current
`CreateRunIdempotencyRegistry` and `RunLifecycle` remain in-memory protocol
models and are not production persistence.

A SQLite-backed pure-Python store may be implemented only as an explicit-
path library with deterministic tests. It must not select or secure the
production Service database location, perform native resource discovery or
cleanup, or claim that persisted records prove Windows resource state.


## 15. Service identity and provider trust provisioning

The proposed candidate for the previously unresolved identity/install boundary is documented in `p2-sandbox-service-identity-trust-provisioning-design.md`. It selects LocalService plus a dedicated restricted service SID for native feasibility testing, a protected Program Files Service image, and a read-only ProgramData provider registry provisioned only by an explicit elevated installer/administrative path.

This is a design candidate only. No SCM Service, installation, machine-wide ACL, provider key, trust registry, or CNG private key has been created. The user-facing Host authentication path remains a separate unresolved gate; the P4.2 PID-bound pipe prototype is not authentication.
