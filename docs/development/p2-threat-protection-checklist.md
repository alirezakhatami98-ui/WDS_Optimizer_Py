# P2 — Threat and Protection Checklist

**Status:** Initial draft; threat-by-threat review in progress  
**Created:** 2026-12-06  
**Scope:** User-authored algorithm execution in WDS Optimizer  
**Decision rule:** No protection is accepted merely because it is common practice or because a security mechanism is available. Each protection must map to an agreed threat and have a defined verification test.

## 1. Purpose

This document defines the threats that WDS must consider when executing a user-authored optimization algorithm, the assets that may be affected, the protection agreed for each threat, and the evidence required before marking that protection complete.

The checklist is reviewed one threat at a time. A threat is not considered accepted until its scenario, responsibility boundary, and required protection have been discussed and explicitly agreed. Implementation work for a threat must not begin merely because it appears in the proposed list.

The document is a living engineering record. New threats may be added, existing threats may be split or combined, and out-of-scope decisions must include a reason.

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

- Direct termination or fatal in-process failure of the Host caused by executing algorithm code in the Host process.
- Host unresponsiveness caused by algorithm code running synchronously on a Host execution thread.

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

- The public `run_optimization()` path calls `run_experiment()` directly.
- `experiments/runner.py` resolves the selected algorithm function from the in-process algorithm registry and invokes it directly as `algo_fn(...)`.
- The API v2 `algorithm_api/runner.py` also invokes the supplied algorithm callable directly in its current process.
- `algorithm_api/registry.py` stores and validates algorithm metadata; it does not load or execute algorithms and does not provide process isolation.
- `algorithm_api/sandbox/windows_process.py` can create a separate Windows AppContainer process and assign it to a Job Object, but the production algorithm execution paths inspected above are not connected to it. Its production worker creation path deliberately returns a suspended Worker; the code documentation states that it must not be resumed until the filesystem ACL and hard-workspace-quota gates are satisfied.

**Assessment:** The agreed process boundary is not present in either inspected production algorithm execution path. The Windows process component is currently infrastructure, not an integrated algorithm execution route. Therefore T1 requires implementation.

The GUI's exact threading and responsiveness behavior, and whether every other algorithm entry path is covered, still require separate inspection before the final design and acceptance test are approved. This assessment is limited to the inspected branch and files; it is not a claim that every possible execution path has been exhaustively audited.

### 5.6 Acceptance test

Not yet approved. Candidate scenarios for review:

1. An algorithm abruptly terminates its Worker process (for example, using `os._exit()`); the Host remains alive, reports the failed run, and can execute a subsequent valid run.
2. An algorithm blocks indefinitely; the Host and GUI remain responsive, and the run can be cancelled or terminated without freezing the Host.

Host liveness and responsiveness must be verified independently of the Worker exit status. These scenarios are proposals for the acceptance test, not yet approved criteria.

### 5.7 Decision record

- Threat accepted: **Yes — 2026-12-06**
- Responsibility boundary accepted: **Yes — direct Host termination/unresponsiveness caused by in-process algorithm execution is WDS's concern**
- Required protection accepted: **Yes — separate OS process for user algorithm execution, with a deliberate Host/algorithm boundary**
- Specific implementation mechanism: **Not decided**
- Existing implementation assessment: **Inspected partially; direct in-process calls confirmed in the public API and API v2 Runner paths; production Worker integration absent from the inspected paths**
- Acceptance test approved: **No**
- Verification evidence: **None**
- Status: **IMPLEMENTATION REQUIRED** (not implemented or verified)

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
