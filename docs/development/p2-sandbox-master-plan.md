# WDS Optimizer Sandbox - Master Plan

**Last reconciled:** 2026-12-20
**Branch:** work/p2-windows-sandbox
**Status:** Active engineering; NOT production-ready
**Authoritative roadmap:** P0-P6 below.
**Current active work packages:** P3 (V2-to-V3 migration readiness/cutover) and P4.1 (Service identity/trust-registry feasibility, currently TPM rollback-anchor validation). P4.2's fixed-child Native Endpoint prototype matrix is complete at its bounded scope; authentication/authorization remain open.

> This is the short, authoritative project map. It answers where we are, where we are going, what remains, and what blocks release. Detailed implementation evidence belongs in the execution log; package-level detail belongs in the workstream status. Historical A/B/C and Stage 1/2A/2B/2C/2D labels are retained only when referring to older designs or test records. They are not a second roadmap.

## 1. Project destination

Deliver a controlled Windows Worker architecture for user-supplied optimization algorithms, with:
- Host-owned WNTR/EPANET, hydraulic evaluation, trusted state, GUI, and final result validation.
- A separate Worker process for algorithm execution, communicating through a narrow, versioned, bounded protocol.
- A Supervisor/Service boundary that owns process lifecycle, identity, authorization, resource limits, recovery, and cleanup.
- Native Windows enforcement demonstrated by direct evidence before arbitrary user code is enabled.
- No silent in-process fallback.

The current work is a prototype and security-foundation effort. It is not an authorization to run arbitrary user algorithms.

## 2. One roadmap: P0-P6

| Phase | Objective | Current status | Exit condition |
|---|---|---|---|
| **P0 - Architecture and governance** | Accepted architecture, threat model, security boundaries, evidence discipline, change control. | **BASELINE ESTABLISHED; maintained continuously.** | Architecture and threat requirements are reviewed and internally consistent. |
| **P1 - Trusted Worker runtime and transport** | Curated runtime/bootstrap, subprocess IPC, protocol, Host Evaluator RPC, Supervisor mechanics. | **IMPLEMENTED IN SLICES; integration and verification gaps remain.** | Reproducible trusted-code end-to-end subprocess prototype; correct ownership and cleanup; no in-process fallback; legacy public route unchanged. |
| **P2 - Durable Service state and recovery** | Durable Run state, versioned stores, action journal, recovery review, conservative resource ownership. | **V2 FOUNDATION EXISTS; V3 MODEL/ADAPTERS ARE PARTIALLY BUILT; CUTOVER NOT DONE.** | Versioned production store, atomic migration, recovery/lifecycle integration, and verified restart semantics. |
| **P3 - V2-to-V3 migration and consumer cutover** | Retire active v2 journal writes safely; migrate existing records to immutable archive/quarantine; move lifecycle and consumers to v3. | **ACTIVE; NOT COMPLETE.** P3.1 largely complete; P3.2 partial; P3.3 migration entry point and P3.4 cutover remain. | Atomic, reversible migration; preservation of all records; no post-cutover v2 writes; all consumers version-aware. |
| **P4 - Native Windows security enforcement** | Service/client identity, authenticated IPC, AppContainer, Job Object, handle isolation, ACLs, storage limits, native recovery evidence. | **ACTIVE ENGINEERING; RELEASE GATES OPEN.** P4.2's fixed-child prototype matrix is complete at its stated scope. Current P4 feasibility work is under P4.1 (protected Service identity/trust provisioning and TPM rollback-anchor validation); authenticated IPC and all other native enforcement gates remain open. | Direct native evidence for every accepted control under the intended deployment identity and supported OS matrix. |
| **P5 - End-to-end controlled integration** | Compose the verified runtime, Service/Supervisor, IPC, Host Evaluator, and result validation behind explicit gates. | **NOT COMPLETE; production wiring remains gated.** | One reproducible, gated end-to-end path with all prerequisite P1/P2/P4 exits satisfied. |
| **P6 - Release qualification** | Adversarial testing, supported-platform matrix, performance, UX, documentation, residual-risk acceptance. | **NOT STARTED AS A RELEASE PHASE.** | Independent review and explicit acceptance of all release evidence and residual risks. |

### How the roadmap relates to old labels

- Old Stage A/B/C described broad prototype / native enforcement / release-gate groupings. They are historical cross-references, not parallel phases.
- Current phase numbering is P0-P6 only.
- P4.2 is a work-package identifier within P4, not a phase alongside P4.
- Historical Stage 2A/2B/2C/2D labels are internal checkpoints in the P4.2 evidence history. They do not define project-wide stages.
- Do not introduce another top-level numbering system. Add new work only under an existing P-phase or explicitly review the roadmap first.

## 3. Where we are now

### P3 - Migration workstream
- Tracked in-repository v2 consumer inventory, legacy archive/read adapters, read-only recovery/evidence review, startup assessment, schema-version dispatch, and read-only versioned Router composition have been implemented in slices.
- The active database/default initializer remains v2.
- Startup Recovery and transactional rename feasibility tests were user-run on 2026-12-19: 8 passed in 1.46s. The v2 Store rejection/lifecycle/schema regression was user-run: 67 passed in 4.45s; the Store dispatcher suite: 12 passed in 1.14s; the read-only router/startup/readiness/dispatch/lifecycle regression: 74 passed in 4.77s; and the three initial versioned-router composition tests: 3 passed in 0.66s.
- Commit `70bc296` adds focused tests for v2/v3 API separation, v3 Controller-to-Store/Verifier identity, and a real RELEASED transition through the versioned v3 selection. These new tests are awaiting the user's local run.
- The v3 lifecycle controller remains an isolated full-Service fixture component; active v2 writers, default initialization, and active Service lifecycle remain unchanged.
- User verification at `ff432bf`: the expanded transactional rename contract passed **5 tests**; the four-module rename/production-schema/production-store/v3-store regression passed **50 tests**. Coverage now includes multi-Run fixtures, SQLite sequence and trigger behavior, rollback, index signatures, and retained Service-table preservation. This remains rename-feasibility evidence only.
- The v2→v3 field/semantic preservation matrix is now documented in Section 24 of the migration-readiness review. The archive-index naming decision is closed: transactionally replace v2 `idx_resource_ops_run` with the v3 canonical `idx_legacy_resource_ops_run` on `(run_id, phase)`, verifying identical lookup semantics and rollback to the original v2 index.
- The separate test-only migration entry point, exact production preservation, rollback/fault matrix, commit-ambiguity handling, and controlled cutover remain open.
- No production Service entry point or migration-on-open behavior is enabled.

### P4.2 - Native Endpoint work package
- The fixed-child Launch, Connection, Stream, and Lifecycle prototype matrix is **complete at its bounded prototype scope**.
- User-reported Orchestrator-focused Mock regression: **91 passed in 1.62s** at `cac9b06`.
- At `a61d65b`, user-reported adapter/Stream Mock regression: **48 passed in 1.75s**; opt-in Windows Native endpoint connection probe: **9 passed in 1.17s**.
- Exact-child PID binding, bounded overlapped stream exchange, test-only correlated control flow, malformed-correlation rejection, peer disconnect, child exit, and quarantine behavior have evidence at their stated prototype scope.
- This does not establish connected-client authentication, authorization, production protocol, Service transport, Worker activation, or arbitrary algorithm execution. These remain separate P4 release gates; P4.2 security work is not complete merely because the fixed-child prototype matrix passed.

## 4. Release blockers - do not waive

1. **Hard storage limits:** hard per-run and aggregate quotas covering every Worker-writable location are unresolved. Monitoring or cleanup is not a substitute.
2. **Native identity and authentication:** connected-client token inspection/impersonation, session binding, guaranteed revert, authorization, and hostile same-user boundary are not implemented/verified.
3. **AppContainer and Job enforcement:** actual Worker token, AppContainer identity, Job policy/read-back, child-process behavior, and packaged-runtime behavior require target-environment evidence.
4. **Handle and filesystem isolation:** production handle exposure and effective ACLs across every writable/protected path remain open.
5. **Service and recovery integration:** no production Service activation or authenticated native evidence provider is established.
6. **Migration/cutover:** P3 remains open; the active database is still v2.
7. **Integration and qualification:** P1/P5/P6 exits and independent security review are incomplete.

Until all applicable gates are closed, production Worker activation and arbitrary user-source execution remain disabled.

## 5. Next actions

| Order | Workstream | Next action | Completion evidence |
|---|---|---|---|
| 1 | Documentation governance | Keep this roadmap, workstream status, and execution log synchronized; do not duplicate historical evidence. | One authoritative P0-P6 map with current package status and blockers. |
| 2 | P3 | Continue the disposable v2-to-v3 migration harness and preservation/rollback/commit-ambiguity matrix. Keep the active database/default initializer on v2. | Exact preservation, quarantine coverage, empty v3-only journals, atomic rollback, and verified commit classification. |
| 3 | P4.1 | Validate the fixed public-only P-256 test templates/Names and complete trial-command wire sequence against a disposable software TPM/emulator before considering a Windows TBS diagnostic. The normal development TPM remains read-only. | Both branch digests and final PolicyOR digest match TPM2_PolicyGetDigest; exact Names match; no NV contents or persistent TPM state touched. |
| 4 | P4.2 | Resume connected-client authentication/session binding and authorization design separately from the completed fixed-child transport prototype. | Native token/session evidence, guaranteed impersonation revert, authorization tests, and independent review. |
| 5 | P4.3-P4.5 | Address Worker AppContainer/Job enforcement, hard per-Run/aggregate storage limits, and authenticated native evidence/recovery. | Direct evidence for each mandatory control under the intended deployment identity. |

The composed P4.2 Orchestrator probe matrix has passed at its stated fixed-child prototype scope; connected-client authentication and authorization have not. P3 remains active and incomplete. The current P4.1 feasibility subtask is the TPM-backed trust-registry revision anchor: the pure policy calculator has passed the user's 41-test local run at `be02144`, and the fixed public-only P-256 test templates, serialized TPMT_PUBLIC values, and expected Names are now specified in Section 15.2.2. The next gate is independent software-TPM/emulator validation of those fixtures and the full trial command sequence; no Windows TBS trial implementation is authorized yet. Do not use the normal development TPM for trial-session experiments, define/read/increment NV state, migrate the active database, change the default initializer, or activate a Service/Worker. Hard storage quotas and all production identity/authorization controls remain release blockers.

## 6. Document map

| Document | Responsibility |
|---|---|
| p2-sandbox-master-plan.md | Short authoritative P0-P6 roadmap, current position, blockers, next actions. |
| p2-sandbox-workstream-status.md | Detailed current status and remaining work for P1, P2, P3, P4.2, P5, and P6. |
| p2-sandbox-execution-log.md | Concise milestone/evidence index and links to the preserved historical combined plan. |
| p2-sandbox-master-plan-legacy-archive-2026-12-19.md | Unmodified snapshot of the former combined master plan, retained for complete historical traceability. |
| p4.2-native-endpoint-orchestrator-design.md | Accepted design boundary and acceptance criteria for the next P4.2 model slice. |
| p2-sandbox-schema-v2-to-v3-migration-readiness.md | P3 migration contract and implementation status. |
| p2-sandbox-schema-v3-legacy-consumer-audit.md | P3 tracked-consumer inventory and compatibility limits. |
| p2-sandbox-v2-writer-retirement-contract.md | P3.2 v2 writer retirement, typed API separation, and v3 lifecycle boundary contract. |
| p2-threat-protection-checklist.md | Detailed threat register and control status vocabulary. |
| p2-sandbox-service-contract.md | Service security, storage, lifecycle, and release requirements. |
| p2-sandbox-service-identity-trust-provisioning-design.md | Proposed SCM Service identity, protected provider trust registry, provisioning, and native acceptance gates. |
| Other protocol, IPC, native-job, and recovery contracts | Detailed component-specific requirements; they do not replace this roadmap. |

## 7. Status and change-control rules

- Update the phase table only when phase-level status or exit evidence changes.
- Update the workstream status when a package task changes state.
- Add test/commit details to the execution log; do not append another dashboard or duplicate roadmap to this file.
- Every claim must distinguish Mock/unit evidence, subprocess evidence, Native Windows evidence, and production evidence.
- A test pass proves only the behavior it exercised on the stated environment.
- Do not mark a phase complete while its exit condition or mandatory gates remain open.
- Keep work on work/p2-windows-sandbox; no new branch or merge to main.


The P3 evidence-verification path now has a tested Windows CNG signature primitive, but its trust registry remains gated on P4 Service identity and protected provisioning. The candidate identity/provisioning design is recorded separately; it does not change the active roadmap phase or authorize Service installation.
