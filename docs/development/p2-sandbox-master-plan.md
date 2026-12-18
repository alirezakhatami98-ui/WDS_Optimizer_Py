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
- Tracked in-repository v2 consumer inventory, legacy archive/read adapters, read-only recovery/evidence review, startup assessment, and schema-version dispatch foundations have been implemented in slices.
- The active database/default initializer remains v2.
- Startup Recovery and transactional rename feasibility tests were user-run on 2026-12-19: 8 passed in 1.46s. This verifies only the isolated review/rename contract.
- The design-only v2 Writer Retirement/lifecycle boundary contract is now recorded; active v2 writers, lifecycle semantics, and default initialization remain unchanged.
- The separate test-only migration entry point, complete row-preservation migration, rollback/fault matrix, versioned Service composition, and controlled cutover are still open.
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
| 3 | P3 | Run target-Windows v3 lifecycle-guard and v2 schema-version rejection regression; then define explicit versioned Service composition before test-only migration implementation. | No v2 writer can target v3/archive; lifecycle invariants and schema dispatch are tested; migration remains isolated. |
| 5 | P1/P4/P5 | Resolve remaining integration and native security gates in dependency order. | Evidence recorded per control; no gate inferred from mocks. |

The composed P4.2 Orchestrator probe matrix has passed at its stated fixed-child prototype scope. The immediate P3 coding focus is **writer/lifecycle boundary verification and versioned Service composition**; only after those gates should test-only v2-to-v3 migration and preservation/fault implementation begin. P4.2 and all P4 security gates remain open where authentication, authorization, Service integration, AppContainer enforcement, and storage quotas are concerned.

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
| Other protocol, IPC, native-job, and recovery contracts | Detailed component-specific requirements; they do not replace this roadmap. |

## 7. Status and change-control rules

- Update the phase table only when phase-level status or exit evidence changes.
- Update the workstream status when a package task changes state.
- Add test/commit details to the execution log; do not append another dashboard or duplicate roadmap to this file.
- Every claim must distinguish Mock/unit evidence, subprocess evidence, Native Windows evidence, and production evidence.
- A test pass proves only the behavior it exercised on the stated environment.
- Do not mark a phase complete while its exit condition or mandatory gates remain open.
- Keep work on work/p2-windows-sandbox; no new branch or merge to main.
