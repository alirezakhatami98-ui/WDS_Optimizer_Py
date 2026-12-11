# P2 — Trusted Broker TB-01-PROBE-01 Report Transport Contract

**Status:** DESIGN APPROVED — REPOSITORY DOCUMENTATION ONLY. This contract defines the bounded report channel for TB-01-PROBE-01. Source/test changes, static test execution, compile/link, account or service creation, ACL/security changes, elevation, native execution, deployment, and cleanup remain NOT AUTHORIZED.
**Date:** 2026-12-12
**Branch:** `work/p2-windows-sandbox`
**Related:** `p2-trusted-broker-tb-01-probe-01-contract.md`

## 1. Purpose

Define a bounded, local-only, one-way transport for the Service Probe to deliver its report to Observer A.

The transport is not the subject of the primary experiment. Its ACL, successful creation, connection, and data transfer must never be treated as evidence that the Service Process Object DACL denies or permits `PROCESS_DUP_HANDLE`.

This document is subordinate to the parent TB-01-PROBE-01 contract. If a transport detail conflicts with the parent experiment's scope or authorization boundary, the parent contract controls.

## 2. Approved architecture

- Service Probe is the sole Named Pipe server and report writer.
- Observer A is the Named Pipe client and report reader.
- Data flows only from Service Probe to Observer A.
- Observer A sends no request, challenge, command, or other application data through this pipe.
- The pipe carries report bytes only; it is not a command channel and does not transfer process handles.
- No second IPC channel is introduced for a run identifier.
- The report contains no secret whose confidentiality depends on excluding other processes in the same interactive logon session.

The transport is deliberately one-way. No impersonation API is required or permitted by this design.

## 3. Named Pipe configuration

The implementation shall use the following configuration:

| Property | Requirement |
|---|---|
| Server access | `PIPE_ACCESS_OUTBOUND` |
| Data type | `PIPE_TYPE_BYTE` |
| Client read mode | `PIPE_READMODE_BYTE` |
| Wait mode | `PIPE_WAIT`, with bounded connection and I/O handling |
| I/O mode | `FILE_FLAG_OVERLAPPED` on both server and client handles for pipe I/O; client `CreateFile` connection establishment is a synchronous open |
| Instance count | Exactly one |
| First instance | `FILE_FLAG_FIRST_PIPE_INSTANCE` |
| Remote clients | `PIPE_REJECT_REMOTE_CLIENTS` |
| Client access | Read-only |
| Handle inheritance | Disabled |
| Impersonation | Not used |
| Application messages | Exactly one bounded report per service-process instance |

The pipe name shall be fixed, versioned, and specific to this probe (for example, `\\.\pipe\WDSOptimizerProbe-TB01-v1`). The implementation must use the exact approved name consistently; it must not derive a name from untrusted input.

If first-instance creation fails because the name is already occupied, the run is INCONCLUSIVE and fail-stops. The Service Probe must not connect to, reuse, or replace an existing pipe instance.

The Service Probe must create the first pipe instance with `FILE_FLAG_FIRST_PIPE_INSTANCE`, then arm `ConnectNamedPipe` using a valid overlapped structure and manual-reset event before it reports the service state as RUNNING to SCM. The server must correctly handle `ERROR_IO_PENDING` (connection pending) and `ERROR_PIPE_CONNECTED` (a client connected between instance creation and the connect call); the latter is an established connection, not a startup failure. If pipe creation or connection arming fails, service startup fails; the process must not report RUNNING and must not connect to or reuse another instance. This ordering, together with the SCM-reported running state and service-process identity checks in §5, is the evidence that the expected service instance created the pipe.

Observer A establishes the client connection with a read-only `CreateFile` open. If that call returns `ERROR_PIPE_BUSY`, it may make one finite `WaitNamedPipe` call and then one bounded `CreateFile` attempt; it must not retry blindly. If another same-session process wins the single-instance connection race, the client PID check will fail and the run is INCONCLUSIVE; no second connection or retry is permitted. The client handle is opened with `FILE_FLAG_OVERLAPPED` for subsequent pipe reads. After connection, the Service Probe obtains the connected client's PID with `GetNamedPipeClientProcessId` on its server-side pipe handle and includes it in the report. Observer A accepts the report only if this client PID equals its own independently obtained process ID.

The server accepts one connection and writes one framed report. After the overlapped write has reached terminal successful completion, the Service Probe retains its server pipe handle open for the remainder of that service-process lifetime. It does not call `DisconnectNamedPipe` and does not close the server handle after writing. Observer A reads the exact framed length, validates the report, and closes its client handle. No second report or reconnect is accepted during the same service-process instance. The server pipe handle is an intentionally retained live handle, not a leak or a handle reported as closed; its eventual closure occurs only as part of normal service-process termination, which this experiment does not initiate automatically.

Byte mode is selected so that framing and exact-length validation are explicit and do not depend on message-mode read semantics. The implementation must not call `FlushFileBuffers`: that API can wait for the client to consume all buffered data and would undermine the bounded-I/O requirement. Closing or disconnecting the server endpoint is also prohibited before the Observer has read the complete frame because unread data may be discarded. A successful write completion is not proof that Observer A accepted a valid report. The implementation gate in §13 must fix a maximum report size and server buffer sizing; it must not assume that a single write completes immediately or that configured pipe buffer sizes are guaranteed capacities.

## 4. DACL and identity boundary

The pipe shall be created with an explicit security descriptor. The implementation must not rely on a permissive default Named Pipe DACL.

The design candidate is a protected, non-inheriting DACL with only the following explicit allow ACEs:

| Order | Trustee | Proposed access mask | Purpose |
|---:|---|---:|---|
| 1 | Resolved Service SID | `0x00120116` | Create the single server instance and perform the required outbound-pipe write operations |
| 2 | Observer A's Logon SID | `0x00120089` | Open the client endpoint and read the report |
| 3 | OWNER RIGHTS (`S-1-3-4`) | `0x00020000` | Preserve `READ_CONTROL` for the owner while suppressing the owner's implicit `WRITE_DAC` right |

The security descriptor owner is intended to be the resolved Service Account SID. The implementation must resolve and record the account SID and Service SID independently and record whether they are equal. If they are equal, the descriptor must contain only one Service SID allow ACE; it must not add a duplicate ACE for the same SID. The OWNER RIGHTS ACE remains a separate ACE.

The DACL must be present, protected against inheritance, and contain no inherited ACEs. The implementation must record the owner, group, DACL-present and DACL-protected states, ACE count, ACE order, ACE types, flags, masks, and trustee SIDs. No access decision is based on the group field; its actual value must nevertheless be recorded.

No explicit allow ACE is proposed for SYSTEM, Administrators, Everyone, Authenticated Users, or Anonymous. In particular, SYSTEM is not included merely by convention: no SYSTEM access requirement has been identified for this report channel. If implementation evidence establishes a required SYSTEM operation, stop and return to design rather than silently broadening the DACL.

### 4.1 Important scope limitation

A Logon SID identifies a logon session, not one particular process. Granting read access to Observer A's Logon SID therefore permits other processes running in that same logon session to attempt to read the pipe. This design does not claim process-exclusive authorization.

The report must contain no secret. The transport is a local evidence channel, not a defense against a malicious process already running in Observer A's logon session, a local administrator, SYSTEM, or kernel-mode code. The absence of an explicit SYSTEM or Administrators ACE is not a claim that the design defeats privileged actors or privilege-based access paths.

### 4.2 Proposed access-mask derivation

These are explicit hexadecimal ACE masks, not generic-rights shorthand. The proposed values are derived from the documented Named Pipe access model:

| Trustee | Mask | Included rights |
|---|---:|---|
| Service SID | `0x00120116` | `FILE_WRITE_DATA` (`0x00000002`), `FILE_APPEND_DATA` / `FILE_CREATE_PIPE_INSTANCE` (`0x00000004`), `FILE_WRITE_EA` (`0x00000010`), `FILE_WRITE_ATTRIBUTES` (`0x00000100`), `READ_CONTROL` (`0x00020000`), `SYNCHRONIZE` (`0x00100000`) |
| Observer Logon SID | `0x00120089` | `FILE_READ_DATA` (`0x00000001`), `FILE_READ_EA` (`0x00000008`), `FILE_READ_ATTRIBUTES` (`0x00000080`), `READ_CONTROL` (`0x00020000`), `SYNCHRONIZE` (`0x00100000`) |
| OWNER RIGHTS | `0x00020000` | `READ_CONTROL` only |

For `PIPE_ACCESS_OUTBOUND`, the server handle receives the Named Pipe `FILE_GENERIC_WRITE` rights together with `SYNCHRONIZE`. The Named Pipe access check for creating a server instance also requires `FILE_CREATE_PIPE_INSTANCE`. On Named Pipes, `FILE_CREATE_PIPE_INSTANCE` and `FILE_APPEND_DATA` share the same `0x00000004` bit. Consequently, the Service SID mask deliberately contains that bit, while the Observer mask does not. This is why the implementation must not substitute `FILE_GENERIC_WRITE` in an Observer ACE.

The read-only client opens the outbound pipe with `GENERIC_READ`. Its Named Pipe mapping corresponds to the Observer mask above: read data, read attributes, read extended attributes, read the DACL, and synchronize. It does not include write data, append/create-instance, write attributes, write extended attributes, `WRITE_DAC`, or `WRITE_OWNER`.

The OWNER RIGHTS SID represents the current owner. An ACE for this SID causes the access check to ignore the owner's implicit `READ_CONTROL` and `WRITE_DAC` rights. The proposed OWNER RIGHTS ACE explicitly grants `READ_CONTROL` only; it does not grant `WRITE_DAC`. The Service SID ACE independently grants the service's required pipe-operation rights, without granting `WRITE_DAC` or `WRITE_OWNER`.

Microsoft references for this derivation:
- [Named Pipe Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
- [Named Pipe Open Modes](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-open-modes)
- [File Access Rights Constants](https://learn.microsoft.com/en-us/windows/win32/fileio/file-access-rights-constants)
- [Security Identifiers — OWNER RIGHTS](https://learn.microsoft.com/en-us/windows/security/identity-protection/access-control/security-identifiers)

### 4.3 Implementation and validation gate

The masks above are the approved design candidate for this probe, not a claim that the descriptor has already been implemented or empirically validated on Windows 10 build 19045. They remain an implementation gate until all of the following are demonstrated using the actual Service Probe and Observer tokens:

1. The Service Probe can create the first `PIPE_ACCESS_OUTBOUND` instance and complete the bounded report write with the proposed Service SID ACE.
2. Observer A can open the client endpoint with `GENERIC_READ` and read the complete report.
3. Observer A cannot write data, append data, write attributes or extended attributes, create another pipe instance, change the DACL, or change the owner.
4. The owner is the resolved Service Account SID, the OWNER RIGHTS ACE is present, and an owner access check does not obtain `WRITE_DAC` or `WRITE_OWNER` through implicit owner rights.
5. The retrieved security descriptor matches the expected protected-DACL state, ACE count, order, types, flags, masks, and trustee SIDs.
6. A process outside Observer A's logon session is denied, while the accepted same-logon-session read limitation in §4.1 is recorded.

The implementation must not assume that assigning the Service Account SID as owner will succeed merely because it is the configured service account. It must verify the resulting owner on the actual pipe object. If the owner cannot be set or verified as specified, or any required access test fails, stop and return to design; do not substitute a different owner, add a SYSTEM ACE, or broaden any mask as a workaround.


## 5. Pipe instance and server identity checks

Observer A shall obtain the service PID independently from SCM using the service status information. The service must be in the expected running state.

Observer A shall:

1. obtain the service PID independently from SCM and confirm the service is RUNNING;
2. connect to the fixed pipe using read-only access;
3. open the SCM-reported service process with `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`;
4. obtain that process handle's creation time using `GetProcessTimes` and confirm the process has not exited;
5. receive the report and compare its service PID and creation time with the independently observed values;
6. confirm that the Service Probe's reported client PID, obtained server-side with `GetNamedPipeClientProcessId`, equals Observer A's own PID; and
7. confirm the service remains RUNNING with the same PID and that the held identity-verification process handle remains unsignaled through the bounded probe window.

The client-side Observer must not call `GetNamedPipeServerProcessId`; this contract does not rely on that API being supported for a client handle. The service's SCM RUNNING state is published only after it has successfully created the first pipe instance. A pre-existing pipe therefore causes service startup failure rather than being accepted as the service's channel.

A PID match alone is insufficient because Windows may reuse PIDs. Holding the independently opened process handle and verifying that it remains unsignaled establishes that the observed process did not exit during the probe window; if it exits, the run is INCONCLUSIVE. A service restart, PID change, process exit, creation-time mismatch, or ambiguous identity binding also makes the run INCONCLUSIVE.

The identity-verification process handle is separate from each primary `OpenProcess(PROCESS_DUP_HANDLE)` attempt. Its requested access mask and result must be recorded separately and must not be confused with the primary probe result.

## 6. Run freshness and replay handling

A separate `RUN_ID` is intentionally omitted. No second IPC channel or service-start argument is introduced solely to transport a run identifier.

Freshness is bounded by the conjunction of:

- the fixed service name;
- the SCM-reported live service PID;
- the independently observed process creation time;
- the Service Probe's successful first-instance creation before it reports RUNNING to SCM;
- the Service Probe's reported client PID matching Observer A's PID;
- one accepted connection and one accepted report per service-process instance; and
- rejection of any incomplete, duplicate, or identity-mismatched report.

This is a bounded local freshness check, not cryptographic replay protection. It does not defend against a privileged local attacker or a malicious process able to interfere with the service, SCM, or host. If the implementation cannot establish the exact live service instance and first-instance pipe ownership, it must classify the transport as INCONCLUSIVE.

## 7. Report framing and schema

The report shall use a fixed, documented encoding and a versioned frame. The implementation must specify byte order, string encoding, field lengths, maximum total frame size, and validation rules before source implementation.

The logical fields are:

```text
MAGIC
PROTOCOL_VERSION
HEADER_LENGTH
TOTAL_LENGTH

SERVICE_NAME
SERVICE_PID
SERVICE_CREATION_TIME
OBSERVER_CLIENT_PID

SERVICE_ACCOUNT_NAME
SERVICE_ACCOUNT_SID
SERVICE_SID
SERVICE_SID_EQUALS_ACCOUNT_SID
SERVICE_SID_TYPE

PROCESS_DACL_READ_RESULT
PROCESS_DACL_OWNER
PROCESS_DACL_PRESENT
PROCESS_DACL_PROTECTED
PROCESS_DACL_ACE_COUNT
PROCESS_DACL_ACE_DETAILS
PROCESS_DACL_FINGERPRINT

REPORT_SEQUENCE
REPORT_COMPLETE
```

Requirements:

- `MAGIC` must identify this report protocol.
- `PROTOCOL_VERSION` must match the one version implemented by the probe.
- Length fields must be validated before variable-length fields are parsed.
- `TOTAL_LENGTH` must be within a fixed maximum selected before implementation.
- All required fields must be present and structurally valid.
- Strings must use one specified encoding; ambiguous or invalid encodings are rejected.
- The report must be fully read before it is parsed or accepted.
- Truncated, oversized, malformed, duplicate, unknown-version, or trailing-data frames are rejected.
- `REPORT_SEQUENCE` is fixed to the single permitted report for this service-process instance.
- `REPORT_COMPLETE` is set only after the Service Probe has completed report construction. It is not, by itself, proof that the transport delivered the complete frame.

The transport must not silently repair, default, or fill missing report fields from a previous run.

## 8. Bounded connection and I/O behavior

The server's `ConnectNamedPipe` operation must use overlapped I/O with a valid `OVERLAPPED` structure and manual-reset event. The client establishes its connection with a read-only `CreateFile` call; if it receives `ERROR_PIPE_BUSY`, it may call `WaitNamedPipe` once with a finite timeout and then make one bounded `CreateFile` attempt. `WaitNamedPipe` only waits for an available instance and does not guarantee that the subsequent open will succeed. A failed second open, a connection race, or any other connection error is INCONCLUSIVE; no blind retry is permitted. Pipe `ReadFile` and `WriteFile` operations use overlapped I/O with explicit finite deadlines selected and documented before implementation. `PIPE_WAIT` is the pipe wait mode and does not itself provide a finite timeout. Each pending operation must have a separately accounted event/overlapped state as required by the implementation.

The implementation must handle partial reads and writes explicitly. It must not assume that one read returns the entire frame or that one write makes the complete report available to the client. The maximum report size and server-side input/output buffer sizes must be fixed and documented before implementation. A write that remains pending while the client drains the pipe must be handled under the finite deadline. `FlushFileBuffers` must not be used because it can wait for the client to consume all buffered data.

On timeout, cancellation, broken pipe, unexpected disconnect, short transfer, or any I/O error:

- classify the transport as INCONCLUSIVE;
- preserve the exact API result and error code;
- do not retry blindly;
- do not create another instance or accept a second report; and
- retain evidence and unresolved handle state.

## 9. Handle and artifact accounting

Every transport-related handle must be accounted for, including:

- the Service Probe's Named Pipe server handle, intentionally retained after the report write until the service process exits;
- Observer A's Named Pipe client handle;
- any event or wait handle introduced for overlapped I/O; and
- the process handle used for independent service-process identity verification.

For each handle, record its owner process, purpose, creation/open result, access requested where applicable, and terminal disposition. No handle may be silently inherited or transferred. The server pipe handle is the explicit exception to prompt close accounting: after a successful report write it remains intentionally open until the service process exits, and the evidence must record it as retained rather than closed. The implementation must not call `DisconnectNamedPipe` or close this handle merely to make the accounting appear complete.

If an overlapped operation is cancelled, cancellation is only a request: the implementation must wait for and record its terminal completion before releasing the associated OVERLAPPED structure, event, or pipe handle. If terminal completion or handle state cannot be established within the bounded recovery procedure, the operation and its handles remain unresolved; they must not be described as closed. Any unresolved handle state causes the transport result to be INCONCLUSIVE and invokes the parent contract's fail-stop/evidence-preservation rules.

The report file, logs, and sidecars are evidence artifacts. They must be uniquely associated with the run's evidence directory, hashed where required by the parent evidence plan, and retained. This contract does not authorize cleanup.

## 10. Failure classification

The report transport is VALID only if all of the following hold:

- the expected first pipe instance was created by the Service Probe;
- the explicit security descriptor matches the approved implementation descriptor;
- Observer A connected using read-only access;
- the Service Probe's reported client PID matches Observer A's PID;
- the SCM-reported service PID matches the report's service PID;
- the service process creation time is independently verified and matches the report;
- exactly one complete, correctly framed report was read;
- all required fields pass validation; and
- all transport handles are accounted for: client and completed overlapped-operation handles are closed with results recorded; the server pipe handle is explicitly recorded as intentionally retained until service-process exit; any other unresolved handle is reported as unresolved.

Any failure, ambiguity, timeout, mismatch, duplicate, or incomplete evidence makes the transport INCONCLUSIVE. Transport validity does not set the parent experiment's PASS or FAIL result.

## 11. Fail-stop and evidence preservation

On any transport failure or inconclusive condition:

- stop the current probe sequence;
- do not begin another case;
- do not automatically restart, stop, terminate, or delete the service;
- do not automatically delete or replace the pipe, report, logs, or sidecars;
- do not perform automatic retries;
- preserve partial reports, exact errors, hashes, and unresolved handle information; and
- require separate explicit authorization for recovery, service changes, ACL changes, or cleanup.

## 12. Parent experiment verdict remains authoritative

The transport reports only whether the report was delivered and independently bound to the intended service-process instance.

It does not determine the result of `OpenProcess(PROCESS_DUP_HANDLE)`. The parent TB-01-PROBE-01 contract remains authoritative for PASS, FAIL, and INCONCLUSIVE classification.

A valid report transport is a prerequisite for interpreting the Service Probe's reported evidence. It is not proof that the reported Process Object DACL is correct, nor proof that the operating system enforced that DACL in a particular way.

## 13. Acceptance gates before implementation

The following must be resolved and documented before source implementation is authorized:

1. Exact pipe name and single-instance lifecycle.
2. The proposed owner SID, group value, protected DACL, ACE order, trustee SIDs, and masks in §4, with confirmation that the actual pipe object's descriptor matches them.
3. Runtime proof that the Service Probe can create/write with its proposed mask and Observer A can read but cannot write, create a pipe instance, or modify the DACL/owner.
4. Fixed report encoding, byte order, field lengths, maximum frame size, and server pipe buffer sizing.
5. Exact finite server-connect, client-open/wait, read, and write time limits and overlapped-I/O cancellation/completion handling.
6. Independent SCM PID and process-creation-time verification procedure.
7. Complete transport handle inventory and close accounting.
8. Evidence file naming, hashing, and association with the parent experiment.

These are implementation prerequisites, not permission to improvise. Any unresolved gate blocks implementation and native execution.

## 14. Authorization boundary

This document records the report-transport design only.

| Stage | Status |
|---|---|
| Report transport design | APPROVED |
| Repository documentation on `work/p2-windows-sandbox` | AUTHORIZED |
| Source or test changes | NOT AUTHORIZED |
| Static test execution | NOT AUTHORIZED |
| Compile/link | NOT AUTHORIZED |
| Local account or service creation/configuration | NOT AUTHORIZED |
| ACL/security-descriptor changes | NOT AUTHORIZED |
| Elevation or privilege changes | NOT AUTHORIZED |
| Native execution | NOT AUTHORIZED |
| Service deployment/integration | NOT AUTHORIZED |
| Cleanup or deletion | NOT AUTHORIZED |

Every stage beyond repository documentation requires its own separate, explicit authorization.
