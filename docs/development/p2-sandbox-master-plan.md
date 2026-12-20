# WDS Optimizer — Desktop Worker Master Plan

**Last reconciled:** 2026-12-20  
**Branch:** work/p2-windows-sandbox  
**Status:** Active engineering prototype; NOT production-ready  
**Authoritative roadmap:** M1–M6 in this document  
**Scope authority:** docs/development/desktop-worker-minimum-scope-rebaseline-2026-12-20.md

> This M1–M6 roadmap supersedes the former P0–P6 roadmap for active planning of the initial standalone desktop release. The former roadmap and its evidence remain preserved in the legacy archive and supporting documents; they are historical context, not active prerequisites. Do not resume TPM, Trust Registry, Windows Service, Service-state migration, or Native Service authentication work as a prerequisite for the minimum desktop Worker.

## 1. Product boundary

The initial desktop release executes user-supplied optimization algorithms in a separate Windows Worker process while keeping WDS Host internals, WNTR/EPANET, hydraulic solver state, evaluator, and authoritative result validation in the Host.

Mandatory principles:
- The Host never imports, evaluates, or executes user plugin code.
- A fresh Worker process is used for each algorithm run.
- The Worker receives only a curated runtime, documented public API, serialized inputs, and a narrow IPC contract.
- The Host owns hydraulic and objective evaluation and validates every Worker result.
- AppContainer and filesystem policy must be demonstrated by actual access outcomes, not inferred from API calls or ACL text.
- No in-process fallback is permitted.
- Arbitrary plugin execution remains disabled until all applicable gates, including hard storage quotas, have passed.

The threat model does not promise protection against the device owner, a local administrator, kernel compromise, or a modified/repackaged installation.

## 2. Authoritative roadmap

| Milestone | Objective | Current status | Exit evidence |
|---|---|---|---|
| **M1 — Freeze scope and inventory execution routes** | Identify all algorithm import/execution paths and close legacy in-process user-plugin execution. | **COMPLETE** | Route audit, fail-closed legacy facade, GUI/CLI/API regression showing no Host plugin import/read/execute. |
| **M2 — Complete a minimal real Worker launch** | Build a pinned standalone CPython runtime and create/own a real suspended Windows Worker process. | **IN PROGRESS** | Reproducible bundle, resolver and import-boundary tests, native suspended launch/Job verification/cleanup, and packaged Host build verification. |
| **M3 — Establish protected-file access policy** | Apply and verify exact per-run AppContainer filesystem permissions; prove runtime read, workspace write, and protected Host-file denial from inside the real Worker identity. | **IN PROGRESS — M3.1 VERIFIED; M3.2a VERIFIED (68 TESTS); M3.2b LEASE/RAW-DACL SLICE VERIFIED BY USER (80 TESTS); RELATIVE-HANDLE OPENER + CONCRETE BACKEND COMMITTED; FIRST INTEGRATED RUN: 97 PASSED, 1 FAILED, 2 SKIPPED; TEST FIX COMMITTED; RETEST AND NATIVE VERIFICATION PENDING** | Native AppContainer access probe, descriptor read-back, token identity verification, rollback/cleanup evidence, packaged-path probe. |
| **M4 — Integrate algorithm dispatch and Host-owned evaluation** | Import user algorithm only in Worker; route evaluations through bounded IPC to Host-owned WNTR/evaluator; validate results in Host. | **NOT STARTED** | Real test algorithm completes Worker → IPC → Host Evaluator → Worker; invalid/malicious result rejected. |
| **M5 — Failure handling and adversarial regression** | Exercise exceptions, malformed IPC, timeouts, cancellation, hostile filesystem attempts, repeated runs, and cleanup. | **NOT STARTED** | Host remains usable; no fallback; process exit and cleanup confirmed; failed runs never reported successful. |
| **M6 — Product UX and release qualification** | Responsibility warning/approval UX, exact-source digest approval, packaged build, platform matrix, residual-risk documentation, and review. | **NOT STARTED** | Reproducible release package and completed release checklist/independent review. |

## 3. Verified progress

### M1 — Complete

The M1 audit found legacy Host-side plugin import through importlib.util.spec_from_file_location / exec_module, followed by metadata validation and registry insertion. GUI, CLI, public API, and experiment entry points were audited.

The legacy plugin facade is now fail-closed: discovery does not enumerate/read plugin files, load does not import them, and legacy GUI/CLI paths report that plugin execution is unavailable. Built-in algorithms remain separate and unchanged.

User-reported evidence:
- Focused plugin/GUI/Worker-boundary/coordinator/runner regression: **107 passed**.
- tests/test_algorithm_api_plugin_metadata.py: **15 passed**.

This closes the audited legacy Host execution routes; it does not prove filesystem isolation.

### M2 — In progress

Pinned runtime:
- CPython 3.13.17 Windows x64 embeddable distribution.
- NumPy 2.2.6 CPython 3.13 Windows x64 wheel.
- Separate worker-python/ and worker-runtime/ bundle directories.
- Bundle resolver validates fixed layout, manifest, and isolated ._pth policy without executing bundle files.
- Worker launcher supplies only the fixed bootstrap/self-check and returns the process suspended; it does not resume or authorize plugin execution.

User-reported evidence on 2026-12-20:
- Runtime bundle directories and required files exist.
- Focused regression including runtime builder, bundle resolver, bundle preparation, and native-launch test: **35 passed, 1 skipped in 2.21s**.
- Earlier opt-in native Windows suspended-launch probe: **1 passed in 1.05s**. It created a real AppContainer Worker process, verified it remained suspended, and closed it without activation.

Still open:
- Build the actual PyInstaller onedir Host package with the Worker bundle embedded and verify the resulting layout.
- Record packaged build evidence in the M2 local verification record.

No Worker bootstrap or user plugin was resumed during the M2 launch probe.

### M3 — In progress: path-policy and inventory foundation

User-reported evidence on 2026-12-20:
- `tests/test_algorithm_api_sandbox_worker_file_access_policy.py`: **23 passed in 0.44s**.
- `worker_file_access_policy.py` provides pure canonical-path and overlap classification; it does not inspect or mutate filesystem objects.
- `worker_file_access_inventory.py` now composes the policy with the existing handle-backed Windows path inspector, validates object type/final path and rejects distinct policy roots resolving to the same volume/file identity. The focused policy/inventory/Windows ACL regression reported by the user passed: **51 passed in 0.90s**. The subsequent M3.2a ACL-plan regression reported by the user passed: **68 passed in 1.21s**, including the policy, inventory, and Windows ACL test modules. Native Windows path inspection still requires verification.

The implementation audit confirms:
- windows_appcontainer.py creates/owns a fresh capability-free AppContainer profile/SID but does not configure filesystem ACLs.
- windows_process.py creates a suspended AppContainer process, configures/verifies its Job Object, and uses no inherited handles when IPC is absent.
- windows_acl.py performs read-only path inspection; it does not modify ACLs or prove access.
- service_win32_security_descriptor_api.py reads and parses security descriptors and contains a strict exact-ACE verifier, but it is not a complete filesystem ACL mutation/ownership solution.
- No fixed in-container probe currently proves runtime readability, workspace write access, or protected Host-file denial.

The M3 design is recorded in docs/development/m3-protected-file-access-policy-design.md. M3.1 path policy and handle-backed inventory tests have been user-verified. M3.2a adds a pure, immutable root/file-descendant/directory-descendant ACE plan for runtime read/execute and workspace access, bound to the exact AppContainer package SID; the user-reported focused regression passed **68 tests**. This plan is not a native ACL change and does not prove effective permissions. A source audit found that the current path inventory closes its handles and the existing descriptor snapshot discards raw ACE bytes, so neither is suitable as the native mutation/restore owner. The separate handle-bound lease contract is recorded in docs/development/m3-native-acl-lease-design.md. The initial implementation adds a pure/injected lease coordinator with exact occupied-ACE-byte preservation, rollback, confirmed-exit gating, divergence quarantine, and a bounded Win32 raw-DACL read/write adapter for an already-open handle. The concrete relative-handle opener and backend are now implemented but await local and native verification, so they are not yet safe to wire into product launch. The user reported that the focused M3.2b lease/raw-DACL plus M3.2a policy/inventory/Windows ACL regression passed **80 tests in 0.84s** after commit `85def56` fixed a syntax error. This is injected/unit evidence only; it is not native ACL or effective AppContainer access evidence. On the first integrated run of the newly-added opener/backend suite, the user reported **97 passed, 1 failed, 2 skipped**. The sole failure was in the fake backend test: its test double returned string handles, whereas the native Windows API contract returns integer HANDLE values. The test now uses integer-style fake handles and asserts exact same-handle use plus reverse-order closure (commits `7b0d2bf` and `f267674`); this correction still requires local rerun. The relative-handle opener design is recorded in docs/development/m3-relative-handle-opener-design.md. The selected approach opens each child relative to a retained parent handle (native `NtCreateFile`) to avoid reopening a checked absolute path and introducing a TOCTOU gap. The user first reported **97 passed, 1 failed, 2 skipped** in the integrated suite; the failure was a fake test API returning strings instead of native-style integer handles. After correcting that test, the user reported **98 passed, 2 skipped**. The first opt-in native disposable-NTFS probe then exposed a valid Windows 8.3 short-name versus long-name spelling mismatch: the configured path used `BANKJA~1`, while the handle-derived final path reported `bank jame`. The implementation now validates each child against the previously validated handle-derived parent path, retaining the relative NtCreateFile walk and rejecting a child reported under a different parent; injected regressions cover alias acceptance and parent redirection rejection. Commits `7f68f5d`, `7da7bfa`, and `67b1b85` contain this correction and its documentation. The correction has not yet been run locally. Native Windows behavior remains unverified. AppContainer token inspection and runtime/workspace/protected-file access probes remain unimplemented. The Worker remains unavailable for user-plugin execution.

## 4. Release blockers

1. **Protected installation files:** M3 must demonstrate denial through real AppContainer file-open attempts.
2. **Workspace and storage:** M3 must restrict filesystem writes to approved locations. Hard per-run and aggregate storage quotas remain a separate mandatory release blocker; cleanup/monitoring alone is insufficient.
3. **Worker identity and process controls:** exact AppContainer identity, Job policy/read-back, child-process policy, and process cleanup must be verified.
4. **IPC and Host evaluation:** bounded IPC and Host-owned evaluation must be integrated and tested in M4.
5. **Failure handling:** cancellation, timeouts, abnormal exits, malformed messages, and ACL cleanup recovery must pass M5.
6. **Packaged release:** the packaged Host/Worker layout and supported Windows configuration must pass M2/M3/M6 evidence requirements.
7. **Independent review:** residual risks and the supported threat model must be reviewed before release.

Until the applicable gates are closed, arbitrary user-source execution must remain unavailable.

## 5. Immediate next actions

| Order | Workstream | Next action | Required evidence |
|---|---|---|---|
| 1 | M2 | Run the actual PyInstaller onedir build using the prepared build/worker-bundle; inspect the packaged Worker directories. | Successful build and verified worker-python / worker-runtime contents in output. |
| 2 | M3 | Verify the committed relative-handle opener/backend and two-phase lease locally; then run the opt-in native disposable-NTFS ACL lease and reparse-point probes. Fix all failures before marking M3.2b complete. | Component/reparse validation, final-path/object identity checks, raw-DACL preservation, exact per-run SID policy, read-back, safe rollback, divergence quarantine, injected failure coverage. |
| 3 | M3 | Add token inspection and fixed trusted AppContainer access probe. | Actual runtime read, workspace write, protected-file denial, unrelated-user-data denial, and zero inherited handles. |
| 4 | M3 | Integrate the policy owner into suspended Worker construction only after the standalone native probe passes. | Fail-closed launch and retryable ACL/profile cleanup. |
| 5 | M4–M6 | Proceed in milestone order after M3; retain hard storage quotas as an independent release gate. | Each milestone's exit evidence above. |

## 6. Document map

| Document | Responsibility |
|---|---|
| desktop-worker-minimum-scope-rebaseline-2026-12-20.md | Scope decision, threat model, M1–M6 baseline, and initial progress estimate. |
| m2-worker-launch-runtime-design.md | Pinned runtime, bundle, suspended process launch, and M2 design. |
| m2-worker-local-verification.md | Exact M2 local commands and user-reported verification record. |
| m3-protected-file-access-policy-design.md | M3 filesystem policy, implementation slices, probe design, and exit criteria. |
| m3-native-acl-lease-design.md | M3.2b native handle-bound ACL mutation, raw descriptor preservation, lease lifecycle, rollback, and quarantine contract. |
| m3-relative-handle-opener-design.md | M3.2b relative native handle-walk design, TOCTOU controls, identity validation, ownership, and probe requirements. |
| p2-sandbox-master-plan-legacy-archive-2026-12-19.md | Preserved former P0–P6 roadmap and historical status. |
| Existing protocol, IPC, evaluator, supervisor, and Windows API documents | Component-level contracts and historical implementation evidence; none supersedes this M1–M6 roadmap. |

## 7. Change-control rules

- Keep all active work on work/p2-windows-sandbox; do not merge to main.
- This M1–M6 document is the single active roadmap for the initial desktop Worker.
- Preserve the former P0–P6 plan as history; do not treat TPM, Trust Registry, Windows Service, P3 migration, or Native Service authentication as initial desktop prerequisites.
- Distinguish pure/unit tests, injected Win32 tests, native Windows probes, packaged probes, and production evidence.
- A test pass proves only the behavior it actually exercised.
- Do not claim a milestone complete while any exit criterion or mandatory release blocker remains open.
- No in-process fallback and no arbitrary plugin execution before all required gates pass.
