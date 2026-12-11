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
| Instance count | Exactly one |
| First instance | `FILE_FLAG_FIRST_PIPE_INSTANCE` |
| Remote clients | `PIPE_REJECT_REMOTE_CLIENTS` |
| Client access | Read-only |
| Handle inheritance | Disabled |
| Impersonation | Not used |
| Application messages | Exactly one bounded report per service-process instance |

The pipe name shall be fixed, versioned, and specific to this probe (for example, `\\.\pipe\WDSOptimizerProbe-TB01-v1`). The implementation must use the exact approved name consistently; it must not derive a name from untrusted input.

If first-instance creation fails because the name is already occupied, the run is INCONCLUSIVE and fail-stops. The Service Probe must not connect to, reuse, or replace an existing pipe instance.

The server creates the outbound pipe before publishing that it is ready to report. Observer A connects as a read-only client. The server accepts one connection, writes one framed report, flushes it, and closes its server handle. Observer A reads the exact framed length, validates the report, and closes its client handle. No second report or reconnect is accepted during the same service-process instance.

Byte mode is selected so that framing and exact-length validation are explicit and do not depend on message-mode read semantics. A successful write or flush is not proof that Observer A accepted a valid report.

## 4. DACL and identity boundary

The pipe shall be created with an explicit security descriptor. The implementation must not rely on a permissive default Named Pipe DACL.

The intended access policy is:

- Service Probe identity: only the rights required to create and operate its single outbound server instance.
- Observer A's interactive logon SID: read access only.
- SYSTEM: only the administrative access required by the operating environment and evidence handling.
- All other identities: no access.

The DACL shall be protected against unintended inheritance. The owner, group, DACL-present state, DACL-protected state, ACE order, ACE types, flags, access masks, and trustee SIDs shall be recorded and checked against the implementation's approved descriptor.

### 4.1 Important scope limitation

A Logon SID identifies a logon session, not one particular process. Granting read access to Observer A's Logon SID therefore permits other processes running in that same logon session to attempt to read the pipe. This design does not claim process-exclusive authorization.

The report must contain no secret. The transport is a local evidence channel, not a defense against a malicious process already running in Observer A's logon session, a local administrator, SYSTEM, or kernel-mode code.

### 4.2 Exact access masks remain an implementation gate

The exact ACE masks and the rights required by the server's create/connect/write operations must be verified against the documented Named Pipe access model and tested in the reference environment before implementation is authorized. Generic rights must not be used as unexplained shorthand.

In particular, the implementation must account for the Named Pipe-specific `FILE_CREATE_PIPE_INSTANCE` right and the overlap between that right and generic write mappings. It must not grant Observer A `FILE_CREATE_PIPE_INSTANCE`, write, attribute modification, or pipe-control rights.

The implementation must prove that Observer A can open and read the pipe with the selected read-only mask and cannot create another instance or write to the pipe. If these conditions cannot be achieved with a narrowly scoped descriptor, stop and return to design; do not broaden the DACL as a workaround.

## 5. Pipe instance and server identity checks

Observer A shall obtain the service PID independently from SCM using the service status information. The service must be in the expected running state.

After connecting, Observer A shall:

1. obtain the server PID from the connected pipe handle using `GetNamedPipeServerProcessId`;
2. compare that PID with the PID independently obtained from SCM;
3. open the service process with only the access needed for independent identity verification;
4. obtain its creation time using `GetProcessTimes`;
5. compare the independently observed creation time with the report's service creation time; and
6. ensure the same service process instance remains valid throughout the bounded report/probe window.

A PID match alone is insufficient because Windows may reuse PIDs. A service restart, PID change, process exit, creation-time mismatch, or ambiguous identity binding makes the run INCONCLUSIVE.

The additional process handle used for identity verification is separate from the primary `OpenProcess(PROCESS_DUP_HANDLE)` probe. Its requested access mask and result must be recorded separately and must not be confused with the primary probe result.

## 6. Run freshness and replay handling

A separate `RUN_ID` is intentionally omitted. No second IPC channel or service-start argument is introduced solely to transport a run identifier.

Freshness is bounded by the conjunction of:

- the fixed service name;
- the SCM-reported live service PID;
- the independently observed process creation time;
- the connected pipe server PID;
- first-instance creation of the fixed pipe name;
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

Connection, write, read, and flush operations must be bounded by explicit finite time limits chosen and documented in the implementation plan.

The implementation must handle partial reads and writes explicitly. It must not assume that one read returns the entire frame or that one write makes the complete report available to the client.

On timeout, broken pipe, unexpected disconnect, short transfer, or any I/O error:

- classify the transport as INCONCLUSIVE;
- preserve the exact API result and error code;
- do not retry blindly;
- do not create another instance or accept a second report; and
- retain evidence and unresolved handle state.

## 9. Handle and artifact accounting

Every transport-related handle must be accounted for, including:

- the Service Probe's Named Pipe server handle;
- Observer A's Named Pipe client handle;
- any event or wait handle introduced by the implementation; and
- any process handle used for independent server identity verification.

For each handle, record its owner process, purpose, creation/open result, access requested where applicable, and close result. No handle may be silently inherited or transferred.

If an operation's handle state is uncertain, it must be reported as unresolved; it must not be described as closed. Any unresolved handle state causes the transport result to be INCONCLUSIVE and invokes the parent contract's fail-stop/evidence-preservation rules.

The report file, logs, and sidecars are evidence artifacts. They must be uniquely associated with the run's evidence directory, hashed where required by the parent evidence plan, and retained. This contract does not authorize cleanup.

## 10. Failure classification

The report transport is VALID only if all of the following hold:

- the expected first pipe instance was created by the Service Probe;
- the explicit security descriptor matches the approved implementation descriptor;
- Observer A connected using read-only access;
- the connected server PID matches the SCM service PID;
- the service process creation time is independently verified and matches the report;
- exactly one complete, correctly framed report was read;
- all required fields pass validation; and
- all transport handles are accounted for and closed or explicitly reported unresolved.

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
2. Exact owner, group, protected DACL, ACE order, trustee SIDs, and access masks.
3. Proof that Observer A can read but cannot write or create a pipe instance.
4. Fixed report encoding, byte order, field lengths, and maximum frame size.
5. Exact finite connection/read/write/flush time limits.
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
