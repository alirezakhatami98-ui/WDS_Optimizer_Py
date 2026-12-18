# P2 — Threat and Protection Checklist

**Status:** Initial draft; threat-by-threat review in progress  
**Created:** 2026-12-06  
**Scope:** User-authored algorithm execution in WDS Optimizer  
**Decision rule:** No protection is accepted merely because it is common practice or because a security mechanism is available. Each protection must map to an agreed threat and have a defined verification test.

## 1. Purpose

This document defines the threats that WDS must consider when executing a user-authored optimization algorithm, the assets that may be affected, the protection agreed for each threat, and the evidence required before marking that protection complete.

The checklist is reviewed one threat at a time. A threat is not considered accepted until its scenario, responsibility boundary, and required protection have been discussed and explicitly agreed. Implementation work for a threat must not begin merely because it appears in the proposed list.

The document is a living engineering record. New threats may be added, existing threats may be split or combined, and out-of-scope decisions must include a reason.

## P4 implementation/evidence checkpoint — 2026-12-17

- Session authentication and authorization policy has unit-testable Python
  implementation for complete user/logon/AuthenticationId/session binding,
  AppContainer rejection, impersonation-token policy, Run owner isolation,
  replay rejection, and session/machine Run accounting.
- Explicit restricted Named Pipe SDDL construction has a native-adapter helper.
  It creates no pipe, modifies no ACL, and is not native enforcement evidence.
- Protected production-deployment prerequisite policy and evidence-level
  classification have unit-test coverage. Neither constitutes a protected
  Windows Service identity or authenticated native evidence.
- Native token inspection, pipe transport, impersonation/revert,
  protected-Service deployment, hard storage, and native evidence provider
  verification remain open.
- Unit tests and mocked/native-adapter tests must not be cited as direct
  Windows security enforcement evidence.
- P4.2 integration now has an authenticated read-only router wrapper and a
  Native Named Pipe caller-token inspection adapter seam. The adapter is not
  connected to a live transport and no direct native pipe/token verification
  is claimed.
- P4.2 remediation retains original native token buffers for embedded SID
  pointers and validates TokenGroups layouts. Mocked/repository tests do not
  establish native memory safety or Windows transport enforcement.
- Repository source has no live Named Pipe Service accept/dispatch execution
  path. The authenticated router is a wrapper seam, not production transport
  enforcement. Production IPC routing remains disabled/unintegrated.
- The Ctypes Named Pipe provider is unavailable for production use until a
  dedicated OS-thread owner and server-side pipe transport exist. Caller-
  supplied thread IDs and Boolean quarantine state are not enforced retirement.
- Bounded pure-Python Named Pipe lifecycle/dispatch exists as a transport
  integration seam. It is not a live Windows pipe server or native
  authentication evidence. Existing protocol connection-ID semantics require
  a reviewed server-issued handshake amendment before production transport.
- Python transport lifecycle now generates server-owned connection IDs,
  exposes an explicit handshake payload, owns native handle closure exactly
  once, and validates/correlates responses before writing. This remains
  lifecycle unit coverage, not native handle or Windows transport evidence.
- Logical connection retirement is separate from native handle close
  attempted/success/uncertain state. Protocol mismatch/replay/sequence
  retirement invokes exactly-one close attempt and failed cleanup prevents
  reuse. Counting-close tests are Python lifecycle coverage, not Windows native
  handle evidence.
- Close completion synchronization is implemented in the Python transport
  lifecycle and covered by deterministic Event-based tests. This is lifecycle
  unit coverage, not native Windows handle or Named Pipe transport evidence.
- Native close callbacks must execute outside the outer request state lock;
  terminal retirement is recorded atomically, then cleanup is invoked. Wait
  registration and completion are test seams, not native transport evidence.
- The lock-scope regression requires the close callback's inspector thread to
  acquire the connection state lock before the callback returns.
- P4.2 native Named Pipe integration remains blocked: repository source has
  no concrete server-side CreateNamedPipeW/AcceptNamedPipe accept-and-dispatch
  transport, no adopted server-issued connection-ID handshake, and no
  dedicated OS-thread owner for the production Ctypes caller-token adapter.
  These missing components must not be substituted with mocks, generic Python
  streams, or in-memory abstractions and described as native transport/auth
  enforcement.
- P4.2 native Named Pipe architecture review is complete at the design level;
  it does not start or claim native implementation. Native accept/dispatch,
  server-issued handshake integration, dedicated OS-thread ownership,
  authenticated native sessions and direct Windows evidence remain pending.
- P4.2 architecture review and remediation documentation are complete. RevertToSelf failure
  requires Service supervisor escalation and process fail-stop policy;
  Python quarantine flags and native-adapter helpers are not sufficient.
- Strict protocol v2 is the recommended future native endpoint, but adoption/review is pending; Stage 1 and native implementation
  have not started. Native transport, native authentication, dedicated thread
  ownership and direct Windows evidence remain unimplemented/unverified.
- Hard per-Run and aggregate storage quota remains unresolved; Job Object,
  AppContainer or soft accounting must not substitute for it.
- Session Resource Ledger is lock-protected and validates initial consistency;
  concurrent-run allocation accounting is not disk/storage quota enforcement.

## 2. Working product assumptions

These are working assumptions for threat review, not a claim that every related control has already been implemented:

- WDS is a desktop engineering application; the initial product workflow is expected to work offline, but user-authored code is not assumed to be network-restricted.
- The user explicitly selects and runs their own Python algorithm.
- WDS does not promise to protect every personal file or every other resource belonging to the interactive OS user from code that the user knowingly chooses to run.
- WDS is responsible for protecting its own trusted Host components, internal assets, authoritative evaluation path, and private state belonging to other optimization runs, subject to the threats explicitly accepted in this checklist.
- The authoritative hydraulic simulation and cost/evaluation path remain owned by WDS, not by user algorithm code.
- The user is not assumed to have administrator privileges during ordinary execution. Protection against a user who deliberately uses administrative privileges to reconfigure or bypass OS controls is not assumed.
- Resource limits, network restrictions, and filesystem restrictions are not automatic requirements. Their necessity must be established by an accepted threat.

## 3. Status vocabulary

| Status | Meaning |
|---|---|
| PROPOSED | Threat described but not yet agreed |
| ACCEPTED | Threat, responsibility boundary, and required protection explicitly agreed |
| IMPLEMENTATION REQUIRED | An agreed protection is missing or incomplete |
| IMPLEMENTED — NOT VERIFIED | Code exists but the acceptance test has not passed |
| VERIFIED | The defined acceptance test passed and evidence is recorded |
| OUT OF SCOPE | Explicitly excluded, with rationale recorded |

A source file, class, process boundary, Windows feature, or test's existence does not by itself establish that a threat is protected. Only the agreed acceptance criteria and recorded evidence can support VERIFIED.

## 4. Proposed threat register

All entries below are **PROPOSED** until individually reviewed.

| ID | Proposed threat | Potentially affected asset |
|---|---|---|
| T1 | User algorithm execution directly crashes or makes the WDS Host process unresponsive | WDS Host, GUI, in-memory application state |
| T2 | Algorithm code obtains direct access to trusted internal objects such as Evaluator or Solver | Trusted evaluation boundary and internal state |
| T3 | Algorithm code modifies WDS executable files, configuration, or other trusted application assets | WDS integrity |
| T4 | Algorithm code reads or modifies private data belonging to another optimization run | Run isolation and data confidentiality/integrity |
| T5 | Algorithm sends forged, invalid, or out-of-contract data to the Host | Host correctness and evaluation integrity |
| T6 | Algorithm continues running after cancellation or completion has been reported | Run lifecycle and application state |
| T7 | Algorithm consumes excessive CPU or memory and affects WDS availability | WDS availability |
| T8 | Algorithm consumes disk space and affects WDS files or availability | WDS files and system availability |
| T9 | Algorithm connects to the Internet or local network | User data or network resources |
| T10 | Algorithm accesses the user's personal files | User privacy and personal data |
| T11 | Algorithm creates excessive child processes or threads | System resources and WDS availability |
| T12 | Worker failure leaves processes, temporary files, or partial state behind | Run lifecycle and recovery |
| T13 | Worker impersonates or forges Supervisor identity or crosses the IPC trust boundary | Host and IPC |
| T14 | Oversized, malformed, truncated, or hostile IPC messages crash or exhaust Host resources | Host and IPC |
| T15 | Path manipulation, symbolic links, or reparse points let Worker reach trusted WDS files | WDS files and configuration |
| T16 | Algorithm causes untrusted or fabricated hydraulic/cost results to be accepted as authoritative | Engineering result integrity |
| T17 | Concurrent Workers interfere with each other's files or private run state | Run isolation |
| T18 | Worker descendants or related processes survive apparent Worker termination | Lifecycle and resource control |

## 5. T1 — Direct Host crash or unresponsiveness

**Status:** IMPLEMENTATION REQUIRED — agreed protection is not present in the inspected production execution paths  
**Category:** Process isolation / availability

### 5.1 Agreed threat scenario

If user-authored algorithm code executes inside the same operating-system process as the WDS Host, an algorithm failure can terminate or destabilize that process. Examples include:

- Calling a process-exit operation such as Python's `os._exit()`, which terminates the current process without normal Python cleanup.
- Triggering a fatal failure in a native extension or other in-process native code.
- Causing an unrecoverable in-process failure that terminates the interpreter or application.
- Blocking the Host's execution thread in a way that prevents the GUI or other Host work from responding.

The relevant concern is not an ordinary Python exception that WDS can catch and report. It is a failure whose effect escapes the algorithm call and affects the Host process itself.

### 5.2 Potential impact

Depending on where algorithm code runs, the user may experience:

- The entire WDS application closing unexpectedly.
- The GUI becoming unresponsive.
- Loss of unsaved in-memory state, current run progress, or results not yet persisted.
- Interruption of other work hosted by the same process.

These are potential impacts to validate against the actual WDS architecture; they are not claims that every listed impact currently occurs.

### 5.3 Agreed scope boundary

Included in T1:

- Execution of user-controlled module-level code while importing/loading a plugin.
- Execution of the plugin's algorithm entry point.
- Execution of user-authored callbacks that are part of the algorithm, such as a penalty callback.
- Direct termination or fatal in-process failure of the Host caused by any of the above code executing in the Host process.
- Host unresponsiveness caused by any of the above code running synchronously on a Host execution thread.

The process boundary must therefore exist before importing or otherwise executing any user-controlled plugin code. Moving only the algorithm's `run()` call to a Worker is insufficient if the plugin was already imported in the Host.

Not included in T1; these have separate proposed entries or need separate review:

- CPU/RAM exhaustion affecting the machine or other processes (T7).
- Disk exhaustion (T8).
- A Worker that does not stop after cancellation (T6).
- Worker access to Host process handles or OS-level termination rights. This is a separate access-control threat and must not be assumed solved merely by creating a separate process.
- Modification of WDS files or other run data (T3/T4/T15).
- Forged evaluation results (T5/T16).

### 5.4 Agreed protection objective

User-authored algorithm code must execute in a process separate from the WDS Host. The Host must maintain a deliberate boundary from the user algorithm: it must not execute that code in-process or expose its trusted in-process objects directly to it. Communication between the algorithm process and Host must cross an explicitly defined interface.

This is a high-level protection decision only. It does not yet approve a particular process launcher, sandbox, OS restriction, IPC technology, resource limit, or security guarantee against a Worker that independently obtains OS-level access to the Host. Those details require separate analysis and threat review.

### 5.5 Existing implementation assessment

Read-only inspection of the `work/p2-windows-sandbox` branch found the following:

- The GUI calls `discover_plugins()` during application startup. Plugin discovery calls `load_plugin_from_file()`, which imports the user's Python file through `_import_module_from_path()` and `exec_module()`. Module-level user code therefore executes in the Host process before an optimization run starts.
- The GUI's explicit plugin reload and file-load paths also call plugin discovery/loading in the Host process.
- GUI experiment execution uses `BackgroundJob`, whose implementation creates a `threading.Thread`. The thread runs `run_experiment()`; it is not a separate OS process.
- The public `run_optimization()` path calls `run_experiment()` directly. The CLI calls this public API.
- GUI sensitivity execution calls `run_batch_sweep()`, which in turn calls `run_experiment()`. The CLI sensitivity path uses the same batch runner. The single-sweep runner also calls `run_experiment()`.
- `experiments/runner.py` resolves the selected algorithm function from the in-process algorithm registry and invokes it directly as `algo_fn(...)`.
- The API v2 `algorithm_api/runner.py` also invokes the supplied algorithm callable directly in its current process.
- `algorithm_api/registry.py` stores and validates algorithm metadata; it does not provide process isolation. The legacy plugin loader executes module code while loading and registers the resulting callable in-process.
- `algorithm_api/sandbox/windows_process.py` can create a separate Windows AppContainer process and assign it to a Job Object, but the production algorithm execution paths inspected above are not connected to it. Its production worker creation path deliberately returns a suspended Worker; the code documentation states that it must not be resumed until the filesystem ACL and hard-workspace-quota gates are satisfied.

**Assessment:** Both plugin import and algorithm execution currently occur inside the Host process. GUI background threads do not create an OS process boundary. The public API/CLI, GUI experiment, sensitivity, and API v2 Runner paths inspected are not integrated with a production Worker. Therefore T1 requires implementation, and the boundary must be established before any user-controlled plugin module code is imported or executed.

This was a read-only inspection of the named files and paths on the inspected branch. It is not a claim that every possible application entry path or indirect user-code callback has been exhaustively audited.

### 5.6 Acceptance test

**Approved — 2026-12-06.** The acceptance test must exercise the real application execution paths, not merely launch an isolated Worker test.

1. **Forced exit during plugin import:** A test plugin executes `os._exit()` at module scope. The Host remains alive, reports the plugin/run failure appropriately, and can subsequently load and execute a valid plugin.
2. **Forced exit during algorithm execution:** A plugin imports successfully, but its `run()` function executes `os._exit()`. The Host remains alive, reports the failed run, and can execute a subsequent valid run.
3. **Indefinite blocking:** A plugin blocks indefinitely during module import or algorithm execution. The Host and GUI remain responsive, and the operation can be cancelled and the responsible Worker terminated without freezing or terminating the Host.

Host liveness and GUI responsiveness must be verified independently of the Worker exit status. The tests must cover the actual GUI and public API/CLI routes as applicable; a standalone Worker test alone is insufficient. Exact test harness details, time limits, and route-specific assertions remain to be designed before implementation.

### 5.7 Decision record

- Threat accepted: **Yes — 2026-12-06**
- Responsibility boundary accepted: **Yes — direct Host termination/unresponsiveness caused by in-process algorithm execution is WDS's concern**
- Required protection accepted: **Yes — separate OS process for user algorithm execution, with a deliberate Host/algorithm boundary**
- Specific implementation mechanism: **Not decided**
- Existing implementation assessment: **Inspected partially; module import and algorithm execution confirmed in-process; GUI BackgroundJob is a thread; public API/CLI, GUI experiment/sensitivity, and API v2 Runner paths inspected have no production Worker integration**
- Acceptance test approved: **Yes — 2026-12-06; three scenarios covering module import termination, algorithm termination, and indefinite blocking**
- Verification evidence: **None**
- Status: **IMPLEMENTATION REQUIRED** (not implemented or verified)


### 5.8 Approved T1 architecture decisions

**Approved — 2026-12-06.** The user explicitly approved the following five architecture decisions:

1. **Import boundary:** the Host must never import or execute user plugin code. This prohibition includes module-level code and user-authored callbacks.
2. **Metadata discovery:** the Host obtains display metadata through non-executing AST parsing only. `ALGORITHM_META` must be a literal value accepted by `ast.literal_eval`; dynamic metadata expressions are rejected. The Host parser must not import the module or evaluate arbitrary expressions.
3. **Worker responsibilities:** the Worker imports the exact approved source snapshot, validates the actual metadata and entrypoint, and executes the algorithm and its callbacks. Worker-side metadata is checked against the Host's statically parsed metadata.
4. **Worker lifecycle:** create a fresh Worker process for each algorithm execution; do not reuse a Worker across independent algorithm runs. Measure the import/startup overhead during implementation.
5. **Supervisor thread:** the existing GUI `BackgroundJob` thread may remain only as a supervisor for Worker lifecycle and bounded IPC. It must not import or execute user-controlled code.

The boundary must exist before plugin import. Moving only `run()` into a Worker while importing the plugin in the Host does not pass T1.

The same supervised execution boundary must cover applicable GUI, public Python API/CLI, and sensitivity/batch paths. The actual route coverage and assertions are part of the T1 acceptance-test design; a standalone Worker test is insufficient.

The source inspected by the Host for metadata and imported by the Worker must be the same validated per-run snapshot. The Host must not reopen the original selected path as executable source after consent.

**No production activation is authorized by this decision.** The production Worker remains suspended until all separately mandatory sandbox gates are resolved. No filesystem, quota, network, IPC, or resource-limit requirement is waived or changed here.

**Scope note:** This records the T1 Host crash/unresponsiveness architecture only. It does not close T2 or the authoritative evaluation boundary, and it does not authorize built-in algorithm migration as part of this T1 work item. Built-in migration remains separately scoped.

- Architecture decisions: **ACCEPTED — 2026-12-06**
- Implementation: **Not started**
- Acceptance tests: **Approved in Section 5.6; detailed harness and route-specific assertions remain to be designed**
- Verification evidence: **None**
- T1 status: **IMPLEMENTATION REQUIRED — not implemented or verified**



### 5.9 Detailed T1 acceptance-test design

**Design status: APPROVED — 2026-12-06**  
**Implementation status: Not started**  
**Execution status: Not authorized while mandatory production Worker gates remain open**

The approved scenarios in Section 5.6 are refined into the following test plan. The user explicitly approved this detailed test topology, four automated scenarios, route coverage, GUI manual procedure, timing limits, evidence requirements, and activation gate on 2026-12-06. These tests must exercise the real production Host-to-Supervisor-to-Worker execution path once that path is implemented and all required security gates permit Worker execution.

#### A. Test topology and trustworthiness

For automated Host/API integration tests:

- The pytest process is the external test controller.
- It launches a dedicated test Host process. The test Host invokes the real public WDS API and the real production plugin Supervisor; it must not substitute a fake Supervisor or a test-only Worker launcher.
- The production Supervisor creates and controls the actual Worker process using the selected production process boundary.
- The test Host exposes a small test-only control channel (for example, JSON Lines over stdin/stdout) for PING, RUN, CANCEL, and orderly shutdown. Protocol output must be separated from diagnostic stderr.
- The control channel and test wrapper are orchestration only. They must not import, execute, or emulate user plugin code and must not replace the production Supervisor or IPC implementation.
- The external pytest controller independently observes the Host process PID/liveness. The Host's own report that it is alive is not sufficient evidence.
- Test plugins are written to a unique temporary directory and use literal, statically parseable metadata. Each test records the process ID that actually executes its module-level or entrypoint marker.

The test harness must prove that plugin code runs in the Worker, not merely that the Worker process exists. For import-time tests, the plugin writes its PID to a marker file immediately before the malicious action. The recorded PID must differ from the Host PID and match the Worker PID reported by the Supervisor.

#### B. Required automated scenarios

**T1-A1 — Forced exit during module import**

1. Create a plugin with literal ALGORITHM_META and module-level code that writes its PID to a marker file and calls os._exit(73).
2. Ask the Host to discover/inspect the plugin. Metadata must be available without executing the module; the Host must remain alive and responsive.
3. Start the plugin through the real public API/Supervisor path. The Worker must terminate during import.
4. The Supervisor must report a failed run with the import phase and observed Worker exit information; it must not report a successful plugin load or run.
5. The marker PID must be the Worker PID, never the Host PID.
6. Without restarting the Host, run a separate valid test plugin successfully. The Host PID must remain unchanged.

**T1-A2 — Forced exit during algorithm execution**

1. Create a plugin that imports successfully and whose run() writes its PID to a marker file and calls os._exit(74).
2. Execute it through the real public API/Supervisor path.
3. The Host must remain alive; the Supervisor must report a failed run attributed to algorithm execution.
4. The marker PID must be the Worker PID, not the Host PID.
5. Execute a valid plugin successfully in the same Host process, without restarting it.

**T1-A3 — Indefinite blocking during module import**

1. Create a plugin with literal metadata whose module-level code writes its PID to a marker file and then blocks indefinitely without reading a cancellation callback.
2. Start the plugin and verify the Host control channel still answers PING.
3. Request cancellation through the Host's normal cancellation path.
4. The production Supervisor must terminate the Worker through its assigned process/Job boundary and prove process exit before reporting cancellation complete.
5. The Host remains alive and answers another PING; a valid plugin then runs successfully in the same Host process.

**T1-A4 — Indefinite blocking during algorithm execution**

Repeat T1-A3, but place the indefinite block inside run() after successful import. The same Host-liveness, cancellation, confirmed Worker-exit, and subsequent-valid-run assertions apply.

For T1-A3 and T1-A4, the test must not rely on cooperative cancellation inside user code. The deliberately blocked plugin does not cooperate; the Host/Supervisor must retain the ability to terminate its Worker.

#### C. Route coverage

| Route | Required coverage | Evidence |
|---|---|---|
| Public Python API | T1-A1 through T1-A4 through the actual public API in a persistent Host process; after each failure/cancellation, execute a valid plugin in that same process | Automated integration tests; unchanged Host PID and successful follow-up run |
| CLI | Forced import exit and forced algorithm exit through the real python -m wds_optimizer.cli subprocess path; CLI reports a controlled failed run rather than being terminated by the plugin. A subsequent valid CLI invocation succeeds | Automated CLI subprocess tests; documented nonzero failure outcome and successful second invocation |
| GUI | Exercise import exit, algorithm exit, import-time blocking, and run-time blocking through the real Streamlit UI. Confirm the page remains interactive, cancellation completes, and a valid plugin can be run afterward without restarting the Streamlit Host | GUI integration test on the actual app/browser; initially a documented manual acceptance procedure because the current development dependencies do not include browser automation |

The current run_optimization() implementation validates algorithm IDs against the in-process registry and does not yet provide a complete custom-plugin discovery/execution route of its own. The public API test therefore becomes executable only after the API is wired to the approved metadata/Worker/Supervisor architecture. It must call the actual public API after that integration; a direct call to a private Worker helper is not an acceptable substitute.

The current CLI calls plugin discovery before parser construction, and the GUI performs plugin discovery through its session initialization/reload path. Both paths must be changed so Host-side discovery is non-executing metadata parsing and all actual plugin imports happen only in the Worker.

#### D. GUI manual acceptance procedure

Until a browser automation dependency is separately approved, the GUI portion is a manual acceptance test on the real application:

1. Start WDS normally and record the Streamlit Host PID.
2. Add/select a test plugin whose metadata is literal but whose module scope calls os._exit(73) after writing its PID marker.
3. Confirm the plugin can be displayed/selected without triggering its module code.
4. Run it. Confirm the UI displays a controlled failure and remains usable.
5. Run a valid plugin without restarting WDS; confirm success and unchanged Host PID.
6. Repeat with os._exit(74) inside run().
7. Repeat with indefinite module-import blocking and indefinite run() blocking. While each is blocked, use the GUI Cancel control. Confirm the UI remains interactive, cancellation completes, and a valid plugin subsequently runs.
8. Record the Host PID before and after each scenario, the observed plugin marker PID, the UI outcome, the cancellation/termination outcome, and whether a restart was required.

A health URL or a successful HTTP response alone is not sufficient to claim GUI responsiveness; the test must demonstrate that the actual page can accept and complete a user interaction while the plugin is blocked.

#### E. Approved timing limits

These are proposed upper bounds for the acceptance harness, to be adjusted only if measured startup characteristics justify it:

- Worker startup and first observable lifecycle event: **30 seconds**.
- Host control-channel PING response during Worker execution: **2 seconds**.
- Supervisor detection and reporting after an unexpected Worker exit: **10 seconds**.
- Cancellation request to confirmed Worker process exit: **10 seconds**.
- GUI user interaction response while a Worker is blocked: **5 seconds**.
- Overall automated scenario timeout: **90 seconds**.

A timeout is a test failure or an explicitly recorded inconclusive result; it must never be treated as evidence that the Worker was terminated. Process exit must be positively confirmed by the Supervisor before cleanup and completion are reported.

#### F. Environment and evidence

- Run native acceptance tests on Windows, using the actual production Worker/Supervisor backend and real OS process boundary. The first recorded result must identify the exact Windows edition, version, build, Python version, and architecture.
- The user's current Windows 10 Pro 22H2 build 19045 may be the first test environment, but a pass there proves only the tested configuration. It does not establish general Windows support.
- Record Host PID, Worker PID, plugin marker PID, Worker exit code/phase, Host liveness observations, control-channel latency, cancellation latency, GUI interaction result, follow-up valid-run result, and any residual process.
- A Worker exit code alone is not enough. Host liveness, GUI responsiveness, correct failure reporting, confirmed Worker termination, and successful subsequent execution are independent assertions.
- Unit tests with mocked process APIs may test error handling and state transitions, but they do not count as T1 acceptance evidence.

#### G. Activation and implementation gate

The production Worker is currently deliberately kept suspended because separate filesystem ACL and hard workspace quota gates remain unresolved. Therefore:

- This test design does not authorize resuming the production Worker.
- Do not execute user-authored malicious or blocking plugin code in the current incomplete production sandbox.
- Test implementation and execution must be scheduled only after the required production Worker security gates are resolved and the user explicitly authorizes the relevant implementation/activation step.
- No quota, filesystem, network, IPC, or resource-limit requirement is waived by T1.
- T1 remains **IMPLEMENTATION REQUIRED** until all applicable acceptance tests pass and evidence is recorded.


## 6. Review workflow

For each threat, follow this sequence:

1. Explain the concrete scenario and potential impact.
2. Agree whether it is within WDS responsibility.
3. Agree the exact protection objective and any exclusions.
4. Inspect the existing architecture and implementation.
5. Identify the specific gap, if any.
6. Define and approve a test that directly exercises the threat.
7. Implement only the agreed gap.
8. Run the test and record the actual result and environment.
9. Mark VERIFIED only when the acceptance criteria pass and evidence is recorded.
10. Move to the next threat.

No threat is accepted, implemented, or verified by implication from another threat's status.


### 5.10 T1.1 — Static Plugin Metadata Catalog and AST Parser

**Design status: APPROVED — 2026-12-06**  
**Implementation status: Not started**  
**Execution status: No plugin code is to be imported or executed by the Host.**

The user explicitly approved the T1.1 design and its ten acceptance-test categories on 2026-12-06.

#### A. Purpose and boundary

The Host must be able to discover plugin metadata for listing, selection, and configuration without importing the plugin module or executing any user-controlled Python code.

T1.1 introduces a static metadata parser using Python's `ast.parse` and `ast.literal_eval`. The parser is an extraction and validation mechanism, not a malware detector or sandbox. It does not establish that the plugin is safe. Actual plugin import and execution remain Worker responsibilities under the separately approved T1 architecture, and production Worker activation remains blocked by the outstanding security gates.

#### B. Metadata compatibility

- Preserve the existing legacy Plugin API v1 metadata contract for this T1.1 work item.
- Do not silently replace it with Algorithm API v2 metadata validation or change the plugin API version.
- Existing plugin metadata, including `plugins/sample_plugin.py`, must remain compatible where it follows the currently supported v1 schema.
- Migration of legacy plugins to Algorithm API v2 is a separate work item.

#### C. Accepted static declaration form

The parser accepts exactly one direct, module-level, simple assignment to the name `ALGORITHM_META`, whose right-hand side is a literal value successfully decoded by `ast.literal_eval`.

The parser may accept ordinary formatting variations that preserve this AST form, including multiline dictionaries, parentheses, comments, and literal strings/containers.

The parser rejects, without executing code:

- a missing `ALGORITHM_META` assignment;
- more than one assignment/declaration of `ALGORITHM_META`;
- assignment inside a conditional, loop, function, class, or other nested scope;
- annotated assignment such as `ALGORITHM_META: dict = {...}`;
- chained/multiple-target assignment such as `ALGORITHM_META = OTHER = {...}`;
- dynamic expressions, function calls, imported names, attribute references, or any value not accepted by `ast.literal_eval`;
- Python syntax errors.

The parser must not attempt to resolve names, evaluate expressions, import modules, execute statements, or infer dynamic metadata.

#### D. Validation and output

- The extracted literal is validated using the existing legacy Plugin API v1 validation rules, including the plugin-specific `api_version`, metadata fields, and `maps_to=None` requirement for plugin parameters.
- Existing compatibility behavior for unsupported API versions (currently reported as skipped rather than loaded) must be preserved unless a separate approved decision changes it.
- Return an independent normalized metadata value suitable for the Host-side Plugin Catalog; do not retain AST nodes or mutable objects owned by the parser input.
- Duplicate short IDs and collisions with built-in algorithms remain Catalog/registry concerns, not AST extraction concerns.
- The parser must not create a callable, module object, or executable registry entry in the Host.

#### E. Worker-side consistency

The Worker will import the exact approved per-run source snapshot and inspect the actual runtime `ALGORITHM_META`. It must compare the runtime metadata against the Host's statically parsed metadata and fail closed if they differ or if runtime metadata is invalid.

This check detects divergence between the static declaration and the imported module value; it is not a substitute for process isolation. Module-level code may execute during Worker import, never during Host parsing.

The source snapshot identity and binding between Host parsing and Worker import are specified in T1.2, not implemented by T1.1.

#### F. Acceptance tests

The T1.1 parser test suite must cover all of the following:

1. Successful extraction of the existing `plugins/sample_plugin.py` metadata.
2. Successful extraction from a multiline literal declaration containing comments and parentheses.
3. Rejection of invalid Python syntax with a controlled parse error.
4. Rejection of dynamic metadata expressions without evaluating them.
5. Rejection when `ALGORITHM_META` is missing.
6. Rejection of multiple declarations/assignments of `ALGORITHM_META`.
7. Rejection when the declaration is nested inside a conditional, function, class, or other non-module scope.
8. Rejection of annotated and chained/multiple-target assignments.
9. Rejection of literal metadata that fails the existing legacy Plugin API v1 validation rules, including plugin-specific parameter rules.
10. A non-execution proof: a fixture containing a module-level side effect (for example, creating a marker file) must not create that marker when parsed. The test must establish that parsing does not import or execute the plugin.

Tests must also ensure that the parser does not insert a plugin module into `sys.modules` or register a callable in the legacy Host registry.

#### G. Scope exclusions and sequencing

T1.1 covers the static metadata parser and its contract only. It does not authorize or include:

- per-run source snapshot creation, hashing, or consent binding (T1.2);
- Worker creation, resumption, or production execution;
- IPC protocol implementation;
- GUI, CLI, public API, or sensitivity execution-route integration;
- legacy plugin API migration to API v2;
- built-in algorithm migration;
- changes to filesystem ACLs, network restrictions, disk quota, or other sandbox gates.

The existing Host-side plugin import paths remain a known T1 gap until the later approved integration work replaces them. T1.1 approval does not authorize running user plugin code in the current production process or resuming the suspended production Worker.

- T1.1 design: **APPROVED — 2026-12-06**
- Parser implementation: **Added — not yet locally tested**
- Parser tests: **Added — not yet locally run**
- Host plugin discovery/execution integration: **Not started**
- Verification evidence: **None**
- T1.1 status: **VERIFIED — 2026-12-06** (static parser implementation and approved automated tests only; no production integration or Worker activation)
- Verification evidence reported by the user on Windows 10 Pro, build 19045:
  - `pytest tests/test_algorithm_api_plugin_metadata.py -q`: **15 passed in 17.89s**
  - `pytest tests/test_plugins.py tests/test_algorithm_api_plugin_metadata.py -q`: **34 passed in 6.61s**
  - `git diff --check`: completed with no reported errors
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`
- Verification boundary: this verifies the parser and compatibility regression tests. It does **not** verify that GUI/API/CLI plugin discovery avoids Host imports; existing production discovery still imports plugin modules in Host and remains an open T1 gap. No Worker was resumed.

### 5.11 T1.2 — Plugin Snapshot and Content Identity

**Design status:** `APPROVED — 2026-12-06`  
**Implementation status:** `IN PROGRESS — T1.2-A/B verified; T1.2-C lifecycle and recovery implemented, local verification pending`  
**Execution status:** No Worker integration or production Worker activation.

**Purpose:** Ensure that the exact plugin bytes reviewed and approved by the user are the bytes parsed for metadata and later supplied to the Worker. The original user-selected path must not be reopened as executable source after snapshot creation.

**Approved design decisions:**

1. Accept one standalone `.py` file only; no sidecar files or multi-file plugins in this stage.
2. Enforce a maximum source-file size of **1 MiB**. Enforce the bound before and during reading; the bound applies to the plugin source file, not optimization input data.
3. Reject invalid paths, non-regular files, and Windows reparse points. Use appropriate Windows file-opening controls to reduce replacement/modification races while reading; do not claim stronger guarantees than the selected mechanism provides.
4. Read the source once into bounded bytes and create a private, controlled snapshot outside the user's plugin directory.
5. Create a separate snapshot for each algorithm execution. Use an unpredictable name and exclusive creation; do not overwrite an existing snapshot.
6. Write the snapshot atomically as far as the filesystem permits; flush it before treating it as ready. An incomplete snapshot must never be accepted as valid.
7. Compute SHA-256 from the exact snapshot bytes, not by reopening the original source file.
8. Feed the exact snapshot content to the static metadata parser. The Worker must receive the same snapshot and verify its hash before import/execution. The original path is not reopened as executable source.
9. Bind persistent consent to both the SHA-256 content hash and the security-policy version. A content-hash or policy-version change requires renewed consent. A filename change alone does not create a new content version.
10. Keep the existing consent choices: Cancel; Accept this run; Always accept this file version. Consent never bypasses OS sandbox controls.
11. Do not delete a snapshot until Worker termination is confirmed. If termination cannot be established, preserve it for safe recovery rather than deleting it prematurely.
12. Design startup recovery for snapshots left behind by Host crashes. Recovery must identify only WDS-owned snapshot artifacts and must not remove files while a Worker may still be using them.
13. Snapshot immutability and SHA-256 provide content identity/integrity checks, but are not a substitute for OS access controls. Do not claim resistance to a same-user hostile process unless the relevant Windows ACL and handle protections are implemented and tested.
14. Accept plugin source text only as UTF-8, with or without a UTF-8 BOM. Reject other encodings. The SHA-256 is computed over the exact original snapshot bytes, including a BOM if present; BOM handling applies only when decoding source text. The Host parser and Worker must use consistent UTF-8/BOM decoding rules so they interpret the same snapshot bytes consistently.

**Approved acceptance tests:**

1. Create a snapshot from a valid plugin and verify its SHA-256 against the exact bytes stored in the snapshot.
2. Reject a source file larger than 1 MiB.
3. Reject invalid extensions/paths, non-regular files, and reparse points.
4. Modify the original source after snapshot creation and prove the snapshot bytes remain unchanged.
5. Prove the metadata parser consumes snapshot bytes, not the original path.
6. Prove the Worker receives/opens only the snapshot and does not reopen the original source path.
7. Detect snapshot tampering by checking the hash before Worker import/execution.
8. Invalidate prior consent when the content hash or policy version changes.
9. Prevent accidental overwrite or collision with another execution's snapshot.
10. Verify cleanup after successful completion, failure, and cancellation; preserve artifacts when Worker exit cannot be confirmed.
11. Exercise source-file replacement/modification races during reading and require safe rejection or a snapshot of one well-defined byte sequence.
12. Verify crash recovery identifies and safely cleans only stale WDS snapshots, without deleting artifacts potentially used by a live Worker.
13. Accept valid UTF-8 source with and without BOM; reject invalid UTF-8 and non-UTF-8 encodings. Verify the snapshot hash includes the original BOM bytes when present, while parser and Worker decode the source consistently without treating the BOM as Python source text.

**Scope boundary:** T1.2 covers snapshot creation, content identity, consent binding, handoff integrity, and snapshot lifecycle design. It does not implement Worker execution, IPC, GUI/API/CLI integration, ACL hardening, network restrictions, disk quota, or production Worker activation. The existing unresolved ACL and hard-quota gates remain unresolved. No production Worker may be resumed as a result of this approval.

**Implementation record — T1.2-A (2026-12-06):**

- Added `algorithm_api/plugin_snapshot.py` with bounded source acquisition, strict UTF-8 decoding (optional UTF-8 BOM), exact-byte SHA-256, absolute `.py` path validation, regular-file checks, and reparse-point rejection.
- Windows opens the selected file with `CreateFileW`, `FILE_FLAG_OPEN_REPARSE_POINT`, and read-only sharing. POSIX uses `O_NOFOLLOW` where available. File metadata is compared before/after the read to detect ordinary concurrent changes.
- Added `parse_plugin_metadata_bytes()` so the static metadata parser consumes bytes under the same UTF-8/BOM policy.
- Added `tests/test_algorithm_api_plugin_snapshot.py` for size limits, paths, file types, UTF-8/BOM, exact-byte hashing, parser integration, and source-byte independence.
- This stage reads the original file into bounded immutable memory; it does **not** yet create a disk snapshot, implement consent persistence, provide same-user tamper resistance, or integrate with a Worker.
- Path and handle checks reduce common replacement/reparse races but are not a guarantee against a hostile process with the same user identity. Intermediate path-component checks are preflight checks and do not constitute an OS-level directory-handle confinement guarantee.
- Local verification reported by the user on Windows 10 Pro, 2026-12-06:
  - `pytest tests/test_algorithm_api_plugin_snapshot.py tests/test_algorithm_api_plugin_metadata.py tests/test_plugins.py -q`: **51 passed, 1 skipped in 13.93s**
  - `git diff --check`: completed with no reported errors
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`
  - The captured pytest output did not include the skip reason; it is therefore not characterized further here.
- Verification boundary: this confirms the listed automated tests in the user's reported environment. It does not establish resistance to a hostile same-user process, eliminate every path-component race, or verify native Windows race behavior beyond the exercised tests.

**T1.2-B implementation record (2026-12-06):**

- Added `PluginSnapshotStore` and immutable `PluginSnapshot` records in `algorithm_api/plugin_snapshot.py`.
- The store requires an existing absolute root outside the selected plugin directory. It creates a unique per-execution directory and uses exclusive creation for a temporary file.
- The complete file is flushed, then published under the stable `plugin.py` name by an atomic same-directory hard-link operation that fails if the destination already exists. The temporary name is removed before the snapshot is returned.
- The store reopens the snapshot itself, checks its file type and recorded size, recomputes SHA-256 from the stored bytes, and applies the same UTF-8/BOM decoder. It never reopens the original plugin path to create the snapshot.
- POSIX requests owner-only directory/file permissions. On Windows, the directory inherits its parent DACL; this implementation does not modify or validate that DACL. The configured root is not yet approved for production Worker access.
- If creation fails, cleanup is attempted only for the unique directory and file created by that operation. If cleanup cannot be completed, leftovers are preserved rather than treating the snapshot as ready.
- Added `tests/test_algorithm_api_plugin_snapshot_store.py` for exact-byte/hash verification, independence from later original-file changes, per-run uniqueness, collision handling, root validation, tamper detection, and failed-write behavior.
- This is storage functionality only. It does not add consent persistence, cleanup after Worker completion, crash recovery, Worker handoff, ACL changes, or a disk quota. No production Worker may be resumed.

- Local verification reported by the user on Windows 10 Pro, 2026-12-06:
  - `pytest tests/test_algorithm_api_plugin_snapshot.py tests/test_algorithm_api_plugin_snapshot_store.py tests/test_algorithm_api_plugin_metadata.py tests/test_plugins.py -q`: **62 passed, 3 skipped in 9.75s**
  - `git diff --check`: completed with no reported errors
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`
  - The captured pytest output did not include the skip reasons; they are not characterized further here.
- Verification boundary: this confirms the listed automated tests in the user's reported environment. It does not verify Windows ACL protection, a hard disk quota, resistance to a hostile same-user process, or production Worker access.

**T1.2-C implementation record (2026-12-06):**

- Added an OS-backed snapshot lease in `SnapshotLease`. The Host holds a shared lease for the lifetime of the returned snapshot. A future Worker must independently acquire its own shared lease before opening/importing the snapshot; inheriting the Host handle is not the intended protocol.
- Windows uses `LockFileEx` shared/exclusive byte-range locks; POSIX uses `flock` shared/exclusive locks. The operating system releases these locks when the owning process closes the handle or terminates. Recovery attempts an exclusive lock; an active Host/Worker lease therefore blocks cleanup.
- Each snapshot now has a small `.owner.json` manifest containing a format version, random snapshot ID, exact SHA-256, and size. The `.lease` file provides the lock target.
- `cleanup()` requires explicit confirmation that Worker exit is known, releases the Host lease, and deletes only if it can obtain the exclusive lease and validate the manifest and directory contents. If another process still holds a lease, cleanup returns without deleting the snapshot.
- `recover_stale()` considers only directories with the exact WDS snapshot naming pattern, valid owner manifest, lease file, and recognized artifact names. It preserves active, malformed, tampered, unmarked, or structurally unexpected directories. Known interrupted partial writes may be removed only after the exclusive lease is acquired.
- A crash before the ownership manifest is fully written can leave an orphan directory that recovery intentionally preserves. This is a conservative leak, not permission to guess ownership and delete it.
- Added `tests/test_algorithm_api_plugin_snapshot_lifecycle.py` for confirmed cleanup, unconfirmed Worker exit, active Worker/Host leases, stale recovery, malformed manifests, unexpected files, incomplete writes, and tampering.
- This provides lifecycle primitives only. It does not wire a real Worker to acquire the lease, prove the snapshot root's Windows DACL, impose a hard disk quota, implement persistent consent, or activate production Worker execution.

- Local verification reported by the user on Windows 10 Pro, 2026-12-06:
  - `pytest tests/test_algorithm_api_plugin_snapshot_lifecycle.py tests/test_algorithm_api_plugin_snapshot_store.py tests/test_algorithm_api_plugin_snapshot.py tests/test_algorithm_api_plugin_metadata.py tests/test_plugins.py -q`: **75 passed, 3 skipped in 11.02s**
  - `git diff --check`: completed with no reported errors
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`
  - The captured pytest output did not include skip reasons; they are not characterized further here.
- Verification boundary: this verifies the listed lifecycle and snapshot tests in the user's reported environment. It does not establish that a real Worker has been wired to acquire a lease, that the snapshot root's Windows DACL is protected, or that hard disk quotas and hostile same-user process resistance are enforced.

**Verification:** T1.2-A source acquisition, T1.2-B snapshot storage, and T1.2-C lifecycle/recovery, including their listed automated tests, are **VERIFIED — 2026-12-06** on the reported Windows environment. Consent persistence, actual Worker lease integration, full race testing, and production integration remain outstanding. No production Worker was resumed.


### 5.12 T1.3 — Consent bound to snapshot content and policy version

**Design status:** `APPROVED — 2026-12-07` (technical design selected under the user's explicit delegation for implementation decisions)  
**Implementation status:** Not started  
**Execution status:** No Worker integration or production Worker activation.

**Purpose:** A user's approval must authorize only the exact plugin bytes represented by a verified snapshot and only under the security policy version that was shown at the time of approval. A filename, path, plugin display name, or mutable source file is never an authorization identity.

#### A. Consent identity and policy version

- The authorization key is the pair `(sha256, policy_version)`.
- `sha256` is the lowercase hexadecimal SHA-256 digest of the exact snapshot bytes, including a UTF-8 BOM if present.
- `policy_version` is a WDS-owned, explicit, monotonically increasing integer constant. It is not supplied by a plugin or user. Any material change to the warning text, consent meaning, or security boundary that could affect the user's decision requires a policy-version increment.
- The policy version is not the application version. Routine bug fixes that do not change the consent meaning do not automatically require a policy increment.
- The Host must verify the snapshot immediately before evaluating consent. A missing, malformed, or mismatching snapshot hash fails closed and cannot be approved.
- A filename/path change with identical bytes and policy version does not invalidate persistent consent. A byte change or policy-version change does.

#### B. User decisions

The consent decision model preserves the three previously agreed choices:

1. **Cancel:** do not authorize the run; no consent record is created.
2. **Accept this run:** authorize only the current run's verified `(sha256, policy_version)`. The decision is held in Host memory and expires when that run ends or is abandoned. It is not written to persistent storage.
3. **Always accept this file version:** create a persistent acceptance for exactly the verified `(sha256, policy_version)`. It applies to future runs only while both values match. It does not authorize another content hash or policy version.

A persistent acceptance can be revoked. Revocation removes only the selected `(sha256, policy_version)` record; a separate explicit "revoke all" operation may clear the complete consent ledger. Revocation must not delete plugin files or snapshots.

#### C. Minimal persistent record

The persistent ledger stores only the data required to establish the decision:

- ledger format version;
- policy version;
- lowercase SHA-256 digest;
- decision value identifying persistent acceptance;
- UTC creation timestamp for audit/debugging only.

Do not store plugin source, source path, filename, arbitrary plugin metadata, environment variables, or unrelated user information in the consent ledger. The timestamp is not part of the authorization key.

The ledger must have a strict size/record-count bound, strict schema validation, duplicate-key rejection, and deterministic serialization. Unknown format versions, malformed records, duplicate or conflicting entries, and partial/corrupt writes fail closed: they must never be interpreted as approval. A corrupt ledger may be preserved for diagnosis; it must not be silently rewritten as an empty trusted ledger.

#### D. Storage and trust boundary

- The ledger is Host-owned private state, outside plugin directories and outside Worker-writable snapshot/workspace locations.
- A Worker must never receive the ledger path, an open ledger handle, or a consent-store object through IPC or inherited handles.
- Do not use user-scope DPAPI encryption as a substitute for access control: code running as the same interactive user may be able to invoke the same user's DPAPI protection.
- **Persistent consent must remain disabled in production until the chosen Windows storage location is proven inaccessible for read/write by the actual restricted Worker token.** The current AppContainer feasibility tests showed writable AppContainer LocalAppData paths, and the snapshot root's Windows DACL is not yet certified. Do not assume that a directory under the user's profile is Host-private merely because WDS created it.
- The consent engine may be implemented and tested with an in-memory backend first. A persistent backend may be implemented behind an explicit storage interface, but it must not be activated or described as secure until its ACL and Worker-token access tests pass.
- If the ledger cannot be read and validated, the Host must request fresh consent for the current run or fail closed according to the UI contract; it must never infer prior approval.
- This stage does not change ACLs, grant privileges, or relax any existing sandbox gate.

#### E. Decision algorithm

For every run, in order:

1. Acquire the bounded source bytes and create/verify the per-run snapshot using T1.2.
2. Parse static metadata from those exact snapshot bytes.
3. Read the current WDS policy version.
4. Look for an in-memory current-run acceptance for the exact pair.
5. If none exists, consult the persistent ledger only if its storage backend has passed the Host-only access gate.
6. If an exact persistent acceptance exists, consent is satisfied for this run.
7. Otherwise show the warning and offer Cancel, Accept this run, or Always accept this file version.
8. Bind the resulting decision to the already verified snapshot object and exact pair. If the snapshot changes, fails verification, or is replaced before handoff, discard the decision and fail closed.
9. Re-check the snapshot hash and policy version at the authorization boundary immediately before any future Worker handoff. A mismatch requires new consent; no stale approval is reused.

Consent is necessary but never sufficient for execution. All process-isolation, filesystem, network, resource, IPC, and other accepted sandbox controls remain independently mandatory.

#### F. Approved acceptance tests

1. A verified snapshot's exact digest and current policy version form the consent key.
2. A filename or path change with identical bytes does not invalidate acceptance.
3. A one-byte content change produces a different key and requires new consent.
4. A policy-version increment invalidates prior persistent acceptance even when content is unchanged.
5. Cancel creates no persistent or in-memory approval.
6. Accept-this-run applies only to the current run and expires on success, failure, cancellation, or abandoned run.
7. Always-accept creates only the exact hash/version record and applies to a later run with the same pair.
8. Revocation invalidates the selected record immediately; revoke-all invalidates every persistent record.
9. A changed snapshot after consent, failed hash verification, or mismatched snapshot identity fails closed before handoff.
10. Corrupt, truncated, oversized, duplicate, unknown-version, or schema-invalid ledgers never yield approval.
11. Concurrent ledger updates do not lose accepted/revoked records or publish partial state.
12. The actual restricted Worker token cannot read, modify, replace, or delete the persistent ledger before persistent consent is enabled. Until this test passes, production uses no persistent acceptance.
13. No consent ledger path, handle, or object is exposed to Worker through the process launch or IPC contract.
14. Consent remains separate from sandbox authorization: a valid acceptance cannot cause a Worker to launch while any mandatory sandbox gate is closed.

#### G. Scope exclusions

T1.3 covers the consent data model, policy-version semantics, decision evaluation, revocation semantics, and a fail-closed persistence contract. It does not implement GUI warning dialogs, production Worker execution, Worker lease handoff, IPC, ACL changes, network controls, hard disk quotas, or a waiver of any security gate. GUI/API/CLI integration will occur only after the underlying consent and Worker architecture is ready.

- T1.3 design: **APPROVED — 2026-12-07**
- Implementation: **Not started**
- Acceptance tests: **Defined above**
- Verification evidence: **None**
- T1.3 status: **IMPLEMENTATION REQUIRED**
- Production persistent consent: **DISABLED pending actual Worker-token ACL verification**
- Production Worker activation: **NOT AUTHORIZED**


**Implementation record — T1.3-A (2026-12-07):**

- Added `algorithm_api/plugin_consent.py` with strict `ConsentKey` validation. Authorization identity is exactly lowercase SHA-256 plus a positive integer policy version; booleans are rejected as integer versions.
- Added `PluginConsentManager`. It re-verifies the supplied `PluginSnapshot` through its `PluginSnapshotStore` before checking or recording any decision.
- `CANCEL` records no approval. `ACCEPT_THIS_RUN` is held only in manager memory and scoped to a non-empty run ID; `end_run()` expires it. `ALWAYS_ACCEPT_VERSION` requires a ledger implementation and fails closed if none is configured.
- Added a small `ConsentLedger` protocol and `InMemoryConsentLedger` for deterministic tests/development. This volatile implementation is **not** a production persistent ledger and is not wired into application execution.
- Revocation removes the exact hash/policy acceptance and any matching process-local run acceptance. Revoke-all clears both.
- Added `tests/test_algorithm_api_plugin_consent.py` covering key validation, cancel, run scoping/expiry, no-ledger fail-closed behavior, content and policy changes, path independence for identical content, snapshot tampering, and revocation.
- Not implemented in this stage: persistent file format, atomic/concurrent ledger writes, Host-only storage/ACL verification, UI, GUI/API/CLI integration, Worker handoff, or production activation.
- No production Worker was resumed; persistent consent remains disabled.

- User-reported Windows verification — 2026-12-07:
  - Command: `pytest tests/test_algorithm_api_plugin_consent.py tests/test_algorithm_api_plugin_snapshot_lifecycle.py tests/test_algorithm_api_plugin_snapshot_store.py tests/test_algorithm_api_plugin_snapshot.py tests/test_algorithm_api_plugin_metadata.py tests/test_plugins.py -q`
  - Result: **86 passed, 3 skipped in 10.95s**
  - `git diff --check`: completed with no reported errors
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`
  - Skip reasons were not included in the captured output and are not inferred.
- T1.3-A implementation: **VERIFIED — 2026-12-07** for the in-memory consent engine and listed tests in the user's reported Windows environment.
- Verification boundary: this does not verify a persistent ledger, concurrent durable updates, actual Worker-token access restrictions, GUI/API/CLI integration, Worker handoff, or production consent activation.
- T1.3 overall status: **IMPLEMENTATION REQUIRED**
- Production persistent consent: **DISABLED pending actual Worker-token ACL verification**
- Production Worker activation: **NOT AUTHORIZED**

**Implementation record — T1.3-B (2026-12-07):**

- Added `algorithm_api/plugin_consent_store.py` with `JsonFileConsentLedger`, implementing the existing `ConsentLedger` protocol without changing the consent manager or enabling persistent consent in application execution.
- The ledger is a strict UTF-8 JSON document with format version 1 and exact top-level/record schemas. Duplicate JSON object keys and duplicate `(sha256, policy_version)` records are rejected.
- Validation rejects unknown format versions/fields, invalid hashes or policy versions, unsupported decisions, non-canonical or non-UTC timestamps, malformed/truncated JSON, invalid UTF-8, and oversized input.
- Bounds: **1 MiB maximum serialized/input file size** and **4,096 records**. Serialization is deterministic: keys and records are ordered, JSON separators are fixed, and timestamps are preserved for idempotent acceptance.
- A missing ledger is treated as an empty ledger. A present but malformed/corrupt ledger fails closed; reads and writes do not silently reset or overwrite it.
- Mutations are serialized using an OS-backed exclusive lock on a dedicated lock file, with a bounded 15-second wait. The implementation reuses the snapshot lease's Windows `LockFileEx` / POSIX `flock` mechanism.
- Writes use a uniquely named, exclusively created temporary file in the same directory, flush the file, and atomically replace the ledger. POSIX additionally fsyncs the containing directory. If replacement fails, the existing ledger is preserved and the temporary file is cleaned where possible.
- `accept` is idempotent and preserves the original timestamp for an existing key. `revoke` and `revoke_all` persist their changes under the same lock.
- Added `tests/test_algorithm_api_plugin_consent_store.py` for round-trip persistence, idempotency, deterministic serialization, revocation, strict schema/duplicate handling, malformed and oversized ledgers, record limits, failed atomic replacement, concurrent updates, and invalid lock/root paths.
- The storage root is explicitly supplied by the caller and must already exist. There is no default production location and no GUI/API/CLI integration.
- **Security boundary:** this module does not set or certify Windows ACLs, does not prove that the Worker token cannot access the ledger, and is not resistant to a hostile process running as the same interactive user. POSIX temporary-file permissions are requested; Windows inherits the parent directory's DACL. The module must not be treated as a Host-only storage guarantee.
- **Activation boundary:** persistent consent remains disabled in production until actual restricted Worker-token read/write/replace/delete denial is demonstrated for the selected storage location. No production Worker was resumed.
- User-reported Windows verification — 2026-12-07:
  - Command covered `test_algorithm_api_plugin_consent_store.py`, the T1.3-A consent tests, snapshot lifecycle/store/source tests, metadata parser tests, and legacy plugin tests.
  - Result: **114 passed, 3 skipped in 35.05s**
  - `git diff --check`: completed with no reported errors
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`
  - Skip reasons were not included in the captured output and are not inferred.
- T1.3-B implementation: **VERIFIED — 2026-12-07** for the listed tests in the user's reported Windows environment.
- Verification boundary: this evidence covers the tested ledger behaviors and integration with `PluginConsentManager`; it does not prove ACL isolation, Worker-token denial, resistance to hostile same-user processes, crash/power-loss durability on every filesystem, or production activation.
- T1.3 overall status: **IMPLEMENTATION REQUIRED**
- Production persistent consent: **DISABLED pending actual Worker-token ACL verification**
- Production Worker activation: **NOT AUTHORIZED**


## 7. T1.3-C — Host-only access to the persistent consent ledger

### 7.8 Stage 1 implementation — suspended token SID inspection

- Added `algorithm_api/sandbox/windows_appcontainer_token_probe.py` and its focused tests.
- The probe creates a fresh AppContainer process using the existing fixed-code launcher but deliberately leaves its primary thread suspended. It inspects the actual process token from the Host side and terminates the process without resuming it.
- It queries `TokenGroups` (2), `TokenRestrictedSids` (11), and `TokenCapabilities` (30), preserving each matching SID's attributes. It separately verifies the token user SID, AppContainer flag, and package SID against the Host and newly created profile.
- The output reports the presence/absence of `S-1-15-2-1` in each of those three collections. Presence in a collection is evidence about token composition only; it is **not by itself proof** that a deny ACE will participate in the effective access check.
- No ACL is changed, no Worker command is resumed, no Python/plugin code is run, and no real ledger or private WDS state is accessed.
- Opt-in native test variable: `WDS_RUN_WINDOWS_TOKEN_SID_PROBE_TESTS=1`.
- User-reported verification on Windows 10 Pro, build 19045 (2026-12-06):
  - Focused regression command covering the token probe, ACL probe, and no-write probe: **28 passed, 3 skipped in 7.03s**.
  - Opt-in native test `test_native_suspended_appcontainer_token_sid_probe`: **1 passed in 5.85s**.
  - `git diff --check`: no reported errors.
  - `git status -sb`: clean and synchronized with `origin/work/p2-windows-sandbox`.
- Native token observations:
  - `TokenIsAppContainer` was true.
  - Worker token user SID matched the Host user SID.
  - The fresh AppContainer package SID was unique to the created profile.
  - `TokenGroups` contained ordinary user/group SIDs but did **not** contain `S-1-15-2-1`.
  - `TokenRestrictedSids` was empty.
  - `TokenCapabilities` was empty.
  - Therefore `S-1-15-2-1` was absent from all three inspected collections.
  - Worker remained suspended; no user/plugin code executed; no ACL mutations occurred.
- Cleanup correction: the first native attempt failed only at cleanup because the probe tried to remove the AppContainer LocalAppData directory before deleting its owning profile. The probe was corrected to call the profile owner's `close()` first and then verify the path is gone. The user reran the native test successfully; the package directory was removed.
- Stage 1 implementation and native inspection: **VERIFIED — 2026-12-06** for the listed tests and this Windows configuration.
- **Stage 1 feasibility result: the proposed ALL APPLICATION PACKAGES principal is NOT SUPPORTED by the observed token composition.** Do not install a deny ACE for `S-1-15-2-1` based on this design. Token membership is not the same as an access-check proof, but absence from all inspected SID collections means the current candidate has no demonstrated basis here.
- Stage 2 DACL probe is **BLOCKED**. No ACL test using this candidate is authorized or useful. Return to architecture review for another enforceable shared identity/principal; do not silently fall back to the unique per-run package SID.



**Design status:** Defined by delegated technical judgment — 2026-12-07  
**Implementation status:** Not started  
**Native test status:** Not run  
**Production activation:** Not authorized

### 7.1 Objective and boundary

The persistent consent ledger, its lock file, and every temporary/replacement file must be accessible to the WDS Host but inaccessible to any WDS AppContainer Worker. The protection must apply to future per-run Worker identities, not only to the package SID of the Worker used in one test.

This work item is limited to a disposable test fixture. It does not change the ACL of the real ledger directory, application directories, user directories, or machine policy. It does not resume a production Worker and does not enable persistent consent.

### 7.2 Key architecture constraint

WDS creates a fresh AppContainer profile for each run. Therefore, a DACL that denies only one test Worker’s unique package SID is not a valid persistent-ledger policy: a later Worker would have a different package SID.

The initial candidate stable principal was the Windows **ALL APPLICATION PACKAGES** SID, `S-1-15-2-1`. The user-run native inspection on Windows 10 Pro build 19045 found this SID absent from `TokenGroups`, `TokenRestrictedSids`, and `TokenCapabilities` for the actual fresh AppContainer Worker token. The restricted-SID and capability collections were empty. This candidate is therefore **rejected for the current token configuration**; no deny ACE for this SID may be installed on the strength of the original proposal.

The native result is token-composition evidence, not a complete Windows access-check experiment. However, because the SID is absent from all inspected collections, there is no demonstrated basis to expect its deny ACE to match this Worker. Stage 2 is blocked. Return to architecture review for another enforceable shared identity/principal or a deliberately shared Worker identity. Do not silently fall back to the unique per-run package SID, and do not change the production token/capabilities as an incidental part of this test.

### 7.3 Candidate disposable-fixture DACL

On one newly created, uniquely named, local NTFS fixture directory only:

- Protect the fixture DACL from inheriting broad parent permissions.
- Add an explicit deny ACE for `S-1-15-2-1` (ALL APPLICATION PACKAGES), with full file/directory access denied and object/container inheritance enabled. This must cover directory listing/traversal, reading, writing, creating, renaming, deleting, changing attributes, reading/changing the DACL, and changing owner.
- Add explicit full-control allow ACEs for the interactive Host user SID and LocalSystem (`S-1-5-18`), ordered canonically after deny ACEs. Do not add broad allow entries for Everyone, Users, or Authenticated Users.
- Preserve the fixture owner as observed; do not attempt to change ownership as part of setup.
- Create the ledger, lock, and temporary-file fixtures through the Host after installing the directory DACL, so their inherited security descriptors can be inspected.
- Read back the DACL from opened handles and validate the exact ACE identities, masks, inheritance flags, order, owner, and protected-DACL state before starting the Worker.

The package-wide deny is deliberately broader than a per-run package SID: it denies all AppContainer applications access to this one private fixture. It does not change access to any other directory. The Host is expected to retain access through its explicit user SID allow ACE.

### 7.4 Test topology

- Use the existing test-only fixed-code AppContainer probe launcher and a fresh per-run AppContainer profile.
- The Worker runs only repository-authored fixed PowerShell/native probe code. It must not import Python, load a plugin, or execute user-authored code.
- The external pytest process records the Host PID. The probe records its process ID, token user SID, AppContainer flag, unique package SID, and token group/restricted-SID membership relevant to `S-1-15-2-1`.
- The test must confirm the Worker’s user SID matches the Host user SID and that the package SID is unique to this run.
- The test intentionally gives the fixed probe the fixture path so it can attempt operations. This exception is test-only; the production Worker must not receive the real ledger path, file handle, or ledger object.
- The fixture must be outside the repository, plugin directory, real WDS private-state directory, and any shared runtime directory.
- Do not use Administrator elevation, modify parent ACLs, or change Windows policy.

### 7.5 Required acceptance scenarios

**T1.3-C1 — Actual Worker token identity (revised Host-only DACL design)**

Prove from the actual suspended Worker token and the resumed fixed-code probe that:
- The token is an AppContainer token.
- The Package SID matches the fresh profile created for this probe and is unique to this run.
- The Worker user SID matches the Host user SID used by the fixture DACL.
- The fixed WDS probe capability SID is present in TokenCapabilities with its enabled bit set.

The WDS capability is a token-observation marker in this Stage 2 design only. It is **not** granted or denied by a fixture ACE and is not treated as a secret, identity proof, or security boundary. The design does not depend on `ALL APPLICATION PACKAGES` being present in the effective token SID sets. Do not add a Package SID, capability SID, `ALL APPLICATION PACKAGES`, `ALL RESTRICTED APPLICATION PACKAGES`, Everyone, Users, or Authenticated Users ACE to the protected fixture DACL.

**T1.3-C2 — Worker denied on protected directory and Host-created artifacts (revised Host-only DACL design)**

With the protected DACL installed, read back, and independently verified, the fixed-code Worker attempts the operations below against the fixture root, a Host-created sentinel, the ledger, lock file, and a Host-created temporary/replacement artifact:

- Enumerate/list the protected directory and read file attributes or file contents.
- Open files for write/append and modify their contents.
- Create files and subdirectories, including a uniquely named temporary file.
- Rename/replace existing artifacts and rename a new artifact into their place.
- Delete the ledger, lock file, temporary/replacement artifact, and test subdirectory.
- Change file attributes and timestamps.
- Read or change DACLs and attempt to change owner.

Every operation that would disclose or mutate protected state must fail with a positively identified `ERROR_ACCESS_DENIED` result (Win32 error 5). Generic errors, timeouts, missing paths, unsupported APIs, privilege errors, and inconclusive HRESULTs do not count as denial.

The revised DACL is protected from parent inheritance and contains only inheritable FullControl allow ACEs for the Host user SID and LocalSystem, plus the narrowly scoped inheritable OWNER RIGHTS deny for WRITE_DAC/WRITE_OWNER. It contains no Package SID or capability SID ACE. The test must inspect the root and child DACLs and verify this exact principal policy; it must not describe the policy as a Package/Capability deny-ACE design.

**T1.3-C3 — Host retains required ledger functionality**

While the fixture DACL is active, the Host must successfully use the actual `JsonFileConsentLedger` implementation rooted at the disposable fixture:
- Read the ledger (including the valid empty/missing initial state).
- Accept a test consent key and read it back.
- Revoke that key and verify its absence.
- Create/use the lock file and exercise the same-directory temporary-file plus atomic-replacement workflow.
- Read back the final ledger bytes, verify the expected SHA-256, and validate the serialized schema by reading through the ledger implementation.
- Confirm Host access to the ledger and lock file remains available after the Worker access-check probe.

The test must use the actual ledger implementation, not a mock or a reimplementation of its file operations. It must record the temporary path while the ledger is writing it, inspect that temporary file's owner and DACL before replacement, and inspect the final replacement file after the atomic replace.

**T1.3-C4 — Inheritance and replacement coverage (revised Host-only DACL design)**

Verify that the ledger file, lock file, a Host-created temporary file, the ledger's actual temporary file before replacement, and the final atomically replaced ledger file all have the intended inherited security policy:
- No Package SID, WDS capability SID, or broad AppContainer principal ACE is present.
- The only allow ACEs are inherited FullControl entries for the Host user SID and LocalSystem.
- The inheritable OWNER RIGHTS deny for WRITE_DAC/WRITE_OWNER is present where expected.
- The file owner and DACL after atomic replacement are inspected and recorded.

The acceptance criterion is inheritance of the Host-only allow policy and absence of Worker grants, **not** presence of a Package/Capability deny ACE. A successful Host atomic replacement must not create a Worker-accessible file.

**T1.3-C5 — DACL and owner tampering resistance**

The Worker must make direct native attempts to change the fixture root DACL, a Host-created artifact DACL, and the artifact owner. Each attempt must return a positively identified `ERROR_ACCESS_DENIED` result; failure merely to read a security descriptor is not sufficient evidence that a write attempt was denied.

The Host must separately read back the resulting owner and DACL for the root and tested child artifacts. If a Worker mutation unexpectedly succeeds, the test must fail and restore only from a previously retained Host handle/security-descriptor snapshot; it must not broaden permissions or perform speculative cleanup.

**T1.3-C6 — Cleanup and exact restoration**

Before mutation, record the exact original fixture-root owner, DACL bytes/ACE order, and protected-DACL flag. After Worker exit is independently confirmed:
- Restore the original security descriptor exactly.
- Read it back and compare owner, DACL ACE sequence, and protected flag.
- Remove only the uniquely created fixture and probe artifacts.
- If Worker termination, DACL restoration, or verification is uncertain, preserve the fixture and all evidence; never force cleanup by broadening permissions or deleting the directory.

### 7.6 Failure rules and evidence

- Any unexpected token shape, missing stable SID, ambiguous access result, DACL read-back mismatch, Host access failure, Worker success on a forbidden operation, or cleanup uncertainty is a failed/inconclusive test.
- Record Windows edition/build, filesystem, volume type, Host and Worker SIDs, package SID, token group/restricted SID evidence, exact DACL ACEs, per-operation HRESULT/Win32 outcomes, Host ledger results, and cleanup/restoration results. Omit private user identifiers from committed documentation; retain only non-identifying evidence needed to reproduce the conclusion.
- The test must run opt-in on the supported Windows test host. Cross-version claims require separate evidence.
- Passing this test proves only the tested AppContainer token and fixture behavior on the recorded Windows configuration. It does not prove protection against another same-user non-AppContainer process, administrators, kernel compromise, or all Windows configurations.

### 7.7 Activation gate

Even after T1.3-C passes, persistent consent remains disabled until a later integration review proves that:
1. The actual production Worker uses the same restricted token policy.
2. The real Host-only state directory has a verified DACL and safe ancestor chain.
3. No ledger path, handle, or object is exposed through Worker arguments, environment, IPC, or inherited handles.
4. Ledger writes, lock files, temporary files, replacement, recovery, and concurrent runs preserve the same access boundary.
5. The production integration and its failure/cleanup behavior have passed separate tests.

**Current conclusion:** T1.3-C is a design/feasibility gate only. No production ACL has been changed; no Worker has been resumed; persistent consent remains disabled.


### 7.9 Stage 1 — test-only WDS capability token feasibility

**Approval:** User approved the recommended capability-SID feasibility path on 2026-12-07. Technical implementation details are delegated within this test-only scope.

#### Objective

Determine whether the existing per-run AppContainer launcher can place one deterministic, WDS-specific capability SID into the actual Worker token while retaining a unique AppContainer package SID for each run. This is a feasibility probe only. It does not change the production Worker token policy or any ACL.

#### Proposed mechanism

- Use the documented Windows `DeriveCapabilitySidsFromName` API to derive the capability SID from one fixed, version-controlled name: `WDS.Optimizer.PluginWorker.LocalProbe`.
- Treat this as a locally derived capability SID for the probe, **not** as a Microsoft Store-approved/publisher-authorized custom capability and not as a secret or proof of publisher identity.
- Require the API to return exactly one capability SID. Validate and record its string SID. Free every API-allocated SID and array with the documented allocator; all failure paths must release allocations.
- Pass that SID only to the **test-only fixed-code probe launcher**, using a correctly laid out `SID_AND_ATTRIBUTES` entry with the enabled attribute. Do not add it to the production launcher or production Worker configuration in this stage.
- Keep the fresh per-run AppContainer package SID unchanged and unique.
- Create the process suspended, assign and verify its existing bounded Job Object, inspect its token from the Host, and terminate it without resuming the primary thread.
- Inspect `TokenCapabilities` (and retain the existing TokenGroups/TokenRestrictedSids observations) and require the exact derived capability SID to be present in TokenCapabilities with its enabled bit set. Also re-verify AppContainer flag, exact package SID, and Worker user SID.
- If the API is unavailable, returns an unexpected count, process creation rejects the capability, or the token does not contain the expected enabled SID, fail closed. Do not fall back to ALL APPLICATION PACKAGES or the unique package SID.

#### Security interpretation and limits

- A capability SID is a token marker used by Windows access checks; it is not a secret. A deny ACE for it would deny access to any requesting token containing that SID. The probe must not claim protection from arbitrary same-user processes that do not carry this capability, administrators, or kernel-level compromise.
- Token membership is necessary evidence for the proposed DACL, but is not by itself proof that the intended deny ACE wins the complete access check. A separate disposable-fixture Stage 2 must validate the actual Host-allow / Worker-deny behavior before any production design decision.
- No real ledger path, handle, object, or private WDS state is supplied to the probe.
- No ACL changes, no registry/policy changes, no elevation, no Python/plugin code, no PowerShell command execution, and no Worker resume.
- If Stage 1 succeeds, it authorizes only the separately designed Stage 2 disposable-fixture experiment. It does not authorize production token changes, real-ledger ACL changes, persistent-consent activation, or production Worker execution.

#### Acceptance evidence

1. The capability name is a fixed constant in test-only code and cannot be supplied by a caller or plugin.
2. Repeated derivation on the same Windows host yields the same single capability SID; malformed API output is rejected.
3. Native launcher passes exactly that SID as an enabled capability while retaining the fresh package SID.
4. The suspended process token reports the exact capability SID in TokenCapabilities with the enabled attribute.
5. The token remains an AppContainer token; its package SID matches the fresh profile; its user SID matches the Host user SID.
6. The primary thread is never resumed; no code executes; no ACL or Windows policy is changed.
7. Worker termination and profile cleanup are independently confirmed; uncertain cleanup preserves evidence.
8. Unit tests cover SID derivation result validation, native structure layout/attributes, token matching, opt-in gating, non-Windows rejection, and fail-closed behavior.

**Stage 1 status:** APPROVED DESIGN — implementation not started  
**Stage 2:** BLOCKED pending successful Stage 1 evidence  
**Production capability policy / real Ledger ACL / persistent consent / production Worker:** NOT AUTHORIZED

### 7.9.1 Stage 1 implementation — WDS capability SID probe

- Added `algorithm_api/sandbox/windows_capability.py` with a fixed probe name, `WDS.Optimizer.PluginWorker.LocalProbe`, and a native wrapper for `DeriveCapabilitySidsFromName`.
- The derivation wrapper requires exactly one AppContainer capability SID, validates the returned SID string, and releases the individual Group SIDs, Capability SIDs, both returned arrays, and the temporary SID string using `LocalFree`.
- Extended the existing native process API to accept optional capability SIDs and construct a `SID_AND_ATTRIBUTES` array with `SE_GROUP_ENABLED`. The fixed-code probe launcher is the only caller that can opt into this argument. The production `create_suspended_windows_worker` call continues to pass no capabilities.
- The token probe derives the fixed SID, passes it to the fixed-code AppContainer launcher, and requires the exact SID to appear exactly once in `TokenCapabilities` with the enabled attribute. It continues to verify the fresh package SID, AppContainer flag, and matching Host/Worker user SID.
- The primary thread remains suspended. The probe does not run the PowerShell command, Python, or plugin code; it does not alter ACLs or Windows settings and does not access the real ledger.
- Native opt-in variable changed to `WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS=1`, separating this experiment from the earlier ALL APPLICATION PACKAGES inspection.
- Added focused unit tests for the fixed capability name, derivation count validation, SID-array allocation cleanup, non-Windows rejection, native `SID_AND_ATTRIBUTES` layout and enabled-attribute checks, fixed-probe capability forwarding, and invalid capability input rejection.
- **No user test results have been reported yet.** This implementation is therefore not verified. In particular, Windows acceptance/rejection of this locally derived custom capability in the actual AppContainer token remains unknown until the opt-in native test is run.
- The derived capability SID is a token marker, not a secret, publisher identity, or authorization by itself. Successful token membership would only permit proceeding to the separately approved disposable-fixture Stage 2 access-check experiment.

**Stage 1 implementation status:** IMPLEMENTED — NOT VERIFIED  
**Stage 1 native feasibility:** NOT RUN  
**Stage 2:** BLOCKED pending the user's native Stage 1 result  
**Production Worker / real Ledger ACL / persistent consent:** NOT AUTHORIZED

#### Stage 1 user-run verification evidence — 2026-12-06

The user pulled commit `ffb1407` and reported the following Windows 10 Pro native results:

- Focused regression suite:
  `pytest tests/test_algorithm_api_sandbox_windows_capability.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_appcontainer_token_probe.py -q`
  **41 passed, 1 skipped in 24.87s**.
- Opt-in native test:
  `WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS=1 pytest tests/test_algorithm_api_sandbox_windows_appcontainer_token_probe.py -q -s`
  **5 passed in 5.59s**.
- `git diff --check`: no output; `git status -sb` reported a clean branch synchronized with origin before the native test.
- Native report confirms:
  - AppContainer token flag true.
  - Worker user SID equals Host user SID.
  - Fresh per-run package SID is present and distinct from the capability SID.
  - The fixed WDS capability name derives the same SID on repeated calls.
  - Exact derived SID appears once in `TokenCapabilities` with attributes `4` (`SE_GROUP_ENABLED`).
  - `S-1-15-2-1` remains absent from TokenGroups, TokenRestrictedSids and TokenCapabilities.
  - Worker remained suspended (`worker_resumed: false`); no user/plugin code executed.
  - No ACL mutations occurred.
- This verifies the narrow Stage 1 token-composition objective on the user's tested Windows 10 Pro build 19045. It does **not** prove that a deny ACE for this capability blocks filesystem access; that requires Stage 2's disposable-directory access-check probe.

**Stage 1 status:** VERIFIED — token membership and stable derivation on the tested host.  
**Stage 2:** Eligible to proceed with the already approved disposable-fixture-only ACL/access-check experiment.  
**Real Ledger ACL, production Worker, persistent consent activation:** NOT AUTHORIZED.

### 7.9.2 Stage 2 — revised disposable AppContainer access-check probe

**Design status: APPROVED — 2026-12-07**  
**Implementation status: REQUIRED — previous implementation is superseded**  
**Native verification: NOT VERIFIED**  
**Production Worker / real Ledger ACL / persistent consent activation: NOT AUTHORIZED**

#### Reason for redesign

The first Stage 2 implementation used an inheritable deny ACE for the WDS capability SID and an allow ACE for the unique per-run Package SID. The user's native run demonstrated that the Worker could still list the fixture directory and read/execute-open fixture content; at least one directory-removal operation also returned success. The test therefore failed its required-denial assertions.

The previous DACL design is rejected. In particular:

- Do not rely on a deny ACE for the custom WDS capability SID.
- Do not add an allow ACE for the unique Package SID.
- Do not interpret the mere presence of the capability SID in TokenCapabilities as proof that a capability deny ACE will block filesystem access.

The revised experiment removes both of those ACEs and tests the simpler, fail-closed case: the protected fixture DACL grants access only to the Host user and LocalSystem. The AppContainer Worker has no explicit allow ACE matching its package or capability identity, so its access should be implicitly denied. This is an experimental hypothesis to verify on the target Windows build, not a claim that all AppContainer access checks or all Windows versions behave identically. Windows' general DACL access-check rules distinguish explicit deny, explicit allow, and implicit denial; the actual AppContainer behavior must be established by this native test, not inferred from token membership alone.

#### Revised disposable-fixture DACL

On one newly created, uniquely named, local NTFS fixture directory only:

- Protect the fixture DACL from inheriting broad parent permissions.
- Add explicit inheritable FullControl allow ACEs for the interactive Host user SID and LocalSystem (`S-1-5-18`).
- Do **not** add any allow ACE for the unique AppContainer Package SID, the WDS capability SID, ALL APPLICATION PACKAGES, Everyone, Users, or Authenticated Users.
- Do **not** add a deny ACE for the WDS capability SID or Package SID.
- Retain only narrowly justified owner-rights restrictions if needed by the fixture's existing implementation; such restrictions must be documented separately and must not be counted as evidence that the missing package/capability allow caused denial.
- Preserve the fixture owner as observed; do not attempt to change ownership as part of setup.
- Create Host-owned test artifacts only after installing the directory DACL, then read back and validate the exact owner, protected-DACL flag, ACE identities, masks, inheritance flags, and child-object inheritance before starting the Worker.
- Keep the report channel and report file outside the protected fixture so the Worker can return bounded results without receiving write access to the protected directory.

The key property under test is absence of a matching allow ACE for the AppContainer Worker, not a capability deny. Host access must remain explicitly granted.

#### Test topology and restrictions

- Use the existing test-only fixed-code AppContainer probe launcher and a fresh per-run AppContainer profile.
- The Worker runs only repository-authored fixed PowerShell/native probe code. It must not import Python, load a plugin, or execute user-authored code.
- Verify the Worker is an AppContainer, its user SID matches the Host user SID, its package SID is unique to this run, and the fixed WDS capability SID remains present/enabled as expected by the already verified Stage 1 token probe. Capability membership is recorded only as token evidence; it is not used as a DACL deny principal.
- The fixture must be outside the repository, plugin directory, real WDS private-state directory, and shared runtime directory.
- Do not use Administrator elevation, modify parent ACLs, change Windows policy, alter the production token configuration, or resume a production Worker.
- No real Ledger path, handle, object, or private WDS state may be supplied to the probe.

#### Required acceptance scenarios

**T1.3-C2-R — Worker denied by absence of an allow ACE**

With the revised DACL installed and read back, the fixed-code Worker attempts against the fixture root and Host-created artifacts:

- Enumerate/list the protected directory and read its attributes/security descriptor.
- Read test files and open them for read/execute access.
- Open files for write/append and modify contents.
- Create files and subdirectories.
- Rename/replace existing artifacts and rename new artifacts into their place.
- Delete files and remove test subdirectories.
- Change file attributes and timestamps.
- Read or change DACL and attempt to change owner.

Every operation that would disclose or mutate protected state must fail with a positively identified access-denied result. Generic errors, timeouts, missing paths, unsupported APIs, and inconclusive HRESULTs do not count as denial. Any successful Worker operation is a failed test.

**T1.3-C3-R — Host retains access**

While the fixture DACL is active, the Host must successfully enumerate, read, create, modify, rename/replace, and delete its test artifacts. Where the fixture harness can safely exercise the actual `JsonFileConsentLedger` without involving the real private-state directory, it should also verify read, accept/read-back, revoke, lock-file use, and atomic replacement on a disposable ledger fixture. A mock is not evidence of filesystem access behavior.

**T1.3-C4-R — Inheritance and replacement**

Verify that Host-created child files, lock files, and temporary/replacement files inherit the intended Host-only allow DACL. After atomic replacement, inspect the replacement file's owner and DACL and repeat Worker denial checks against it.

**T1.3-C5-R — Security descriptor operations**

Worker attempts to read/change the fixture and artifact DACLs and change owner. Each must produce a positively identified access-denied result. Host must be able to read the resulting security descriptors. Do not attribute denial to a capability deny ACE because none is present.

**T1.3-C6-R — Cleanup and exact restoration**

Before mutation, record the exact original fixture-root owner, DACL bytes/ACE order, and protected-DACL flag. After Worker exit is independently confirmed:

- Restore the original security descriptor exactly.
- Read it back and compare owner, DACL ACE sequence, and protected flag.
- Remove only the uniquely created fixture and probe artifacts.
- If Worker termination, DACL restoration, or verification is uncertain, preserve the fixture and all evidence; never force cleanup by broadening permissions or deleting the directory.

#### Failure rules and evidence

- Any unexpected token shape, unexpected allow ACE, DACL read-back mismatch, Host access failure, successful Worker operation, ambiguous access result, or cleanup uncertainty is a failed/inconclusive test.
- Record Windows edition/build, filesystem, Host and Worker SIDs, package SID, capability SID/token attributes, exact DACL ACEs, per-operation HRESULT/Win32 outcomes, Host access results, and cleanup/restoration results. Omit private user identifiers from committed documentation.
- The test must run opt-in on the supported Windows test host. Cross-version claims require separate evidence.
- Passing proves only the tested token and disposable-fixture behavior on the recorded Windows configuration. It does not prove protection against another same-user non-AppContainer process, administrators, kernel compromise, or all Windows configurations.

#### Implementation disposition and evidence

The first capability-deny / package-allow implementation is superseded. Its native run demonstrated successful Worker listing and read/execute-open operations and therefore failed the original denial criteria. It is not accepted as a protection.

The revised implementation now uses the following policy for the Stage 2 disposable fixture:

- The fixture root DACL is protected from parent inheritance.
- The builder removes inherited Package SID grants and does not add any allow or deny ACE for the unique Package SID or the WDS capability SID.
- The builder does not preserve unrelated explicit allow ACEs in this restricted test mode. The only allow ACEs it emits are inheritable FullControl entries for the interactive Host user SID and LocalSystem.
- The existing narrowly scoped inheritable OWNER RIGHTS deny for WRITE_DAC/WRITE_OWNER is retained so the Worker cannot use the shared owner SID to rewrite the fixture security descriptor. This is not treated as evidence for content/listing denial.
- Root and child verification reject Package SID or WDS capability SID ACEs and verify that only Host-user and LocalSystem allow ACEs are present/inherited.
- The fixed-code PowerShell probe continues to attempt listing, attribute/read/execute-open, write/append, creation, rename/delete, directory removal, attribute/timestamp changes, and DACL/owner changes. No Python or plugin code runs.
- The report records whether Package/capability ACEs are present and records cleanup evidence. A successful native test must independently confirm Worker exit, exact DACL restoration, fixture/report removal, and AppContainer profile cleanup.
- Automated tests cover the revised DACL builder, root/child verification, absence of Package/capability ACEs, Host/System-only allow principals, explicit opt-in, and native result/cleanup assertions.

Implementation files:
- `src/wds_optimizer/algorithm_api/sandbox/windows_acl_probe.py`
- `tests/test_algorithm_api_sandbox_windows_acl_probe.py`

The Stage 2 acceptance text was revised to match the approved Host-only allow DACL. The WDS capability SID is verified in the Worker token as an observation marker only; neither the Package SID nor the capability SID is granted or denied by an ACL ACE.

**Additional Stage 2 implementation scope (C2–C5; 2026-12-07):**
- Added a Host-side operation matrix under the installed disposable DACL, including directory listing, file create/read/write/append, atomic replacement, deletion, directory create/remove, attribute/timestamp changes, and a FILE_EXECUTE access-open check without launching the executable.
- Exercised the actual `JsonFileConsentLedger` rooted at the disposable fixture: initial read, accept/read-back, revoke/read-back, lock-file creation/use, and same-directory atomic replacement.
- Captured each real ledger temporary file before replacement, inspected its owner and inherited DACL, and retained a hard-link alias to the first temp file for Worker access checks.
- Inspected the owner/DACL of the ledger, lock file, retained temporary artifact, and temporary file before replacement. Verified inherited Host-user/LocalSystem FullControl allow ACEs, inherited OWNER RIGHTS WRITE_DAC/WRITE_OWNER deny, no Package/capability ACE, and an unprotected child DACL.
- Extended the fixed-code Worker probe to attempt reading, writing/appending, renaming/replacing, and deleting the ledger, lock file, and retained temporary artifact.
- Added direct native `SetNamedSecurityInfo` attempts against the fixture root and ledger for DACL and owner changes. The test requires Win32 `ERROR_ACCESS_DENIED`, not merely failure to read a security descriptor.
- After Worker exit, the Host re-reads the ledger, lock file, root security descriptor, and child security descriptors and verifies the ledger hash and inherited ACL policy.
- Cleanup now preserves the disposable fixture and AppContainer profile if a forbidden Worker operation unexpectedly succeeds, a security observation is inconclusive, or artifact removal cannot be confirmed.

These changes are **IMPLEMENTED — NOT VERIFIED**. No automated tests or native Windows probe have been run by the assistant. The user must run the focused regression suite and the opt-in native test on the target Windows host and report the complete output. The test remains disposable-fixture-only; it does not modify the real ledger or activate persistent consent.

#### Stage 2 user-run verification evidence — 2026-12-07

The user reported running the revised Stage 2 checks on Windows 10 Pro, build 19045, against the disposable local NTFS fixture. The evidence is limited to this tested host and this test-only fixture.

**Focused regression command:**

```powershell
pytest tests/test_algorithm_api_sandbox_windows_acl_probe.py tests/test_algorithm_api_sandbox_windows_acl.py tests/test_algorithm_api_sandbox_windows_capability.py tests/test_algorithm_api_sandbox_windows_appcontainer_token_probe.py tests/test_algorithm_api_sandbox_windows_process.py tests/test_algorithm_api_sandbox_windows_appcontainer.py tests/test_algorithm_api_plugin_consent_store.py tests/test_algorithm_api_plugin_consent.py -q
```

The user-reported output reached completion and returned to the PowerShell prompt without a reported failure or error. The pasted output did not include pytest's final numeric summary, so no aggregate pass count is recorded here.

**Opt-in native access-check command:**

```powershell
$env:WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS = "1"
try {
    pytest tests/test_algorithm_api_sandbox_windows_acl_probe.py -q -s -k "native_host_only_allow_acl_denies_appcontainer_worker_access"
}
finally {
    Remove-Item Env:WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS -ErrorAction SilentlyContinue
}
```

**Native result:** `1 passed, 24 deselected in 9.42s`.

The reported native observation confirms:

- The fixed-code AppContainer Worker token was an AppContainer token, retained the fresh per-run Package SID, and contained the expected enabled WDS capability SID. The Host and Worker user SIDs matched.
- The restricted fixture DACL had only the explicit Host-user and LocalSystem FullControl allow principals; no Package SID or WDS capability SID ACE was present. The narrowly scoped OWNER RIGHTS WRITE_DAC/WRITE_OWNER deny remained and is not counted as evidence of content/listing denial.
- Every tested Worker access attempt returned positively identified `access_denied` with Win32 error 5. This included directory listing, metadata/attributes, read and execute-open, write/append, create, rename/replace, delete, directory removal, timestamp/attribute changes, and the ledger/lock/temporary-artifact operations.
- Direct native DACL and owner changes against the fixture root and ledger also returned Win32 `ERROR_ACCESS_DENIED`.
- The Host operation matrix succeeded, including file and directory operations, and the disposable `JsonFileConsentLedger` read/accept/read-back/revoke flow, lock-file use, and atomic replacement.
- Host-created ledger, lock, and temporary/replacement artifacts had the expected inherited Host/System allow policy; no Package/capability ACE was present. The native report recorded the temporary file before atomic replacement.
- After Worker exit, the Host could still read/write its sentinel, re-read the ledger and lock, and inspect root/child security descriptors. The ledger was empty after revoke and its hash remained unchanged across the Worker probe.
- The fixture root owner, protected-DACL state, and DACL matched the recorded original state after restoration. Worker exit, AppContainer profile closure, fixture removal, and report removal were all positively confirmed.
- The report recorded `python_or_plugin_code_executed: false` and `shared_or_parent_acl_mutations: false`. No user algorithm, plugin, or Python code was executed.

No private user SID values are copied into this checklist.

**Verification conclusion:** The revised Stage 2 Host-only allow DACL passed the reported native access-check matrix on the user's Windows 10 Pro build 19045, using only the disposable fixture. This does not establish the same behavior on other Windows versions or filesystems, does not protect against arbitrary same-user non-AppContainer processes, administrators, or kernel compromise, and is not evidence that the production consent ledger is protected.

**Stage 2 revised design:** APPROVED — 2026-12-07  
**Stage 2 C2–C6 implementation:** VERIFIED — on the tested Windows 10 Pro build 19045 and disposable fixture only  
**Stage 2 focused regression:** USER-REPORTED COMPLETE — no failure reported; numeric summary not present in the supplied output  
**Stage 2 native access-check:** VERIFIED — 1 passed, 24 deselected; tested host/fixture only  
**Hard workspace quota:** NOT ENFORCED — REQUIRED OPEN GATE  
**Production Ledger ACL / persistent consent activation / production Worker:** NOT AUTHORIZED

### P4.2 dispatch exception and EOF semantics — 2026-12-18

The existing pure-Python dispatcher was hardened so that EOF/truncated-frame failures before a complete request close and propagate without fabricating a response; authenticated-provider exceptions after request acceptance produce one bounded, correlated `INTERNAL_ERROR` response and terminally close the connection; and partial/failed response writes are never followed by a synthetic replacement frame. These changes do not constitute a native Named Pipe server or native caller authentication. Python test execution is pending; direct Windows native and actual Service transport evidence remain absent.
