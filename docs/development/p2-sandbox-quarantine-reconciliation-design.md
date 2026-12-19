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
