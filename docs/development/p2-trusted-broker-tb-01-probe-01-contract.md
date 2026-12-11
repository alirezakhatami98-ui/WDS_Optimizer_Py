# P2 — Trusted Broker TB-01-PROBE-01 Service Process Security Descriptor Probe Contract

**Status:** CONTRACT APPROVED FOR DOCUMENTATION — DESIGN ONLY. Repository documentation is authorized; source/test changes, static test execution, compile/link, account or service creation, ACL/security changes, elevation, native execution, deployment, and cleanup remain NOT AUTHORIZED.
**Date:** 2026-12-12
**Branch:** `work/p2-windows-sandbox`
**Related:** `p2-native-job-04-duplicatehandle-contract.md`, `p2-native-job-04-duplicatehandle-design.md`, and the P2 Trusted Broker design work.

## 1. Purpose and falsifiable question

This bounded experiment measures, on the reference Windows host, whether an ordinary non-elevated process running under the interactive user's normal account can obtain a process handle to a dedicated service process with the `PROCESS_DUP_HANDLE` right by calling `OpenProcess`.

The experiment also records the service process's actual security descriptor and relevant identities so that the observed access result can be interpreted rather than guessed from a service account name or Service SID configuration.

The primary question is:

> Can Observer A, under the explicitly recorded ordinary-user token, successfully call `OpenProcess(PROCESS_DUP_HANDLE, FALSE, service_pid)` for the tested service process?

This is a feasibility probe for one service configuration and one Windows build. It is not a proof of the complete Trusted Broker architecture.

## 2. Scope and prohibitions

### Included

- One fixed, repository-authored, benign Service Probe executable.
- One dedicated Virtual Service Account for that service.
- The Service SID associated with the service, with its configured SID type recorded.
- One Observer A running under the ordinary interactive user account.
- Reading and reporting the Service Probe's own Process Object security descriptor.
- A separate, supplementary observation of the Service Object security descriptor.
- `OpenProcess` requests for the exact masks in §6.
- Bounded, immutable evidence and fail-stop classification.

### Explicitly excluded

- LocalSystem.
- A second observer identity or comparative account.
- Any actual `DuplicateHandle` call or handle transfer.
- Event or Section creation/provisioning.
- Creator/Recipient roles or implementation of the Trusted Broker.
- Shell, Python, plugin, command interpreter, arbitrary executable path, or user-supplied code.
- Changes to existing services or application ACLs.
- Elevation, enabling privileges, token modification, account-policy changes, or machine-wide security changes.
- Automatic service stop, deletion, account deletion, or evidence cleanup.

The test must not weaken a security descriptor, enable `SeDebugPrivilege`, or broaden requested access to make a probe succeed.

## 3. Fixed identities and reference environment

| Role | Required configuration |
|---|---|
| Service Probe | Dedicated Virtual Service Account: `NT SERVICE\\WDSOptimizerProbe`; start type: `SERVICE_DEMAND_START` only |
| Service SID | Service SID associated with the exact service name |
| Observer A | Ordinary interactive user account; non-elevated |
| OS | Windows 10 Pro, build 19045 |
| Architecture | x64 |

The service name is fixed for this experiment: `WDSOptimizerProbe`. It must not collide with an existing service. The service must be configured for `SERVICE_DEMAND_START` only and must not have automatic or trigger-start configuration; Observer A is the only intended start initiator for this probe.

### 3.1 Virtual Service Account and Service SID distinction

The service is configured to run as the Virtual Service Account `NT SERVICE\\WDSOptimizerProbe`. The SID represented by this virtual account name is associated with the service's Service SID. Therefore, the contract explicitly does **not** assume that the service account SID and Service SID are two different SIDs.

The implementation must record separately:

- the configured service account name;
- the account SID resolved from that name;
- the Service SID resolved for the service name;
- the Service SID type configured for the service; and
- whether the two resolved SID values are equal.

No result may depend on assuming that these SID values differ.

For this first probe, the Service SID type is fixed to `SERVICE_SID_TYPE_UNRESTRICTED`. This is a deliberate baseline configuration, not a claim that unrestricted mode is the final production choice. Restricted Service SID behavior is outside this experiment and would require a separately designed test.

### 3.2 Observer Logon SID provenance and service startup

Observer A is also the service-control program for this bounded probe; no separate Launcher executable is introduced. Before starting the dedicated service, Observer A obtains its own access token and calls `GetTokenInformation(TokenGroups)`. It identifies the Logon SID by locating the single `SID_AND_ATTRIBUTES` entry for which:

```text
(Attributes & SE_GROUP_LOGON_ID) == SE_GROUP_LOGON_ID
SE_GROUP_LOGON_ID = 0xC0000000
```

The SID must be valid and exactly one qualifying entry must be found. Observer A converts that SID to its canonical string form with `ConvertSidToStringSidW`, retains the binary SID for its own comparison, and passes the string as the sole service-specific argument to one `StartServiceW` call with `dwNumServiceArgs = 2` (service name plus one service-specific argument). The service receives the service name as `ServiceMain` argument zero and the Logon SID string as its one additional argument. It must validate and echo that SID in the report.

The startup argument is configuration input, not independent proof of the caller's identity or proof that the SID is a Logon SID. The Service Probe validates only its SID syntax and uses it to form the Observer read ACE. Observer A independently derives its own Logon SID from its token, converts it to the canonical string form, and accepts the report only when the echoed string exactly matches that canonical string and the parsed report SID is binary-equal to the retained token SID (for example, using `EqualSid`). A missing, malformed, non-canonical, or mismatching SID makes the run INCONCLUSIVE. The report contains no secret; the pipe ACL is a same-logon-session read restriction, not a way to authenticate the process that supplied the startup argument.

No SID is transported through the process command line, environment, registry, a second IPC channel, or an Observer-to-service pipe message.

## 4. Preconditions

Before any service installation or native execution is separately authorized, the design requires these conditions:

1. The target host is Windows 10 Pro build 19045, x64.
2. The service name is unused and reserved for this probe.
3. The service runs under the specified Virtual Service Account and is configured for `SERVICE_DEMAND_START` only, without automatic or trigger-start configuration.
4. The service SID type is exactly `SERVICE_SID_TYPE_UNRESTRICTED`.
5. Observer A runs as the ordinary interactive user, without elevation.
6. Observer A is not relying on `SeDebugPrivilege`; its presence and enabled state are recorded, and an enabled `SeDebugPrivilege` makes the run INCONCLUSIVE.
7. Observer A's token user SID, groups, integrity level, elevation state, and relevant privileges are recorded.
8. The service process identity is bound by PID and process creation time.
9. The Service Probe can report its own process identity and read its own Process Object security descriptor.
10. Observer A can obtain exactly one valid Logon SID from its own token's `TokenGroups` information using the `SE_GROUP_LOGON_ID` attribute.
11. Observer A is the service-control program for this probe and can invoke exactly one `StartServiceW` call while the dedicated service is STOPPED, passing its canonical Logon SID as the sole service-specific startup argument.
12. The newly created dedicated Service Object DACL grants the Observer account SID only the rights required by this contract: `SERVICE_START` (0x0010), `SERVICE_QUERY_STATUS` (0x0004), and `READ_CONTROL` (0x00020000), combined as 0x00020014. It grants no `SERVICE_STOP`, `SERVICE_CHANGE_CONFIG`, `DELETE`, `WRITE_DAC`, or `WRITE_OWNER` right to Observer A. This applies only to the new probe service object; no existing service DACL may be changed. The service-object DACL configuration remains a separately authorized ACL operation.
13. A bounded report transport is selected and reviewed before implementation. The transport must not require weakening unrelated system ACLs and must not be treated as proof of the Process Object DACL.
14. All service installation, account configuration, ACL changes, native execution, and cleanup have their own explicit approvals.

If any required precondition cannot be verified, the result is INCONCLUSIVE.

## 5. Service Probe responsibilities

The fixed Service Probe must:

- be started by the Service Control Manager (SCM);
- run under the configured Virtual Service Account;
- record its PID and process creation FILETIME;
- record its configured service account name and resolved account SID;
- obtain and record the Service SID and configured Service SID type;
- record the relevant service-token identity information needed to distinguish the account SID and Service SID;
- read its own Process Object security descriptor using `GetSecurityInfo` on its own process handle;
- report the Process Object security descriptor owner, DACL presence/control flags, and ordered ACE details;
- report exact API return values and Win32 errors;
- create the first instance of the approved report pipe and arm its overlapped `ConnectNamedPipe` operation before reporting the service state as RUNNING to SCM; correctly handle both `ERROR_IO_PENDING` and the already-connected `ERROR_PIPE_CONNECTED` case; if creation or arming fails, fail service startup and never attach to or reuse an existing pipe;
- after Observer A connects, obtain the connected client PID with `GetNamedPipeClientProcessId` on the server-side pipe handle and include it in the report;
- remain alive and stable for the bounded Observer attempts; and
- accept no arbitrary commands or executable input from Observer A.

### 5.1 Startup argument validation

The Observer Logon SID is supplied only through the arguments passed to `StartServiceW`. The Service Probe's `ServiceMain` must receive exactly two arguments: the exact service name `WDSOptimizerProbe` at index zero and one canonical SID string at index one. It must reject missing, additional, duplicate, malformed, oversized, or non-canonical arguments and fail service startup without creating the pipe. It must parse the SID as a SID value, validate it, convert it back to its canonical string form, and require an exact string match before using it in the pipe DACL. No other startup parameter is accepted.

The Service Probe cannot treat the supplied SID as proof of the StartService caller's token identity. It records the value as `OBSERVER_LOGON_SID` in the report. Observer A independently compares that value with the Logon SID extracted from its own token. A mismatch prevents acceptance of the report and makes the run INCONCLUSIVE.

The Service Probe must not obtain this SID from its own Virtual Service Account token: that token belongs to the service identity, not Observer A's interactive logon session.

The Process Object DACL evidence must include, where retrievable, the owner SID, DACL-present state, DACL-protected state, ACE count, and each ACE's type, flags, access mask, and trustee SID. Any unreadable or ambiguous descriptor field makes the result INCONCLUSIVE.

The Service Probe's report is evidence supplied by the process under test. The Controller/Observer must bind it to the service instance using the SCM-reported PID and the service-reported creation FILETIME. A PID by itself is not a sufficient process identity.

## 6. Observer A access probes

Observer A obtains the current service PID from SCM using the service's status information and verifies that the service is in the expected running state. Before the primary access probes, Observer A opens and retains a separate identity-verification handle to that PID with `SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`, obtains its creation FILETIME with `GetProcessTimes`, and verifies that the process is still unsignaled. This retained handle is used only to establish that the same target process remains alive throughout the primary probe window; its access request and result are recorded separately. Observer A then issues independent `OpenProcess` calls using the exact masks below.

| Probe | Requested access | Role |
|---|---|---|
| Primary | `PROCESS_DUP_HANDLE` | Determines the experiment's primary result |
| Comparator 1 | `PROCESS_QUERY_LIMITED_INFORMATION` | Records limited query access |
| Comparator 2 | `SYNCHRONIZE` | Records synchronization access |
| Comparator 3 | `PROCESS_QUERY_INFORMATION` | Records broader query access |

For every call, record:

- exact requested mask;
- Boolean return value;
- `GetLastError()` captured immediately on failure;
- target PID;
- service creation FILETIME associated with that PID;
- Observer A token identity and elevation/privilege state; and
- attempt sequence and timestamp.

Every successfully returned primary/comparator process handle must be closed by Observer A after the result has been recorded. The separate identity-verification handle is retained until all primary probes and post-probe identity checks are complete, then closed and accounted for. No returned handle is passed to another process or used for any operation other than the bounded identity/handle bookkeeping expressly defined by the implementation.

If the primary `OpenProcess(PROCESS_DUP_HANDLE)` call succeeds, the experiment is FAIL even if the other comparator probes fail. The experiment does not call `DuplicateHandle` after that success.

### 6.1 Target identity and PID reuse

Observer A must not treat a PID as a durable identity. The SCM-reported PID must correspond to the same live service instance for the complete probe window. The separately opened identity-verification handle is retained throughout the primary probes. Observer A records its creation FILETIME and verifies with `WaitForSingleObject` that this handle remains unsignaled before and after each primary probe. Because the retained handle refers to the original process object, an unsignaled result establishes that this process has not exited and its PID has not become available for reuse during that interval. Observer A also rechecks the SCM service state and PID after the probes. The Service Probe's self-reported creation FILETIME must match the independently observed creation FILETIME. If the service restarts, exits, changes PID, the retained process handle becomes signaled, or the identity binding becomes ambiguous during the probe, stop and classify INCONCLUSIVE.

### 6.2 Starting the dedicated service

Before service startup, Observer A must verify through SCM that the dedicated service is STOPPED. It opens the SCM with `SC_MANAGER_CONNECT` and the fixed service object with only the rights required for this probe: `SERVICE_START | SERVICE_QUERY_STATUS | READ_CONTROL` (0x00020014). It records the service-object access result and, where available, reads the supplementary Service Object security descriptor.

Observer A then makes exactly one `StartServiceW` call with `dwNumServiceArgs = 2` and two argument strings: `WDSOptimizerProbe` and the canonical Logon SID obtained from its own token. The count includes the service name at argument index zero; `ServiceMain` must receive exactly two entries, with the SID string at index one. The service object's DACL must grant these limited rights to Observer A's account SID, not to Everyone or a broad interactive-user group. The implementation must not change the service object's DACL at run time. The service is not reused if it was already running before this call; an already-running service, a start error, an unexpected state, or failure to reach RUNNING within the fixed deadline makes the run INCONCLUSIVE. No start retry is permitted.

Observer A waits for the bounded SCM state transition, then obtains the service PID and independently opens the identity-verification process handle as specified above. The Service Probe creates and arms the first pipe instance before reporting RUNNING. The Logon SID supplied in the startup argument must later match the SID independently held by Observer A and the value echoed in the complete report.

## 7. Process Object DACL and Service Object DACL

These are separate security descriptors and must never be conflated.

### 7.1 Process Object DACL — primary descriptor

The Service Probe reads its own Process Object security descriptor through `GetSecurityInfo`. This is the descriptor relevant to the access check for Observer A's `OpenProcess` request, subject to the actual token and Windows access-check behavior.

The descriptor must be captured before or during the same stable service instance as the Observer probes. If it cannot be read or reliably bound to the target process instance, the primary result is INCONCLUSIVE.

### 7.2 Service Object DACL — supplementary descriptor

The Service Object DACL controls access to the SCM service object; it is not the Process Object DACL.

The experiment should separately record the Service Object security descriptor when it can be queried with the available service-object rights. The exact query path and required rights must be documented in the implementation report.

Failure to read the Service Object DACL does not by itself change the primary `OpenProcess` outcome, but it must be reported as unavailable. It must not be substituted for the Process Object DACL or used to infer the Process Object's access policy.

## 8. Report transport — approved architecture; implementation prerequisites remain

The Service Probe communicates its self-reported PID, creation FILETIME, token identities, Process Object DACL, and the PID of the connected Observer client to the evidence collector. The approved transport is the one-way Named Pipe defined in the companion Report Transport Contract. The Observer client PID is obtained by the Service Probe using `GetNamedPipeClientProcessId` on its server-side pipe handle and must match Observer A's independently obtained PID.

Before implementation, the companion Report Transport Contract and its acceptance gates must be satisfied, including:

- exact pipe name, first-instance lifecycle, owner, and protected DACL;
- exact server/client access masks and proof that Observer A is read-only;
- how Observer A obtains its Logon SID, supplies it as the sole `StartServiceW` argument, and independently verifies the echoed value;
- the limited Service Object DACL rights needed for service start/status query and supplementary descriptor reading;
- how the service's SCM RUNNING state is ordered after successful first-instance creation and arming of overlapped `ConnectNamedPipe`, including `ERROR_IO_PENDING` and `ERROR_PIPE_CONNECTED` handling;
- how the report is bound to the exact service instance and Observer client PID;
- bounded overlapped I/O, framing, cancellation, and partial-report rejection; and
- how transport handles and evidence artifacts are accounted for.

The transport's own ACL is an independent security boundary. A successful transport operation does not prove anything about the Process Object DACL. The Observer client must not rely on `GetNamedPipeServerProcessId` being callable on its client-side pipe handle. Instead, it independently binds the service PID to SCM and a retained process handle/creation time; the Service Probe reports the connected Observer PID obtained server-side with `GetNamedPipeClientProcessId`. The service must create its first pipe instance and arm overlapped `ConnectNamedPipe` before reporting RUNNING; `ERROR_IO_PENDING` means the connection is pending, while `ERROR_PIPE_CONNECTED` means a client connected in the intervening window and must be treated as an established connection. If creation or arming fails, or if any identity binding fails, stop; do not improvise a channel during implementation.

## 9. Classification

### PASS — limited observation

Classify PASS only when all required identities (including exact agreement between Observer A's token-derived Logon SID, the sole `StartServiceW` argument, and the report echo), token properties, process identity, Process Object DACL evidence, and test preconditions are verified, and the primary call:

`OpenProcess(PROCESS_DUP_HANDLE, FALSE, service_pid)`

fails specifically with `ERROR_ACCESS_DENIED`.

PASS means only that this exact Observer A token could not obtain the requested right against this exact service process on this exact host/configuration during this test.

### FAIL

Classify FAIL if Observer A successfully obtains a process handle with the requested `PROCESS_DUP_HANDLE` right and independently binds that successful call to the intended live service-process instance as specified in §9.1.

No `DuplicateHandle` operation is performed.

### INCONCLUSIVE

Classify INCONCLUSIVE for any of the following, except that a primary success already independently bound to the intended live service process is classified FAIL under §9.1:

- an error other than `ERROR_ACCESS_DENIED` on the primary call;
- Observer A is elevated or has `SeDebugPrivilege` enabled;
- Observer A's Logon SID cannot be extracted uniquely, or the token-derived SID, service-start argument, and report SID do not match;
- service account, Service SID, or Service SID type cannot be verified;
- PID/creation-time binding is missing, stale, or ambiguous;
- Process Object DACL cannot be read or is incomplete;
- the service restarts or exits during the probe;
- report transport integrity cannot be established when required to establish a PASS;
- wrong OS build or architecture;
- unexpected API result, incomplete evidence, or unexplained mismatch.

Comparator results do not override the primary classification. They are diagnostic evidence only.

### 9.1 Verdict precedence when the report transport fails

A successful `OpenProcess(PROCESS_DUP_HANDLE)` call is classified FAIL even if the report transport later fails, but only when Observer A can independently establish that the successful handle targeted the intended service-process instance. Observer A must have retained the separate identity-verification process handle from before the primary call, verified its creation FILETIME against the SCM-bound service instance, and confirmed that the retained handle remained unsignaled across the primary call. The service PID/state must also remain consistent on the post-probe SCM check. This proves that the original target process remained alive while the primary PID-based `OpenProcess` call was made, so PID reuse cannot explain the successful handle.

If the primary call succeeds but the intended process identity cannot be established by these independent checks, classify INCONCLUSIVE rather than FAIL. If the primary call fails, a valid report transport and all other required evidence remain necessary for PASS. Thus a broken report channel cannot erase an independently proven primary FAIL, but it does prevent PASS.

## 10. Fail-stop and evidence preservation

On any failure or inconclusive condition:

- stop the current probe sequence;
- do not begin another test case;
- do not automatically restart, stop, terminate, or delete the service;
- do not delete the service account or change its configuration;
- do not delete reports, logs, or other evidence;
- retain the exact error codes and partial evidence; and
- require separate explicit authorization for any recovery or cleanup action.

No automatic retries are permitted.

## 11. Evidence report schema

```text
TEST_ID=TB-01-PROBE-01
CONTRACT_VERSION=1
CONTRACT_STATUS=APPROVED_DESIGN_ONLY

OS_NAME=
OS_EDITION=
OS_BUILD=
ARCHITECTURE=

SERVICE_NAME=WDSOptimizerProbe
SERVICE_ACCOUNT_NAME=NT SERVICE\\WDSOptimizerProbe
SERVICE_ACCOUNT_SID=
SERVICE_SID=
SERVICE_SID_EQUALS_ACCOUNT_SID=
SERVICE_SID_TYPE=

SERVICE_STATE=
SERVICE_PROCESS_ID=
SERVICE_PROCESS_CREATION_TIME=
OBSERVER_CLIENT_PID=
REPORT_PIPE_NAME=\\.\pipe\WDSOptimizerProbe-TB01-v1
REPORT_PROTOCOL_VERSION=1
OBSERVER_LOGON_SID_LOCAL=
OBSERVER_LOGON_SID_SOURCE=TOKEN_GROUPS_SE_GROUP_LOGON_ID
OBSERVER_LOGON_SID_REPORT=
OBSERVER_LOGON_SID_MATCH=
SERVICE_START_API_RESULT=
SERVICE_START_API_ERROR=
SERVICE_START_ARGUMENT_COUNT=
SERVICE_START_ARGUMENT_LOGON_SID=
SERVICE_STATE_BEFORE_START=
SERVICE_STATE_AFTER_START=
IDENTITY_PROCESS_HANDLE_ACCESS_MASK=SYNCHRONIZE|PROCESS_QUERY_LIMITED_INFORMATION
IDENTITY_PROCESS_HANDLE_CREATION_TIME=
IDENTITY_PROCESS_HANDLE_PRE_PROBE_WAIT_RESULT=
IDENTITY_PROCESS_HANDLE_POST_PROBE_WAIT_RESULT=

PROCESS_DACL_READ_RESULT=
PROCESS_DACL_OWNER=
PROCESS_DACL_PRESENT=
PROCESS_DACL_PROTECTED=
PROCESS_DACL_ACE_COUNT=
PROCESS_DACL_ACE_DETAILS=
PROCESS_DACL_FINGERPRINT=

SERVICE_OBJECT_DACL_READ_RESULT=
SERVICE_OBJECT_DACL=

OBSERVER_USER_SID=
OBSERVER_GROUPS=
OBSERVER_INTEGRITY_LEVEL=
OBSERVER_ELEVATION_STATE=
OBSERVER_SE_DEBUG_PRIVILEGE_PRESENT=
OBSERVER_SE_DEBUG_PRIVILEGE_ENABLED=

OPEN_PROCESS_DUP_HANDLE_RESULT=
OPEN_PROCESS_DUP_HANDLE_ERROR=

OPEN_PROCESS_QUERY_LIMITED_RESULT=
OPEN_PROCESS_QUERY_LIMITED_ERROR=

OPEN_PROCESS_SYNCHRONIZE_RESULT=
OPEN_PROCESS_SYNCHRONIZE_ERROR=

OPEN_PROCESS_QUERY_INFORMATION_RESULT=
OPEN_PROCESS_QUERY_INFORMATION_ERROR=

REPORT_TRANSPORT=
REPORT_TRANSPORT_VALIDATION=

FINAL_RESULT=
```

## 12. Acceptance boundaries and limitations

A PASS does not establish:

- that all ordinary users or all same-user processes are denied;
- that a different service account, Service SID mode, Windows build, or OS edition behaves identically;
- that the service process is protected from administrators, SYSTEM, kernel-mode components, or privileged debugging;
- that the complete Trusted Broker design is secure;
- that a successful process handle could or could not be used for any particular later operation beyond the access right requested; or
- that process/thread DACLs, IPC, handle manifests, barriers, or Controller identity isolation are solved.

This probe answers only the stated `OpenProcess(PROCESS_DUP_HANDLE)` feasibility question for one measured configuration.

## 13. Authorization boundary

This document records the approved experiment contract only.

| Stage | Status |
|---|---|
| Contract design | APPROVED |
| Repository documentation | AUTHORIZED |
| Source or test changes | NOT AUTHORIZED |
| Static test execution | NOT AUTHORIZED |
| Compile/link | NOT AUTHORIZED |
| Local account or service creation/configuration | NOT AUTHORIZED |
| ACL/security-descriptor changes | NOT AUTHORIZED |
| Elevation or privilege changes | NOT AUTHORIZED |
| Native execution | NOT AUTHORIZED |
| Service deployment/integration | NOT AUTHORIZED |
| Cleanup or deletion | NOT AUTHORIZED |

Each stage beyond repository documentation requires its own separate, explicit approval.
