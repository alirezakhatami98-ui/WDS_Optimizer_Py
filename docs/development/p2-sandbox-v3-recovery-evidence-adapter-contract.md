# P2 Sandbox — V3 Recovery Evidence Adapter Contract

**Status:** Implemented as a pure v3 evidence validator and read-only review adapter; provider authentication remains unresolved  
**Date:** 2026-12-15  
**Scope:** Read-only evidence binding for the isolated/full-Service schema-v3 action journal

## 1. Purpose

Define a separate v3 evidence model and adapter that can associate one untrusted native observation with one exact persisted action endpoint. The adapter may validate the shape, durable identity binding, and freshness of supplied evidence. It must not authenticate the evidence provider, prove that a native observation is truthful, infer that an OS resource is safe to mutate, or authorize lifecycle actions.

The existing `service_recovery_evidence.py` is explicitly tied to the v2 `LegacyResourceOperationRecord`. It must remain unchanged and must not be widened to accept v3 action records.

## 2. Durable identity that evidence must bind

One evidence record represents exactly one endpoint of exactly one persisted v3 action attempt. Its binding tuple is:

- Service instance ID, read from the production schema's singleton `store_metadata` row;
- `run_id`;
- `operation_id`;
- `ActionKind`;
- endpoint role and ordinal;
- endpoint `resource_key` and `ResourceType`;
- endpoint's persisted per-resource `sequence`.

The validator must compare every field against the persisted `PersistedActionIntent` and one of its `PersistedActionEndpoint` entries. Matching only `run_id`, `operation_id`, or `resource_key` is insufficient. A mismatch in any field rejects the evidence.

The endpoint sequence is the sequence allocated by the v3 journal for that resource incarnation. It is not a timestamp, generation number, OS handle, or provider-supplied sequence.

## 3. Evidence payload

Introduce a v3-specific immutable evidence DTO in a new module, rather than changing the legacy v2 evidence contract. It should contain:

- fixed schema version;
- the complete binding tuple from section 2;
- typed observation using the existing closed `NativeObservation` vocabulary only if its semantics are explicitly documented as claims, not verified facts;
- bounded UTC observation timestamp;
- optional typed native identity containing resource type, opaque stable ID, generation token, and a bounded allowlist of attributes;
- evidence completeness status.

Complete evidence requires a typed native identity of the same resource type and a non-ambiguous observation. Incomplete/conflicting evidence must be represented as ambiguous and cannot be promoted to complete by the adapter. Paths, raw handles, process command lines, arbitrary provider payloads, and executable instructions are excluded.

## 4. Adapter behavior

The v3 adapter is a pure validation/classification boundary:

1. Accept a persisted action attempt, one of its persisted endpoints, a typed evidence item, expected Service instance ID, and an explicit `now_utc` / maximum-age policy.
2. Validate schema version, enum registration, bounded tokens, timestamp syntax, future skew, and maximum age.
3. Validate the full binding tuple exactly against the selected persisted endpoint and parent action.
4. Reject incomplete or conflicting evidence for any favorable classification.
5. Return an immutable validated-evidence result that still labels provider authority as **unverified**.

The adapter must not query or mutate SQLite itself. Its caller obtains the attempt and endpoint from the production v3 store/reviewer. The adapter must not accept caller-constructed endpoint identity as authoritative without checking it against the persisted attempt object.

## 5. Recovery reviewer integration

The read-only `review_v3_recovery_evidence` adapter requests one provider result per endpoint of each unresolved v3 action attempt, using the `service_instance_id` captured by the single-snapshot `SQLiteProductionV3RecoveryReviewer`. Missing provider, exception, malformed result, stale evidence, or binding mismatch must be reported as unavailable/ambiguous evidence; none may be interpreted as resource absence.

The combined evidence assessment retains the original `V3RecoveryAssessment` unchanged and adds a separate per-endpoint evidence collection. It preserves separate collections for:
- unresolved v3 action attempts and their per-endpoint evidence assessments;
- unresolved v2 legacy quarantine records.

Do not merge v2 quarantine into v3 attempts, infer chronology across the two record families, or infer native state from action phases.

Evidence for different endpoint sequences is not interchangeable. Evidence for one endpoint must never satisfy another endpoint, even if the resource type or native identity appears similar.

## 6. Explicit non-authorizations

No evidence status, including complete evidence with an exact binding and fresh timestamp, may:

- advance an action phase;
- confirm a native side effect;
- reconcile legacy quarantine;
- change Run state or recovery flags;
- release a resource or capacity;
- create, resume, terminate, or clean up a Worker, Job, IPC endpoint, profile, workspace, or storage resource.

The adapter does not establish provider authenticity, Service-process ownership, native handle identity, ACL truth, Job membership, process-tree exit, or hard storage enforcement. These require a separately designed and independently authenticated native observation boundary.

## 7. Required tests

### Exact binding
- Accept exact binding for each endpoint role and ordinal.
- Reject wrong Service instance, Run, operation, action kind, role, ordinal, resource key, resource type, and sequence independently.
- Reject evidence for an endpoint not present in the persisted action attempt.
- Reject evidence from another attempt even when it references the same resource key.

### Shape and freshness
- Reject unknown schema version and unregistered enum values.
- Reject malformed/naive/non-UTC timestamps, future timestamps beyond allowed skew, stale evidence, invalid maximum-age values, and unbounded tokens/attributes.
- Reject mismatched native identity resource type, duplicate attribute keys, and malformed attribute pairs.
- Reject COMPLETE without native identity or with ambiguous/conflict observation.
- Reject INCOMPLETE/CONFLICT evidence that claims a favorable observation.

### Conservative semantics
- Missing provider result and provider exceptions remain unavailable/ambiguous.
- Exact, fresh, complete evidence remains explicitly unauthenticated.
- Validation never changes action phase, Run state, quarantine disposition, or any database row.
- A favorable observation for one endpoint/sequence cannot satisfy another endpoint/sequence.
- v2 legacy evidence tests and APIs remain unchanged.

## 8. Implementation status and boundary

Implemented components:

- `service_action_v3_evidence.py`: immutable evidence DTO and pure exact-binding/freshness validator.
- `service_action_v3_recovery.py`: Service identity, full journal verification, v3 attempt reads, and legacy quarantine reads from one SQLite snapshot.
- `service_action_v3_evidence_review.py`: pure read-only adapter that requests one provider result per unresolved persisted endpoint and classifies provider absence, exceptions, multiple results, rejected evidence, and accepted-but-unverified evidence.
- `tests/test_algorithm_api_sandbox_service_action_v3_evidence_review.py`: tests for missing/error providers, multiple results, endpoint isolation, stale/mismatched evidence, invalid journals, and v2 quarantine separation.

The adapter runs after the journal snapshot has been materialized into immutable DTOs; provider calls do not hold the SQLite read transaction open. It does not write to the database. Accepted evidence always carries `V3EvidenceAuthority.UNVERIFIED`. Provider authenticity and native truth remain unresolved.

The former separate-transaction limitation in `SQLiteProductionV3RecoveryReviewer` has been resolved for journal reads. Provider calls occur after that snapshot is closed, so evidence freshness is evaluated against an explicit caller-supplied `now_utc`; provider results are not represented as part of the SQLite snapshot.

This implementation does not authorize v2→v3 migration, Service initialization cutover, native resource operations, or arbitrary Worker execution.
