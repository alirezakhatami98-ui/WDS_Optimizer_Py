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

**Status:** PROPOSED — awaiting user agreement  
**Category:** Process isolation / availability

### 5.1 Threat scenario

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

### 5.3 Proposed scope boundary

Included in T1:

- Direct termination or fatal in-process failure of the Host caused by executing algorithm code in the Host process.
- Host unresponsiveness caused by algorithm code running synchronously on a Host execution thread.

Not included in T1; review under separate entries:

- CPU/RAM exhaustion affecting the machine or other processes (T7).
- Disk exhaustion (T8).
- A Worker that does not stop after cancellation (T6).
- Worker access to Host process handles or OS-level termination rights. This is a separate access-control threat and must not be assumed solved merely by creating a separate process.
- Modification of WDS files or other run data (T3/T4/T15).
- Forged evaluation results (T5/T16).

### 5.4 Proposed protection objective

Prevent an ordinary failure or termination of user algorithm execution from directly terminating or freezing the WDS Host process.

No implementation mechanism is prescribed in this section. A separate process boundary is one possible design, but it is not accepted as sufficient until its limitations and the relevant OS access rights are reviewed.

### 5.5 Proposed acceptance test

The acceptance test must demonstrate, using controlled test algorithms, that:

1. A test algorithm can terminate its own execution process abruptly.
2. A test algorithm can trigger a fatal in-process failure in the algorithm runtime, where safely and reproducibly testable.
3. A test algorithm can block indefinitely in its own execution context.
4. In each applicable case, the WDS Host remains alive and responsive, reports the run as failed or stopped, and can start a subsequent valid optimization run.
5. The test verifies Host liveness independently of the Worker result; a Worker exit code alone is not sufficient evidence.

The final test design and exact pass criteria are **not yet approved**. Tests must not intentionally crash the user's normal interactive WDS session; use a controlled test harness or disposable process.

### 5.6 Existing implementation and evidence

Not assessed yet.

The project has previously developed process-launching and sandbox components, but their existence must not be treated as proof that the production algorithm execution path is isolated. The current production integration, Host responsiveness, and failure recovery must be inspected after T1 is agreed.

### 5.7 Decision record

- Threat accepted: **Pending**
- Required protection accepted: **Pending**
- Existing implementation assessment: **Not started**
- Acceptance test approved: **Pending**
- Verification evidence: **None**
- Notes: Do not implement or mark complete based solely on this proposal.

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
