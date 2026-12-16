# Schema-v3 Run Lifecycle Completion Contract

**Status:** isolated v3 lifecycle assessment and transaction guard implemented; focused guard tests verified by user  
**Scope:** isolated/full-Service schema-v3 lifecycle policy only  
**Date:** 2026-12-16

## 1. Purpose and boundary

The active `SQLiteServiceStateStore` remains schema v2. Its current
`transition_run(..., target_state=RELEASED)` and
`mark_failed_cleanup_complete()` checks are intentionally v2-only and inspect
`resource_operations`. This contract defines the replacement policy for a
future schema-v3 cutover. It does not change those active v2 methods.

The v3 policy is a **journal-completion assessment**, not proof of native
operating-system state. Persisted `CONFIRMED` phases are reported outcomes;
the current v3 evidence adapter still has authority `UNVERIFIED`. Therefore
a successful journal assessment must not, by itself, authorize native
termination, deletion, ACL changes, resource release, Service activation, or
Worker resume. Those actions remain blocked until provider authentication and
resource-specific native evidence are independently established.

## 2. Two independent gates

A Run may be considered journal-complete only when both gates pass:

1. **Attempt gate:** every action attempt for the Run is in
   `CONFIRMED` or `NO_EFFECT_CONFIRMED`. Any
   `INTENT_RECORDED`, `APPLIED_UNCONFIRMED`, or `AMBIGUOUS` attempt blocks
   completion, regardless of resource type.
2. **Legacy gate:** no `legacy_operation_quarantine` row for the Run has
   disposition `UNRESOLVED`. Archived v2 rows are never interpreted as
   sequenced v3 attempts and are never considered released based on legacy
   timestamps or phases.

The Run's `recovery_required` flag is not a substitute for either gate.
Quarantine remains independent so a terminal `RELEASED` Run can be surfaced
for review without violating the Run-state invariant.

## 3. Resource materialization and closure

An incarnation row reserves a resource identity; it does not prove that the
native resource was successfully created. For each
`resource_incarnations` row belonging to the Run:

- Resolve the creator action using `created_by_operation_id`; it must be a
  registered Create action for the exact resource key, Run, and resource type.
- Examine **all** Create attempts bound to that exact resource incarnation,
  not just the reservation-origin attempt. A retry can follow a
  `NO_EFFECT_CONFIRMED` Create attempt and use the next resource sequence.
- If no Create attempt for the incarnation is `CONFIRMED`, and all Create
  attempts are `NO_EFFECT_CONFIRMED`, the incarnation was never journaled as
  materialized and does not require a release action.
- If any Create attempt is `CONFIRMED`, the incarnation is materialized for
  lifecycle accounting and must have at least one matching confirmed closure
  action.
- Any unresolved attempt still blocks completion under the attempt gate,
  including unresolved Create retries and unresolved closure attempts.

The closed registry's resource-to-closure mapping is:

| Resource type | Confirmed closure action | Endpoint binding |
| --- | --- | --- |
| `WORKSPACE` | `RELEASE_WORKSPACE` | PRIMARY |
| `APPCONTAINER_PROFILE` | `DELETE_PROFILE` | PRIMARY |
| `IPC_ENDPOINT` | `CLOSE_IPC` | PRIMARY |
| `JOB_OBJECT` | `TERMINATE_JOB` | PRIMARY |
| `WORKER_PROCESS` | `TERMINATE_JOB` or `TERMINATE_PROCESS` | RELATED for Job termination; PRIMARY for direct process termination |

A confirmed `TERMINATE_JOB` closes both the exact Job incarnation in its
PRIMARY endpoint and the exact Worker incarnation in its RELATED endpoint.
It must not be generalized to other Workers or Jobs. A confirmed
`TERMINATE_PROCESS` closes only its exact PRIMARY Worker incarnation.
The registry's preconditions (including process-tree exit, dependent-resource
quiescence, membership readback, and known-unassigned requirements) remain
separate prerequisites; the lifecycle assessor must not recreate or weaken
them.

A `NO_EFFECT_CONFIRMED` closure attempt does not close a resource. It merely
permits a later, separately sequenced retry. At least one matching closure
attempt must reach `CONFIRMED`.

## 4. Non-closure actions

The following confirmed actions do not establish resource closure:

- `CONFIGURE_WORKSPACE_ACL`
- `CONFIGURE_JOB_LIMITS`
- `ASSIGN_WORKER_TO_JOB`
- `RESUME_WORKER`
- any Create action

A Run with all attempts terminal can still be incomplete because one or more
materialized resources have no confirmed closure action. In particular,
“every attempt is resolved” is not equivalent to “every resource is released.”

## 5. Assessment result

Implement a pure, immutable lifecycle assessment with explicit outcomes and
reason codes. It must report at least:

- journal verification failure;
- unresolved legacy quarantine;
- unresolved action attempts;
- materialized resources missing confirmed closure;
- journal complete.

The assessment should identify blocking operation IDs and resource
incarnation keys deterministically. It must be read-only and consume a single
SQLite snapshot that includes Run state, Service instance identity, action
attempts/endpoints, resource incarnations, and legacy quarantine. It must not
read these through independently opened connections.

Do not collapse the separate blocker families into a generic Boolean. The
caller needs to distinguish an unresolved attempt from an unclosed resource
and from legacy quarantine.

## 6. Run transition integration at future cutover

At the v3 cutover boundary:

- Transition to `RELEASED` must run the complete v3 journal lifecycle policy
  and reject unresolved legacy quarantine.
- Failed-run cleanup completion must run the same resource closure policy and
  reject unresolved legacy quarantine, while preserving `FAILED` as the
  terminal execution result.
- These checks and the Run state update/CAS must occur in the **same
  `BEGIN IMMEDIATE` transaction**. A separate read-only assessment followed
  by a later write is vulnerable to a concurrent action intent or phase change.
- The transition must not mutate quarantine disposition or invent a v3 action
  to absorb an archived v2 row.
- The isolated `SQLiteProductionV3RunLifecycleController` implements these
  guards without changing the active v2 Service store. `release_run()` permits
  only `CLEANUP_PENDING` → `RELEASED`; `mark_failed_cleanup_complete()` applies
  the same lifecycle assessment to a `FAILED` Run while preserving its failure
  result. Both operations assess, verify, compare-and-swap, and append the
  transition journal within one `BEGIN IMMEDIATE` transaction.
- The active v2 implementation remains unchanged until migration, production
  adapters, and all consumer cutovers are complete.

The policy must also reject new action intents for terminal Runs, as the v3
store already does. The same transaction must re-check the Run state and
lifecycle blockers immediately before the terminal state update.

## 7. Required test matrix

### Attempt and quarantine gates
- Each nonterminal phase blocks completion.
- `CONFIRMED` and `NO_EFFECT_CONFIRMED` pass the attempt-outcome gate.
- Any unresolved legacy quarantine blocks, including for a
  `RELEASED` Run whose `recovery_required` flag is false.
- Reconciled quarantine does not block; archive rows remain immutable and
  separate from v3 attempts.

### Resource closure mapping
- Each materialized resource type requires its exact registered closure.
- Missing closure blocks even when all attempts are otherwise terminal.
- `NO_EFFECT_CONFIRMED` closure does not count as closure.
- A later confirmed retry does count.
- `TERMINATE_JOB` closes only its exact PRIMARY Job and RELATED Worker.
- `TERMINATE_PROCESS` closes only its exact PRIMARY Worker.
- A confirmed closure for another resource key, Run, or endpoint role does
  not count.
- Configuration, assignment, resume, and Create actions never count as
  closure.

### Create retry and reservation semantics
- A reservation whose Create attempts are all
  `NO_EFFECT_CONFIRMED` does not require closure.
- A later confirmed Create retry makes the incarnation materialized and
  requires closure.
- A confirmed Create attempt requires closure even when the reservation's
  original `created_by_operation_id` belongs to an earlier no-effect attempt.
- An unresolved Create attempt blocks independently of materialization.

### Integrity and atomicity
- Invalid action journal or endpoint binding fails closed.
- The assessment uses one consistent SQLite snapshot.
- `release_run()` rejects any source state other than `CLEANUP_PENDING`,
  and `mark_failed_cleanup_complete()` rejects any state other than `FAILED`.
- Stale expected state versions are rejected without transition-journal
  mutation.
- Terminal Run transition and lifecycle check are atomic under one
  `BEGIN IMMEDIATE` transaction.
- A competing writer cannot acquire a write reservation between lifecycle
  assessment and terminal Run update.
- Failure at any lifecycle check leaves Run state/version and transition
  journal unchanged.
- Successful release increments the state version, clears
  `recovery_required`, and appends the transition journal; successful failed
  cleanup clears `recovery_required` while preserving `FAILED` and its
  `failure_code`.
- No test or implementation treats journal completion as authenticated
  native-state proof.

## 8. Implementation order

1. **Implemented.** Added a read-only resource-incarnation query to the
   production v3 store, returning a distinct immutable DTO and supporting
   caller-owned read snapshots.
2. **Implemented; user-run tests pending.** Added
   `service_action_v3_lifecycle.py` with a pure lifecycle classifier and a
   production reviewer. The reviewer pins one read-only SQLite snapshot,
   runs full schema/semantic verification, then reads all Run attempts,
   resource incarnations, and legacy quarantine from that same snapshot.
3. **Implemented and partially verified.** Tests cover materialized
   Workspace closure, no-effect Create reservations, unresolved action
   attempts, independent legacy quarantine, stale-version rejection, and
   successful/blocked release and failed-cleanup transitions. The focused
   lifecycle-guard module previously passed (8 tests). Additional tests now
   cover unresolved action attempts and legacy quarantine blocking
   `mark_failed_cleanup_complete()`, repeated failed-cleanup completion,
   rejection from a non-FAILED state, repeated release without duplicate
   journal insertion, and invalid UTC timestamps. These additions are
   committed but await the user's local test run. The separate
   production-store and v3-evidence modules were also verified by the user
   (27 passed); the preceding broad run reported 309 passed but omitted those
   two modules because of a malformed production-store path and an omitted
   evidence module. Extend coverage for every resource type, exact Job/Worker
   endpoint-role mapping, confirmed closure retries, and malformed bindings.
4. **Implemented and focused-test verified.** Added the separate
   `SQLiteProductionV3RunLifecycleController` transaction guard for future
   production Run transitions; it is not wired into the active v2 store.
5. Only after migration and consumer audit, replace the v2 lifecycle
   predicates in the production cutover path.

## 9. Explicitly out of scope

This contract does not implement v2-to-v3 migration, native evidence
authentication, a Native Provider, OS resource observation, cleanup,
termination, Service installation/activation, Worker resume, hard storage
quota enforcement, or arbitrary user-algorithm execution.
