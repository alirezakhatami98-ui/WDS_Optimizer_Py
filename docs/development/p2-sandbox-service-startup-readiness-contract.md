# Service Startup Readiness and Capacity Contract

**Status:** Design contract with an initial pure readiness classifier implemented; no production Service startup orchestration or native readiness gates verified  
**Branch:** `work/p2-windows-sandbox`  
**Date:** 2026-12-17  
**Related documents:**
- `p2-sandbox-master-plan.md`
- `p2-sandbox-service-request-handling-contract.md`
- `p2-sandbox-service-store-version-dispatch-contract.md`
- `p2-native-evidence-provider-trust-boundary-review.md`

## 1. Purpose

Define the only permitted derivation of the protocol's `GetServiceStatus` fields:
- `service_state`: `READY`, `DEGRADED`, or `UNAVAILABLE`;
- `capacity_state`: `AVAILABLE`, `AT_LIMIT`, or `UNKNOWN`;
- `protocol_version`: the registered Service protocol version.

The classifier is a pure model. It does not inspect Windows, authenticate clients, select a database, verify a native resource, or perform startup recovery.

## 2. Readiness is a conjunction, not a database-health flag

A successful SQLite open, valid schema, valid journal, or completed recovery review is necessary evidence for only its own gate. None establishes protected process identity, Host authentication, kernel-enforced isolation, native resource truth, storage enforcement, or available capacity.

The following gates are mandatory and independently evidenced:

1. `DATABASE_SELECTION` — exactly one supported version-specific Store was selected after read-only inspection.
2. `JOURNAL_INTEGRITY` — the selected version's schema and semantic journal checks passed.
3. `RECOVERY_REVIEW` — the correct version-specific startup review completed and no unresolved operator action remains.
4. `SERVICE_PROCESS_IDENTITY` — protected Service identity and expected service SID/account were verified.
5. `SERVICE_CODE_INTEGRITY` — executable, dependencies, and runtime integrity were verified.
6. `PRIVATE_DATA_ACL` — private Service data and database ACLs were verified.
7. `AUTHENTICATED_TRANSPORT` — the listener and OS-authenticated peer identity mechanism were verified.
8. `HOST_AUTHENTICATION` — the Host trust policy, including hostile same-user process resistance, was satisfied.
9. `NATIVE_EVIDENCE_AUTHORITY` — fixed Service-owned provider construction and resource-specific observation authority were verified.
10. `STORAGE_ENFORCEMENT` — workspace and aggregate hard-storage limits were independently enforced and observed.
11. `RESOURCE_POLICY_VERIFICATION` — required AppContainer, Job Object, IPC, Worker identity, and resource-policy postconditions were verified.
12. `CAPACITY_ACCOUNTING` — a Service-owned capacity authority can account for all reserved, active, uncertain, and quarantined resources.

No caller may omit a gate or substitute a single aggregate boolean for the individual evidence.

## 3. Gate states and Service state derivation

Each mandatory gate has exactly one result:
- `VERIFIED`: the specific gate has direct, current, independently acceptable evidence.
- `UNVERIFIED`: evidence is absent, incomplete, stale, ambiguous, or not authoritative.
- `FAILED`: evidence positively demonstrates that the gate is invalid or violated.

Derivation is deterministic:
- Any `FAILED` gate → Service `UNAVAILABLE`.
- Otherwise, any `UNVERIFIED` gate → Service `DEGRADED`.
- Otherwise, an outstanding operator-review requirement → Service `DEGRADED`.
- Only all gates `VERIFIED` and no operator review → Service `READY`.

A gate's issue code is a bounded uppercase token, not raw exception text, paths, command lines, secrets, or provider output. A report preserves all gate results; it must not collapse distinct failures into one inferred status.

## 4. Capacity derivation

Capacity is independent of Service readiness and is conservative:
- If `CAPACITY_ACCOUNTING` is not `VERIFIED`, capacity MUST be `UNKNOWN`.
- If it is `VERIFIED`, the capacity authority must explicitly supply `AVAILABLE` or `AT_LIMIT`, and `DATABASE_SELECTION`, `JOURNAL_INTEGRITY`, `RECOVERY_REVIEW`, `NATIVE_EVIDENCE_AUTHORITY`, `STORAGE_ENFORCEMENT`, and `RESOURCE_POLICY_VERIFICATION` must also be `VERIFIED`.
- Never infer `AVAILABLE` from zero visible Runs, a clean journal, a healthy database, no current Worker PID, or absence of recovery candidates.
- A quarantined, ambiguous, partially observed, or not-yet-released resource remains unavailable for reuse unless a separately verified capacity policy proves otherwise.

## 5. Version-specific startup review inputs

The startup orchestrator must branch once on the selected discriminated Store type:
- **v2:** use the v2 recovery review over the v2 operation journal. The existing synthetic-observation entry point is not a native provider. Without a trusted provider, pending operations remain conservative/ambiguous; never mark capacity available from synthetic defaults.
- **v3:** use `review_v3_startup_recovery()` with the exact selected production Store and verifier. Preserve the single SQLite snapshot for candidates, journal verification, action attempts, archived v2 records, and quarantine. Evidence-provider calls occur only after the snapshot closes. Accepted evidence remains unverified until the provider authority gate is separately established.
- Invalid schema/journal or failure to complete the selected review means the corresponding startup gate is `FAILED`; unresolved recovery/operator work means `UNVERIFIED` plus `operator_review_required=True`.

Do not construct both Store versions, probe methods, or fall back between recovery models.

## 6. Initial implementation boundary

`service_startup_readiness.py` implements only:
- the closed mandatory-gate enum;
- immutable per-gate results;
- exact-one-result validation for every gate;
- deterministic Service-state derivation;
- capacity-state validation, prerequisite-gate enforcement, and conservative UNKNOWN default;
- bounded issue-code validation.

It does not yet orchestrate Store selection/review or supply actual gate evidence. Until that integration exists, the current system cannot truthfully report `READY`; its production capacity remains `UNKNOWN`.

## 7. Required next implementation steps

1. Add version-specific startup review adapters that consume the exact `V2ServiceStoreSelection` or `V3ServiceStoreSelection`.
2. Produce a complete gate-result set from actual startup observations, marking unavailable native gates `UNVERIFIED`, not `VERIFIED`.
3. Integrate the resulting immutable readiness report with the `GetServiceStatus` reader.
4. Test v2/v3 selection, invalid journals, unresolved recovery, reviewer exceptions, and the invariant that no current path reports `AVAILABLE`.
5. Only after separately verified native providers, protected Service identity, authenticated transport/Host, storage enforcement, and resource policy exist may a later implementation promote those gates to `VERIFIED`.

No Service activation, native cleanup, Worker resume, resource release, capacity reuse, or arbitrary plugin execution is authorized by this contract or classifier.
