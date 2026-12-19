# WDS Optimizer Sandbox - Master Plan

**Last reconciled:** 2026-12-19
**Branch:** work/p2-windows-sandbox
**Status:** Active engineering; NOT production-ready
**Authoritative roadmap:** P0-P6 below.
**Current active work packages:** P3 (V2-to-V3 migration readiness/cutover) and P4.2 (Native Endpoint prototype).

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
| **P4 - Native Windows security enforcement** | Service/client identity, authenticated IPC, AppContainer, Job Object, handle isolation, ACLs, storage limits, native recovery evidence. | **ACTIVE ENGINEERING; RELEASE GATES OPEN.** P4.2 is the current Native Endpoint work package. | Direct native evidence for every accepted control under the intended deployment identity and supported OS matrix. |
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
- Existing Launch, Connection, Stream, and Lifecycle components have a narrow disposable local-pipe prototype.
- User-reported latest Orchestrator-focused Mock regression: **91 passed in 1.62s** at `cac9b06`.
- At `a61d65b`, user-reported adapter/Stream Mock regression: **48 passed in 1.75s**; opt-in Windows Native endpoint connection probe: **9 passed in 1.17s**.
- Exact-child PID binding, bounded overlapped stream exchange, test-only correlated control flow, malformed-correlation rejection, peer disconnect, child exit, and quarantine behavior have evidence at their stated prototype scope.
- Orchestrator is split into a pure-Python transition model and a separate owner-thread runtime composition façade. Its composed fixed-child Native happy path and the complete existing Native connection-probe matrix have passed. At `a61d65b`, the user reported 48 focused adapter/Stream Mock tests passed and 9 opt-in Windows Native probe tests passed. These remain prototype-scope results only.
- This is not client authentication, authorization, a production protocol, Service transport, Worker activation, or arbitrary algorithm execution.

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
| 1 | Documentation governance | Keep this roadmap, the workstream status, and execution log synchronized without duplicating history. | One authoritative phase map; current package statuses and blockers are explicit. |
| 2 | P4.2 | Reconcile the complete Native probe evidence and retain explicit prototype/security boundaries. | Current design, status, and execution log agree on the 9-test Native result and remaining exclusions. |
| 3 | P3 | Close the archive-index naming contract, then translate the documented v2→v3 preservation matrix into a disposable test-only migration harness and rollback/commit-ambiguity tests. Keep external API compatibility and production-Service lifecycle integration as cutover gates. | Exact preservation, quarantine coverage, empty v3-only journals at migration, atomic rollback, and verified commit classification; active schema remains v2. |
| 5 | P1/P4/P5 | Resolve remaining integration and native security gates in dependency order. | Evidence recorded per control; no gate inferred from mocks. |

The composed P4.2 Orchestrator probe matrix has passed at its stated fixed-child prototype scope. The immediate P3 focus is **turning the documented v2→v3 preservation matrix into an executable migration contract**, beginning with the archive-index naming decision and disposable migration fixture. Do not migrate the user's active database or change the default initializer. P4.2 and all P4 security gates remain open where authentication, authorization, Service integration, AppContainer enforcement, and storage quotas are concerned.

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
