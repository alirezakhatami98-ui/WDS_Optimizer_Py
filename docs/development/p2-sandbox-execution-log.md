# WDS Optimizer Sandbox - Execution Log and Evidence Index

**Created:** 2026-12-19
**Branch:** work/p2-windows-sandbox

> This file is the concise index of significant implementation and verification milestones. It is not a second roadmap. Current phase status is maintained in p2-sandbox-master-plan.md; current package details are in p2-sandbox-workstream-status.md. The complete former combined plan, including its detailed historical entries, is preserved unchanged in p2-sandbox-master-plan-legacy-archive-2026-12-19.md.

## 1. Recent P4.2 Native Endpoint milestones

| Area | Commit / checkpoint | User-reported evidence | Scope boundary |
|---|---|---|---|
| Protocol V2 handshake | 95ffb4c | Handshake 18 passed; v1 regression 63 passed. | Pure-Python handshake; no native client authentication. |
| Native pipe owner model | d11ab0e | Owner model 13 passed; combined 36 passed. | Mock state/ownership model. |
| Injected Win32 pipe adapter | Stage 2B | Adapter 19 passed; combined regression 94 passed. | Injected API tests; not kernel enforcement. |
| Local Named Pipe vertical slice | 822e524 | Native 1 passed in 0.48s. | Local pipe exchange/cancel/cleanup only. |
| Independent fail-stop probe | a3658f7 | Native 1 passed in 0.96s. | Disposable process/supervisor probe. |
| No-inheritance process creation | ff67ab4 and follow-ups | Native 16 passed in 2.36s. | Disposable child and Job Object probe. |
| Runtime identity / DACL read-back | 0019343, 2ebf9e9 | Native DACL tests 2 passed in 0.23s; current-process token identity probe 1 passed in 0.23s. | Current-process identity and test endpoint DACL; not connected-client authentication. |
| Endpoint launch/connection/stream | Commits recorded in legacy archive | Focused coordinator regressions passed; exact-child connection, echo, control, disconnect, and child-exit probes passed. | Fixed disposable child; no production protocol or authentication. |
| Endpoint lifecycle quarantine | 0ca1801 | Mock regression 101 passed, 4 skipped in 1.68s. | Fail-stop quarantine after uncertain event CloseHandle; no retry. |
| Native endpoint connection probe | 0ca1801 | Native 8 passed in 0.67s. | Exact-child PID binding, test-only control flow, malformed correlation, disconnect and child-exit cases. |
| Orchestrator design, split implementation, and boundary hardening | 2e98f47, 65cd209, 8760890, 6cd82e6, 918a91a, e8ae58d, 712c210, a45b47c, cac9b06 | At `cac9b06`, user-reported `py_compile` passed and six focused modules reported 91 passed in 1.62s. | Pure transition model is separate from runtime composition façade; exact endpoint capability identity and launch cleanup disposition are enforced; Mock evidence only. |

## 2. Other active workstream evidence

### P1 - Trusted Worker runtime and transport
The previous combined plan records the runtime/bootstrap, anonymous-pipe transport, protocol, Host Evaluator RPC, cancellation, Supervisor, dispatcher, watchdog, and resource-ownership slices. P1 remains open because the packaged-runtime matrix and end-to-end integration/verification conditions have not all been closed. See the archived plan and the component contracts linked from the master plan.

### P2/P3 - Durable state, V3, and migration
- The v3 consumer audit records a tracked-file lexical inventory and public import/export review. It found no internal production-source call site of the two v2 resource-operation writers outside their definitions; external/downstream and dynamic callers remain unknown.
- The migration-readiness contract records the archive/quarantine model, v3 read/recovery/evidence adapters, schema-version dispatch, and startup assessment work.
- The user-reported evidence recorded there includes v2 compatibility/recovery and v3 production-store/dispatcher regression runs.
- The active database remains v2. The separate test-only migration entry point, complete preservation/fault matrix, and controlled cutover remain open.

## 3. Current P4.2 checkpoint

At source baseline `dbb738c7b41e30bd2eb2c53369e513451bfab887`:
- Pre-Orchestrator coordinator regression: 101 passed, 4 skipped (earlier user-reported run).
- Orchestrator has a pure-Python transition model and a separate owner-thread runtime composition façade.
- User-reported Orchestrator regression at `cac9b06`: six focused modules, 91 passed in 1.62s.
- At `dbb738c`, user-reported `py_compile` passed for the runtime façade and Native probe. Ordinary probe run: 4 passed, 5 skipped.
- User-reported opt-in Windows Native case `-k orchestrator-valid-control-flow`: 1 passed, 8 deselected in 0.53s (Windows, Python 3.12.10, pytest 9.2.0). It proves only the fixed-child composed path exercised; the complete Native matrix remains pending.
- Stage 2D remains open. No authentication, authorization, production endpoint, Service, Worker activation, arbitrary user-code execution, or hard storage quota is established.

## 4. Historical record preservation

The former p2-sandbox-master-plan.md had grown into a combined roadmap, architecture contract, live dashboard, and long chronological implementation log. It has been moved byte-for-byte to:

p2-sandbox-master-plan-legacy-archive-2026-12-19.md

No historical entry or test result was intentionally removed. The archive is for traceability only; do not append new status dashboards to it or treat its older "next action" statements as current.

## 5. Recording a new milestone

For each material change, record:
1. Date and commit SHA.
2. Workstream and bounded scope.
3. Exact user-run command or CI job.
4. OS/build, Python/runtime, and relevant configuration.
5. Passed, failed, and skipped counts.
6. What the evidence proves and, equally importantly, what it does not prove.
7. New blockers or changed next action.

Keep this log chronological and factual. Do not copy the full roadmap or repeat component contracts here.
