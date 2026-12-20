# WDS Optimizer — Minimum Desktop Worker Scope and Re-baseline

**Date:** 2026-12-20  
**Status:** Proposed implementation baseline, accepted in project discussion; detailed technical gates remain subject to verification  
**Branch:** `work/p2-windows-sandbox`  
**Source baseline reviewed:** `898802e0ad53d7631d9e53aef9d11e50350a0c6b`  
**Purpose:** Replace the previous enterprise-style sandbox target for the initial desktop release with the smallest useful Host/Worker boundary.

## 1. Decision

The initial desktop release will prioritize one narrow outcome:

> User-supplied algorithm code executes only in a separate Worker process and is not given direct access to WDS Host internals or Host-owned runtime objects. The Worker must also be prevented, to the extent supported by the Windows security model and verified in testing, from reading protected WDS installation files.

The product does not need a privileged Windows Service, TPM-backed trust registry, cloud sandbox, or enterprise identity infrastructure to pursue this initial objective.

The public/private status of the source repository is a separate product and licensing decision. A private repository is compatible with this architecture; repository privacy does not itself protect files installed on an end user's computer.

This document narrows the initial release scope. It does not claim that the current implementation is complete or that arbitrary user code is already safe to execute.

## 2. Security boundary and limitations

### 2.1 Required boundary

- The Host does not import, evaluate, or execute user algorithm modules.
- A fresh Worker process is created before user-controlled code is imported.
- The Worker receives only documented input/configuration data and a narrow algorithm API.
- Host-owned WNTR/EPANET objects, solver instances, evaluator internals, GUI objects, trusted stores, and private run state are never passed as Python object references or native handles.
- Host/Worker communication uses bounded, versioned, schema-validated IPC.
- Worker output is untrusted. The Host validates candidates and performs/controls authoritative hydraulic and objective evaluation.
- Worker crash, timeout, cancellation, malformed messages, or abnormal exit cannot be mistaken for a successful run or silently corrupt Host state.
- No in-process fallback is permitted if Worker setup or a required isolation check fails.

### 2.2 Protected installation files

A separate process running under the same Windows user identity can normally read files that the user can read. Process separation alone is therefore insufficient to prevent a Worker from opening WDS source or installation files.

The implementation must establish and test an OS-enforced access boundary, preferably using a restricted AppContainer identity and explicit access policy:
- allow the Worker to read only its curated runtime and required algorithm inputs;
- allow writes only to a per-run workspace and other explicitly required locations;
- deny access to protected WDS Host installation/source locations and unrelated user data where the selected Windows mechanism permits;
- expose only the minimum IPC handles required for the run;
- verify the effective token, profile/capabilities, ACLs, inherited handles, and actual read/write outcomes from inside the Worker.

If this cannot be demonstrated on a supported Windows configuration, the release must not claim that internal files are protected from algorithm code. A warning or user consent is not a substitute for an OS-enforced boundary.

### 2.3 Explicit non-goals

The initial release does not promise:
- protection against the computer owner, a local administrator, kernel-level malware, or a user who can modify/repackage the installation;
- protection of every personal file or the entire operating system;
- guaranteed network isolation unless separately implemented and tested;
- tamper-proof scientific evidence or proof that a published experiment was honestly performed;
- cloud execution, a marketplace, TPM anti-rollback, a privileged Service, or a centralized trust registry.

The architecture is a defense against unintended or malicious plugin interference within the stated local threat model, not a guarantee that hostile code run by the computer owner can never be reverse-engineered or bypass local controls.

## 3. Minimal component model

### Host (trusted)
Owns the GUI, project/network model, WNTR/EPANET, solver, evaluator, authoritative result validation, run approval, and trusted application state. It sends serialized data and receives serialized candidate/results only.

### Worker (untrusted)
Runs in a separate Windows process. It loads the selected algorithm and the curated public API/runtime. It can request evaluations through IPC and returns candidate decisions and telemetry. It must not import Host-only modules or receive Host object references.

### IPC
Carries only the documented messages required for initialization, evaluation requests/results, progress, cancellation, and terminal status. Message sizes, schemas, sequencing, and timeouts are bounded and validated on both sides.

### Host evaluation
The Host remains authoritative for hydraulic simulation and objective/constraint evaluation. Values reported by the Worker are treated as untrusted claims and checked or recomputed by the Host.

## 4. Scope classification of previous work

| Existing area | Decision for initial desktop | Rationale |
|---|---|---|
| Curated Worker runtime and manifest | Keep and complete | Needed to give Worker a small, controlled runtime. |
| Worker bootstrap and import boundary | Keep and complete | Needed to prevent Host modules from loading in Worker. |
| Windows process creation and suspended launch | Keep; simplify if possible | Needed for a real OS process boundary and pre-execution checks. |
| AppContainer / restricted identity | Keep only to the extent required for verified file isolation | This is the likely OS boundary for denying protected installation paths. |
| Job Object lifecycle/resource controls | Keep the minimum reliable subset | Useful for termination, child-process policy, and basic resource bounds; verify each retained setting. |
| Anonymous-pipe IPC, protocol, DTOs | Keep and integrate | Required Host/Worker communication surface. |
| Host Evaluator RPC and Remote Evaluator | Keep and integrate | Keeps WNTR and solver state in Host. |
| Supervisor, cancellation, timeout, cleanup | Keep the minimum proven path | Prevents a failed Worker from leaving the Host in an ambiguous state. |
| Windows ACL/protected-file helpers and probes | Audit and reuse selectively | Retain only the policy and tests that directly establish protected-file access denial. |
| Named-pipe Native Endpoint / Service authentication | Pause | Not required if the minimal Worker can use a smaller, reviewed IPC channel. |
| TPM, NV policy, rollback anchor, Trust Registry | Out of initial scope | No concrete initial desktop requirement justifies this complexity. |
| Windows Service, privileged provisioning, service identity | Out of initial scope | Initial product is a standalone desktop application. |
| P2/P3 durable Service state and v2-to-v3 migration | Pause pending dependency audit | Do not complete a Service persistence subsystem unless the selected desktop execution path demonstrably needs it. Preserve historical work. |
| Linux sandbox backends | Defer | Initial target is Windows desktop. |
| Cloud sandbox, marketplace, AI/research evidence | Future product work | Not prerequisites for the minimal desktop Worker. |

No existing source or historical documentation should be deleted as part of this re-baseline. Paused work remains preserved and clearly labeled.

## 5. Implementation plan and release gates

### M1 — Freeze the scope and inventory real execution routes
- Find every algorithm discovery, import, loading, and execution route.
- Prove that no production route imports user code in the Host.
- Identify the exact curated runtime files and public API exposed to the Worker.
- Identify all Host-only modules and protected installation paths.
- Remove or disable obsolete in-process plugin execution routes before enabling Worker execution.

**Exit evidence:** tracked route inventory, tests proving Host does not import the plugin, and a reviewed Worker import allowlist.

### M2 — Complete a minimal real Worker launch
- Build the curated runtime reproducibly.
- Launch a real Windows subprocess with a clean environment and explicit handle inheritance.
- Start the Worker before importing user code.
- Use one fresh Worker per algorithm run.
- Do not enable plugin dispatch until the Host/Worker launch and cleanup path is complete.

**Exit evidence:** real Windows subprocess test; no Host plugin import; clean exit and confirmed termination on forced failure.

### M3 — Establish protected-file access policy
- Select the minimum Windows identity/AppContainer and ACL design that works with the packaged desktop application.
- Separate protected Host installation files from Worker-readable runtime files and writable run workspace.
- Pass only the intended IPC handles.
- Verify effective access from inside the Worker, not merely API availability or configuration intent.
- Test allowed and denied reads/writes against representative protected paths.

**Exit evidence:** native Windows tests showing Worker can read the curated runtime and required inputs, cannot read protected Host files, cannot write outside approved locations, and cannot obtain unintended handles. Record Windows edition/build, Python/runtime packaging, identity, and exact paths tested.

### M4 — Integrate algorithm dispatch and Host-owned evaluation
- Implement the Worker-side entry point that imports and invokes the selected user algorithm.
- Send only validated problem/configuration data.
- Route evaluation requests through the Remote Evaluator and Host Evaluator.
- Validate every Worker message and candidate in Host.
- Keep final objective/hydraulic evaluation under Host control.

**Exit evidence:** a real user test algorithm completes through Worker → IPC → Host Evaluator → Worker and returns a Host-validated result; a malicious/invalid result is rejected.

### M5 — Failure handling and adversarial regression
Test at minimum:
- algorithm exception and malformed return;
- attempted import of Host-only modules;
- attempted read of protected WDS files;
- attempted write outside the run workspace;
- oversized/malformed/replayed IPC messages;
- Worker hang, timeout, cancellation, self-termination, and abnormal exit;
- repeated runs and cleanup after failure.

**Exit evidence:** Host remains usable, no in-process fallback occurs, process exit is confirmed, and no failed run is reported as successful.

### M6 — Product UX and release qualification
- Add a clear user responsibility warning and approval choices.
- Bind “always approve this exact code” to the exact source/package digest.
- Make clear that approval is not a security scan and AI review is not a guarantee.
- Document the supported Windows/Python matrix and residual risks.
- Complete packaging and a focused independent review of the stated threat model.

**Exit evidence:** reproducible packaged build and complete release checklist.

## 6. Progress estimate at the reviewed source baseline

The percentages below are engineering estimates, not test coverage, LOC ratios, or a claim of security certification. They measure progress against the *new minimum desktop scope*, not against the former P0-P6 enterprise roadmap.

| Work package | Weight | Estimated completion | Weighted contribution | Evidence / gap |
|---|---:|---:|---:|---|
| Host/Worker boundary and curated runtime | 15% | 75% | 11.25% | Runtime builder, manifest, bootstrap and import-boundary tests exist; production plugin dispatch is not enabled. |
| Windows process launch and restricted identity foundation | 20% | 55% | 11.00% | Native suspended process, Job Object and AppContainer foundations exist; final policy and production composition are not verified. |
| Protected installation-file access | 25% | 20% | 5.00% | ACL/protected-file and AppContainer-related components/probes exist; effective end-to-end denial for the packaged Worker is not established. |
| IPC and Host Evaluator boundary | 15% | 75% | 11.25% | Protocol, bounded framing, RPC DTOs, Host dispatcher and Remote Evaluator exist in slices; final integrated path remains open. |
| Actual user-plugin dispatch and result integration | 15% | 0% | 0.00% | Bootstrap explicitly has plugin execution disabled; a complete real algorithm run through the production Worker path is not demonstrated. |
| Lifecycle, cancellation and cleanup | 5% | 65% | 3.25% | Supervisor/watchdog/cleanup foundations and focused tests exist; end-to-end ownership and failure matrix still needs closure. |
| Packaged Windows end-to-end verification and release qualification | 5% | 10% | 0.50% | Focused native probes exist; no complete packaged hostile-plugin acceptance matrix or release qualification. |
| **Total** | **100%** |  | **42.25%** | |

**Planning estimate: approximately 40–45% complete; approximately 55–60% remains.** Use **42% complete / 58% remaining** as the current planning figure, with an uncertainty of at least ±8 percentage points until M1–M3 are audited and the first complete Worker run is demonstrated.

This estimate is intentionally conservative. The most heavily weighted requirement—effective denial of access to protected WDS installation files—has not yet been demonstrated end-to-end. The existence of AppContainer, ACL, process, or probe modules is not equivalent to a verified production boundary.

### What the estimate does not mean

- It does not mean 42% of all previous sandbox code is complete.
- It does not mean the old P0-P6 roadmap is 42% complete.
- It does not mean the application is currently safe to execute arbitrary user code.
- It does not credit TPM, Service, v3 migration, or Native Endpoint work toward the minimum desktop scope unless a later dependency audit proves a direct requirement.

## 7. Immediate next actions

1. Keep the active branch as `work/p2-windows-sandbox`; do not merge to `main`.
2. Pause new TPM, Trust Registry, Windows Service, Native Service authentication, and v3 Service migration work.
3. Perform M1: inventory every actual algorithm import/execution route and map it to the Worker boundary.
4. Audit AppContainer/ACL/protected-file components to determine the smallest Windows policy that denies Worker access to protected Host installation files.
5. Implement and verify M2–M4 in that order; do not activate arbitrary user code before the file-access boundary and IPC path are verified.
6. Update the old master plan only after the M1 dependency audit. Preserve the old roadmap as historical context rather than silently rewriting completed evidence.

## 8. Acceptance statement

The initial desktop Worker feature is complete only when a packaged Windows build can run a real user algorithm in a separate process, demonstrate that the Worker cannot read protected WDS Host installation files under the supported threat model, communicate through the bounded IPC contract, obtain authoritative evaluations from the Host, and fail safely under the adversarial tests above.

Until then, the feature remains an engineering prototype and arbitrary user-code execution must remain disabled or explicitly unavailable.
