# P2 — CreateRun Progress and Snapshot Transfer Handshake Proposal

**Status:** Proposed protocol amendment; not yet accepted or implemented  
**Date:** 2026-12-17  
**Branch:** work/p2-windows-sandbox  
**Related:** p2-sandbox-service-ipc-contract.md, p2-sandbox-create-run-preparation-contract.md, p2-snapshot-data-plane-contract.md, p2-sandbox-session-auth-and-source-ingress-design.md

## 1. Problem

Three existing contracts must be satisfied simultaneously:

1. T8.2-C1 requires the Host to transfer the exact snapshot over a separate data-plane Named Pipe bound to an existing Service-generated Run.
2. The current Store creates a durable Run reservation in REQUESTED; the Run must then enter PROVISIONING through a guarded lifecycle transition before resource preparation.
3. The current management protocol defines CreateRun success only as PREPARED with a persisted expiry. A REQUESTED or PROVISIONING reservation must never be reported as successful CreateRun.

A synchronous request/response with only one terminal response cannot satisfy all three unless the Host can learn the Service-generated Run ID and start the separate data-plane transfer before the terminal response.

## 2. Proposed solution

Keep one logical CreateRun request, but add a non-terminal progress response in a new protocol version.

The Service:
1. authenticates and authorizes the local user/logon-session client;
2. validates the closed CreateRun request and resolves the fixed profile;
3. atomically reserves the Run/idempotency record in REQUESTED;
4. transitions REQUESTED to PROVISIONING through the selected schema's guarded lifecycle API;
5. emits a non-terminal SOURCE_TRANSFER_REQUIRED progress frame containing the Service-generated Run ID;
6. accepts the exact source bytes on the separate T8.2-C1 data-plane pipe, authenticating that pipe connection independently and binding it to the same owner tuple and Run;
7. verifies exact length and Service-computed SHA-256, atomically publishes the immutable snapshot, and verifies quota/read-only requirements;
8. continues the remaining preparation stages and commits PREPARED plus the policy-derived expiry;
9. emits the terminal CreateRun success response only after the durable PREPARED commit and required evidence re-read.

The progress frame is not a success response. It does not change the meaning of CreateRun success and must never be interpreted as permission to start a Worker.

## 3. Protocol versioning and frame shape

The existing protocol is closed-schema and accepts only response status ok/error. Adding progress to that response status is a wire-contract change. Do not silently add it to protocol v1. The proposal therefore requires a protocol version bump (v2) or an explicitly negotiated equivalent before implementation.

For protocol v2, the response status enum becomes:
- ok: terminal successful response;
- error: terminal failed response;
- progress: non-terminal progress event, permitted only for CreateRun.

A CreateRun progress payload has exactly:
- stage: the fixed enum SOURCE_TRANSFER_REQUIRED;
- run_id: the Service-generated Run UUID.

It contains no path, pipe name, filename, token, capability secret, SID, handle, quota value, or arbitrary resource setting. The dedicated data-plane endpoint is a fixed Service-owned local endpoint defined by the versioned client configuration; possession or knowledge of its name is not authentication.

The progress frame echoes the active connection ID, request sequence, and request ID. It does not consume another request sequence. The client must keep the CreateRun request pending until it receives exactly one terminal ok/error response or the connection is lost.

No progress frame is defined for other operations. Unknown progress stages, progress for another operation, duplicate terminal responses, and out-of-order frames invalidate the control session.

## 4. Data-plane binding

The data-plane connection independently:
- rejects remote clients;
- performs the same OS-backed user/logon-session token authentication and owner derivation;
- rejects Worker/AppContainer clients;
- checks that the Run exists, is PROVISIONING, and belongs to the authenticated owner tuple;
- enforces one active transfer per Run;
- accepts the C1 transfer header containing the opaque Run ID and declared source length, followed by sequential chunks;
- enforces a maximum total source size of 1 MiB and maximum chunk size of 64 KiB;
- rejects zero/oversized length, excess bytes, early EOF, duplicate/out-of-order chunks, and malformed framing;
- computes SHA-256 inside the Service and compares it with the digest already bound to the Run;
- publishes only after exact length and digest verification;
- charges staging, partial, and final bytes to the same Run's hard quota and the machine-wide aggregate storage cap.

The Run ID and request ID are correlation identifiers, not credentials. The data-plane connection must not inherit authority merely because the control connection emitted a progress frame.

## 5. Retry, duplicate, and disconnect semantics

### 5.1 Same idempotency key

A retry with the same idempotency key, semantic request digest, and authenticated owner resolves to the same Run. It must not create another Run or repeat an already committed native side effect.

- If the Run is PREPARED and evidence remains valid, return the same terminal PREPARED outcome after revalidation.
- If the Run is PROVISIONING and no transfer is active, issue a fresh SOURCE_TRANSFER_REQUIRED progress frame for the same Run and allow a new transfer from byte zero only after the prior partial transfer is proven aborted or quarantined.
- If a transfer is active, reject the duplicate request with a bounded retryable RUN_IN_PROGRESS error; do not start a second transfer.
- If transfer publication or any native operation has an uncertain outcome, do not restart it blindly. Reconcile the durable journal and native evidence first.
- If the Run requires operator review or is quarantined, do not issue another upload authorization.

### 5.2 Data-pipe disconnect

A data-pipe disconnect, timeout, malformed chunk, or digest mismatch never creates a usable snapshot. The partial transfer is aborted. Cleanup occurs only when ownership and absence of active writers are proven; otherwise the partial is retained as cleanup-pending/quarantined and capacity remains charged.

A retry starts at byte zero. No append, offset resume, or partial-file reuse is permitted.

### 5.3 Control-pipe disconnect

The data-plane connection is independently authenticated and bound to the Run. Loss of the control connection does not authorize the data-plane client to exceed the existing transfer policy. The Service may allow an already-authenticated bounded transfer to finish; if it does, the Run remains non-successful until preparation completes and the terminal response is recoverable through an idempotent retry.

The exact policy must be frozen before implementation. In either case, a control disconnect never releases capacity, deletes uncertain artifacts, or changes the Run to PREPARED.

## 6. Failure semantics

- Authentication or authorization failure: reject before reservation.
- Reservation failure: no Run is created unless durable inspection proves the commit occurred.
- REQUESTED-to-PROVISIONING transition failure: no data pipe transfer is accepted.
- Source length, framing, or digest failure: no snapshot is published; preserve or safely abort partial state.
- Hard quota or aggregate-capacity unavailable/unknown: no transfer is accepted.
- Snapshot publication, ACL, flush, or commit uncertainty: retain ownership and require recovery review; do not report PREPARED.
- Later resource preparation failure: preserve ambiguous resources and keep the Run non-PREPARED.
- Lost terminal response after PREPARED commit: same-key retry re-reads the exact durable Run and evidence, then returns the existing PREPARED outcome.

## 7. Required state and journal ordering

The minimum ordering is:

1. durable idempotency + Run reservation (REQUESTED);
2. guarded Run transition to PROVISIONING;
3. durable transfer intent bound to Run, owner tuple, expected digest, and quota reservation;
4. partial transfer state and monotonically increasing chunk sequence/byte count;
5. source flush/close and independent exact length/hash verification;
6. atomic snapshot publication and storage-object identity capture;
7. durable snapshot-finalized event and transfer completion;
8. subsequent resource intents/effects/evidence;
9. atomic PREPARED + expiry commit;
10. terminal success response.

No database state may claim snapshot-finalized before the published object is verified. No response may claim PREPARED before step 9. The upload journal must be reconciled with the selected active schema; schema v2 is active and schema v3 remains isolated. This proposal does not authorize v2-to-v3 migration or new v3 writes.

## 8. Required tests before implementation

Pure protocol/state tests:
- v1 clients reject v2 progress frames and v2 negotiation is explicit;
- progress is accepted only for CreateRun and only at SOURCE_TRANSFER_REQUIRED;
- progress echoes the active request/connection/sequence and does not advance request sequencing;
- exactly one terminal response follows progress;
- no REQUESTED/PROVISIONING state is projected as CreateRun success;
- same-key retries reuse the same Run and never create a second active transfer;
- changed semantic request or owner conflicts;
- duplicate active transfer is rejected;
- interrupted transfer retries from byte zero only after safe reconciliation;
- uncertain commit and publication preserve ownership and capacity;
- lost terminal response after PREPARED commit replays the same outcome.

Target-Windows tests:
- independent control/data pipe token authentication;
- same-user non-Host client is confined to its own owner tuple and limits;
- separate logon session and Worker/AppContainer are rejected;
- remote pipe clients are rejected;
- hard per-Run and aggregate quota include every staging/partial/final byte;
- atomic publication and Worker read-only access are independently observed;
- crash/restart at every journal boundary does not expose a partial snapshot or falsely free capacity.

## 9. Open decision

This is a proposal, not an accepted protocol change. Before implementation, review whether the protocol-v2 progress frame is preferable to a separate explicit reservation operation. Do not implement both. The selected mechanism must preserve the existing CreateRun PREPARED-only success meaning, the T8.2-C1 Run-bound transfer, durable idempotency, and fail-closed recovery.

Until the wire handshake and its recovery semantics are accepted and verified, CreateRun and all mutating Service routes remain disabled.
