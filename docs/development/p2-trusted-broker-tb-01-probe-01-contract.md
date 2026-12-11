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
| Service Probe | Dedicated Virtual Service Account: `NT SERVICE\\WDSOptimizerProbe` |
| Service SID | Service SID associated with the exact service name |
| Observer A | Ordinary interactive user account; non-elevated |
| OS | Windows 10 Pro, build 19045 |
| Architecture | x64 |

The service name is fixed for this experiment: `WDSOptimizerProbe`. It must not collide with an existing service.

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

## 4. Preconditions

Before any service installation or native execution is separately authorized, the design requires these conditions:

1. The target host is Windows 10 Pro build 19045, x64.
2. The service name is unused and reserved for this probe.
3. The service runs under the specified Virtual Service Account.
4. The service SID type is exactly `SERVICE_SID_TYPE_UNRESTRICTED`.
5. Observer A runs as the ordinary interactive user, without elevation.
6. Observer A is not relying on `SeDebugPrivilege`; its presence and enabled state are recorded, and an enabled `SeDebugPrivilege` makes the run INCONCLUSIVE.
7. Observer A's token user SID, groups, integrity level, elevation state, and relevant privileges are recorded.
8. The service process identity is bound by PID and process creation time.
9. The Service Probe can report its own process identity and read its own Process Object security descriptor.
10. A bounded report transport is selected and reviewed before implementation. The transport must not require weakening unrelated system ACLs and must not be treated as proof of the Process Object DACL.
11. All service installation, account configuration, ACL changes, native execution, and cleanup have their own explicit approvals.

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
- remain alive and stable for the bounded Observer attempts; and
- accept no arbitrary commands or executable input from Observer A.

The Process Object DACL evidence must include, where retrievable, the owner SID, DACL-present state, DACL-protected state, ACE count, and each ACE's type, flags, access mask, and trustee SID. Any unreadable or ambiguous descriptor field makes the result INCONCLUSIVE.

The Service Probe's report is evidence supplied by the process under test. The Controller/Observer must bind it to the service instance using the SCM-reported PID and the service-reported creation FILETIME. A PID by itself is not a sufficient process identity.

## 6. Observer A access probes

Observer A obtains the current service PID from SCM using the service's status information, verifies that the service is in the expected running state, and issues independent `OpenProcess` calls.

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

Every successfully returned process handle must be closed by Observer A after the result has been recorded. No returned handle is passed to another process or used for any operation other than the bounded identity/handle bookkeeping expressly defined by the implementation.

If the primary `OpenProcess(PROCESS_DUP_HANDLE)` call succeeds, the experiment is FAIL even if the other comparator probes fail. The experiment does not call `DuplicateHandle` after that success.

### 6.1 Target identity and PID reuse

Observer A must not treat a PID as a durable identity. The SCM-reported PID must correspond to the same live service instance for the complete probe window. The Service Probe's self-reported creation FILETIME is recorded and associated with the SCM PID. If the service restarts, exits, changes PID, or the identity binding becomes ambiguous during the probe, stop and classify INCONCLUSIVE.

## 7. Process Object DACL and Service Object DACL

These are separate security descriptors and must never be conflated.

### 7.1 Process Object DACL — primary descriptor

The Service Probe reads its own Process Object security descriptor through `GetSecurityInfo`. This is the descriptor relevant to the access check for Observer A's `OpenProcess` request, subject to the actual token and Windows access-check behavior.

The descriptor must be captured before or during the same stable service instance as the Observer probes. If it cannot be read or reliably bound to the target process instance, the primary result is INCONCLUSIVE.

### 7.2 Service Object DACL — supplementary descriptor

The Service Object DACL controls access to the SCM service object; it is not the Process Object DACL.

The experiment should separately record the Service Object security descriptor when it can be queried with the available service-object rights. The exact query path and required rights must be documented in the implementation report.

Failure to read the Service Object DACL does not by itself change the primary `OpenProcess` outcome, but it must be reported as unavailable. It must not be substituted for the Process Object DACL or used to infer the Process Object's access policy.

## 8. Report transport — unresolved implementation prerequisite

The Service Probe must communicate its self-reported PID, creation FILETIME, token identities, and Process Object DACL to the evidence collector. The transport is not frozen by this contract.

Before implementation, a separate design note must choose and specify a bounded transport (for example, a narrowly ACLed named pipe or a dedicated report file), including:

- object name/path and namespace;
- exact owner and DACL;
- which identity can create, write, and read;
- how the report is bound to the exact service instance;
- how partial, stale, replayed, or replaced reports are rejected; and
- how transport handles and artifacts are accounted for.

The transport's own ACL is an independent security boundary. A successful transport operation does not prove anything about the Process Object DACL. If a safe, bounded transport cannot be specified without introducing unapproved system ACL changes, stop; do not improvise a channel during implementation.

## 9. Classification

### PASS — limited observation

Classify PASS only when all required identities, token properties, process identity, Process Object DACL evidence, and test preconditions are verified, and the primary call:

`OpenProcess(PROCESS_DUP_HANDLE, FALSE, service_pid)`

fails specifically with `ERROR_ACCESS_DENIED`.

PASS means only that this exact Observer A token could not obtain the requested right against this exact service process on this exact host/configuration during this test.

### FAIL

Classify FAIL if Observer A successfully obtains a process handle with the requested `PROCESS_DUP_HANDLE` right.

A successful primary call is sufficient for FAIL; no `DuplicateHandle` operation is performed.

### INCONCLUSIVE

Classify INCONCLUSIVE for any of the following:

- an error other than `ERROR_ACCESS_DENIED` on the primary call;
- Observer A is elevated or has `SeDebugPrivilege` enabled;
- service account, Service SID, or Service SID type cannot be verified;
- PID/creation-time binding is missing, stale, or ambiguous;
- Process Object DACL cannot be read or is incomplete;
- the service restarts or exits during the probe;
- report transport integrity cannot be established;
- wrong OS build or architecture;
- unexpected API result, incomplete evidence, or unexplained mismatch.

Comparator results do not override the primary classification. They are diagnostic evidence only.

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

PROCESS_DACL_READ_RESULT=
PROCESS_DACL_OWNER=
PROCESS_DACL_PRESENT=
PROCESS_DACL_PROTECTED=
PROCESS_DACL_ACE_COUNT=
PROCESS_DACL_ACE_DETAILS=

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
