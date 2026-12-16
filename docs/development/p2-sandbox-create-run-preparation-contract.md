# CreateRun Admission and Preparation Contract

**Status:** Design contract; no runtime behavior changed  
**Branch:** `work/p2-windows-sandbox`  
**Date:** 2026-12-17  
**Related documents:**
- `p2-sandbox-master-plan.md`
- `p2-sandbox-service-request-handling-contract.md`
- `p2-sandbox-service-startup-readiness-contract.md`
- `p2-sandbox-v2-writer-retirement-contract.md`
- `p2-native-evidence-provider-trust-boundary-review.md`

## 1. Purpose

Define the boundary between durably reserving a Run and truthfully reporting a successful `CreateRun` response. The existing protocol defines success as a fully prepared Run. A database reservation alone is not preparation.

This contract is design-only. It does not enable `CreateRun`, change protocol schemas, add a Service handler, provision resources, or authorize native operations.

## 2. Current implementation facts

The current pieces have deliberately different semantics:

- `SQLiteServiceStateStore.reserve_create_run()` validates a `CreateRun` request and atomically inserts the Run row, idempotency row, and initial transition-journal row.
- A newly reserved v2 Run starts in `REQUESTED`, with `recovery_required=1` and `expires_at_utc=NULL`.
- An idempotent replay with the same key, semantic request digest, and owner returns the existing Run record; a changed digest or owner raises `IdempotencyConflict`.
- The current protocol success validator accepts a `CreateRun` response only when `state=PREPARED`, `accepted_profile=standard-v1`, and `expires_at_utc` is a valid UTC timestamp.
- The read-only request router intentionally disables `CreateRun` and all other state-changing operations.

Therefore, the reservation record cannot be projected directly into a successful wire response. In particular, returning `PREPARED` for a `REQUESTED` row would violate the protocol's meaning and misrepresent resource/security state.

## 3. Normative invariants

1. **Reservation is not preparation.** A committed Run/idempotency row is an admission reservation only.
2. **No fabricated success.** The handler must never return the existing `CreateRun` success payload until the exact Run has reached `PREPARED` through the complete preparation contract.
3. **Authenticate before owner binding.** The owner identity must be derived from an independently authenticated peer context. A request field, connection UUID, nonce, or caller-supplied PID is not an identity source. The accepted owner is derived from the authenticated Windows user/logon-session context; this authenticates the session, not the exact Host executable.
4. **Idempotency is durable and semantic.** Same key + same canonical request + same authenticated owner resolves to the same Run. Same key with changed semantic input or owner returns `IDEMPOTENCY_CONFLICT`.
5. **No duplicate provisioning on retry.** A replay must inspect the durable Run and operation journal, then resume only from a separately authorized and verified recovery decision. It must not blindly repeat resource creation.
6. **Snapshot identity is exact.** The requested digest is bound to the authenticated Run reservation. The exact source bytes are transferred afterward through the accepted Run-bound T8.2-C1 data plane; the Service computes and verifies the digest before the Run can become PREPARED. A digest string by itself does not prove that bytes exist, are complete, or remain available.
7. **Intent precedes side effect.** Every future native resource side effect requires a durable, version-specific operation intent before the side effect.
8. **Preparation is evidence-gated.** Workspace ACL and hard quota, AppContainer identity/profile, Job policy and membership, IPC ownership, Worker suspended state, runtime integrity, and every other required preparation postcondition must be verified by an authenticated native authority.
9. **Expiry is explicit.** A successful response must contain a persisted, policy-derived expiry timestamp. The handler must not invent an expiry at response time or return a null expiry.
10. **Uncertainty preserves ownership.** A crash, timeout, lost response, uncertain commit, missing evidence, or conflicting observation leaves the Run recoverable/reviewable and capacity unavailable. It never implies successful preparation or safe cleanup.
11. **Version isolation is mandatory.** V2 admission uses only v2 APIs while schema v2 is active. V3 admission must use v3 action attempts, resource incarnations, and v3 lifecycle rules; archived v2 rows are not v3 actions.
12. **No fallback.** A schema, authentication, evidence, or preparation failure cannot switch stores, schemas, identities, or execution paths.

## 4. Required CreateRun flow

The future handler must implement the following logical stages. Each stage must have an explicit failure and retry policy.

### 4.1 Authenticate and authorize

- Authenticate the peer using the approved OS-backed trust boundary.
- Derive the stable owner identity from the authenticated session.
- Authorize that session owner for the requested registered profile and bounded source-ingress policy.
- Reject before any durable reservation if authentication or authorization fails.

The selected model authenticates an approved local user/logon-session client, not the genuine Host executable. Native transport/token/session enforcement is not implemented or verified and remains a hard blocker. A hostile same-user process may request only its own strictly bounded allocation; Service policy must prevent privilege escalation, cross-owner access, arbitrary paths/commands, and unbounded resource consumption.

### 4.2 Resolve the immutable request

- Validate the closed protocol request.
- Resolve `standard-v1` through a versioned profile registry.
- Validate `plugin_snapshot_sha256` as the expected digest and bind it to the authenticated owner and Run reservation. The source bytes are transferred after the durable reservation through the accepted T8.2-C1 Run-bound data plane; do not require a Service snapshot to exist before reservation, and never trust a client-supplied path or mutable Host-side reference.
- Compute/verify the canonical semantic request digest using the authenticated owner.
- Treat all client-supplied source as untrusted; reject missing, mutable, unbounded, or digest-mismatched material. The Service must copy accepted bytes into protected storage and calculate the digest itself.

### 4.3 Reserve idempotently

- In one database transaction, reserve the idempotency key and create the Run in `REQUESTED`.
- A retry with the same key/request/owner returns the same Run identity and inspects its current state.
- A retry with changed semantic input or owner returns `IDEMPOTENCY_CONFLICT`.
- Resolve uncertain transaction outcomes by reopening the selected Store and querying the durable key/Run identity. Never infer rollback from a lost response.

This stage is already modeled for schema v2 by `reserve_create_run()`. It is not a production request handler and does not establish a native security boundary.

### 4.4 Prepare resources

- Transition the Run to `PROVISIONING` through the selected schema's guarded lifecycle API.
- Persist each resource-operation/action intent before invoking its native operation.
- Before native resource preparation, receive the exact source bytes through the dedicated T8.2-C1 Run-bound Named Pipe data plane: one .py file, at most 1 MiB, sequential chunks of at most 64 KiB, one active transfer per Run, no resume, exact length and Service-computed SHA-256 verification, atomic publication, and Worker read-only access.
- Charge staging, partial, and final snapshot bytes to the same Run's hard quota and enforce the aggregate storage cap. If this cannot be independently proven, keep admission disabled.
- Provision only through the protected Service-owned resource factory.
- Collect authenticated, exact-resource postcondition evidence.
- On any failure or uncertainty, retain resource ownership and recovery requirements; do not mark the Run `PREPARED`.

No production resource factory, authenticated native evidence provider, verified SecurityGate, complete hard-storage enforcement, protected immutable source-ingress path, or native user/session transport currently exists. This stage is not implementable as a production path yet.

### 4.5 Commit preparation and respond

- Revalidate that all required preparation postconditions are VERIFIED and bound to the exact Service instance, Run, operation, and resource incarnation.
- Persist the policy-derived `expires_at_utc` and transition to `PREPARED` using one schema-specific transaction/CAS boundary.
- Only after that commit may the handler return the protocol's existing success payload: `run_id`, `state=PREPARED`, `expires_at_utc`, and `accepted_profile=standard-v1`.
- If the response is lost, a retry must return the already committed outcome only after re-reading and validating the same durable Run and preparation evidence.

The exact two-phase wire handshake needed to expose the Run ID for data-plane transfer without returning false CreateRun success, expiry policy, source snapshot retention policy, and v3 transaction shape require explicit design before implementation.

## 5. Retry and failure matrix

| Condition | Required behavior |
|---|---|
| New key, valid authenticated request | Reserve once; proceed to preparation only if all startup and native gates permit |
| Same key, same request, same owner; Run already PREPARED and evidence remains valid | Return the same prepared outcome |
| Same key, same request, same owner; Run REQUESTED/PROVISIONING | Reconcile durable intents and evidence; never repeat side effects blindly |
| Same key with changed request or owner | Return `IDEMPOTENCY_CONFLICT` |
| Authentication/authorization failure | Reject before reservation |
| Source transfer missing, incomplete, or digest-mismatched | Do not publish a snapshot or report PREPARED; retain/reconcile the Run reservation and partial-transfer ownership conservatively |
| Startup readiness DEGRADED/UNAVAILABLE | Keep mutation disabled; capacity remains UNKNOWN |
| Native operation outcome uncertain | Preserve unresolved ownership and require recovery review |
| Preparation incomplete | Do not return CreateRun success |
| Expiry missing or invalid | Do not return CreateRun success |
| Store commit outcome uncertain | Reopen and inspect durable state; do not assume success or rollback |

## 6. Required verification before enabling the route

### Pure Store and request-handler tests

- Atomic creation of Run + idempotency + initial transition journal.
- Same-key/same-request/same-owner replay returns the exact existing Run.
- Same-key/changed-request and same-key/changed-owner conflict.
- Concurrent duplicate requests produce one Run and one durable idempotency outcome.
- Crash/exception before commit leaves no partial reservation.
- Uncertain commit is resolved by reopen and durable lookup.
- Replay in REQUESTED/PROVISIONING never returns PREPARED and never repeats native side effects.
- PREPARED transition and expiry persistence are atomic and version-specific.
- Response is emitted only after the committed PREPARED record and required evidence are re-read.
- V2 and v3 paths cannot cross-read or cross-write lifecycle records.

### Independent security gates

The route remains disabled until all applicable gates are independently verified, including:

- protected Service identity and code/data integrity;
- authenticated user/logon-session transport and Service-derived owner authorization (not genuine Host executable identity);
- authenticated native evidence authority;
- immutable source snapshot custody and profile registry;
- Workspace ACL and complete hard-storage quotas;
- AppContainer token/profile and Job policy/membership;
- verified suspended Worker and runtime integrity;
- production Service transport, startup, and request handler;
- recovery and cleanup behavior under crash, timeout, and uncertain outcome.

Unit tests and synthetic providers cannot satisfy these native gates.

## 7. Explicit non-goals

This contract does not change the `CreateRun` response schema to accept `REQUESTED`, expose a reservation-only success response, enable the router operation, implement native provisioning, change schema v2/v3, introduce migration, or enable arbitrary user-algorithm execution.

## 8. Acceptance condition

The CreateRun route may be enabled only when the authenticated request is bound to an immutable source snapshot and registered profile, durable idempotency is atomic, every resource is prepared and independently verified, expiry is persisted, and the handler can truthfully return `PREPARED` after the durable commit. Until then, `CreateRun` remains disabled and the reservation API remains an internal persistence primitive.

### Verification clarification — post-commit response loss

A deterministic Store test may model the caller losing its response after the
transaction has successfully committed, then verify that reopening the Store
and retrying the same semantic request returns the existing reservation rather
than creating a duplicate. This validates idempotent replay for that specific
failure window.

It must not be described as proof of recovery from power loss, storage or
filesystem durability faults, or an ambiguous SQLite `COMMIT` error. Those
conditions require distinct fault-injection and target-platform evidence.


### Authentication-boundary decision alignment

The current accepted threat model authenticates a bounded local Windows
user/logon-session client, not the genuine WDS Host executable. A hostile
same-user process may request work only for its own owner/session and within
Service-enforced per-session and aggregate limits. This does not independently
prove a Host UI consent action.

All client-supplied algorithm source is untrusted. A future Service ingress
must copy bounded source bytes into Service-controlled immutable storage and
calculate/verify the digest itself; arbitrary client paths and mutable source
references are prohibited. See
`p2-sandbox-client-authentication-decision.md`.

Native user/session transport, immutable source ingress, per-session limits,
and all preparation/security gates remain unimplemented and unverified.


## 9. Run-bound source-transfer handshake — open protocol amendment

The current durable Store and accepted T8.2-C1 data plane create a sequencing requirement: reserve REQUESTED, transition to PROVISIONING, transfer the source over the separate Run-bound pipe, then continue preparation. The existing CreateRun wire contract still permits success only as PREPARED. The proposed protocol-v2 progress-frame solution is documented in `p2-sandbox-create-run-progress-handshake-proposal.md`.

This is a proposal only. The current protocol-v1 response schema remains unchanged. Do not return REQUESTED/PROVISIONING as CreateRun success, and do not implement a new reservation operation or progress frame until the wire handshake and retry/recovery semantics are accepted.
