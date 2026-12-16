# P2 — Native Evidence Provider Trust-Boundary Review

**Status:** Architecture decision record; no production provider implemented or authenticated  
**Branch:** `work/p2-windows-sandbox`  
**Related:** `p2-sandbox-native-resource-discovery-contract.md`, `p2-sandbox-v3-recovery-evidence-adapter-contract.md`, `p2-sandbox-schema-v2-to-v3-migration-readiness.md`

> This review defines the trust boundary for a future read-only native evidence provider. It does not implement a provider, authenticate the Host, activate the Service, migrate the active database, or authorize any native mutation.

## 1. Decision summary

Do not implement a Windows resource-discovery provider yet.

The v3 evidence DTO and read-only review adapter are useful policy components, but they accept a Python callable supplied by their caller. That seam is intentionally testable and is not an authority boundary. A typed result, exact journal binding, freshness check, service-instance identifier, or provider object identity cannot establish that the producer actually queried Windows or that its result is truthful.

The future production shape is:

`Service process (protected identity and code) → Service-owned provider factory → resource-type-specific read-only native adapters → immutable evidence DTO → pure v3 evidence review`

The provider must be constructed by fixed product code inside the trusted Service boundary. Host requests, plugin code, database fields, environment variables, caller-supplied factories, and persisted Python objects must never select or replace it.

The provider's authority comes from the independently protected Service execution boundary and its direct use of native query APIs—not from fields included in its own evidence result.

## 2. Current implementation facts and blockers

1. `service_action_v3_evidence.py` validates DTO shape, exact v3 journal binding, and wall-clock freshness. It always reports `V3EvidenceAuthority.UNVERIFIED`.
2. `service_action_v3_evidence_review.py` accepts an injected `EvidenceProvider` callable. This is a pure review/test seam; the callable is not authenticated.
3. `SQLiteProductionV3RecoveryReviewer` reads the isolated full-Service v3 fixture and materializes its journal assessment from one SQLite snapshot. The active Service state store remains schema v2; v3 has not been migrated or cut over.
4. The v2-to-v3 migration readiness audit still has legacy-consumer and lifecycle integration work. The native discovery contract requires durable resource identity and ordering guarantees before native adapters are built.
5. The Host and Service same-user authentication problem remains unresolved. A process running under the expected interactive user, knowing a run ID/nonce, or presenting a matching path/command line is not authenticated.
6. Hard per-run and aggregate workspace quota enforcement remains an independent open gate.
7. Several resource types are not recoverable after process restart with the current mechanisms. In particular, anonymous pipe handles are process-local, and the current unnamed Job Object cannot be reopened by a restarted Service.

These are independent blockers. Passing evidence DTO/reviewer tests does not close any of them.

## 3. Threat model and trust assumptions

### 3.1 In-scope adversary

Assume an unprivileged process running as the same interactive user as the GUI Host may:

- connect to user-accessible IPC endpoints;
- read or modify user-writable files, environment variables, and process launch arguments;
- create processes with expected names or command lines;
- know public run IDs, resource keys, correlation values, and object names;
- submit forged DTOs and replay old observations;
- race native enumeration and object replacement;
- cause provider timeouts, partial enumeration, access denial, and unexpected errors.

The design must not treat knowledge of an identifier as proof of ownership or authority.

### 3.2 Explicitly excluded assumptions

This phase does not claim protection against a local administrator, kernel compromise, arbitrary code execution inside the trusted Service process, or compromise of the trusted product signing/build pipeline. Those require separate platform and deployment controls.

### 3.3 Trust roots

The eventual authority chain requires all of the following:

- A product-controlled Service executable and dependency set installed in a location not writable by the interactive user.
- A dedicated Service security identity (preferably a service SID and a service account distinct from the interactive user), with least privilege.
- Service-private database, configuration, and runtime directories whose ACLs exclude ordinary interactive-user write access.
- A Service startup path that verifies the expected executable/dependency integrity before constructing recovery components.
- A fixed provider factory invoked only by Service-owned startup code.
- A Host-to-Service transport that authenticates the approved Windows user/logon-session client and enforces per-operation owner authorization. Under the accepted threat model it does not prove the exact Host executable; see `p2-sandbox-client-authentication-decision.md`.

A service SID or protected directory is a required building block, not proof by itself that the complete deployment is secure. The actual service configuration, token, ACLs, executable integrity, and IPC behavior must be observed and tested on Windows.

## 4. Provider construction and authority rules

### 4.1 Construction

The provider must be instantiated once by the Service-owned startup composition root. The factory must not accept a module name, class name, DLL path, Python import path, command line, or arbitrary options from the Host or journal.

The provider interface exposed to recovery should be narrow and read-only. It receives immutable persisted DTOs, not raw database connections, writable stores, Host request objects, or arbitrary paths.

### 4.2 No self-asserted authority

Do not add an `authority`, `trusted`, `verified`, signature, or Boolean field to `V3RecoveryEvidence` that the provider can populate itself.

A provider-generated HMAC or signature is not sufficient if the same untrusted producer controls the key or can ask the signing component to sign arbitrary claims. A signature is meaningful only when the signing key and signing policy are outside the producer's control and the verifier independently authenticates the signer and the signed observation context.

Do not use Python object identity, a private constructor, a module path, a PID, or a matching executable path as a substitute for OS-enforced process isolation and code integrity.

### 4.3 Native observation path

The first production implementation should prefer an in-process provider inside the protected Service process, using direct, read-only Windows query APIs. This avoids creating a second privileged helper and an additional IPC trust boundary.

If a separate native helper is later required, it must have its own protected executable, process identity, restricted token, authenticated Service-only channel, startup nonce bound to the Service instance, and explicit crash/replay behavior. A helper process is not automatically more trustworthy because it is written in native code.

The provider must acquire only the minimum query rights needed. It must not request terminate, write-DACL, write-owner, delete, or other mutation rights as part of evidence collection. Any action executor remains a separate future component.

## 5. Host authentication is a separate gate

Native provider authority and Host authentication must not be conflated.

A genuine Service may be protected from the interactive user while accepting requests from another process in the same user/logon session. This is an accepted caller class only if the Service constrains it to its own bounded allocation and prevents privilege escalation and cross-owner access. Conversely, an authenticated session request does not prove that a native object belongs to a Run.

The Host protocol therefore needs an independently reviewed design that answers:

- What OS identity is authorized to connect?
- Which local user/logon-session contexts are authorized, and how are hostile same-session clients constrained to their own bounded allocation?
- Who issues and protects any capability or secret?
- How are client process identity and creation time bound to the connection?
- How are replay, reconnect, stale instances, and concurrent clients handled?
- What prevents a same-session process from obtaining Service privileges, another owner's resources, arbitrary paths/commands, or exceeding per-session and aggregate limits?

A user-SID ACL, nonce, or pipe name does not distinguish the Host executable; that stronger property is not claimed by the accepted model. Do not mark the native user/session gate closed until concrete transport, impersonation, session-binding, isolation, and adversarial tests pass.

## 6. Resource-specific discovery policy

There will be no universal `is_resource_alive()` implementation. Each registered resource type needs a dedicated adapter and an explicit discovery-completeness statement.

| Resource | Required identity evidence | Current restart limitation / disposition |
|---|---|---|
| Worker process | PID plus process creation identity, immutable process identity, expected image/runtime identity, token context, and Service/run launch binding | PID alone is insufficient. Query-only handle acquisition and race checks are required. |
| Job Object | Exact Job incarnation, protected security descriptor/creator binding, Worker membership, and configured limits | Current Job is unnamed and cannot be reopened after Service restart. Ambiguous until a reviewed named-Job design is implemented and verified. |
| Anonymous IPC | Exact process/handle lifetime and endpoint ownership | Lost anonymous-pipe handles cannot be reconstructed. Do not claim absence solely because the Service restarted. |
| AppContainer profile | Exact profile identity/SID plus Service-owned creation record and run/resource binding | Name or SID alone is insufficient. Profile deletion and SID-related state are separate postconditions. |
| Workspace | Canonical volume and path, file ID, reparse-point-safe traversal, owner/DACL, incarnation binding, and all dependent writable locations | Path/marker existence is insufficient. Hard quota and aggregate storage enforcement remain unverified. |

If discovery is unsupported, incomplete, raced, access-denied, timed out, or unable to establish ownership, return an ambiguous result. Do not convert an unobservable resource into `ABSENT_CONFIRMED`.

## 7. Evidence freshness, replay, and snapshot semantics

- Bind every observation to the exact Service instance, Run, operation attempt, action kind, endpoint role/ordinal, resource incarnation, and per-resource sequence already required by the v3 DTO.
- Never reuse evidence across retries. A retry has a new operation ID and requires a new observation.
- Treat UTC timestamps as diagnostic/freshness metadata, not an authentication mechanism. Wall-clock time can move; the provider should also measure query duration and race windows with a trusted monotonic clock.
- The provider must identify whether its observation was atomic, handle-bound, or assembled from multiple calls. Multi-call observations must revalidate object identity between calls.
- A point-in-time observation is not a lease. Any future mutation must independently re-open/revalidate the exact object immediately before acting and then verify the action's postcondition.
- A SQLite journal snapshot and a native OS observation are not one atomic transaction. Record their distinct observation times and preserve ambiguity when the gap permits an unsafe race.

## 8. Required failure semantics

All of the following produce `AMBIGUOUS` (or a specific conflict/quarantine classification where a positive contradiction is established):

- provider not initialized, self-check failure, unexpected provider identity;
- unsupported resource type or evidence schema;
- access denied, timeout, API failure, partial/truncated enumeration;
- PID reuse, object replacement, identity change during multi-call inspection;
- incomplete discovery scope or inability to prove ownership;
- stale/future evidence or binding mismatch;
- Service instance or journal/native identity conflict;
- provider exception or malformed native response.

No provider failure may trigger a non-idempotent native action, automatic cleanup, capacity reuse, or Worker resumption.

## 9. Implementation sequence and exit gates

Proceed in this order:

1. **Finish v3 persistence readiness:** complete the legacy consumer audit, lifecycle transaction integration, migration plan, migration/corruption/rollback/concurrency tests, and explicit cutover criteria. Keep active Service schema v2 until this is complete.
2. **Resolve Service deployment identity:** specify the service account/service SID, executable and dependency protection, private data ACLs, least-privilege token, upgrade behavior, and Windows verification probes.
3. **Resolve Host authentication:** design and verify genuine-Host authentication against a hostile same-user process. This remains a separate release blocker.
4. **Select one resource adapter:** start with the narrowest resource whose identity and discovery scope can actually be proven. Document exact API rights, identity tuple, races, and completeness boundary before coding.
5. **Implement read-only provider:** fixed Service-owned construction, bounded native queries, no mutation APIs, no Host-configurable provider selection.
6. **Test adversarially:** include PID reuse, object replacement, stale/replayed evidence, same-user spoofing, permission failures, partial enumeration, concurrent changes, Service restart, and provider crash.
7. **Integrate with v3 review:** only after the above gates, replace the injected test seam in the Service composition root with the fixed provider. Keep the pure reviewer independent of Windows APIs.

### Explicit non-goals until separately approved

- No v2→v3 database migration or active-store cutover in this phase.
- No Service installation/activation or privilege changes.
- No native termination, Job closure, profile deletion, workspace deletion, ACL mutation, quota configuration, or capacity reuse.
- No Worker resume, arbitrary plugin execution, or change to the disabled execution gate.
- No claim that an accepted DTO proves native truth.

## 10. Definition of done for this design phase

This review phase is complete when the architecture and resource-specific contracts are approved, the active-v2/v3-isolated distinction is reflected in the migration plan, and the Host-authentication and Service-deployment blockers have explicit owners and verification plans.

It is not complete merely because the pure-Python evidence review tests pass. Production provider authority remains **NOT ESTABLISHED** until the Service identity, code-integrity, IPC, and resource-specific native verification gates pass on the supported Windows environment.


### Authentication decision alignment

The accepted client trust boundary is an authenticated local Windows
user/logon-session client, not proof of the genuine WDS Host executable. The
Service must be safe when a hostile same-session process invokes it, limiting
that client to its own strictly bounded Run allocation. Native evidence
provider authenticity remains an independent trust root and is not supplied
by client authentication. See
`p2-sandbox-client-authentication-decision.md`.
