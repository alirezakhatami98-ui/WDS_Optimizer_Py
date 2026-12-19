# P2/P3 — Legacy Quarantine Reconciliation Event-Ledger Design

**Status:** Design contract for independent review; not implemented
**Baseline:** `67a0ae8550f8f17947478c1ef281c1685b74ceb8` on `work/p2-windows-sandbox`
**Scope:** Platform-neutral schema and API design for disposable schema-v3 development only

> This document authorizes no database mutation, production migration, Service route, operator action, native resource cleanup, Service activation, or Worker execution.

## 1. Problem and design objective

The current full-Service v3 schema contains `legacy_operation_quarantine.disposition` with values `UNRESOLVED` and `RECONCILED`. The Store exposes read methods but no supported reconciliation command. The lifecycle classifier currently treats the stored disposition as authoritative. Consequently, a row could cease blocking lifecycle without a durable record of who made the decision, under which permission, on what evidence, or whether the decision was later revoked.

The objective is to preserve the archive and initial quarantine facts while representing each later decision as an independently auditable, append-only event chain. Effective quarantine state must be derived from that chain, never from an operator-editable status field.

## 2. Binding invariants

1. **Archive immutability:** `legacy_resource_operations_v2` is historical input and never changes during reconciliation.
2. **Quarantine and obligation identity:** every decision is bound to one immutable obligation row, which is itself bound to the exact `(operation_id, run_id)` and archived resource identity. An operation may have multiple independent obligations.
3. **No mutable authority:** the existing disposition field remains the migration seed `UNRESOLVED`. It is frozen and ignored when computing effective disposition. No projection table is required.
4. **Append-only history:** accepted decisions and later revocations/reopenings are separate events. UPDATE and DELETE are rejected by database triggers and Store API.
5. **Explicit scope:** a decision resolves only the named operation's stated uncertainty. It does not imply Run release, closure of sibling resources, or proof of every native security property.
6. **Trusted provenance:** actor identity and permission are established outside SQLite by a future authenticated Service ingress. Persisted text fields are audit references, not authentication.
7. **Evidence is independently verifiable:** evidence is a content-addressed immutable bundle with provenance, observation time, resource identity, and a closed evidence class. A digest proves byte identity only; it does not by itself prove truth or authenticity.
8. **Fail closed:** missing, malformed, stale, unsupported, conflicting, revoked, or unverifiable data leaves the item unresolved.
9. **One database snapshot:** lifecycle reads the archive binding, complete obligation set, all decision events, action journal, and resource state in one read transaction.
10. **No v2 inference:** archived phase, attempt count, timestamp, PID, resource key, correlation ID, or result code cannot manufacture a v3 attempt, sequence, prerequisite, native-state proof, or cleanup confirmation.

## 3. Proposed event table

Add both `legacy_quarantine_obligations` and `legacy_quarantine_reconciliation_events` to the final full-Service v3 schema before v3 activation. The obligation table defines the complete, immutable set of questions that must be answered for each quarantined operation; the event table maintains one append-only chain per obligation. Exact SQLite DDL and CHECK expressions are to be finalized during schema implementation.

### 3.1 Immutable obligation registry

Each quarantine row receives one or more obligation rows during migration. The migration mapping is deterministic and versioned; it must not infer that a resource is absent or cleaned merely from v2 phase/result fields. At minimum, the obligation contract distinguishes:

- `HISTORICAL_INTERPRETATION` — non-gating audit clarification; never proves current resource state.
- `RESOURCE_IDENTITY` — establishes the exact resource instance to which later evidence applies.
- `CURRENT_RESOURCE_STATE` — establishes the current existence/state proposition for the resource.
- `CLEANUP_OR_ABSENCE` — establishes verified cleanup or absence where lifecycle policy requires it.

The applicable required obligations are selected by a closed, versioned policy keyed by resource type and quarantine reason. Not every resource type necessarily uses every kind, but the migration must materialize the complete required set; an absent or unknown mapping is a migration/verifier failure, not an empty set. Each row carries an immutable `obligation_id`, exact `(operation_id, run_id)`, obligation kind, resource type/key, required resolution scope, policy version, and a `blocks_lifecycle` flag from the trusted migration policy. The table has a composite FK to the quarantine row and a verified exact binding to the archived operation; it has unique `(obligation_id, operation_id, run_id)` and `(operation_id, run_id, obligation_kind, resource_key)` keys, no cascading deletion, and UPDATE/DELETE rejection. `resource_key` is non-null and canonically encoded so SQLite NULL uniqueness semantics cannot admit duplicate logical obligations. Informational obligations have `blocks_lifecycle=0`; required obligations have `blocks_lifecycle=1`. This flag is migration-authored policy, not operator input.

| Column | Contract |
|---|---|
| `decision_id` | Stable UUID-like opaque identifier; primary key and idempotency key. |
| `obligation_id` | Exact immutable obligation being decided; foreign key to `legacy_quarantine_obligations`. |
| `operation_id`, `run_id` | Denormalized audit binding; must exactly match the referenced obligation and quarantine/archive rows. |
| `revision` | Positive integer, unique per `obligation_id`; first event in each obligation chain is revision 1. |
| `prior_decision_id` | Null only for revision 1; otherwise points to revision - 1 in the same obligation chain. |
| `event_kind` | Closed set: `RECONCILED` or `REOPENED`. |
| `actor_principal_ref` | Stable issuer-qualified authenticated principal reference; never accepted from an untrusted request body. |
| `authorization_decision_ref` | Reference to the trusted authorization decision that allowed this exact action and scope. |
| `decided_at_utc` | Strict UTC timestamp generated by the trusted Service boundary. |
| `rationale` | Required bounded operator rationale; explanatory only, never evidence. |
| `resolution_scope` | Closed scope describing what is resolved: historical interpretation, current resource identity, or verified cleanup/absence. |
| `resource_type`, `resource_key` | Exact resource identity copied from the archived operation and checked against it. |
| `evidence_class` | Closed resource-specific evidence class compatible with resource type and resolution scope. |
| `evidence_bundle_ref` | Opaque immutable content-addressed artifact reference. |
| `evidence_bundle_sha256` | Canonical lowercase SHA-256 digest of the evidence manifest/bundle. |
| `evidence_observed_at_utc`, `evidence_expires_at_utc` | Observation time and optional expiry; freshness policy is evidence-class-specific. |
| `decision_digest` | SHA-256 of canonical semantic event content, excluding transport-only fields. |

Required structural constraints:

- Primary key on `decision_id`.
- Unique `(obligation_id, revision)`; decision IDs remain globally unique.
- Unique `(decision_id, obligation_id)` to support a composite self-reference.
- Composite foreign key `(obligation_id, operation_id, run_id)` to the immutable obligation row's matching unique key; this prevents a valid obligation ID being paired with a different operation or Run.
- Composite foreign key `(operation_id, run_id)` to the quarantine row.
- Composite self-reference `(prior_decision_id, obligation_id)` to `(decision_id, obligation_id)`; this makes cross-obligation predecessor links structurally impossible, with the semantic verifier additionally requiring exactly preceding revision.
- The verifier requires every quarantine row to have exactly the complete policy-defined obligation set; missing, extra, duplicate, or unsupported obligations fail closed. It verifies the obligation row's exact archived-operation/resource binding and the event row's three-part obligation/operation/Run binding.
- CHECK constraints for positive revisions, registered event kinds/scopes, bounded non-empty fields, digest shape, and timestamp representation.
- No cascading deletion from archive/quarantine to event history.
- BEFORE UPDATE and BEFORE DELETE triggers that abort.
- Index on `(operation_id, run_id, obligation_id)` for obligation lookup and `(obligation_id, revision)` for chain reads.
- The verifier rejects gaps, duplicate revisions, wrong prior links, cross-operation links, unsupported values, and any event chain whose head cannot be established uniquely.

A materialized `RECONCILED` projection is intentionally omitted. If a later optimization adds one, it must be a non-authoritative cache checked against the event chain in the same transaction; it must never be independently writable or trusted by lifecycle.

## 4. Event-chain state machine

For each exact obligation, effective state is computed from its complete, valid chain ordered by revision. A quarantine item is lifecycle-cleared only when **every** obligation with `blocks_lifecycle=1` is currently reconciled with valid evidence for its required scope. Non-gating informational obligations may be reconciled for audit purposes but never clear a required blocker. The aggregate state is unresolved if any required obligation is unresolved, reopened, missing, invalid, stale, or unverifiable:

| Current effective state | New event | Result |
|---|---|---|
| No accepted decision / unresolved | `RECONCILED` with valid, resource-appropriate evidence | Reconciled for the recorded scope |
| Reconciled | `REOPENED` with separate revocation permission and rationale | Unresolved |
| Unresolved after reopening | New `RECONCILED` with fresh evidence and authorization | Reconciled for the new scope |
| Reconciled | Another `RECONCILED` without an intervening reopen | Reject |
| Unresolved | `REOPENED` | Reject |
| Any state | Malformed, missing, ambiguous, stale, or unverifiable chain | Unresolved / lifecycle invalid |

A `REOPENED` event must identify the exact prior accepted decision it supersedes. A subsequent reconciliation is a new decision with a new ID, revision, authorization, evidence bundle, and timestamp. Revocation never erases or edits the earlier acceptance.

A `HISTORICAL_INTERPRETATION` obligation can be reconciled without affecting the state of `RESOURCE_IDENTITY`, `CURRENT_RESOURCE_STATE`, or `CLEANUP_OR_ABSENCE` obligations. Each obligation has its own revision/CAS chain and evidence class. Even when all required obligations are reconciled, normal v3 action-attempt and resource-closure predicates remain independently mandatory.

## 5. Evidence bundle contract

The evidence bundle is immutable and content-addressed. Its manifest must bind:

- exact operation ID, Run ID, resource type, and resource key;
- evidence class and resolution scope;
- observer/provider identity and its trust/provenance metadata;
- observation time, collection method/version, and expiry/freshness policy;
- exact evidence payload digests and any signatures/attestations required by the provider;
- the specific proposition supported and explicit limitations.

The resource matrix in migration-readiness Section 25.9 remains normative. In particular:

- Worker process: exact process identity plus creation epoch; cleanup requires verified process exit, not PID alone.
- Job Object: exact Job identity and verified membership/termination state.
- IPC endpoint: exact endpoint, effective security descriptor, peer identity where applicable, and observed connection state.
- AppContainer profile/SID: exact identity and direct OS readback; deletion requires post-operation absence verification.
- Workspace: canonical identity and filesystem state, including relevant outstanding handles/reparse points.
- Storage policy: independently verified effective volume/quota enforcement. Job Object accounting is not quota enforcement.
- Service identity: exact principal plus effective token/ACL policy and relevant access decision.

Evidence classes are closed and provider-specific. Unsupported resource types or absent providers cannot be reconciled. A free-form rationale, screenshot of a log, stale log line, PID, path, pipe name, correlation nonce, or user-supplied digest is insufficient. A hash without trusted provenance is not proof. Freshness is checked against an explicit policy; expired or future-dated observations fail closed.

The lifecycle verifier should consume immutable evidence artifacts through a read-only evidence-verification interface. It must not perform native cleanup or discover current resources during a read-only assessment. Evidence collection and native observation adapters are separate future work and require their own authorization/security review.

## 6. Authorization boundary and Store API

The future command path has three distinct responsibilities:

1. **Service ingress:** authenticate the principal, authorize a dedicated permission for the exact operation/resource/scope, and create a trusted authorization context. Reopening/revocation requires a distinct permission or an explicitly defined elevated policy.
2. **Evidence verifier:** validate the immutable bundle, digest, provenance, provider signature/attestation, resource binding, supported class, and freshness before a reconciliation command can be accepted.
3. **SQLite Store:** validate canonical shape and archive/quarantine binding, enforce revision CAS and idempotency, and append the event atomically. The Store does not authenticate users or assert native truth.

Proposed typed seams (names are provisional and not implemented):

- `ReconciliationEvidenceBundleRef`: immutable artifact reference, digest, class, scope, observation time, and expiry.
- `AuthorizedReconciliationContext`: trusted principal reference, authorization-decision reference, and permitted operation/resource/scope. It must be constructed only by the Service authorization boundary; a Python object/type is not itself a security boundary.
- `LegacyQuarantineDecisionRequest`: decision ID, exact operation/run, expected revision, event kind, rationale, scope, resource binding, and evidence bundle reference.
- `LegacyQuarantineDecisionRecord`: immutable persisted event DTO.
- `LegacyQuarantineEffectiveState`: derived state, current revision, accepted decision ID if any, and verification issues.

Proposed Store operations:

- `append_legacy_quarantine_decision(request, authorized_context)`: append one event; no direct update to the quarantine row.
- `list_legacy_quarantine_obligations_on_connection(connection, operation_id, run_id)`: read the complete immutable obligation set from the caller's active transaction.
- `list_legacy_quarantine_decisions_on_connection(connection, obligation_id)`: read the complete chain for one obligation.
- `get_legacy_quarantine_effective_state_on_connection(...)`: pure derivation for each obligation and aggregate required-obligation state plus verified evidence results; no writes.

The public Store must not expose an unauthenticated `set_disposition`, raw SQL escape hatch, or method that accepts an arbitrary actor string as proof. Test-only fixture helpers must remain separate from production-facing APIs.

## 7. Transaction, CAS, and retry semantics

The writer transaction is:

1. Validate command shape and trusted authorization/evidence results before opening the write transaction; bind those results to the exact target and canonical request digest.
2. Open the schema-v3 database and execute `BEGIN IMMEDIATE`.
3. Re-read the archive, quarantine row, and exact immutable obligation row; require exact operation/run/resource/policy binding and immutable seed disposition `UNRESOLVED`.
4. Read and verify the full event chain for that obligation; derive its current revision and effective state. Do not use another obligation's revision or state.
5. If the same decision ID already exists with the same canonical decision digest and exact semantic content, return the original persisted result as an exact retry. If the ID exists with different content, raise an idempotency conflict.
6. Require `expected_revision == current_revision`; otherwise raise a revision conflict without mutation.
7. Validate the state-machine edge and authorization scope; require the new revision to be `current_revision + 1`.
8. Insert the event. Unique constraints protect decision ID and per-operation revision.
9. Re-read/verify the appended chain inside the same transaction.
10. Commit once.

SQLite `BEGIN IMMEDIATE` serializes writers. The unique revision constraint is a second line of defense. Two concurrent writers using the same expected revision cannot both commit. A loser must re-read and obtain a fresh review; it must not silently rebase a decision.

On COMMIT error, close the connection and classify by read-only reopen. A complete chain containing the exact decision ID and digest means the exact append committed; a complete prior chain without that event means it did not commit; mixed/corrupt/unavailable state is indeterminate and blocks lifecycle mutation. Never issue a new decision ID automatically after an uncertain result. An exact retry is allowed only after the durable state is classified or when the idempotency lookup itself can prove the original event.

## 8. Lifecycle and verifier integration

The production semantic verifier must validate every event chain, not only the latest row:

- complete policy-defined obligation coverage and immutable obligation-to-quarantine/archive binding;
- event-to-obligation and archive/quarantine composite binding;
- event IDs, digest, timestamp, rationale, actor and authorization references;
- monotonic revisions and exact prior-event links;
- allowed state-machine edges and correct supersession;
- evidence manifest digest, provenance, resource binding, class/scope compatibility, and freshness;
- absence of UPDATE/DELETE trigger or schema-contract drift.

The lifecycle reviewer must, under the same read-only SQLite snapshot, load:

- the exact archived operation row;
- its quarantine seed row;
- the complete immutable obligation set for that quarantine item;
- all reconciliation events for every obligation;
- v3 action attempts, transitions, prerequisites, and resource incarnations.

It derives each obligation state independently, then aggregates only the obligations marked lifecycle-blocking by the trusted migration policy. The quarantine item is cleared only if every required obligation has a verified, current, non-revoked, resource-appropriate reconciliation. A historical-interpretation event cannot satisfy a resource-identity or cleanup obligation. Any missing required obligation or unresolved sibling obligation on the Run remains blocking. A `JOURNAL_COMPLETE` result still does not establish native security or resource closure beyond the explicitly verified journal predicates.

Missing evidence-verification provider, authorization reference, event, or archive row; schema drift; digest mismatch; invalid chain; unsupported resource type; stale evidence; or any verifier disagreement returns an invalid/unresolved result. No optimistic fallback to the legacy disposition column is permitted.

## 9. Required adversarial tests

### Schema and immutability
- Exact obligation/event table column, CHECK, FK, unique-index, and trigger contract.
- UPDATE/DELETE rejected for every obligation and event; quarantine disposition cannot be changed.
- Every quarantine row has exactly its policy-defined obligation set; missing/extra obligations and unsupported policy versions fail.
- Archive, quarantine, obligation, and event composite bindings reject wrong Run/operation/resource pairs.
- Cross-obligation prior-event links, revision gaps, duplicate revisions, unknown obligation/event kinds/scopes, malformed timestamps/digests, and broken chains fail verification.
- Reconciling `HISTORICAL_INTERPRETATION` while leaving `CURRENT_RESOURCE_STATE` unresolved must leave the quarantine item blocked; partial combinations are also tested.

### Authorization and evidence
- Empty/untrusted actor, forged authorization reference, wrong permission, cross-resource evidence, wrong resource type/key, unsupported evidence class, stale/expired/future observation, tampered bundle, invalid signature, and digest mismatch do not clear quarantine.
- Rationale alone, v2 phase, PID alone, path alone, pipe name, nonce, or log line are insufficient.
- Missing evidence provider or missing immutable artifact leaves the item unresolved.
- Resource-specific positive and negative fixtures cover every supported resource type; unsupported types remain unresolved.

### CAS, idempotency, and transaction faults
- Exact retry with same decision ID/digest returns the original record.
- Same ID with different semantic content conflicts.
- Stale expected revision is rejected without mutation.
- Two concurrent writers at the same revision produce exactly one committed winner.
- Insert, post-insert verification, and COMMIT failpoints are classified by read-only reopen.
- Before-commit failure leaves the exact previous chain; after-commit acknowledgement loss is recognized only by exact ID/digest; mixed or indeterminate state blocks.
- Revocation/reopen is append-only, authorized separately, and restores the blocker.

### Lifecycle integration
- Multiple quarantines on one Run are independent; reconciling one leaves the others blocking.
- Multiple obligations within one quarantine are independent; a non-gating historical clarification cannot clear required resource-state or cleanup obligations.
- Every resource-type/quarantine-reason policy mapping produces the exact expected obligation set; unknown mappings fail closed.
- Lifecycle reads archive, quarantine, events, and v3 journal in one snapshot under concurrent writer activity.
- A reconciled legacy item does not bypass unresolved v3 attempts or unclosed resource checks.
- No reconciliation event creates a v3 action attempt, resource sequence, prerequisite, or native cleanup proof.

## 10. Versioning and implementation sequence

The current v3 production schema is a prototype fixture and has not been activated. Incorporate the event table into the final v3 schema, exact schema verifier, migration DDL, and disposable migration harness **before** v3 cutover. Do not silently add the table to an already-created v3 database. Any pre-existing v3 database must be rejected until an explicit, separately reviewed schema-revision migration is defined.

Implementation order, after independent design review:

1. Freeze the obligation-policy registry and event schema, plus closed registries for obligation kind, event kind, scope, and evidence class.
2. Add disposable obligation/event schema fixtures and exact DDL/FK/index/trigger verification, including complete obligation-set materialization.
3. Add pure chain validator and evidence-verifier interface with deterministic test providers.
4. Add Store append/read APIs and transaction/CAS/idempotency tests on disposable databases.
5. Integrate event-derived state into the read-only lifecycle reviewer using one SQLite snapshot.
6. Extend the disposable v2→v3 migration harness and preservation/rollback/commit-ambiguity matrix.
7. Conduct independent review of actor authorization, evidence provenance, and resource-specific acceptance criteria.
8. Only then consider production Service ingress and eventual schema cutover as separately approved work.

**Approval boundary:** this design authorizes documentation review and, after acceptance, isolated disposable tests. It does not authorize implementation of a production operator workflow, active database changes, native cleanup, Service activation, Worker execution, or claims that storage quota enforcement or Stage 3 readiness has been achieved.


## 11. Independent design-review resolution — obligation-scoped chains

The initial operation-scoped event-chain proposal was insufficient for a quarantine item containing more than one independent uncertainty. A historical interpretation could be recorded but would either block a later resource-state decision under the original state machine or risk being misread as resolving the entire operation. The final contract therefore uses an immutable obligation registry and one revision chain per obligation.

Normative resolution:

- `legacy_quarantine_obligations` materializes the complete, deterministic, versioned set of obligations for each quarantine row during migration. Missing/unknown policy mapping is an error; an empty obligation set is never accepted as success.
- `legacy_quarantine_reconciliation_events` binds to `obligation_id`; revision uniqueness and prior-event continuity are scoped to that obligation, not the whole operation.
- Lifecycle state is derived independently per obligation. Only all required (`blocks_lifecycle=1`) obligations being reconciled with valid evidence can clear the quarantine item. Informational obligations do not satisfy or override required blockers.
- The archive row, quarantine row, obligation set, all event chains, and v3 journal are read from one SQLite snapshot.
- Migration must preserve the existing one-quarantine-row-per-archived-operation rule while additionally creating the policy-defined obligation set. This v3-only metadata must not invent a v3 action attempt, resource sequence, prerequisite, or native cleanup proof.

This section supersedes any operation-scoped chain wording in earlier sections. It remains design-only and requires independent review before disposable implementation.


## 12. Obligation policy registry v1 — resource/reason mapping

### 12.1 Policy selection and source-of-truth fields

The first policy version is keyed by the exact tuple:

`(policy_version, quarantine.reason_code, archive.resource_type)`

For the current migration contract, `policy_version = LEGACY_QUARANTINE_OBLIGATIONS_V1` and the only registered quarantine reason is `UNSEQUENCED_V2_HISTORY`. The resource type is copied exactly from the immutable archived row. The archive's `resource_key` is an opaque legacy binding value, not proof of a current OS identity.

The archived `kind` is checked against the closed legacy kind-to-resource mapping below, but does not select or reduce the obligation set. The migration must reject an unknown kind or kind/resource mismatch. The following fields MUST NOT change the required obligation set or turn a required obligation into informational: `phase`, `attempt_count`, `created_at_utc`, `updated_at_utc`, `result_code`, and `correlation_id`. In particular, `RELEASED_CONFIRMED`, `CONFIRMED`, or any result code is not proof of current resource absence.

| Legacy operation kind | Required archived resource type |
|---|---|
| `CREATE_WORKSPACE`, `RELEASE_WORKSPACE` | `WORKSPACE` |
| `CREATE_PROFILE`, `DELETE_PROFILE` | `APPCONTAINER_PROFILE` |
| `CREATE_IPC`, `CLOSE_IPC` | `IPC_ENDPOINT` |
| `CREATE_WORKER`, `TERMINATE_WORKER`, `RESUME_WORKER` | `WORKER_PROCESS` |
| `ASSIGN_JOB` | `JOB_OBJECT` |
| `APPLY_STORAGE_POLICY` | `STORAGE_POLICY` |
| `RELEASE_IDENTITY` | `SERVICE_IDENTITY` |

This mapping is the current legacy Store mapping, not a v3 action alias table. It must be frozen with the migration policy version and tested against every registered legacy kind. No v3 action kind is inferred from a legacy kind.

### 12.2 Obligation kinds

The closed obligation-kind registry for policy v1 is:

| Obligation kind | Meaning | Lifecycle effect |
|---|---|---|
| `HISTORICAL_INTERPRETATION` | Optional clarification of what the archived record means and what it does not establish. | Informational; `blocks_lifecycle=0`. It can never satisfy a native-resource obligation. |
| `RESOURCE_IDENTITY` | Establishes the exact current OS/resource instance corresponding to the legacy archive binding. | Required for every supported resource type. |
| `CURRENT_RESOURCE_STATE` | Establishes the present state proposition relevant to that resource, including security/configuration state where applicable. | Required for resource types with a current native state. |
| `CLEANUP_OR_ABSENCE` | Establishes verified closure/absence of a transient resource where lifecycle policy requires cleanup. | Required for transient resource types. |
| `POLICY_EFFECTIVENESS` | Establishes that the intended storage policy is actually enforced by the effective volume/quota mechanism. | Required for `STORAGE_POLICY`; no Job Object accounting substitute. |
| `AUTHORIZATION_EFFECTIVENESS` | Establishes the effective security principal, token/ACL policy, and relevant access decision for a Service identity. | Required for `SERVICE_IDENTITY`; identity text alone is insufficient. |

The migration materializes one informational `HISTORICAL_INTERPRETATION` row and the exact required rows listed in the resource matrix for each archived operation. A non-gating row is never counted as satisfying a required row. A quarantine item remains blocked if any required row is missing, unresolved, reopened, invalid, stale, or unverifiable.

### 12.3 Normative resource policy matrix

| Exact legacy resource type | Required obligations in policy v1 | Minimum evidence proposition for each required obligation | Policy disposition |
|---|---|---|---|
| `WORKER_PROCESS` | `RESOURCE_IDENTITY`, `CURRENT_RESOURCE_STATE`, `CLEANUP_OR_ABSENCE` | Identity: exact process object/creation epoch and Run/operation binding. Current state: trustworthy live-handle or post-restart OS observation, including containment/membership facts where relevant. Cleanup: independently verified process exit; PID reuse must be excluded. | Supported by design only; no trusted evidence provider is implemented. |
| `JOB_OBJECT` | `RESOURCE_IDENTITY`, `CURRENT_RESOURCE_STATE`, `CLEANUP_OR_ABSENCE` | Identity: exact Job object identity. Current state: direct membership enumeration and effective limit/security/handle-lifecycle readback. Cleanup: verified termination/absence of all associated processes and defensible Job-handle lifecycle evidence. | Supported by design only; no trusted evidence provider is implemented. |
| `IPC_ENDPOINT` | `RESOURCE_IDENTITY`, `CURRENT_RESOURCE_STATE`, `CLEANUP_OR_ABSENCE` | Identity: exact endpoint instance, not pipe name alone. Current state: effective DACL, local/remote restrictions, exact peer PID where applicable, and connection state. Cleanup: endpoint no longer accepts connections and relevant server/client handles are verified closed. | Supported by design only; the P4.2 prototype matrix is not an authenticated evidence provider. |
| `APPCONTAINER_PROFILE` | `RESOURCE_IDENTITY`, `CURRENT_RESOURCE_STATE`, `CLEANUP_OR_ABSENCE` | Identity: exact profile identity and SID binding. Current state: direct OS readback of existence, owner, and relevant security policy. Cleanup: direct post-operation absence verification. | Supported by design only; no trusted evidence provider is implemented. |
| `WORKSPACE` | `RESOURCE_IDENTITY`, `CURRENT_RESOURCE_STATE`, `CLEANUP_OR_ABSENCE` | Identity: canonical workspace identity including volume/file identity. Current state: filesystem, ACL, reparse-point, and outstanding-handle facts relevant to the operation. Cleanup: verified absence/closure with outstanding-handle and reparse-point considerations. | Supported by design only; no trusted evidence provider is implemented. |
| `STORAGE_POLICY` | `RESOURCE_IDENTITY`, `POLICY_EFFECTIVENESS` | Identity: exact volume, scratch target, and policy configuration identity. Effectiveness: independent readback and enforcement test of the actual disk quota/scratch boundary. | **Hard blocker.** No reconciliation may clear this obligation until actual storage enforcement is independently demonstrated. Job Object memory limits/accounting are not substitutes. |
| `SERVICE_IDENTITY` | `RESOURCE_IDENTITY`, `AUTHORIZATION_EFFECTIVENESS` | Identity: exact principal/SID and issuer/domain binding. Effectiveness: effective token/ACL policy and a scoped access decision verified by an approved independent provider. | Unsupported by current v3 ResourceType/action registry; remains blocked until a separate legacy evidence class/provider and authorization review are approved. |

The v2 schema also permits `APPCONTAINER_SID`, but the current legacy `kind → resource_type` mapping has no operation kind that maps to this exact value; the current v3 `ResourceType` registry also has no `APPCONTAINER_SID` member. It MUST NOT be silently coerced to `APPCONTAINER_PROFILE`. Under policy v1, any archived row with `resource_type='APPCONTAINER_SID'` fails migration preflight as an unsupported kind/resource mapping, leaving the source database at v2. A future policy version may add an explicit legacy SID mapping and its own evidence classes after review.

The current v3 `ResourceType` enum contains only `WORKSPACE`, `APPCONTAINER_PROFILE`, `IPC_ENDPOINT`, `JOB_OBJECT`, and `WORKER_PROCESS`. Do not expand that action registry merely to make legacy reconciliation possible. `STORAGE_POLICY` and `SERVICE_IDENTITY` remain distinct legacy evidence domains and cannot be translated into v3 action endpoints or resource incarnations.

### 12.4 Evidence-class registry and current availability

Evidence class identifiers are closed and scoped to one obligation kind/resource type pair. Policy v1 reserves the following identifiers:

- `LEGACY_HISTORY_CORROBORATION` for informational `HISTORICAL_INTERPRETATION` only.
- `WORKER_PROCESS_IDENTITY`, `WORKER_PROCESS_STATE`, `WORKER_PROCESS_EXIT`.
- `JOB_OBJECT_IDENTITY`, `JOB_OBJECT_MEMBERSHIP_STATE`, `JOB_OBJECT_CLEANUP`.
- `IPC_ENDPOINT_IDENTITY`, `IPC_ENDPOINT_SECURITY_STATE`, `IPC_ENDPOINT_ABSENCE`.
- `APPCONTAINER_PROFILE_IDENTITY`, `APPCONTAINER_PROFILE_SECURITY_STATE`, `APPCONTAINER_PROFILE_ABSENCE`.
- `WORKSPACE_IDENTITY`, `WORKSPACE_FILESYSTEM_STATE`, `WORKSPACE_ABSENCE`.
- `STORAGE_POLICY_TARGET_IDENTITY`, `STORAGE_POLICY_EFFECTIVE_ENFORCEMENT`.
- `SERVICE_IDENTITY_PRINCIPAL`, `SERVICE_IDENTITY_EFFECTIVE_AUTHORIZATION`.

These identifiers define future verification contracts; none is currently an authenticated, production-ready provider. The existing archived-v2 evidence adapter returns `ACCEPTED_UNVERIFIED` and explicitly does not authenticate its provider. Its result cannot satisfy any required reconciliation obligation. The P4.2 native endpoint probe proves a bounded fixed-child transport behavior only; it is not evidence of production endpoint authorization, token impersonation, or cleanup. Until a separately reviewed provider can establish provenance, exact identity, freshness, and the stated proposition, the corresponding obligation remains unresolved.

### 12.5 Obligation materialization and consistency rules

- The migration policy is selected only from the registered policy version, exact quarantine reason, and exact archived resource type. Unknown combinations fail before commit.
- The archived kind/resource-type mapping is a consistency gate. It cannot remove obligations, add a v3 action, or prove that a resource was created/released.
- The obligation set is generated from a canonical tuple containing policy version, operation ID, Run ID, obligation kind, exact resource type, and exact legacy resource key. A fixed namespace/versioned deterministic identifier scheme is required so retries reproduce the same set; no rowid or current wall-clock time participates in identity.
- `resource_key` is copied byte-for-byte as the legacy binding token. It is not normalized, interpreted as a path/PID/SID, or accepted as native identity evidence. It must be non-null and canonically encoded before uniqueness checks.
- Every obligation stores its required resolution scope and evidence-class allowlist. The event writer cannot choose an arbitrary scope/class outside that immutable row.
- The migration verifier compares the actual obligation set to the exact expected set, including informational rows, gating flags, policy version, resource type/key, and deterministic IDs. Missing, extra, duplicate, or changed rows fail closed.
- The required set is independent of v2 phase, attempt count, result code, timestamps, and correlation ID. No terminal-looking legacy value can shrink it.
- A policy change creates a new explicit policy version and a separately reviewed migration/revision path. It never rewrites existing obligations in place.

This matrix is a design baseline, not a claim that the listed evidence providers exist. It requires independent review before disposable implementation.


## 13. Independent coverage and integration-boundary review

### 13.1 Closed legacy operation-kind coverage

The source `ResourceOperationKind` registry currently contains exactly twelve members. Policy v1 must cover every member exactly once in the kind/resource consistency map:

| Legacy operation kind | Exact resource type |
|---|---|
| `CREATE_WORKSPACE` | `WORKSPACE` |
| `RELEASE_WORKSPACE` | `WORKSPACE` |
| `CREATE_PROFILE` | `APPCONTAINER_PROFILE` |
| `DELETE_PROFILE` | `APPCONTAINER_PROFILE` |
| `CREATE_IPC` | `IPC_ENDPOINT` |
| `CLOSE_IPC` | `IPC_ENDPOINT` |
| `CREATE_WORKER` | `WORKER_PROCESS` |
| `TERMINATE_WORKER` | `WORKER_PROCESS` |
| `RESUME_WORKER` | `WORKER_PROCESS` |
| `ASSIGN_JOB` | `JOB_OBJECT` |
| `APPLY_STORAGE_POLICY` | `STORAGE_POLICY` |
| `RELEASE_IDENTITY` | `SERVICE_IDENTITY` |

This is twelve kinds across seven mapped resource types. The separate eighth schema-permitted value `APPCONTAINER_SID` is not a mapped result of any current operation kind and remains a preflight rejection under policy v1. The source enum, mapping function, and tests are the authority for this inventory; the table must be re-audited whenever the enum changes.

### 13.2 Phase-independence coverage

The six registered legacy phases are:

- `INTENT_RECORDED`
- `APPLIED_UNCONFIRMED`
- `CONFIRMED`
- `RELEASE_INTENT_RECORDED`
- `RELEASED_CONFIRMED`
- `AMBIGUOUS`

Policy v1 creates the same required obligation set for a given exact resource type regardless of which of these phases is stored. The phase may be retained as historical context, but it does not change the required set, evidence allowlist, or gating flag.

The disposable policy test design therefore includes the full Cartesian coverage of twelve registered operation kinds by six phases (72 kind/phase cases), using isolated Run/resource fixtures or equivalent independent source rows. For each case, the expected obligation set is derived from the exact resource type mapping and compared byte-for-byte/field-for-field. It also explicitly asserts that `RELEASED_CONFIRMED` creates the same gating obligations as `INTENT_RECORDED`; a terminal-looking phase never proves absence. This supplements, rather than replaces, the existing legacy enum/mapping tests.

### 13.3 Negative source-schema and mapping coverage

Before any obligation rows are materialized, migration preflight must reject:

- every unknown operation-kind string;
- every kind/resource-type mismatch, including each of the seven supported resource types paired with an incompatible registered kind;
- `APPCONTAINER_SID` under policy v1, without coercion to Profile;
- unknown quarantine reason or policy version;
- null/empty/invalid canonical legacy resource binding;
- duplicate logical obligation identity or incomplete/extra expected obligation set.

For every rejection, the disposable harness must prove the original source database reopens as a fully valid schema-v2 database with original table identity, DDL, rows, indexes, and schema marker unchanged. An unsupported input must not be partially archived or partially assigned obligations.

### 13.4 Existing v2/v3 consumer boundaries found in source review

The current implementation is not yet the event-derived policy contract:

1. `classify_archived_legacy_recovery` gives unresolved quarantine precedence over the pending-operation phase filter. Its separate pending list excludes `RELEASED_CONFIRMED`, but an `UNRESOLVED` quarantine still yields `LEGACY_QUARANTINE_PRESENT`. Preserve this as historical v2 recovery behavior; do not reuse its phase-filtered pending list as the new obligation set.
2. `review_archived_legacy_evidence` also skips `RELEASED_CONFIRMED` rows and returns `ACCEPTED_UNVERIFIED` for otherwise valid provider data. It is not a source of reconciliation decisions and cannot be reused as a required-obligation verifier.
3. The current `classify_v3_lifecycle` derives unresolved legacy state directly from `LegacyQuarantineRecord.disposition == UNRESOLVED`. That is compatible only with the current pre-ledger fixture. It is not compatible with the target contract in which disposition is an immutable migration seed and effective state is derived from all obligation chains and verified evidence.
4. The current v3 lifecycle reviewer already pins a read-only SQLite snapshot and reads archive-related quarantine rows with the v3 journal in that snapshot. The future integration must extend that same snapshot to the complete obligation set, all per-obligation event chains, and evidence-verifier results; it must not perform a second read transaction or trust a mutable projection.
5. The current v3 `ResourceType`/action endpoint registry contains only five native resource types. The legacy `STORAGE_POLICY` and `SERVICE_IDENTITY` evidence domains remain outside it. The new legacy reconciliation layer must not manufacture v3 action endpoints or resource incarnations for them.

### 13.5 Review conclusion and implementation gate

The policy v1 mapping is complete for the twelve currently registered legacy operation kinds and seven mapped resource types, with one explicit schema-permitted but unsupported source value (`APPCONTAINER_SID`). Phase independence and negative mapping behavior are now normative test requirements.

The design is **not implementation-ready for lifecycle integration** until the obligation/event schema, evidence-verifier interface, and event-derived lifecycle aggregation are implemented and independently reviewed together. In particular, changing only the lifecycle disposition predicate or adding a reconciliation write method would be insufficient.

No source code, schema, active database, migration behavior, native resource, Service route, or Worker behavior is changed by this review.


## 14. Evidence verification contract v1 — provenance, authority, and proposition

### 14.1 Purpose and non-equivalence rules

A reconciliation event is an authorized decision record; it is not itself proof of the native proposition. An evidence bundle is a set of claims and source observations; its digest proves only byte identity. A valid signature proves that a key signed a particular envelope; it does not prove that the key was authorized for the resource, that the collector ran in an uncompromised context, or that its claim is true.

The verifier therefore returns a typed decision for one exact obligation. It MUST NOT infer success from any one of these alone:

- a database row, mutable disposition, event kind, operator rationale, or manually supplied status;
- a SHA-256 digest, content-addressed object name, timestamp, or correlation ID;
- a provider-supplied `COMPLETE` flag or `NativeObservation`;
- a valid signature whose signer is not authorized for the exact evidence class, resource type, Service instance, and scope;
- a successful OS API call without checking the API result, returned identity, error state, and observation completeness;
- a historical v2 phase, including `RELEASED_CONFIRMED`, or a v3 journal phase by itself.

Three independent questions MUST be answered: **provenance** (who/what produced these bytes?), **authority** (was that producer trusted and permitted for this proposition at observation time?), and **semantics** (does the verified observation actually establish the exact obligation?).

### 14.2 Evidence envelope

The immutable evidence bundle is stored outside mutable SQLite rows in an append-only/content-addressed evidence store. The event stores the bundle reference and SHA-256 digest. The bundle contains a canonical, versioned envelope with at least:

- envelope schema version and canonical serialization identifier;
- evidence class ID and verifier-policy version;
- exact obligation ID, operation ID, Run ID, Service instance ID, policy version, resource type, opaque legacy resource key, and obligation scope;
- provider ID, provider build/version, provider capability ID, signer key ID, and trust-anchor/policy version;
- challenge ID and cryptographically random one-use nonce issued by the trusted Service ingress for this exact obligation and scope;
- provider sequence/epoch, collection start/end UTC, monotonic duration where available, and declared validity/expiry bound;
- typed proposition and allowlisted observations, with explicit per-field completeness and error status;
- native identity tuple and generation/creation epoch sufficient to distinguish reuse where the OS exposes one;
- source API identifiers and normalized result codes; no raw access tokens, secret material, arbitrary executable payloads, or unbounded OS structures;
- digest of the canonical payload and provider signature over the complete canonical envelope, including the challenge and payload digest.

The exact encoding, signature algorithm, key sizes, certificate format, and canonicalization rules MUST be frozen in a versioned cryptographic profile before implementation. Unknown versions, algorithms, fields that alter semantics, duplicate keys, non-canonical encodings, oversized bundles, and ambiguous serialization MUST be rejected. Do not silently downgrade algorithms or schema versions.

The evidence store MUST provide immutable object semantics, digest verification on every read, bounded object size, and a retention/availability policy. SQLite stores only the immutable reference, digest, and verified metadata needed for indexing; a missing or mismatching object makes the obligation unresolved. A digest is integrity addressing, not a trust decision.

### 14.3 Provider identity and authorization

Provider identity is not a string inside the bundle. A trusted verifier resolves `provider_id` and `key_id` against a closed, locally protected provider registry and trust-anchor set. The registry entry is scoped to:

- permitted evidence class IDs and resource types;
- permitted Service instance(s), Run/obligation scope, and operation types;
- provider binary identity/version and required execution boundary;
- signer key validity interval and revocation status;
- verifier policy version and explicit capability restrictions.

A provider must authenticate to the Service ingress over a mutually authenticated, local-only channel or an equivalently reviewed OS-backed identity mechanism. The Service ingress issues the one-use challenge only after authenticating the provider and authorizing the requested evidence class/scope. The signed response must bind that challenge, exact obligation tuple, provider identity, and collection interval. Replayed, expired, wrong-scope, cross-Run, cross-Service, or previously consumed challenges fail closed.

A code-signing certificate alone does not establish that the currently executing process is the signed binary, that its memory is uncompromised, or that its OS observations are truthful. A process ID, image path, pipe name, SID string, or self-reported executable hash alone is not provider authentication. The implementation must separately specify how the provider's runtime identity and integrity are established on the target Windows version. Until that platform-specific trust boundary is implemented and independently reviewed, the provider remains untrusted.

The operator/Service principal authorizing a `RECONCILED` event and the evidence provider are distinct trust roles. An operator cannot self-assert native facts by uploading a signed narrative; a provider cannot authorize its own reconciliation decision. The event's authenticated actor/authorization reference and the evidence envelope's provider identity/signature must both validate.

### 14.4 Freshness, replay, revocation, and time

Freshness is proposition-specific, not one global five-minute default. Each evidence class defines a maximum observation age, maximum collection duration, clock-skew allowance, expiry rule, and whether a second independent observation is required. The verifier uses a trusted Service clock and the challenge issue/expiry window; provider wall-clock timestamps alone are insufficient.

The one-use challenge and provider sequence/epoch prevent simple replay. The verifier records challenge consumption atomically with the accepted decision/event path. Exact retries of the same event ID and digest remain idempotent; reusing a challenge with a different bundle, obligation, or event is a conflict. Sequence rollback, duplicate sequence with different content, or unexplained provider epoch reset fails closed pending review.

Revocation is checked against current trusted policy, not only the bundle's historical certificate status. A revoked provider/key, withdrawn capability, compromised build, expired trust anchor, or retroactively invalidated evidence class causes affected obligations to become unresolved unless a separately reviewed policy explicitly defines a bounded historical-validity rule. Revocation and expiry never delete prior evidence/events; they change the verifier's current acceptance result and require a new decision/reopen event where appropriate.

### 14.5 Resource-specific semantic verification

The provider registry and verifier policy must define, per evidence class, exact required fields, OS source/API, error handling, identity-generation rules, freshness, and negative/positive interpretation. The general minimums are:

| Evidence class family | Required semantic checks | Insufficient by itself |
|---|---|---|
| Worker identity/state/exit | Exact process object or creation-time identity; PID plus creation epoch where available; owning Run/Job relationship; handle-derived exit state; process-tree/dependent-resource checks when required; distinguish access denied from absence. | PID absent from a single process listing, PID alone, exit code copied from an untrusted process, or stale snapshot. |
| Job identity/membership/cleanup | Exact Job object identity; direct membership enumeration; effective limits and security readback; handle lifecycle; verify all associated processes and dependent resources are quiescent before declaring cleanup. | Job name, one process's membership claim, Job memory accounting as disk quota, or closing one handle without proving other relevant handles/processes. |
| IPC identity/security/absence | Exact server endpoint instance and owning process; effective owner/DACL readback; local-only/remote-client policy; exact connected peer identity; overlapped I/O terminal state; server/client handle closure and inability to accept new connections. | Pipe name, correlation nonce, client PID without retained-process binding, successful echo, or prototype probe result as production authorization. |
| AppContainer profile identity/security/absence | Exact profile identity and SID binding; direct OS existence/owner/security-policy readback; distinguish profile SID from profile object; post-delete absence with race/reuse considerations. | SID string, profile display name, API success code without readback, or treating `APPCONTAINER_SID` as a profile. |
| Workspace identity/state/absence | Volume identity plus file ID/canonical root; reparse-point traversal policy; ACL/owner readback; outstanding handles and child objects; post-cleanup absence across the exact volume/object identity. | Path string, directory-not-found from one lookup, or path normalization without file/volume identity. |
| Storage target/effectiveness | Exact volume/scratch target and effective quota configuration; enforcement test demonstrating the configured hard bound under representative writes; verify failure mode and cleanup of test artifacts. | Job Object memory limits, configured-but-not-effective policy, free-space estimate, or registry/configuration value alone. |
| Service principal/authorization | Exact SID/principal and issuer/domain binding; effective token groups/privileges; ACL evaluation for the scoped object/action; access result from an approved independent verifier. | Account name, SID text, declared group membership, or operator assertion. |

A negative observation must distinguish proven absence from inability to observe. Access denied, API failure, timeout, incomplete enumeration, stale handle, provider crash, and inconsistent snapshots are not `ABSENT_CONFIRMED`; they are unresolved/conflicting. If the underlying OS offers no stable identity or sufficiently strong absence test, the verifier must state that the proposition cannot be established and keep the obligation blocked.

For high-impact propositions, one source may be insufficient even when authenticated. The evidence-class policy must state when independent corroboration is required and how independence is measured (separate collection mechanism, trust boundary, or OS authority). Two reports from the same provider process or the same underlying cached API result do not count as independent evidence.

### 14.6 Verification result model

The verifier returns a structured result, not a boolean. The closed result states are:

- `ACCEPTED`: signature, provider authorization, challenge, exact binding, freshness, revocation, completeness, and resource-specific semantic checks all pass.
- `REJECTED`: a definite invalidity exists (bad signature, wrong binding, unsupported class, revoked signer, malformed or contradictory payload).
- `INCOMPLETE`: required observation fields or independent corroboration are missing.
- `STALE`: observation/challenge is outside the class-specific validity window.
- `UNTRUSTED_PROVIDER`: provenance, runtime identity, or provider authorization is not established.
- `CONFLICT`: evidence sources or observations disagree, identity generation is ambiguous, or sequence/replay checks conflict.
- `UNAVAILABLE`: evidence object/provider/trust metadata cannot be retrieved or verified.

Only `ACCEPTED` can satisfy a required obligation, and only while its evidence remains current under the applicable revocation/expiry policy. All other states are lifecycle-blocking. The result includes stable issue codes, verifier version, trust-policy version, provider/key IDs, evidence digest, checked-at time, and exact obligation revision. It must not include raw secrets or unbounded provider output.

The lifecycle reviewer recomputes or validates the current verifier result for the exact bundle while holding the same pinned SQLite snapshot used for archive, quarantine, obligations, event chains, and v3 journal. If external evidence storage cannot participate in the SQLite snapshot, the object must be immutable/content-addressed and re-read by exact digest; a missing object or digest mismatch blocks. Trust/revocation policy version and verification time are included in the assessment so callers cannot mistake a historical result for current validity.

### 14.7 Reconciliation decision and evidence acceptance are separate gates

For each required obligation, a `RECONCILED` event is valid only when:

1. the actor and authorization decision are authenticated and authorized for this exact operation/Run/obligation;
2. the event is valid in that obligation's append-only revision chain and passes revision CAS/idempotency checks;
3. the event references the exact evidence bundle digest and immutable object reference;
4. the evidence verifier returns `ACCEPTED` for the exact obligation scope and current trust policy;
5. the proposition-specific evidence is not expired, revoked, contradicted, or superseded.

An operator decision cannot override an `UNTRUSTED_PROVIDER`, `INCOMPLETE`, `STALE`, `CONFLICT`, or `UNAVAILABLE` result. A new `REOPENED` event can restore a blocker; it cannot erase history or make invalid evidence valid. A policy/provider revocation discovered after reconciliation causes lifecycle assessment to fail closed even if the historical event remains intact.

### 14.8 Required adversarial tests before implementation approval

The disposable verifier test plan must cover at least:

- canonical encoding, duplicate fields/keys, unsupported schema/algorithm, signature corruption, payload digest mismatch, object substitution, truncation, oversize, and missing evidence object;
- unknown provider/key, wrong trust anchor, expired/revoked key, withdrawn class capability, wrong Service/Run/obligation scope, and provider build/runtime-integrity mismatch;
- absent, reused, expired, cross-scope, and concurrently consumed challenges; duplicate/rolled-back provider sequence and provider epoch reset;
- future timestamps, clock skew, stale evidence, excessive collection duration, expired validity, and class-specific freshness differences;
- exact obligation/archive/resource-key binding, wrong resource type, wrong generation, PID reuse, Job membership mismatch, wrong pipe peer, DACL mismatch, reparse-point substitution, and profile/SID confusion;
- access denied, partial enumeration, timeout, API failure, provider crash, contradictory sources, and false absence claims;
- same-provider duplicate reports versus genuinely independent corroboration;
- evidence revocation/expiry after a historical reconciliation event, followed by lifecycle re-assessment and required reopen behavior;
- actor authorization valid while provider evidence invalid, and provider evidence valid while actor unauthorized;
- trust-policy version change, verifier upgrade, and deterministic re-verification of historical bundles;
- no acceptance based solely on a digest, signature, timestamp, event, operator assertion, v2 phase, or current `ACCEPTED_UNVERIFIED` adapter.

### 14.9 Current implementation status and blockers

The existing `RecoveryEvidence` and `V3RecoveryEvidence` models validate typed shape, exact journal/endpoint binding, timestamps, and freshness. Their own module documentation explicitly says they do not authenticate providers or prove native state; v3 authority is always `UNVERIFIED`. The legacy evidence adapter likewise reports `ACCEPTED_UNVERIFIED`. These are useful untrusted input validators, not implementations of this contract.

No provider registry, protected trust-anchor management, authenticated challenge/response ingress, signed evidence envelope, immutable evidence store, revocation service, or resource-specific trusted verifier currently satisfies this contract. The reserved evidence-class IDs in Policy v1 are identifiers only.

Consequently, no required native-resource obligation can currently be cleared through this design. `STORAGE_POLICY` remains a hard blocker until actual disk quota/scratch enforcement is implemented and independently demonstrated. `SERVICE_IDENTITY` remains blocked pending its dedicated legacy evidence provider and authorization review. The other resource types are design-supported but have no authenticated production evidence provider.

### 14.10 Implementation sequencing gate

After independent review, implementation must proceed in isolated, separately testable slices:

1. Freeze canonical envelope, cryptographic profile, provider capability registry, trust-policy versioning, and verifier result schema.
2. Define target-Windows provider runtime identity/integrity and authenticated local challenge/response ingress; do not assume code signing alone is sufficient.
3. Build a deterministic fake-provider verifier for disposable tests, including adversarial signature, replay, revocation, freshness, and semantic cases. Fake keys/providers must never be accepted by production policy.
4. Implement immutable content-addressed evidence storage and exact-digest retrieval.
5. Implement per-class semantic verifiers only after each native observation source and its limitations are documented and independently reviewed.
6. Integrate current verifier results with the event-derived obligation state in the existing single lifecycle snapshot.
7. Extend migration harness and fault injection; conduct independent security review before considering Service ingress or schema cutover.

This contract is design-only. It authorizes no native provider, production trust root, Service ingress, Worker execution, active database change, or migration.


## 15. Disposable schema implementation checkpoint — obligation and event ledger

The first schema slice is implemented in the isolated full-Service schema-v3 fixture and disposable migration harness. It does not activate the schema in the Service or mutate an active database.

### 15.1 Persisted obligation set

The table legacy_quarantine_obligations stores the deterministic policy-v1 obligation identity and exact archive/quarantine binding: obligation ID, operation ID, Run ID, obligation kind, resource type, opaque resource key, policy version, lifecycle-gating flag, resolution scope, and the bounded evidence-class allowlist serialization.

The table has composite foreign-key binding to the exact quarantine operation/Run pair, uniqueness for (operation_id, run_id, obligation_kind), and uniqueness for the complete event-parent identity. The obligation set is migration-seeded: INSERT is permitted only during the migration transaction before immutability triggers are installed; subsequent INSERT/UPDATE/DELETE attempts are rejected.

### 15.2 Append-only event chain

The table legacy_quarantine_reconciliation_events stores the decision ID, exact obligation/archive/Run binding, event kind, monotonic revision, prior decision ID, actor and authorization references, bounded rationale, optional evidence reference/digest/class, UTC timestamp, and decision digest.

Composite foreign keys bind each event to its exact obligation and bind a predecessor to an event on the same obligation chain. SQLite triggers enforce:
- revision starts at one and remains contiguous;
- the predecessor is exactly the current chain head;
- the first event is RECONCILED;
- subsequent RECONCILED and REOPENED events alternate;
- existing events cannot be updated or deleted;
- conflicting decision IDs or obligation/revision identities are rejected before SQLite conflict handling, preventing INSERT OR REPLACE from rewriting an existing event.

The schema stores actor/authorization references and evidence metadata only. It does not authenticate the actor, verify provider provenance, validate the evidence object, or establish native truth. Those checks remain separate implementation gates.

### 15.3 Immutable quarantine seed and migration materialization

The quarantine disposition is constrained to UNRESOLVED and the quarantine seed rows cannot be updated or deleted. The disposable migration harness now uses Policy v1 to materialize the complete deterministic obligation set for every archived row before installing immutability triggers. Unsupported kind/resource pairs, including APPCONTAINER_SID, abort the transaction and must reopen as unchanged valid v2.

The full schema verifier now checks exact table/column inventories, indexes, constraints, composite foreign keys, and trigger inventory. Existing schema-v3 fixture files that lack these exact objects are rejected; no in-place schema revision is attempted.

### 15.4 Scope and next gate

Implemented: schema fixture, exact schema verification, deterministic obligation materialization in the disposable migration harness, append-only/chain triggers, and rollback failpoint after obligation materialization.

Not implemented: Store append/read APIs, actor authentication/authorization, cryptographic evidence verification, evidence-object storage, event-chain semantic verifier, lifecycle aggregation, or Service ingress. The migration harness creates no reconciliation events and clears no obligation. Active Service databases remain v2; no production migration, Service activation, Worker execution, or native operation is authorized.


## 16. Pure event-chain validator — first semantic slice

A platform-neutral pure validator is added in `service_action_v3_legacy_quarantine_chain.py`. It validates one complete obligation chain against the immutable obligation identity: exact obligation/operation/Run binding, registered event kinds, contiguous revisions, exact predecessor, alternating RECONCILED/REOPENED transitions, bounded actor/authorization/rationale references, canonical UTC timestamps, evidence-field rules, obligation evidence-class allowlist, and SHA-256 over canonical semantic event content.

The validator deliberately reports `RECONCILED_EVENT_RECORDED`, not a resolved/accepted state. It has no actor authenticator, authorization authority, evidence-object reader, provider trust registry, freshness/revocation service, or native semantic verifier. A valid digest proves only that the supplied event fields match that digest. Lifecycle must continue to treat every quarantine seed as blocking until those independent gates are implemented and integrated.

Tests cover empty and reconciled/reopened chains, binding substitution, revision/predecessor errors, non-alternation, invalid timestamps, evidence-class substitution, digest tampering, and informational non-gating obligations. The module is not yet wired into Store writes, production schema verification, migration execution, or Lifecycle.


## 17. Snapshot verifier integration for obligation event chains

The schema-v3 semantic verifier now loads all immutable obligation rows and all reconciliation events through the caller-supplied active SQLite transaction, groups events by obligation, and runs the pure chain validator for each obligation. Events with no obligation are reported separately. The production lifecycle reviewer already invokes this verifier on its pinned read transaction before reading Run-scoped quarantine and resource projections; therefore chain structure is checked against that same SQLite snapshot.

This is structural verification only. The verifier does not authenticate actor or authorization references, open evidence objects, verify provider signatures/trust/freshness/revocation, or establish native resource state. A valid chain does not clear the immutable quarantine seed and does not change lifecycle classification. Missing policy-obligation coverage is a separate follow-on invariant; this slice validates every persisted obligation and rejects orphan events without treating a partial set as complete.


## 18. Exact policy-v1 obligation coverage in semantic verification

The schema-v3 semantic verifier now rebuilds the deterministic obligation set for every archived operation with a matching quarantine seed, using the immutable policy-v1 mapping and the exact archived operation kind, resource type, resource key, phase (validation only), and quarantine reason. It compares deterministic IDs and every persisted policy field, including the ordered allowed-evidence-class list.

The verifier reports missing, unexpected, duplicate logical, orphaned, and policy-mismatched obligations. Unsupported or inconsistent archived source rows are reported as policy-source errors; the verifier never repairs or manufactures obligations. All reads and comparisons use the same caller-owned SQLite read transaction as archive, quarantine, and event-chain verification.

This establishes persisted set completeness and consistency only. It does not authenticate operators, authorize reconciliation, validate provider trust or evidence semantics, prove current native state, or clear any quarantine. An informational historical obligation is still required by policy even though its blocks_lifecycle flag is false.

## 19. Lifecycle fail-closed regression — structural events are not authority

The production v3 lifecycle classifier continues to treat every immutable legacy quarantine seed as unresolved. This is intentionally conservative: neither a structurally valid RECONCILED event chain nor a matching decision digest authenticates the actor, authorizes the decision, verifies an evidence provider, or establishes current native resource state.

A regression test now seeds a complete Policy-v1 obligation set and a structurally valid RECONCILED event for every obligation while deliberately using untrusted actor/authorization references and unverified evidence references. The semantic verifier accepts the persisted structure, but lifecycle remains `LEGACY_QUARANTINE_PRESENT`; the Run remains in the recovery-candidate set.

The recovery-candidate Store query also continues to treat the immutable `UNRESOLVED` quarantine seed as a blocker. This is safe for the current stage because the schema and semantic verifier require that seed to remain unchanged. When event-derived resolution is eventually implemented, the lifecycle classifier and recovery-candidate query must be changed together and must consume the same verified effective state; changing only one would create inconsistent recovery semantics.

Windows test evidence supplied for commit `d8cd986`: focused lifecycle/event-chain-verification tests **33 passed**; complete `test_algorithm_api_sandbox_service_action_v3_*.py` suite **320 passed**. This verifies the current fail-closed behavior only. It does not demonstrate actor authentication, provider trust, evidence semantics, event-write authorization, or native cleanup.

## 20. Non-production evidence-envelope verifier contract — first implementation slice

Added `service_action_v3_legacy_quarantine_evidence.py` as a pure, isolated contract. It does not read a database, write reconciliation events, mutate quarantine, or participate in Lifecycle.

The immutable envelope binds the exact Service, Run, operation, obligation, policy, resource type/key, obligation scope, evidence class, provider/build/capability/key identifiers, trust-policy version, one-use challenge identifier/nonce, provider sequence/epoch, collection interval, expiry, proposition, payload digest, and signature algorithm identifier. Payload bytes are limited to 1 MiB and must be canonical UTF-8 JSON objects; duplicate keys, non-canonical encodings, malformed payloads, and oversized objects are rejected. Object reference and digest must match the exact reference recorded by the reconciliation event.

Freshness is supplied by a versioned evidence-class policy; the verifier rejects excessive observation age, collection duration, future timestamps, and expired evidence. The backend must explicitly report signature validity, provider trust, capability authorization, challenge validity/replay, current revocation state, and proposition semantics. These gates map to the closed result states ACCEPTED, REJECTED, INCOMPLETE, STALE, UNTRUSTED_PROVIDER, CONFLICT, and UNAVAILABLE. Missing backend or unavailable dependencies cannot produce ACCEPTED.

**Trust boundary:** no production cryptographic profile, trust registry, challenge issuer/consumer, revocation service, evidence object store, or native semantic provider is implemented. The deterministic fake backend exists only in tests and must never be wired into production. An injected backend is a privileged Service-owned boundary and requires independent platform/security review. The module is not connected to event writes, actor authorization, lifecycle, recovery, migration, or active databases. This slice cannot clear any quarantine. Storage Policy and Service Identity remain blocked.


### P3 evidence-envelope verifier — strict backend result typing

- Tightened the backend assessment contract so `signature_valid` accepts only an actual Boolean or `None`; Python integers such as `0` and `1` are not accepted through Boolean equality semantics.
- Added negative tests for integer and string substitutes. This is input-contract hardening only; it does not authenticate a backend or make a test backend trusted.


### P3 evidence verifier — pass the detached signature to the trust backend

- Source review found the backend received canonical signed bytes but not the detached `EvidenceBundle.signature`, making cryptographic signature verification impossible through the declared interface.
- The backend protocol and invocation now pass the exact bundle signature separately; a regression test asserts exact delivery.
- This closes an interface omission only. It does not choose a cryptographic algorithm, implement signature verification, establish provider trust, or enable lifecycle reconciliation.


## 20. Cryptographic profile decision — evidence signatures v1

### 20.1 Selected profile

Freeze one non-negotiated profile for the first Windows implementation:

- Profile ID and exact envelope `signature_algorithm`: `WDS-ECDSA-P256-SHA256-CNG-P1363-LOW-S-V1`.
- Signature primitive: ECDSA over NIST P-256 with SHA-256, using Windows CNG's `BCRYPT_ECDSA_P256_ALGORITHM` and `BCryptVerifySignature`.
- The verifier hashes the profile-defined signing message with SHA-256 and passes the resulting 32-byte digest to CNG. No DER, RSA, EdDSA, HMAC, algorithm negotiation, or fallback is accepted by this profile.
- Signing message: ASCII domain separator `WDS-LEGACY-QUARANTINE-EVIDENCE-V1\0`, followed by the canonical envelope byte length as an unsigned 64-bit big-endian integer, followed by the exact canonical envelope bytes. Payload bytes are bound through the envelope's SHA-256 payload digest.
- Binary signature representation: exactly 64 bytes, fixed-width big-endian `r || s` (32 bytes each), corresponding to the P-256 ECDSA pair. The wire text is canonical unpadded Base64url; decoding must produce exactly 64 bytes and re-encoding must reproduce the input exactly.
- Canonical signature constraint: `1 <= r < n` and `1 <= s <= floor(n/2)`, where `n` is the P-256 subgroup order. Reject non-canonical/high-S signatures before CNG verification. Signers must normalize to low-S.
- Public key representation in the trust registry: SEC1 uncompressed point, exactly 65 bytes (`0x04 || X[32] || Y[32]`); reject any other encoding, invalid point, or curve. Registry key thumbprint is SHA-256 over these exact 65 bytes. The CNG adapter converts the validated point to the documented `BCRYPT_ECCPUBLIC_BLOB` structure for import.

This is a fixed profile, not a claim that CNG itself provides the entire trust decision. Microsoft documents the P-256 ECDSA CNG algorithm identifier, ECC public-key blob coordinates, and BCrypt signature verification API. The target Windows matrix and exact raw-signature interoperability must still be verified by known-answer tests and a native Windows probe before the adapter is accepted. See Microsoft CNG references: algorithm identifiers, ECC key blob layout, BCryptImportKeyPair, and BCryptVerifySignature.

### 20.2 Provider key registry contract

The host verifier resolves `(provider_id, key_id, trust_policy_version)` only through a closed, locally protected registry. The envelope never supplies or creates trust. Each immutable key record binds:

- provider ID, key ID, public-key thumbprint, and exact public key;
- allowed evidence classes, resource types, Service instance scope, and capability IDs;
- activation time, retirement time, and explicit state;
- registry revision and trust-policy version.

Key IDs are never reused. Trust is provisioned out-of-band by a reviewed deployment/administrative process; no trust-on-first-use, self-registration, remote key download, or bundle-carried trust anchor is allowed. Registry storage must be outside user-writable project/config paths, protected by the eventual Service identity's ACL, and have its effective ACL read back and checked. Until a protected Service identity and provisioning path exist, the registry remains a design contract and no key is trusted.

Rotation is explicit and monotonic: a retired key may be considered only for evidence whose signed collection interval is wholly within that key's authorized validity window and whose policy explicitly permits historical verification. Revocation is terminal for acceptance; revoked keys never satisfy obligations, including historical ones, unless a separately reviewed incident policy explicitly says otherwise. Registry rollback, duplicate key IDs, unknown policy versions, overlapping ambiguous records, stale registry snapshots, or missing revocation state fail closed.

Provider signature validity, provider identity/integrity, capability authorization, challenge/replay, revocation, and proposition semantics remain separate required gates. A valid signature alone does not establish any of the latter. The operator/Service actor authorization remains an independent trust path.

### 20.3 Implementation constraints and acceptance gates

1. Add pure profile constants, strict Base64url/P-256 scalar/low-S validation, domain-separated signing-message construction, and published deterministic test vectors. No private key or production trust anchor belongs in the repository.
2. Implement an injected CNG adapter using BCrypt only after the pure vectors pass. Import public keys only; the verifier must never load provider private keys. Check every NTSTATUS and every native handle close; preserve primary and cleanup failures.
3. Test CNG import/verify with a known-answer vector, altered message, altered signature, wrong key, malformed point, high-S, truncated/oversized encoding, and unsupported algorithm. A native Windows test must prove exact signature-format interoperability; Mock tests alone are insufficient.
4. Add a protected registry reader and provisioning/rotation/revocation design only after Service identity, installation ACL, and authenticated provider ingress are defined and tested. Never accept a registry path or trust anchor supplied by an evidence bundle.
5. Keep the fake backend test-only. Do not connect this profile, CNG adapter, or registry to Lifecycle, reconciliation writes, active databases, migration, Worker, or native resource cleanup until independent security review approves the entire trust chain.

No cryptography dependency is added: the selected verification primitive is Windows CNG. Non-Windows tests must use deterministic vectors and injected API doubles, not an alternate production crypto implementation. The actual signer/provider key lifecycle is outside this verifier and remains unimplemented. This decision does not assert FIPS validation, TPM-backed key storage, protected Service identity, or Stage 3 readiness.


### P3 — Pure cryptographic profile encoding slice

- Added a platform-neutral helper module for the frozen WDS-ECDSA-P256-SHA256-CNG-P1363-LOW-S-V1 wire profile.
- Implemented domain-separated signing-message construction (domain || uint64_be(length) || canonical envelope), SHA-256 digest preparation, strict 86-character unpadded Base64url decoding, fixed-width P1363 scalar-range checks, and low-S enforcement.
- Implemented SEC1 uncompressed P-256 public-point validation and conversion to the documented CNG ECC public-key blob; the thumbprint is SHA-256 over the exact 65-byte SEC1 encoding.
- Added deterministic known-answer tests for signing bytes/digest and the P-256 generator public-key blob, plus malformed encoding, scalar-boundary, high-S, and off-curve rejection tests.
- This module does not verify ECDSA signatures, import a key into Windows CNG, establish provider trust, authenticate a provider, or clear quarantine. The production evidence backend remains unavailable. Native Windows CNG interoperability and independent known-answer signature verification remain mandatory next gates.


### P3 Windows CNG signature-verification adapter slice

- Added an injected CNG API contract and a Windows-only ctypes adapter for BCryptOpenAlgorithmProvider, BCryptImportKeyPair, BCryptVerifySignature, BCryptDestroyKey, and BCryptCloseAlgorithmProvider.
- Added strict public-key-only P-256 import and signature verification using the frozen profile's SHA-256 digest and 64-byte P1363 signature. STATUS_INVALID_SIGNATURE is a negative result; other NTSTATUS values fail explicitly.
- Handle cleanup attempts key destruction and algorithm-provider closure independently. Any cleanup error is surfaced as uncertain native-handle state; it is never converted into a successful verification.
- Added injected API tests and an opt-in native Windows known-answer probe (WDS_RUN_WINDOWS_CNG_SIGNATURE_PROBE=1) using a test-only RFC 6979 vector. No private key is included in production source.
- This adapter is not a provider trust registry, does not authenticate caller/provider identity, does not establish evidence capability or proposition truth, and is not connected to Lifecycle or quarantine reconciliation. Native Windows execution remains pending.


## 21. Service identity prerequisite for evidence-provider trust

The cryptographic profile and public-key registry are not sufficient to establish trust. The future evidence backend needs a protected process identity, protected executable, protected trust-registry path, controlled update authority, and a separately authenticated Host ingress.

The proposed candidate and acceptance matrix are recorded in `p2-sandbox-service-identity-trust-provisioning-design.md`. In summary, the candidate is a dedicated own-process SCM Service running as LocalService with a restricted service SID; the Service consumes a read-only machine-wide provider registry below ProgramData, while only an explicit elevated provisioning path may update it. Provider code is fixed product-owned Service code for the first implementation; no arbitrary provider/plugin loading or unauthenticated external provider IPC is allowed.

This does not resolve Host-to-Service authentication, which still requires connected-client token inspection/impersonation, authorization, and guaranteed revert. The current P4.2 endpoint prototype provides none of those properties. It also does not establish private-key custody, semantic evidence truth, or disk quota enforcement. No Service installation or production trust is authorized.
