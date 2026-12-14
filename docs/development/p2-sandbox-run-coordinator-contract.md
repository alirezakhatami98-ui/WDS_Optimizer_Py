# P2 — Sandbox Run Coordinator Contract

**Status:** INJECTED COORDINATOR IMPLEMENTED — 165 focused regression tests passed on target Windows before the prepared-resource bundle; bundle and retry-safe pipe cleanup committed, target-Windows verification pending; production verifier and launch remain disabled  
**Branch:** `work/p2-windows-sandbox`

## Purpose

Define a separate Host-side composition boundary for one future sandboxed run. The public in-process `run_algorithm()` path remains unchanged. The Coordinator must not import or execute arbitrary algorithm source in the Host, launch production Workers, or weaken any native security gate.

## Repository findings

1. `WindowsSuspendedWorker` owns the Job, process, primary thread, optional pipe endpoints, and ProtocolSession. `close()` confirms process exit before releasing these resources.
2. `create_suspended_windows_worker()` configures and verifies the Job before returning a suspended Worker; it does not resume it.
3. **Resume-boundary enforcement:** `WindowsSuspendedWorker.resume()` now requires an opaque `ResumeAuthorization` and validates its run ID, process ID, AppContainer profile name, canonical workspace, limits fingerprint, evidence references, and verifier version before calling `ResumeThread`. The authorization is consumed before the native call and cannot be replayed. The internal issuance seam is private and explicitly does not verify any security gate; it exists only for future trusted-verifier integration and synthetic unit tests.
4. `WindowsHostPipeEndpoints` owns Host streams and child pipe handles. Exactly two child endpoints are intended for inheritance; Host copies are closed after process creation.
5. `RunSupervisor` owns injected Worker and optional RPC owners. It requires confirmed process exit before cleanup and closes the RPC owner before Worker resources.
6. `HostMessageDispatcher` is the sole Worker-to-Host reader. `run_and_cleanup()` waits for synchronous RPC handling to unwind before closing the Evaluator owner.
7. `HostEvaluatorRpcAdapter` can own the Host Evaluator (`close_evaluator=True`) and serializes cancellation through its arbiter.
8. `inspect_windows_host()` reports API availability only. ACL inspection is read-only; quota probing is read-only. Neither proves restrictive ACLs or hard quota enforcement.
9. Identity, token, hard quota, aggregate storage, storage coverage, IPC authentication, and recovery gates remain unverified in the service contract.

Therefore API presence, read-only snapshots, a quota capability bit, or a caller-supplied boolean cannot authorize resume.

## Ownership graph

- **Coordinator:** ordered preparation, gate evaluation, activation orchestration, dispatch, result translation, rollback.
- **RPC owner:** real Host Evaluator and Host-side evaluation/cancellation adapter.
- **Worker owner:** process, primary thread, Job, ProtocolSession, and pipe endpoints; sole authority for process-exit confirmation and native resource release.
- **RunSupervisor:** receives Worker and RPC ownership exactly once; arbitrates deadline/cancellation and performs cleanup.
- **HostMessageDispatcher:** sole Worker-to-Host read loop; does not own or close the stream or Evaluator.

Before ownership transfer, the Coordinator rolls back partial resources. After transfer, RunSupervisor owns cleanup. If process exit cannot be confirmed, handles and provisioning leases remain retained for recovery; they must not be silently discarded.

## Mandatory resume authorization

A future resume authorization must be opaque, immutable, run-scoped, one-time, and produced only by a trusted gate verifier. It must bind the run ID, Worker/AppContainer identity, canonical workspace and volume identity, per-run and aggregate limits, effective ACL evidence, hard-quota and storage-coverage evidence, Job/token evidence, verifier version, and evidence references.

Reject missing, stale, mismatched, reused, or unverifiable attestations. A boolean, config flag, caller-created dataclass, API-presence check, read-only ACL snapshot, or quota capability bit is insufficient.

**The authorization must be enforced at the Worker `resume()` boundary itself**, not merely checked by the Coordinator before calling an otherwise unguarded method. This prevents alternate callers from bypassing the gate.

## Future production ordering

1. Validate trusted run configuration and resource bounds.
2. Provision per-run storage boundary and identity through a separately approved mechanism.
3. Establish and verify restrictive ACLs plus hard per-run and aggregate storage enforcement across every writable path.
4. Create AppContainer and IPC endpoints with explicit ownership.
5. Create Worker suspended; configure and verify Job before resume.
6. Obtain run-bound authorization covering every mandatory gate.
7. Transfer Worker and RPC ownership to RunSupervisor.
8. Consume authorization exactly once to resume Worker.
9. Complete protocol handshake and initialization/source-snapshot negotiation.
10. Install the single HostMessageDispatcher and use only the approved Worker-side dispatch path.
11. On every terminal/cancel/timeout/transport path, confirm process exit before closing Evaluator, process/session/pipe resources, and provisioning leases.

Any ambiguous or failed step is a hard failure. No in-process or unsandboxed fallback is allowed. **Current status:** the production provisioning/authorization flow does not exist; Coordinator must remain non-activating.

## Proposed injected interfaces

- `RunRequestValidator.validate(request) -> ValidatedRunSpec`
- `RunResourceFactory.prepare(spec) -> PreparedRunResources`
- `WorkerFactory.create_suspended(spec, resources, ipc) -> WorkerOwner`
- `RpcFactory.create(spec, resources, ipc) -> RpcOwner`
- `SecurityGate.verify(resources, worker_identity, limits) -> ResumeAuthorization` (test fake only; no production verifier)
- `SupervisorFactory.create(state, worker, rpc) -> RunSupervisor`
- `DispatcherFactory.create(session, reader, rpc_handler, supervisor) -> HostMessageDispatcher`
- `ResultTranslator.translate(terminal_event, supervisor_snapshot) -> API result/error`

Do not accept algorithm callables or source text for Host execution. Algorithm source dispatch remains disabled until release gates pass.

## State and failure semantics

States: `NEW`, `VALIDATED`, `RESOURCES_PREPARED`, `WORKER_SUSPENDED`, `AUTHORIZED`, `OWNERSHIP_TRANSFERRED`, `RUNNING`, `TERMINAL`, `CLEANING`, `CLOSED`, `FAILED`.

- No `AUTHORIZED` without valid run-bound attestation; no `RUNNING` without one-time authorization consumption and resume confirmation.
- Ownership transfer occurs exactly once. No double-close.
- If process creation may have succeeded, retain ownership until exit is confirmed.
- Cleanup is idempotent but not lossy. Failed close leaves recoverable ownership and no success result.
- Terminal protocol message is not process-exit proof.
- Evaluator cannot close while synchronous RPC is executing.
- Timeout remains authoritative even if Worker later returns a cooperative cancellation terminal.

## Required injected test matrix

1. Invalid request invokes no resource/RPC/Worker factory.
2. Missing/unavailable gate verifier never resumes Worker.
3. Gate denial/exception leaves Worker suspended and safely terminates/closes it.
4. Wrong run/workspace/identity/volume/limits attestation is rejected.
5. Reused/consumed attestation is rejected.
6. Pre-process Worker setup failure rolls back acquired resources.
7. Ambiguous process creation never discards handles without exit confirmation.
8. RPC construction failure terminates/confirms/closes Worker and rolls back RPC resources.
9. Ownership transfers exactly once; no double-close.
10. Resume failure starts no dispatcher or algorithm dispatch.
11. Handshake/initialization failure confirms process exit before release.
12. Result translation respects terminal and process-exit semantics.
13. Worker failure, crash, EOF, timeout, and user cancellation remain distinct.
14. Cancellation during Evaluator RPC waits for synchronous request unwind before Evaluator close.
15. Watchdog failure cannot abandon a blocked dispatcher or falsely report cleanup success.
16. Cleanup failure preserves recoverable ownership and returns no success.
17. `run_algorithm()` behavior and in-process tests remain unchanged.
18. No test activates a production Worker or arbitrary plugin dispatch.

Injected tests establish orchestration only, not native token/Job/ACL/quota/network/storage enforcement.

## Watchdog hardening status

The initial watchdog weaknesses were addressed in the A3.4 bounded-polling slice (focused target-Windows regression tests passed):

- Windows IPC reads now use bounded `PeekNamedPipe` polling. A poll timeout is represented by `SandboxIpcReadTimeout` and does not mark the ProtocolSession failed.
- The dispatcher checks watchdog progress between polls. A stalled watchdog action triggers bounded Worker termination and exit confirmation.
- Watchdog joining is bounded. If the action remains active after Worker termination, `SandboxWatchdogError` is raised and `run_and_cleanup()` deliberately retains RPC and Worker ownership rather than closing resources concurrently with the active action.
- Injected tests cover transient poll timeout, protocol-state preservation, stalled watchdog detection, and owner retention until the action unwinds.

**Verification (2026-12-14):** the user ran the focused Windows regression set after pulling `def31e7`; `tests/test_algorithm_api_sandbox_windows_process.py`, dispatcher, protocol session, IPC, RunSupervisor, Supervisor, and Windows RPC tests all passed: **147 passed in 48.51s**. This verifies the exercised Windows pipe-polling/process-exit paths and the resume-authorization API boundary. It does not verify native ACL restriction, hard quota enforcement, token isolation, aggregate storage coverage, or production authorization.

**Remaining limitation:** a cancellation write is not forcibly interrupted by Python. If it remains blocked, the run is terminated and its owners remain retained until the write unwinds; cleanup is intentionally deferred. This is not yet a production-ready cancellation transport guarantee.

## Implementation sequence

1. Record this contract and findings in the Master Plan.
2. Fix watchdog failure and join semantics with deterministic injected tests.
3. Add opaque resume authorization and enforce it at the Worker resume boundary; retain a separately explicit narrow mechanism for repository-authored native probes only. **API boundary and focused Windows regression tests verified (147 passed); a real trusted gate verifier remains pending.**
4. Implement Coordinator and injected tests while production verifier remains unavailable. **Coordinator code and initial injected tests are now committed; target-Windows test execution is pending.**
5. Perform native feasibility work only through separately reviewed and explicitly approved experiments.
6. Do not wire public API/plugin dispatch until every required native gate passes and a separate activation decision is recorded.

## Acceptance criteria

- `run_algorithm()` remains unchanged.
- No Host execution of arbitrary user source.
- No production Worker resume without non-forgeable run-bound authorization.
- No booleans/read-only diagnostics satisfy ACL or hard-storage gates.
- Native gates remain NOT VERIFIED.
- All failure paths preserve ownership until process exit and resource release are confirmed.


## Resume-boundary authorization implementation

The `WindowsSuspendedWorker.resume(authorization)` boundary now rejects missing or non-`ResumeAuthorization` values before any native call. The immutable authorization binds the Worker run ID, process ID, AppContainer profile name, canonical workspace path, and complete `SandboxLimits` fingerprint. It also carries non-empty evidence references and a verifier version. The Worker checks all bindings and consumes the authorization before invoking `ResumeThread`, so a failed native attempt does not permit replay.

**Critical limitation:** `_issue_resume_authorization()` is an internal issuance seam, not a security verifier. It merely packages the supplied evidence references and current Worker identity. It does not inspect ACLs, storage quotas, aggregate storage coverage, token restrictions, Job configuration evidence, or recovery controls. Its use in unit tests is synthetic only. No production caller may use it until a separately implemented trusted verifier has established every mandatory gate. The authorization seal protects the API against accidental construction and ordinary misuse; it is not a boundary against hostile code already executing inside the Host process.

The existing fixed-code probe path remains separate and is not granted a general bypass. No production Worker has been resumed by this change. The focused Windows API/regression tests passed on 2026-12-14; this is test verification only, not native security-gate verification.


## Injected Coordinator implementation — initial slice

Added `sandbox/run_coordinator.py` and `tests/test_algorithm_api_sandbox_run_coordinator.py`.

The one-shot Coordinator now expresses the following ordered lifecycle through injected collaborators:

1. Validate the request before acquiring resources.
2. Prepare per-run resources and IPC endpoints.
3. Create a suspended Worker.
4. Create the Host RPC owner.
5. Require a SecurityGate result; absence or denial cannot reach resume.
6. Construct RunSupervisor and transfer Worker/RPC ownership exactly once.
7. Resume only by passing the gate result to the Worker's own `resume(authorization)` boundary.
8. Mark the run active, perform the post-resume handshake, and install the single Host dispatcher.
9. Let the dispatcher/Supervisor own terminal processing and Worker/RPC cleanup.
10. Release remaining provisioning resources only after transferred owners close successfully.

The default Supervisor and Dispatcher factories compose the existing implementations. API-specific result translation remains injected; absent a translator, the Coordinator returns a small `SandboxRunResult` containing the terminal event and final Supervisor snapshot.

Initial injected tests cover successful lifecycle ordering, invalid-request short circuit, gate denial and missing authorization, RPC construction failure, resume failure after ownership transfer, one-shot use, and watchdog ownership retention.

**Initial Windows verification (2026-12-14): VERIFIED —** the user pulled the Coordinator implementation and ran the focused eight-file regression command covering Coordinator, RunSupervisor, Supervisor, Host dispatcher, protocol session, IPC, Windows process, and Windows RPC tests: **155 passed in 48.95s**. This is user-reported target-Windows test evidence; it does not establish native security enforcement.

The Coordinator test file has since been expanded with three additional failure-path cases:
- the default DispatcherFactory performs the post-resume handshake, and a handshake failure triggers Supervisor cleanup before provisioning release;
- a dispatcher failure triggers confirmed-exit cleanup before provisioning release;
- a Worker resource-close failure retains provisioning resources and the Supervisor owner for recovery rather than reporting success.

**Expanded failure-path verification (2026-12-14): VERIFIED —** the user reran the same focused eight-file suite after the three additional failure-path tests: **158 passed in 46.50s**. Subsequent partial-process recovery changes are newer and still require target-Windows execution.

Failure handling is deliberately asymmetric:
- Before ownership transfer, Coordinator rolls back RPC, Worker, and provisioning resources.
- After transfer, only RunSupervisor may close Worker/RPC owners.
- A `SandboxWatchdogError` retains all transferred ownership and does not race a possibly active watchdog action.
- Any incomplete rollback/cleanup retains references for recovery and prevents a success result.
- A Worker factory that can create a process and then fail before returning its owner must retain that partial/ambiguous ownership itself.

**Scope limitation:** this is an injected orchestration component, not production activation. There is no production SecurityGate implementation, no trusted verifier, and no default Worker/Resource/RPC factory. Tests must use fakes and must not resume a native production Worker or execute arbitrary plugin source. Native ACL, hard per-run/aggregate quota, token, storage-coverage, and recovery gates remain NOT VERIFIED.

**Verification status:** the initial Coordinator slice passed 155 tests in 48.95s; the expanded handshake/dispatch/cleanup slice then passed 158 tests in 46.50s on the user's target Windows environment. The later partial-process recovery implementation and its new tests are committed but not yet Windows-verified.


## Partial native Worker setup recovery

A review of the native Worker factory found that setup rollback could request process termination and then close process/thread/Job handles without first confirming process exit. This is not an acceptable ownership transition.

The setup paths now use `WindowsPartialProcessOwner`:
- It waits for the process to signal exit before closing process-owned handles.
- If the process is assigned to the Job, recovery requests Job termination; otherwise it requests direct process termination.
- A failed termination request is followed by an authoritative process wait. If exit is still not confirmed, handles and IPC endpoints remain owned.
- Incomplete cleanup is surfaced as a `SandboxSetupError` with a `recovery_owner` attribute. The caller must retain that owner and retry cleanup; the exception is not a successful rollback.
- If native process creation reports success but omits a process HANDLE, the remaining handles are retained as ambiguous ownership and are not closed automatically.
- If the lower-level native creation routine already attached a recovery owner, the outer Worker factory adopts its Job/IPC resources instead of discarding that owner.

**Verification status:** the user ran the focused Windows process tests after this implementation: 39 passed; the focused eight-file regression suite passed 160 in 42.51s (2026-12-14). This verifies the exercised paths only; deterministic ownership tests do not establish native security enforcement or every OS-level recovery scenario.


## Partial Worker recovery-owner handoff — follow-up

The target-Windows verification run after the first partial-process recovery
slice passed **39 tests** in `tests/test_algorithm_api_sandbox_windows_process.py`
and **160 tests** across the focused eight-file regression suite (2026-12-14).
This supersedes the earlier pending status for those code paths.

The Coordinator now recognizes `recovery_owner` on a Worker-setup exception.
It hands that owner to the prepared resource bundle through
`retain_recovery_owner(owner)`. The resource bundle's `close()` contract is
to drain partial Worker owners before closing IPC endpoints, workspace,
AppContainer/profile, or other dependencies. If handoff is missing or fails,
the Coordinator itself retains both the owner and the resource bundle and does
not release resources.

`WindowsPartialProcessRecoveryRegistry` provides the Windows-specific
retention primitive: identity-deduplicated owners, retryable close, and removal
only after `is_closed` confirms complete cleanup. A failed drain keeps the
owner in the registry and raises; it is never silently discarded.

No concrete production ResourceFactory is wired yet. Its implementation must
embed this registry (or provide equivalent semantics) and call
`close_all()` before releasing dependent resources. Injected tests establish
handoff and retention semantics only. They do not establish native security
gates or production activation.


## Prepared Windows run-resource ownership bundle

Added `WindowsPreparedRunResources` as a concrete ownership bundle for the
future ResourceFactory boundary. It owns the Host/Worker IPC endpoints,
AppContainer profile, workspace lease, and a
`WindowsPartialProcessRecoveryRegistry`.

Its cleanup contract is strict:

1. Drain partial Worker recovery owners first.
2. If any process/handle/IPC recovery remains incomplete, stop immediately and
   retain all dependent resources.
3. Only after recovery is fully drained, close IPC endpoints, profile, and
   workspace in dependency order.
4. Clear each owned reference only after that owner's `close()` succeeds;
   later retries therefore do not repeat already-successful closes.
5. Reject new recovery owners after the bundle is fully closed.

This is an ownership primitive, **not** a production ResourceFactory. It does
not provision a workspace, create IPC, configure ACLs, enforce quotas, verify
native gates, or authorize Worker resume. The new focused tests are committed
but target-Windows execution is pending.


### Retry-safe IPC endpoint cleanup

The prepared-resource bundle exposed a retry requirement in the underlying
`WindowsHostPipeEndpoints.close()` implementation. Cleanup now tracks each
Host stream and each child HANDLE independently, marks ownership released only
after the corresponding close operation succeeds, and retries only unfinished
resources. A failed close no longer sets the whole endpoint owner to closed.
The focused retry test uses a deterministic fake Win32 API; target-Windows
regression execution remains pending.


## Injected Windows ResourceFactory assembly

Added `WindowsRunResourceFactory` as the first concrete ResourceFactory
assembly layer. It requires an explicit `workspace_factory.prepare(spec)`
provider and composes it with the native per-run AppContainer profile factory
and anonymous-pipe endpoint factory (both replaceable by test seams).

Acquisition order is workspace, profile, IPC. The returned
`WindowsPreparedRunResources` owns the three components and the partial
process recovery registry. If a later acquisition step fails, the factory
rolls back already-acquired owners in reverse order. If any close fails, the
factory retains strong references in `retained_preparations`; callers can
retry via `retry_retained_cleanup()`. It never reports rollback success while
owners remain retained.

The workspace provider is deliberately mandatory and injected. This factory
does not create directories, apply ACLs, configure quotas, or assert storage
isolation.

If any provider raises with a `recovery_owner` attribute, the factory takes
responsibility for that retryable owner. It attempts recovery before closing
any previously acquired dependency. If recovery remains incomplete, both the
recovery owner and all prior dependencies are retained. The retry method
continues to prioritize recovery and only releases dependencies after the
partial resource has been confirmed closed. If the provider cannot expose a
retryable owner, it remains responsible for preserving any unreturned partial
ownership itself.

This is resource assembly, not production sandbox activation or a trusted
ResourceFactory policy.


### AppContainer partial-creation recovery

A final review of the factory's built-in profile provider found a pre-return
rollback gap: if `CreateAppContainerProfile` succeeded but deleting the
profile or freeing its SID failed during a later setup error, the exception
reported incomplete cleanup without carrying a retryable owner.

The profile creator now attaches a `WindowsAppContainerProfile` as
`recovery_owner` whenever either native resource remains. The owner tracks
profile deletion and SID release independently, so retry closes only the
unfinished part. Coordinator's existing pre-transfer recovery path retains
this owner rather than treating factory preparation as cleanly rolled back.
Focused tests cover both SID-release and profile-deletion failure.


### Provider partial-creation recovery ordering

The ResourceFactory's retained-preparation record can carry a distinct
`recovery_owner` plus dependencies acquired before the provider failed.
Those dependencies are stored in acquisition order. Cleanup closes the
recovery owner first; while it remains open, no dependency is released. Once
recovery succeeds, dependencies are closed in reverse acquisition order, and
only owners whose close failed remain for another retry. This prevents a
partially created native profile or other resource from outliving resources
that its cleanup may still depend on.
