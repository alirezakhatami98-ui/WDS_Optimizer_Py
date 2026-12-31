# Desktop Algorithm Manager — M10

**Status:** M10 complete; M10.5 local engineering stabilization accepted (not a release milestone).  
**Base:** `feature/tauri-python-m9-persistence` plus the M9.5 documentation closeout.  
**Implementation branch:** `feature/tauri-python-m10.5-stabilization`

## Objective

Bring complete built-in and custom algorithm lifecycle management into the Tauri desktop application:

- browse built-in algorithms and inspect their metadata/source;
- select a custom Python source file through an explicit native file picker;
- inspect the selected source in a separate Worker before registration;
- register the original source path without copying or moving the file;
- review and approve execution separately, bound to the exact SHA-256 digest;
- inspect and refresh registered source revisions;
- revoke trust and remove registrations without deleting user files;
- execute custom algorithms only through the existing sandboxed Worker/Host execution path.

The result is a desktop extension workflow. It must not turn the desktop application into a Python source editor, package manager, or plugin marketplace.

## Product and security invariants

1. **No plugin source executes in the desktop Host.** Inspection/import and algorithm execution happen in the existing Worker process. React, Tauri commands, and the Python desktop adapter must never import custom source as a shortcut for metadata or source inspection.
2. **Registration is not trust.** Selecting, inspecting, or registering a source file must not approve it for execution.
3. **Trust is revision-specific.** Approval is bound to the SHA-256 of the exact source bytes. Any byte change invalidates approval for the new revision. There is no blanket "trust all future code" option.
4. **Original-path semantics.** The selected source remains at its original path. The application does not copy, move, rewrite, or delete it. There is no automatic plugin-folder scan or fallback.
5. **Built-ins are immutable.** Built-in algorithms can be inspected/exported but cannot be overwritten, removed, or assigned custom trust state.
6. **Host authority is preserved.** The Worker proposes candidate designs. The Host owns the real Evaluator, hydraulic solver, constraint policy, counters, result validation, and final score/feasibility. Worker-reported scores and feasibility are never authoritative.
7. **Public data only.** A custom algorithm receives the documented public problem/configuration and API interfaces, never the WNTR model, solver objects, private Host runtime, internal caches, or application state.
8. **Fail closed.** Missing, changed, unreadable, invalid, untrusted, or unsupported source must not execute. Errors are bounded and actionable; a failed inspection/refresh must not silently replace the last-known valid registration.
9. **No automatic dependency installation.** The Manager never invokes pip, package managers, shell scripts, or arbitrary setup hooks.
10. **No silent file access guarantee.** The existing Worker provides process separation, restricted environment/working directory, audit-hook guardrails, resource limits, and Windows process-tree management. These are defense-in-depth controls, not a hard OS security boundary: the Worker still runs under the current user's OS identity. M10 must not claim that a malicious plugin is technically incapable of reading every file available to that user. The product guarantee is that the Host does not expose private application objects/paths and does not load plugin code into its own process. Stronger OS-enforced filesystem isolation would require a separately designed restricted-token/AppContainer or equivalent platform sandbox.
11. **No scientific changes.** Built-in algorithm behavior, optimization semantics, hydraulic calculations, constraint handling, and result DTO meaning remain unchanged.

## Existing foundations to reuse

The M9 branch already contains substantial backend capabilities. M10 must extend these rather than create a parallel plugin architecture:

- `src/wds_optimizer/plugins.py`: API v1/v2 plugin inspection, registration, restoration, trust checks, and sandboxed execution integration.
- `src/wds_optimizer/plugin_manifest.py`: versioned per-user original-path registration manifest, atomic writes, duplicate path/ID checks, and source revision refresh.
- `src/wds_optimizer/plugin_sandbox/consent.py`: SHA-256 calculation and separate hash-bound consent store.
- `src/wds_optimizer/plugin_sandbox/host.py` and `plugin_sandbox/api_v2.py`: Worker inspection/execution, source pinning, resource limits, process lifecycle, remote API v2 Evaluator/Context, and Host-owned candidate evaluation.
- `src/wds_optimizer/algorithm_api/`: public API v2 metadata and model contracts.
- `desktop/src-tauri`: existing native dialog and Python sidecar process boundary.
- `desktop/src`: existing algorithm catalog, optimization configuration, and read-only/editable code-viewing dependencies where appropriate.

The current desktop adapter already restores explicitly registered plugins at startup and exposes the algorithm catalog. The desktop Manager should add narrowly scoped versioned IPC operations over these existing Python APIs. Do not duplicate the manifest, consent store, source hashing, inspection loader, or Worker.

The previous Algorithm Manager UI documented in the Streamlit G1–G3 work is not the target UI. Reuse its backend lifecycle and security rules; implement the user workflow in the Tauri desktop application.

## M10.1 implementation notes

- The existing protocol version 1 remains unchanged. A new request/response operation,
  `list_algorithm_manager`, is separate from the existing executable
  `list_algorithms` catalog.
- The Manager catalog reads the built-in registry, explicit plugin manifest,
  current source SHA-256, consent store, and restored runtime plugin IDs. It
  does not inspect, import, or execute custom source.
- Custom lifecycle states currently exposed are `trusted`,
  `pending_trust`, `changed`, `missing`, `unavailable`, and `invalid`.
  Built-ins use the immutable `builtin` state. Only built-ins and custom
  entries confirmed active in the runtime are marked selectable.
- React maintains Manager catalog state independently from the optimizer's
  executable algorithm catalog. The desktop controller validates Manager
  entries received over IPC before storing them.
- M10.2 now adds native `.py` selection, Worker-backed inspection, a read-only
  source view, and registration through a process-local inspection capability.
  Re-registering an existing path updates its SHA-256 and metadata with a
  compare-and-swap check; changed revisions do not inherit old trust. Repeating
  registration for identical bytes is an idempotent no-op preserving trust.
  The capability binds the original absolute path, validated metadata, and
  SHA-256; registration rechecks the exact bytes and does not re-import the
  module. Source files are limited to 2 MiB for inspection/viewing. Removing a registration
  revokes consent for its registered digest, unloads the runtime entry, and leaves
  the original source file untouched.
- M10.1 acceptance completed on 2026-12-27: manual desktop UI acceptance passed;
  focused Python tests passed (76); frontend build passed; frontend results tests
  passed (24); GitHub `lint` and `tests` workflows both completed successfully
  for commit `d18e7e1a39b7d6027abea601269fc12bffd1a88d3`.

## Target user workflow

### Built-in algorithms

- A Built-in tab lists all built-in algorithms with stable ID, display name, category, API/implementation metadata, and concise description.
- Selecting an item shows validated metadata and the exact installed source in a read-only viewer.
- Source export is allowed.
- Built-in entries cannot be edited, removed, refreshed from user paths, or trusted/revoked.

### Custom algorithms

1. The user chooses **Add algorithm** and selects one `.py` file with the native file picker.
2. The UI displays the selected absolute path and clearly states that the file will remain in place.
3. **Inspect source** starts the existing restricted inspection Worker. Module-level statements may execute during Python import; therefore inspection is treated as untrusted code execution inside the Worker. The algorithm `run()` entrypoint is not called.
4. The Worker returns bounded metadata, API version, entrypoint/signature validation, source digest, and diagnostics. The source is displayed read-only.
5. The user chooses **Register source**. Registration records the original path, validated metadata snapshot, and inspected SHA-256. It does not grant execution approval.
6. The user separately chooses **Trust and enable this exact revision**. The confirmation view must show the original path, short ID/display name, API version, SHA-256, and the fact that the source will execute as the current OS user inside the Worker. Approval is explicit and hash-bound.
7. Only a registered, currently matching, hash-approved revision can be restored into the runtime and offered by the optimizer selector.

### Refresh and source changes

- Refresh reads only the registered original path and recomputes SHA-256.
- An unchanged digest reports **Up to date** without unnecessary inspection or re-registration.
- A changed digest unloads the old runtime revision before the new revision can be used. The changed bytes are inspected in the Worker and validated before the registration metadata/hash can be updated.
- Refresh never grants trust. A valid changed revision requires a new explicit approval.
- A changed `short_id` requires removal/re-registration as a new identity.
- Missing, inaccessible, invalid, or unsupported source is shown as a distinct state. No similarly named file or old path is searched as a fallback.
- The worker verifies the expected digest against the exact bytes it imports, closing the inspection-to-execution source substitution window.

### Trust and removal

- **Revoke trust** disables the exact approved digest and unloads the corresponding runtime plugin.
- **Remove registration** removes the manifest entry and unloads the runtime plugin. It never deletes or edits the source file.
- The UI distinguishes registration state from trust state; neither one is inferred from the other.
- All destructive Manager actions require clear confirmation. A trust revocation or registration removal must not affect built-in algorithms or unrelated custom entries.

## Desktop integration requirements

- Add an Algorithm Manager entry point in the desktop navigation/workspace, independent of the Optimization Workspace's run controls.
- Use the existing native file picker for source selection. Do not ask the user to type or paste arbitrary filesystem paths as the normal workflow.
- Use versioned desktop IPC requests/responses with request correlation, bounded payloads, and actionable error messages.
- Proposed operation groups (exact names to be finalized against the current adapter conventions):
  - list built-in/custom catalog and lifecycle states;
  - inspect a selected source file;
  - register an inspected source revision;
  - trust or revoke a specific digest;
  - refresh a registered source;
  - remove a registration;
  - read the registered source for the read-only viewer;
  - export built-in/custom source or download the API v2 starter template.
- All source reads and metadata extraction must occur through Python's existing trusted code paths. The frontend receives bounded source text and metadata only; it never receives a Python module object.
- The source viewer must be strictly read-only. Reuse the already packaged editor/viewer dependency in read-only mode if it meets the requirements; do not add Monaco/ACE or another editor package without a documented integration need.
- Algorithm selection in Optimization Workspace must refresh from the authoritative catalog after Manager operations. Untrusted or changed custom revisions must not remain selectable as executable algorithms.
- Manager state must survive application restart through the existing manifest and consent stores. Runtime algorithm registration is reconstructed from those stores; it is not persisted as executable Python objects.

## Milestone sequence

### M10.1 — Desktop contract and catalog foundation — COMPLETE

- Audit the existing Tauri command, Python sidecar, adapter IPC, algorithm catalog, and plugin lifecycle APIs.
- Define typed IPC contracts for catalog entries, source inspection, lifecycle states, bounded diagnostics, and SHA-256.
- Expose built-in and custom catalog metadata from the authoritative Python registry/manifest/consent stores.
- Add desktop tests proving that built-ins are immutable and unregistered/untrusted custom code is not selectable for execution.
- Preserve current optimization behavior and API v1/v2 compatibility.

**Acceptance:** PASSED. The desktop displays the authoritative catalog and distinguishes built-in, registered, trusted, pending-trust, changed, missing, unavailable, and invalid custom entries without executing custom source. Automated, frontend, CI, and manual desktop checks are complete.

### M10.2 — Source selection, Worker inspection, and registration — COMPLETE

- Add the native `.py` file picker and explicit selected-source state.
- Wire inspection to the existing Worker inspection API with time/resource bounds.
- Display metadata, API version, entrypoint validation, exact source path, SHA-256, and bounded diagnostics.
- Add a strictly read-only source viewer.
- Register only after successful inspection and a second digest check; preserve original-path semantics.
- Do not grant execution trust during inspection or registration.

**Acceptance:** PASSED. The user completed source selection, Worker inspection, registration, changed-revision re-registration, application-restart restoration (`Trusted · ready`), and confirmed the custom algorithm appears in the Optimization Workspace algorithm list. Focused Python tests passed (82); frontend results tests passed (24); frontend build passed; GitHub `lint` and `tests` workflows both succeeded for commit `1faaf7c15b600dd6d8fc9dedfeead86cb0659779`.

### M10.3 — Hash-bound trust, refresh, revoke, and removal — COMPLETE

- Add explicit trust confirmation for the exact inspected digest.
- Add refresh with unchanged/changed/missing/unavailable/invalid states.
- Ensure changed source unloads the old runtime and cannot inherit old trust.
- Require explicit approval after a valid source revision change.
- Add trust revocation and registration removal with confirmation.
- Keep manifest, consent, and runtime registry states consistent under failures and application restart.

**Acceptance:** PASSED. The user manually verified unchanged refresh, trust revocation and runtime unload, re-approval and restoration to `Trusted · ready`, and removal without deleting the original source. Focused Python tests passed (90); frontend tests passed (24); the frontend production build passed; GitHub `lint` and `tests` workflows both succeeded for commit `a9408b6078e3868d3596dfba8c6332e337aa95aa`.

### M10.4 — Sandboxed execution and optimizer integration — COMPLETE

- Connect Manager state to the Optimization Workspace algorithm selector and require the Manager catalog to confirm every selected custom revision as trusted and current.
- Route API v1 and API v2 custom algorithms through the existing Worker execution adapters; no in-Host plugin import fallback. The desktop adapter must refuse in-process plugin restoration or execution even if `WDS_PLUGIN_SANDBOX=0` is present.
- Revalidate the manifest path, registered SHA-256, current file digest, exact-digest consent, and Worker-backed callable immediately before each desktop optimization run.
- Preserve Host-owned evaluation, score/feasibility, NFE/simulation counters, constraint policy, progress, cancellation, timeout, and process-tree cleanup.
- Emit bounded periodic progress updates (at most about 100 per run for the sample plugin); overwrite plugin-reported cost/feasibility/evaluation counters with Host-tracked values.
- Record the Host-tracked best-so-far candidate at every evaluation batch according to the configured constraint policy. Use that same policy-ranked candidate for live progress, convergence history, and final result selection. Constraint violation is considered before objective cost; therefore, the displayed cost may increase when a candidate with lower violation becomes the best-so-far candidate.
- Surface plugin runtime errors as controlled run/history diagnostics.
- Verify built-in algorithms remain unchanged and continue to run through their existing path.

**Acceptance:** PASSED. The user manually verified a trusted API v1 custom algorithm in the Optimization Workspace, a successful Hanoi optimization through the Worker, History persistence after restart, and an unchanged built-in GA run. Focused Python tests passed (150 passed, 1 skipped); frontend tests passed (24); frontend production build passed. Policy-ranked convergence was corrected and explicitly tested: the Host tracks the best candidate under the configured constraint policy, so the displayed cost may rise when constraint violation improves. GitHub `lint` and cross-platform `tests` workflows both succeeded for commit `b81b18e4e66a412c78bfd6ea7cb2aa087dbc3f4e`.

### M10.5 — Local packaging, security regression, and Windows stabilization — COMPLETE

M10.5 was an engineering-validation milestone only. It does not prepare or authorize a public release. Installer signing, release publishing, distribution channels, release notes, and deployment automation remain explicitly deferred.

- Rebuilt the PyInstaller Python Runtime on Windows from the M10.5 branch. The build completed successfully. PyInstaller emitted non-fatal collection warnings for optional Matplotlib test data/Qt bindings and an optional SciPy hidden import; these did not prevent the runtime from being produced.
- Ran the frozen Worker in inspection mode successfully, confirming its packaged executable, startup handshake, inspection response, metadata/signature validation, and clean exit.
- Ran the real `plugins/sample_plugin.py` through the frozen Worker using the Host's deterministic test evaluator. The run returned a finite Host-validated score (170.0), a finite six-element position, five convergence entries, 50 Host evaluations, and five progress messages, with no sandbox warnings.
- Confirmed that no `wds-python-runtime` process remained after the packaged Worker execution.
- The packaged Worker test exposed a frozen-runtime read-path issue: `sys.executable` was outside the guard's allowed read roots. Commit `f4801e1e` added the frozen executable's installation directory to read roots while retaining the explicit `PKG_ROOT` deny rule and private-workdir write restriction. Rebuilding and rerunning the packaged execution test passed; the guard was not disabled.
- Confirmed the desktop adapter refuses Host-side custom-plugin restoration when `WDS_PLUGIN_SANDBOX=0`; focused Python tests for this and the plugin/sandbox/adapter paths passed (184 passed, 1 skipped before the final frozen-runtime path fix). (Historical note: M12 removed the opt-out entirely.)
- Frontend results tests passed (24); frontend production build passed; Rust `cargo check` passed; the local NSIS installer bundle was built. Existing PoC acceptance evidence for Tauri shell, Dockview, map/editor integration, offline operation, sidecar lifecycle, cancellation, and Windows packaging was reused rather than needlessly repeated.
- GitHub Actions `lint` and cross-platform `tests` workflows both completed successfully for final M10.5 fix commit `f4801e1edd66e43b4b1970c08468af8a1d267c22`.
- Security claims remain scoped to the implemented process separation, audit-hook guardrails, restricted environment/working directory, resource controls, and process lifecycle. The Worker is defense in depth, not a hard OS filesystem boundary.

**Acceptance:** PASSED for local engineering stabilization. The packaged Worker executes a real custom algorithm through the Host evaluation path, the Worker exits without an orphan process, Host-side plugin restoration remains blocked when sandboxing is disabled, existing Python/frontend/Rust checks pass, and CI lint/tests pass. Public-release engineering remains out of scope.

## Validation matrix

| Area | Required evidence |
|---|---|
| Built-in catalog | All built-ins listed; metadata/source view/export; no edit/remove/trust controls |
| Source selection | Native picker; only explicit `.py` selection; original path retained |
| Inspection | Worker process used; `run()` not invoked; bounded metadata/errors; import-time code remains isolated from Host |
| Registration | Manifest persistence; duplicate path/ID rejection; second SHA-256 check; no source copy/move |
| Trust | Explicit confirmation; exact digest; no blanket trust; registration alone cannot execute |
| Refresh | unchanged, changed-valid, changed-invalid, missing, inaccessible, identity-changed cases |
| Revocation/removal | immediate runtime unload; source file untouched; restart behavior correct |
| Execution | API v1/v2 Worker paths; Host evaluation authority; no forged result data accepted |
| Lifecycle | progress, cancel, timeout, crash, protocol fault, process-tree termination, no orphan Worker |
| Security | no Host-side custom import; no WNTR/solver/private Host objects exposed; no silent path substitution |
| Compatibility | built-in algorithms, existing API v1 plugins, API v2 plugins, M9 history/results/export unaffected |
| Local engineering validation | focused/full tests, frontend build, Rust checks, local Windows Tauri acceptance, clean diff |
| Release engineering | explicitly deferred: signing, public installer publication, release notes, distribution and deployment automation |

## Explicitly out of scope

- Editing or saving custom Python source inside WDS Optimizer.
- Installing arbitrary Python packages or plugin dependencies.
- Multi-file/ZIP plugin bundles, marketplaces, remote downloads, or cloud synchronization.
- User-defined constraint policies.
- A blanket trust-all-custom-code option.
- Rewriting the Python optimizer or moving scientific evaluation into Rust.
- Claiming a hard OS filesystem sandbox without implementing and validating OS-enforced restrictions.
- Changing built-in algorithm semantics or scientific result DTOs.

## Open engineering decisions

These decisions remain for the relevant later milestones; do not guess or add parallel abstractions:

1. **Resolved in M10.1:** catalog refresh uses the existing request/response IPC pattern; no pushed event or protocol-version bump is needed.
2. **Resolved in M10.2:** the selected source must be at most 2 MiB; larger files are rejected before Worker inspection rather than truncated.
3. **Resolved in M10.3:** removal revokes consent for the registered digest; no stale approval remains usable for a later registration.
4. Whether the current Worker audit-hook/file-access controls meet the intended product threat model. If stronger protection from malicious file reads is required, design a separate OS-enforced sandbox spike rather than describing Job Objects as filesystem isolation.
