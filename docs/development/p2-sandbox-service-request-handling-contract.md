# Service Request Handling and Startup Orchestration Contract

**Status:** Read-only router derives GetServiceStatus from a fresh version-specific startup assessment; no production Service activation  
**Branch:** `work/p2-windows-sandbox`  
**Date:** 2026-12-17  
**Related documents:**
- `p2-sandbox-master-plan.md`
- `p2-sandbox-service-store-version-dispatch-contract.md`
- `p2-sandbox-v2-writer-retirement-contract.md`
- `p2-native-evidence-provider-trust-boundary-review.md`
- `p2-sandbox-create-run-preparation-contract.md`

## 1. Purpose and boundary

Define how a future Windows Service request handler composes the existing control-protocol codec, read-only schema inspector, version-specific persistence stack, startup recovery review, and one-run execution coordinator.

This document is a design contract only. It does not create a Windows Service, named-pipe server, authenticated client session, production request handler, native evidence provider, or executable Worker path. The current Service protocol module remains a pure codec/state model. The dispatcher selects persistence; it does not authenticate a caller or authorize OS operations.

## 2. Existing components and their limits

| Component | Existing responsibility | Explicit non-responsibility |
|---|---|---|
| `service_ipc.py` | Bounded framed JSON, closed request/response schemas, connection sequencing and replay checks, in-memory protocol lifecycle helpers | OS transport, peer authentication, durable idempotency, Service server |
| `service_store_dispatch.py` | Read-only database inspection and typed v2/v3 store selection | Request routing, client authentication, migration, Service activation |
| V2 store | Existing durable Run/idempotency/transition and legacy operation journal | v3 action journal semantics |
| V3 production store/verifier | Full-Service v3 persistence and semantic journal verification | Native resource truth or arbitrary Worker execution |
| V3 startup review | One-snapshot recovery classification and post-snapshot evidence review | Mutating recovery, cleanup, process termination, Worker resume |
| V3 lifecycle controller | Transactionally guarded v3 terminal lifecycle transitions | Native cleanup or proof that OS resources are gone |
| `SandboxRunCoordinator` | Injected one-run orchestration with mandatory SecurityGate and Supervisor ownership | Production resource factory or a verified SecurityGate |

The protocol's in-memory idempotency registry and lifecycle model are test/model helpers. They must not be used as substitutes for durable Store transactions.

## 3. Required process architecture

The future Service process must own the following layers in this order:

1. **Transport acceptor** — accepts a connection using a separately approved Windows IPC transport.
2. **Peer authenticator and authorizer** — derives peer identity from an OS-authenticated mechanism and applies the explicit Host trust policy. A connection UUID, nonce, PID, image path, command line, parent PID, user-SID-only ACL, or user-readable secret is not sufficient to distinguish a hostile same-user process.
3. **Protocol session** — decodes bounded frames, validates exact schemas, enforces connection ID/sequence/request ID rules, and closes invalid or replaying sessions.
4. **Startup gate** — completes schema inspection and version-specific startup recovery before the Service reports READY or accepts operations requiring recovered capacity.
5. **Request router** — dispatches each validated operation to a closed, version-specific handler. It never uses method probing or fallback.
6. **Persistence transaction boundary** — owns durable idempotency, Run state, action intent, and lifecycle changes using the selected Store's explicit API.
7. **Native operation authority** — a separate protected component that may perform OS resource operations only after its identity, evidence, and enforcement gates are independently established.
8. **Run execution owner** — composes the validated request, resource factory, suspended Worker factory, mandatory SecurityGate, Evaluator RPC, Supervisor, and single-reader Host dispatcher.

No layer may silently assume the responsibility of another. In particular, successful protocol validation is not authentication; store selection is not authorization; journal completeness is not native-state proof.

## 4. Startup sequence and readiness

The Service must not report READY until all required steps succeed:

1. Establish and verify the protected Service process identity, executable/dependency integrity, and private data-directory ACLs.
2. Establish the authenticated transport listener and peer-identity policy. If same-user Host authentication is not solved, operations requiring a trusted Host must remain unavailable.
3. Call `inspect_service_database()` before constructing a Store.
4. Call `open_service_store()` and retain exactly one typed selection for the Service lifetime. Do not construct both stores or fall back after an error.
5. For v2, run only the existing v2 recovery path and report its limitations honestly.
6. For v3, run `review_v3_startup_recovery()` using the selected v3 Store and verifier. Preserve the aggregate single-snapshot read model; evidence-provider calls happen after the database snapshot closes.
7. If any journal is invalid, quarantine is unresolved, evidence is ambiguous, or recovery review requires operator action, report DEGRADED/UNAVAILABLE and keep capacity UNKNOWN. Do not auto-clean, terminate, resume, release, or reuse capacity.
8. Only after all mandatory startup gates pass may the Service advertise the specific capabilities actually verified.

A missing database may still be initialized as v2 by the existing dispatcher. This is not permission to activate a production Service or execute user code.

## 5. Request routing contract

Every request must pass protocol validation, authenticated-peer authorization, connection sequencing, and operation-specific authorization before reaching persistence.

| Protocol operation | Required routing | Current safe status |
|---|---|---|
| `GetServiceStatus` | Recompute version-specific startup assessment from the exact selected Store and return only service readiness, capacity, and protocol version | Implemented as a read-only in-process projection; native gates remain UNVERIFIED and capacity UNKNOWN |
| `GetRunStatus` | Query the selected version's Run record; never mix v2 and v3 journal models | Read-only implementation may be added with exact DTO mapping |
| `CreateRun` | Durable idempotency reservation and Run creation must be atomic; bind the request to an immutable source snapshot and registered profile; do not claim PREPARED until resource preparation and all mandatory gates succeed | Disabled for production execution until native gates and orchestration are verified |
| `StartRun` | Require exact Run ownership/state, one-time authorization, suspended Worker, verified Job membership/limits, verified runtime and all SecurityGate evidence before resume | Disabled; no production SecurityGate |
| `CancelRun` | Route cancellation through the authoritative Supervisor; wait for confirmed process-tree exit before cleanup or terminal state | Disabled until Service-owned execution and Supervisor lifecycle are integrated |
| `ReleaseRun` | v2 path uses only v2 lifecycle APIs; v3 path uses only `SQLiteProductionV3RunLifecycleController`; resource closure and unresolved quarantine must block release | v3 journal guard exists in isolation; production handler routing is not implemented |

The existing protocol success response for `CreateRun` reports PREPARED. The handler must not emit that success response merely because a Run row or idempotency record was created. It is valid only after the complete preparation contract has been met. Likewise, `StartRun` success must follow confirmed authorized activation, not a requested state transition.

## 6. Version-specific persistence policy

- Branch on the concrete `V2ServiceStoreSelection` / `V3ServiceStoreSelection` type once, at startup.
- Keep version-specific handler implementations separate; do not create a blended facade that forwards arbitrary methods.
- V2 retains existing v2 writers and lifecycle semantics until an explicit compatibility/cutover decision.
- V3 uses normalized action attempts, resource incarnations, and independent legacy quarantine. Archived v2 rows are read-only and never become v3 attempts.
- The v3 startup review and lifecycle controller must use the exact Store/verifier instances from the selected v3 stack and the same resolved database path and Service identity.
- No v2→v3 migration occurs during startup or request handling. Migration remains a separate reviewed operation.

## 7. Durable idempotency and concurrency

The production handler must not use the in-memory `CreateRunIdempotencyRegistry` as its durable authority.

- Persist the idempotency key, canonical semantic request digest, Run identity, and resulting outcome atomically with the Run creation decision.
- Same key + same canonical request returns the original durable outcome.
- Same key + changed semantic request returns `IDEMPOTENCY_CONFLICT`.
- Concurrent duplicate requests must serialize through a database transaction and return one consistent result.
- A lost response or uncertain commit must be resolved by reopening the Store and querying the durable key/operation identity; never assume rollback.
- Request IDs and connection sequence numbers provide protocol correlation/replay defense, not durable idempotency across connections or Service restarts.

## 8. Failure and recovery semantics

- Malformed frames, duplicate keys, invalid schema, sequence gaps, replays, and mismatched response correlation close or reject the protocol session according to the codec contract.
- Authentication or authorization failure must not create a Run or resource intent.
- Schema inspection or semantic verification failure prevents Store selection and must not trigger fallback initialization.
- Startup recovery uncertainty keeps capacity UNKNOWN and mutation blocked.
- A native operation with uncertain outcome is persisted as unresolved/ambiguous; do not retry destructive operations blindly.
- Process exit must be confirmed before releasing process-dependent resources.
- A failed cleanup retains ownership/evidence for operator review; it must not be converted into RELEASED or available capacity.
- Error responses must use only registered error codes and must not leak paths, secrets, or raw exception details.

## 8.1 CreateRun admission/preparation boundary

The detailed reservation-versus-preparation invariants, idempotency replay rules,
source-snapshot binding, expiry persistence, failure matrix, and route-enablement
gates are specified in
`p2-sandbox-create-run-preparation-contract.md`. The current v2 Store reservation
creates a `REQUESTED` Run; the protocol's successful `CreateRun` response requires
`PREPARED`. The reservation must never be projected as a successful response.
The read-only router therefore continues to reject `CreateRun` until the complete
preparation path and its independent security gates are available.

## 9. Implementation sequence

1. **Completed:** read-only schema inspection and discriminated v2/v3 Store selection in `service_store_dispatch.py`.
2. **Completed and target-Windows verified:** cross-version lifecycle tests cover archived-v2 prerequisite and resource-closure isolation.
3. **Read-only router and Run status readers implemented and target-Windows verified:** typed Store selection, protocol-validated status envelopes, exact v2/v3 Run projection, explicit RUN_NOT_FOUND, and fail-closed state-changing operations. GetServiceStatus now derives its payload from a fresh version-specific startup assessment rather than an injected callback.
4. Add durable idempotency and CreateRun transaction semantics without provisioning native resources; test concurrency, replay, and uncertain commit.
5. **Completed in the read-only model:** startup orchestration selects the version-specific recovery reviewer, produces the mandatory readiness assessment, and exposes conservative status without automatic mutation. The router recomputes this assessment for each GetServiceStatus request; native/security gates remain UNVERIFIED and capacity UNKNOWN.
6. Implement state-changing request operations only after native Service identity, Host authentication, storage enforcement, native evidence, and SecurityGate gates are independently verified.
7. Add the Windows transport/server only after the peer-authentication design is approved and directly tested.
8. Integrate the production Coordinator only after a genuine protected Service-owned resource factory and SecurityGate exist.

Each step must be independently testable. Do not skip from a pure router to a production Service claim.

## 10. Explicit blockers

The following remain open and are not solved by the Store dispatcher or this contract:

- protected Service identity and code/data integrity;
- Host authentication against a hostile process under the same interactive user;
- authenticated native evidence provider and resource-specific observation;
- complete workspace and aggregate hard-storage quotas;
- verified AppContainer token/profile and Job Object policy/readback;
- production Service installation, transport, startup, and request handler;
- production resource factory and SecurityGate;
- arbitrary user-algorithm execution remains disabled.

## 11. Acceptance criteria

The request-handling design is ready for implementation when:
- every protocol operation has one explicit version-specific routing rule;
- startup readiness is based on verified startup recovery and native gates;
- no in-memory model is mistaken for durable state;
- no v2/v3 API blending, fallback, or implicit migration is possible;
- mutations require authenticated caller identity and authoritative native postconditions;
- failures preserve ambiguity and resource ownership;
- the Service never reports PREPARED/RUNNING/RELEASED unless the corresponding end-to-end contract has actually completed.



## 12. Initial read-only router implementation (2026-12-17)

The initial pure router implementation is committed in:
- `src/wds_optimizer/algorithm_api/sandbox/service_request_router.py`
- `tests/test_algorithm_api_sandbox_service_request_router.py`

The initial version accepted two injected read-only projection callbacks. The current version accepts exactly one discriminated `V2ServiceStoreSelection` or `V3ServiceStoreSelection` plus the explicit Run-status reader. `GetServiceStatus` now calls the version-specific `assess_service_startup(selection)` adapter directly on every request and projects only the protocol-defined readiness, capacity, and protocol-version fields. The four state-changing operations (`CreateRun`, `StartRun`, `CancelRun`, `ReleaseRun`) return a registered `SERVICE_UNAVAILABLE` error without invoking a provider. Run-reader failures and startup-assessment failures fail closed with bounded generic messages.

This remains an in-process routing seam, not a production read adapter or trust boundary. The Run-status reader and startup assessment must remain read-only. Authentication, authorization, transport, and durable idempotency are not implemented here.

**Schema distinction:** the isolated v3 test harness has a deliberately reduced `runs` table containing only `run_id`, `state`, and `recovery_required`. The full-Service production v3 schema already preserves the complete v2 Run columns, including `failure_code`, `created_at_utc`, and `updated_at_utc`. Read-only v3 status projection is therefore permitted only through the full-Service production store; the reduced harness is never selected by the Service dispatcher.

Target-Windows verification reported by the user: 10 router tests passed in 0.49s; the related v3 lifecycle suite passed 10 tests in 1.13s.


## 13. Version-specific Run status readers (2026-12-17)

Implemented:
- `service_action_v3_production_store.py` now exposes `get_run_status()`, a read-transaction-only projection from the full-Service v3 `runs` table.
- `service_run_status.py` defines `read_run_status(selection, run_id)`, branching only on the explicit `V2ServiceStoreSelection` or `V3ServiceStoreSelection`.
- Missing Runs raise `RunStatusNotFound`; the request router maps this to the registered non-retryable `RUN_NOT_FOUND` response.
- The projection returns only the fields required by the existing protocol: `run_id`, `state`, `failure_code`, `created_at_utc`, and `updated_at_utc`.
- The v3 reader does not consult the reduced isolated schema, legacy v2 archive, action-attempt timestamps, or inferred timestamps.
- Focused tests in `test_algorithm_api_sandbox_service_run_status.py` were target-Windows verified: 6 passed in 0.91s. The combined router + production Store + production schema regression reported 31 passed in 1.60s.

At the time the Run readers were added, the Service-status projection remained injected. That historical arrangement has since been replaced by the fresh startup-assessment wiring documented in Section 15. Do not report READY or AVAILABLE based on database health alone.


## 14. Pure Service startup readiness classifier (2026-12-17)

Added:
- `service_startup_readiness.py`
- `test_algorithm_api_sandbox_service_startup_readiness.py`
- `p2-sandbox-service-startup-readiness-contract.md`

The classifier defines twelve mandatory gates covering database selection, journal integrity, recovery review, protected Service identity/code integrity/data ACLs, authenticated transport and Host identity, native evidence authority, hard-storage enforcement, resource-policy verification, and capacity accounting.

It requires exactly one immutable result per gate. Any FAILED gate produces UNAVAILABLE; otherwise any UNVERIFIED gate or operator-review requirement produces DEGRADED; READY is possible only when every gate is VERIFIED and no review remains. Capacity stays UNKNOWN unless capacity accounting is VERIFIED and an explicit AVAILABLE/AT_LIMIT value is supplied. Issue codes are bounded tokens rather than raw provider or exception text.

**Boundary:** this is a pure classifier only. It does not inspect the database, run either recovery reviewer, authenticate the Service or Host, verify native enforcement, or provide a capacity authority. Until those adapters exist, production readiness cannot truthfully be READY and capacity cannot be AVAILABLE.

**Verification:** implementation and focused tests are committed; target-Windows execution is pending. No test result is claimed for this slice.


## 15. GetServiceStatus readiness wiring (2026-12-17)

`ReadOnlyServiceRequestRouter` no longer accepts an injected Service-status callback. For each validated `GetServiceStatus` request it calls `assess_service_startup(selection)` using the exact typed Store selection retained by the router, then projects only the protocol-defined fields: `service_state`, `capacity_state`, and `protocol_version`.

The assessment is recomputed per request; the router does not cache a startup snapshot. Assessment exceptions or malformed projections produce the existing generic retryable `SERVICE_UNAVAILABLE` response. `GetRunStatus` retains its explicit read-only reader. State-changing operations remain disabled.

The projection does not add gate details to the wire schema. Native identity, code integrity, ACL, authenticated transport, Host authentication, native evidence authority, storage enforcement, resource policy, and capacity accounting remain UNVERIFIED; therefore the current assessment cannot report READY or AVAILABLE/AT_LIMIT. This remains a pure in-process model, not an activated Windows Service or authenticated request handler.
