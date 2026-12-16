# P2 — Windows Sandbox Service IPC Protocol and Authorization Contract

**Status:** Design proposal; not an implementation or authorization to install/run a privileged service  
**Branch:** `work/p2-windows-sandbox`  
**Parent:** `p2-sandbox-service-contract.md`  
**Purpose:** Define a bounded, versioned Host-to-Service protocol while keeping client authentication and privileged-operation feasibility as explicit release gates.

> This contract specifies message shape and protocol behavior only. It does not establish that a same-user Host process can be authenticated securely, that a Named Pipe is correctly protected, or that any Service operation is safe to implement. No Service, account, pipe, volume, quota, ACL, or machine configuration is created by this document.

---

## 1. Security invariants

1. The Service is a restricted resource broker, never a general command runner.
2. Host input cannot select executable paths, commands, account names, SIDs, ACLs, security descriptors, volumes, mount points, arbitrary filesystem paths, PIDs, or arbitrary quota values.
3. The Service generates and owns every authoritative run identifier and resource mapping.
4. A valid message is not an authenticated or authorized request. Transport authentication, client authorization, schema validation, and lifecycle authorization are separate checks.
5. No privileged operation is dispatched until all four checks succeed.
6. A malformed, truncated, oversized, duplicated, stale, unauthenticated, unauthorized, or state-invalid request fails closed.
7. The Worker never connects to or receives access to the management endpoint.
8. No operation releases resources while process-tree exit or resource ownership is uncertain.
9. Unknown protocol versions and unknown fields are rejected; there is no permissive compatibility fallback.
10. No soft-quota or unsandboxed fallback is permitted.

## 2. Transport framing

### 2.1 Candidate transport

The parent contract selects a local Windows Named Pipe as the candidate Host-to-Service transport. The pipe name, DACL, client authentication, remote-client denial, impersonation policy, and same-user hostile-process defense are not yet verified.

The protocol below is transport-independent. A future implementation must not treat possession of a pipe handle as sufficient authorization.

### 2.2 Frame format

Each frame is:

- Four-byte unsigned big-endian payload length.
- Exactly that many payload bytes.
- Payload is strict UTF-8 JSON.
- Initial maximum payload size: **65,536 bytes**.
- Zero-length frames and frames larger than the maximum are rejected before JSON parsing.
- A receiver reads exactly the declared number of bytes; partial reads are accumulated under a bounded deadline.
- EOF before the full frame, extra bytes interpreted as a separate frame, invalid UTF-8, duplicate JSON keys, non-finite numbers, and trailing non-whitespace JSON data are protocol failures.
- JSON nesting depth, string length, array length, and integer magnitude must also be bounded by implementation constants. These constants must be frozen with tests before deployment.

The 64 KiB limit is a provisional control-plane ceiling, not a measured production value. Service requests must contain identifiers and bounded metadata only; they must never carry plugin source, arbitrary file contents, credentials, tokens, or security descriptors.

### 2.3 Connection lifecycle

A connection is a single authenticated protocol session. A connection must not be reused after framing, authentication, sequencing, or schema failure.

The Service may accept a connection only after transport-level checks and the separately approved client-authentication procedure succeed. Until that procedure is designed and natively verified, the Service must reject all privileged requests.

## 3. Protocol version 1 envelope

All request objects have exactly these top-level fields:

| Field | Type | Rule |
|---|---|---|
| `protocol_version` | integer | Must equal `1` |
| `connection_id` | UUID string | Service-issued for the authenticated connection |
| `sequence` | positive integer | Starts at 1; increases by exactly 1 per request on that connection |
| `request_id` | UUIDv4 string | Unique per request |
| `operation` | enum string | One exact operation from section 4 |
| `run_id` | UUID string or null | Null only for operations that create or query service status |
| `payload` | object | Exact operation-specific schema; unknown keys rejected |

The Service must not accept a caller-selected `connection_id`. It is issued by the Service only after connection authentication and handshake completion.

All response objects have exactly these top-level fields:

| Field | Type | Rule |
|---|---|---|
| `protocol_version` | integer | Must equal `1` |
| `connection_id` | UUID string | Must match the active connection |
| `sequence` | positive integer | Echoes the corresponding request sequence |
| `request_id` | UUIDv4 string | Echoes the request identifier |
| `status` | enum string | `ok` or `error` |
| `payload` | object | Exact operation-specific response schema |
| `error` | object or null | Required null on success; required structured error on failure |

Responses are correlated by both `connection_id` and `request_id`. A response with a mismatched identifier or sequence invalidates the session.

## 4. Operation registry and exact payloads

No generic method name, operation alias, reflection, dynamic dispatch, or caller-selected handler is permitted.

### 4.1 `CreateRun`

Request:
- `payload.requested_profile`: fixed enum selected from a Service-owned allowlist; initially only `"standard-v1"`.
- `payload.plugin_snapshot_sha256`: exactly 64 lowercase hexadecimal characters.
- `payload.idempotency_key`: UUIDv4 string.

The request must not contain a path, executable, account, SID, quota, volume, mount point, ACL, environment block, command line, or arbitrary resource limit.

Success response:
- `payload.run_id`: Service-generated UUID.
- `payload.state`: exactly `"PREPARED"` only after every required resource and native gate has been applied and read back.
- `payload.expires_at_utc`: Service-generated UTC timestamp after which an unused prepared run may be conservatively reclaimed.
- `payload.accepted_profile`: fixed enum.

A partial or uncertain provisioning result must not return `PREPARED`. It returns a failure and retains ambiguous resources for recovery.

### 4.2 `StartRun`

Request:
- Empty payload object.

Success response:
- `payload.run_id`: exact Service-owned run identifier.
- `payload.state`: exactly `"RUNNING"` after the Service has independently confirmed all pre-resume gates and successful resume.

The Service must reject start unless the run is in `PREPARED`, its immutable configuration is intact, its process is the Service-created suspended Worker, and every mandatory security gate has a current positive read-back result. A caller cannot provide a PID or process handle.

### 4.3 `GetRunStatus`

Request:
- Empty payload object.

Success response:
- `payload.run_id`: Service-owned identifier.
- `payload.state`: one of `REQUESTED`, `PROVISIONING`, `PREPARED`, `RUNNING`, `TERMINATING`, `CLEANUP_PENDING`, `RELEASED`, `FAILED`.
- `payload.failure_code`: bounded public error code or null.
- `payload.created_at_utc`: UTC timestamp.
- `payload.updated_at_utc`: UTC timestamp.

Do not expose SIDs, account names, paths, tokens, handles, command lines, raw security descriptors, internal process identifiers, or Service-private diagnostics.

### 4.4 `CancelRun`

Request:
- `payload.reason`: fixed enum `"user_request"`, `"deadline"`, or `"host_shutdown"`.

Success response:
- `payload.run_id`: Service-owned identifier.
- `payload.state`: `"TERMINATING"` or `"CLEANUP_PENDING"`; never claim `"RELEASED"` until cleanup is complete.

Cancellation is idempotent. Repeated cancellation requests for a run already terminating must not start competing termination flows.

### 4.5 `ReleaseRun`

Request:
- Empty payload object.

Success response:
- `payload.run_id`: Service-owned identifier.
- `payload.state`: exactly `"RELEASED"` only after Worker and descendant exit, handle closure, and resource cleanup are positively confirmed.

Release is idempotent for an already released run. It is rejected while the Worker or any descendant may still be alive, while a process handle is retained for recovery, or while any resource ownership/cleanup state is ambiguous.

### 4.6 `GetServiceStatus`

Request:
- Empty payload object.
- `run_id` must be null.

Success response:
- `payload.service_state`: fixed enum `"READY"`, `"DEGRADED"`, or `"UNAVAILABLE"`.
- `payload.capacity_state`: fixed enum `"AVAILABLE"`, `"AT_LIMIT"`, or `"UNKNOWN"`.
- `payload.protocol_version`: integer `1`.

No machine paths, account identifiers, free-space details, privilege lists, or internal resource mappings are exposed.

## 5. Error taxonomy

Every error object has exactly:

- `code`: fixed enum.
- `retryable`: boolean.
- `message`: bounded, non-sensitive diagnostic string.

Initial error codes:

| Code | Meaning | Retry guidance |
|---|---|---|
| `PROTOCOL_VERSION_UNSUPPORTED` | Version is not supported | No retry without compatible client |
| `PROTOCOL_INVALID_FRAME` | Framing or JSON invalid | Close connection; do not retry same frame |
| `PROTOCOL_SCHEMA_INVALID` | Missing, extra, or invalid field | Correct client; do not retry unchanged |
| `PROTOCOL_SEQUENCE_INVALID` | Sequence gap, replay, or mismatch | Close connection |
| `AUTHENTICATION_FAILED` | Client authentication failed | No privileged retry on same connection |
| `AUTHORIZATION_DENIED` | Authenticated client lacks operation authority | No retry absent policy change |
| `RUN_NOT_FOUND` | Run is not owned by this Service | Do not disclose whether another tenant's run exists |
| `RUN_STATE_INVALID` | Operation is invalid in current state | Query status and follow allowed transition |
| `IDEMPOTENCY_CONFLICT` | Same idempotency key reused with different request | Client defect; do not retry unchanged |
| `RESOURCE_LIMIT_REACHED` | Approved capacity unavailable | Retry only after capacity changes |
| `SECURITY_GATE_UNVERIFIED` | Required native gate is not positively verified | Fail closed; no downgrade |
| `PROVISIONING_FAILED` | Resource preparation failed | Service retains ambiguous ownership for recovery |
| `TERMINATION_UNCONFIRMED` | Process-tree exit is not proven | Preserve resources; do not release |
| `CLEANUP_INCOMPLETE` | One or more resources remain owned | Recovery required; do not recycle |
| `SERVICE_UNAVAILABLE` | Service cannot safely process requests | Retry only after health recovery |
| `INTERNAL_ERROR` | Unexpected failure | No sensitive details; Service logs correlation internally |

Raw exception text, filesystem paths, SIDs, account names, security descriptors, tokens, and handle values must never be returned to Host.

## 6. Sequencing, replay, and idempotency

1. The Service issues a fresh unpredictable `connection_id` after successful authentication.
2. The first request on a connection has sequence 1. Every subsequent request must increment by exactly one.
3. Duplicate, lower, skipped, or out-of-order sequence values invalidate the connection.
4. `request_id` must be unique within the connection. Reuse is a protocol failure.
5. Mutating operations (`CreateRun`, `StartRun`, `CancelRun`, `ReleaseRun`) require an idempotency key or a state transition that is intrinsically idempotent.
6. For `CreateRun`, the Service stores the idempotency key and a canonical digest of the validated request. Reuse with the same digest returns the original outcome; reuse with a different digest returns `IDEMPOTENCY_CONFLICT`.
7. `StartRun`, `CancelRun`, and `ReleaseRun` are state-idempotent: retries return the current authoritative state and never launch a second process, start a second termination flow, or double-release resources.
8. Idempotency records must survive Service restart for at least as long as their corresponding run/resource records can survive. If persistence cannot be trusted after restart, the Service must mark affected runs for conservative recovery rather than reconstructing success.
9. No caller-supplied timestamp, sequence reset, or request replay can override Service-owned state.

## 7. Authorization model — authenticated user/session client

The accepted current threat posture is defined in `p2-ipc-threat-model.md` and
`p2-sandbox-client-authentication-decision.md): the Service authenticates an
approved local Windows user/logon-session client, not the exact WDS Host
executable. A same-user non-Host process may request only its own strictly
bounded sandbox allocation. The Service must remain safe if such a process
invokes the interface.

A Named Pipe DACL and token check authenticate a Windows security context; they
do not prove which executable is connected. PID, image path, command line,
parent PID, client-supplied hash, user-scoped DPAPI material, and a client-known
nonce are not accepted as proof of the Host binary.

Before privileged Service implementation, native design and tests must
establish:

- Service-created Named Pipe with an explicit reviewed DACL and remote-client rejection.
- Successful client-token impersonation and inspection; any failure immediately rejects the request.
- Intended user/logon-session binding, Worker/AppContainer client rejection, and guaranteed revert to the Service identity before privileged work.
- Pipe squatting, endpoint substitution, handle-transfer, reconnect, replay, and Service-instance behavior.
- Per-operation authorization, Service-derived owner binding, no cross-owner Run enumeration, and per-session plus aggregate rate/capacity/storage limits.
- Authorization revocation on disconnect, logoff, session change, and Service restart.

Do not treat this as authentication of the genuine Host executable. If the
product requires that stronger property, stop for a separate trust-boundary
review; the current accepted model does not provide it.

Until the native user/session transport and authorization gates pass, the
Service must not perform privileged provisioning, start, cancellation, or
release operations. Protocol conformance tests with a fake transport do not
satisfy this gate.

## 8. Lifecycle authorization matrix

| Operation | Required Service-owned state | Additional authorization |
|---|---|---|
| `CreateRun` | Capacity available; Service healthy | Authenticated user/session client; Service-derived owner; bounded immutable source ingress; approved profile |
| `StartRun` | `PREPARED` | Same authenticated owner/session; every mandatory native gate positively read back |
| `GetRunStatus` | Run exists and belongs to authenticated session owner | Same owner/session; no cross-owner enumeration |
| `CancelRun` | Run exists and is not `RELEASED` | Same authenticated owner/session; Run ownership verified |
| `ReleaseRun` | `CLEANUP_PENDING` or already `RELEASED` | Same authenticated owner/session; process-tree exit and resource cleanup confirmed |
| `GetServiceStatus` | Service running | Authenticated user/session client; bounded public status only |

Host UI consent remains a Host UX boundary and is not independently authenticated by the Service under this threat model. The Service must treat all client input as untrusted, enforce its own resource policy, and must not accept a caller-supplied consent assertion as proof of consent.

## 9. State transition constraints

Allowed forward transitions:

- `REQUESTED → PROVISIONING`
- `PROVISIONING → PREPARED`
- `PREPARED → RUNNING`
- `RUNNING → TERMINATING`
- `PREPARED → TERMINATING`
- `TERMINATING → CLEANUP_PENDING`
- `CLEANUP_PENDING → RELEASED`

Any state may transition to `FAILED` only with a recorded failure reason and conservative resource retention. A failed or ambiguous transition must never be interpreted as success.

Additional rules:

- `PREPARED` means every required resource and security gate was successfully applied and read back; it is not merely "process created".
- `RUNNING` means the Service itself performed the authorized resume and confirmed the transition.
- `RELEASED` means no Worker/descendant can still use the resources and every owned resource has been closed or safely removed.
- A timeout does not prove process exit or cleanup.
- A Service restart must reconcile durable records against actual OS state before accepting new work.
- Unknown or inconsistent records are quarantined for recovery; they are never automatically deleted or recycled.

## 10. Logging and privacy

Service logs may include request IDs, run IDs, operation names, state transitions, fixed error codes, timestamps, and bounded diagnostic categories.

Logs must not include plugin source, user file contents, credentials, tokens, full SIDs, raw security descriptors, or arbitrary Host-provided strings. Any diagnostic string must be length-limited and sanitized. Private identifiers must not be copied into committed repository evidence.

## 11. Required conformance tests

Before any native Service work, a pure protocol implementation must test:

- Exact request/response field allowlists and types for every operation.
- Unknown operation, unknown field, wrong version, nullability, and enum rejection.
- Strict UTF-8, duplicate JSON key, non-finite number, invalid JSON, trailing data, zero-length and oversized frame rejection.
- Partial prefix/body reads, EOF mid-frame, broken pipe, and write failure.
- Sequence gap, replay, duplicate request ID, connection mismatch, and response correlation.
- Idempotent CreateRun retry and idempotency conflict.
- Repeated StartRun, CancelRun, and ReleaseRun without duplicate side effects.
- Every allowed and forbidden lifecycle transition.
- Recovery behavior for Service restart and ambiguous resource cleanup.
- No generic dispatch, path-taking operation, PID-taking operation, or caller-controlled security/resource configuration.

These tests establish protocol behavior only. They do not establish Named Pipe DACL correctness, client authentication, same-user isolation, privilege safety, quota enforcement, or Service lifecycle security.

## 12. Explicitly out of scope for this artifact

- Service executable or installer.
- Service account creation, privileges, or service SID configuration.
- Named Pipe creation, DACL installation, client impersonation, or native authentication.
- VHD/VHDX, volume, NTFS quota, account, ACL, or filesystem mutation.
- Production Workspace Provider.
- Worker creation, resume, plugin source import, or arbitrary code execution.
- Real consent-ledger changes or production private-state access.

## 13. Acceptance and implementation status

The pure-Python first implementation slice is now present:

- `src/wds_optimizer/algorithm_api/sandbox/service_ipc.py` contains bounded
  length-prefixed UTF-8 JSON framing, duplicate-key and non-finite rejection,
  structural JSON limits, closed request/response schemas for all six
  operations, response correlation, per-connection sequence/replay checks,
  and the run lifecycle transition guard.
- `CreateRunIdempotencyRegistry` models same-key/same-request retry and
  same-key/different-request conflict behavior under a process-local lock.
- `tests/test_algorithm_api_sandbox_service_ipc.py` covers the codec,
  schemas, session sequencing, lifecycle transitions, and idempotency rules.

**Important implementation limits:**

- The idempotency registry is in-memory only. It does not survive process
  restart and is not acceptable as the production Service persistence layer.
  Production must atomically persist idempotency records with authoritative
  run/resource records and reconcile those records against actual OS state.
- The session object assumes authentication has already succeeded. It does
  not authenticate the Host, protect a Named Pipe, prevent pipe squatting,
  or establish same-user process isolation.
- The lifecycle model is an in-memory transition guard only. It does not own
  processes/resources, verify process exit, perform cleanup, or establish
  that a native security gate has passed.
- The frame codec validates JSON structure and framing. Callers must invoke
  the operation-specific schema validators; successful decoding alone is not
  an authorized request.

**Verification status:** code and deterministic tests are committed; target
Windows execution is pending. No test result is claimed yet. This pure-Python
slice makes no Windows API calls and does not authorize Service installation,
privileged operations, quota experiments, Workspace provisioning, Worker
resume, or arbitrary user-source execution.

The same-user Host authentication model remains a separate blocking design
gate and must not be hidden behind a mock.


## 8. Proposed CreateRun progress handshake — NOT ADOPTED

The current protocol-v1 contract remains unchanged: response status is still `ok` or `error`, and CreateRun success still means PREPARED. A proposal for a protocol-v2 non-terminal SOURCE_TRANSFER_REQUIRED progress frame is documented in `p2-sandbox-create-run-progress-handshake-proposal.md`.

This proposal exists to reconcile the Run-bound T8.2-C1 data plane with the durable REQUESTED reservation and PREPARED-only success response. It is not an implementation instruction or an accepted protocol amendment. Do not add a progress status to protocol v1, return REQUESTED as CreateRun success, or implement a second reservation operation until the handshake choice and versioning are explicitly reviewed.
