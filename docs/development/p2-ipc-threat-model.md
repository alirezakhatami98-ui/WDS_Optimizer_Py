# P2 — IPC Threat Model and Client Authorization

**Status:** T8.2-A decisions accepted; implementation and native verification not started  
**Date:** 2026-12-08  
**Branch:** `work/p2-windows-sandbox`  
**Related contract:** `p2-sandbox-service-contract.md`

## 1. Purpose and scope

This document analyzes the trust boundary between the WDS Host and the proposed privileged Windows Sandbox Service.

It does not implement IPC, create a Service, change Windows security settings, or authorize privileged operations. It records platform facts, threat scenarios, design constraints, and a proposed authorization model for review.

The central question is whether the Service can distinguish the genuine WDS Host executable from an arbitrary process running under the same interactive Windows account.

## 2. Security conclusion

A Named Pipe DACL that grants access to the interactive user's SID, together with a successful Windows token check for that SID, authenticates the **Windows user/security context**. It does not, by itself, authenticate the specific WDS Host executable.

An arbitrary process running with the same user's access token may satisfy the same user-SID, logon-session, and usually integrity-level checks. Therefore:

- Do not describe a user-SID check as proof that the client is WDS Host.
- Do not treat a pipe name, client PID, executable path, process command line, or client-supplied identity string as an authentication credential.
- Do not rely on a client-held secret protected only for the same interactive user as a strong boundary against hostile processes running as that user.
- Do not make privileged Service operations safe only on the assumption that the caller is the genuine Host binary.

**Proposed security posture:** authorize a bounded local interactive-user client to request only narrowly defined sandbox operations. Design the Service so that even a hostile same-user client cannot obtain Service privileges, arbitrary filesystem access, arbitrary process execution, or authority over resources outside the Service's fixed per-run policy. This is authorization of a constrained user-session capability, not cryptographic proof of the Host executable.

If product requirements later demand that the Service prove the caller is the exact genuine Host binary even against hostile same-user processes, this design is insufficient by itself. That requirement would need a separate, stronger trust boundary and a new feasibility/security review.

## 3. Threat actors and assumptions

### 3.1 In scope

- An unrelated unprivileged process running under the same interactive Windows account as WDS.
- A process in the same interactive logon session that attempts to connect to the management pipe.
- A Worker attempting to connect to the management pipe.
- A remote/network client attempting to connect to a supposedly local-only pipe.
- A client sending malformed, oversized, truncated, replayed, duplicated, stale, or unauthorized requests.
- A client attempting to confuse the Service with caller-supplied PIDs, SIDs, paths, executable names, resource IDs, or state values.
- A client attempting to exhaust Service threads, pipe instances, buffers, run slots, disk capacity, or provisioning operations.

### 3.2 Existing product threat boundary

The P2 threat checklist states that WDS must protect its trusted Host components, internal assets, authoritative evaluation path, and private state belonging to other runs. It does not promise to protect every personal file or resource belonging to the interactive OS user from code that the user knowingly chooses to run. The user is not assumed to have administrator privileges during ordinary execution.

This IPC analysis must not silently expand that boundary into a claim that Windows can distinguish all hostile same-user processes from the WDS Host. It must, however, prevent the privileged Service from becoming a route by which such a process gains Service-level authority.

### 3.3 Out of scope for this analysis

- A local administrator deliberately reconfiguring or bypassing the Service, OS ACLs, or sandbox.
- Kernel compromise or a malicious/compromised Windows kernel.
- A malicious administrator or installer replacing trusted WDS binaries or Service configuration.
- Full protection of all interactive-user personal data from arbitrary code the user intentionally runs.

## 4. Relevant Windows platform facts

### 4.1 Named Pipe access control

Windows Named Pipes support an explicit security descriptor at creation. The default security descriptor is not sufficiently restrictive for this design: Microsoft documents that it grants full control to LocalSystem, Administrators, and Creator Owner, and read access to Everyone and Anonymous. Therefore the Service must always create its pipe with an explicit, reviewed security descriptor; it must never rely on the default DACL.

Microsoft also documents that Named Pipes may be used remotely. For a local-only endpoint, the design must reject remote clients explicitly. The candidate implementation should use `PIPE_REJECT_REMOTE_CLIENTS` and an explicit DACL that does not grant network/remote access; the defense-in-depth combination must be verified on supported Windows versions.

### 4.2 Client impersonation and failure handling

A Named Pipe server can call `ImpersonateNamedPipeClient` to obtain the security context associated with the client message. The Service may use this to inspect the connecting client's token and authorize the user/session context.

A critical Microsoft-documented failure case: if `ImpersonateNamedPipeClient` fails, the client has not been impersonated. Subsequent code would otherwise continue under the Service's own process identity. Therefore **any impersonation failure must immediately reject the request**. No privileged action may run after an impersonation failure.

If impersonation succeeds, the Service must inspect only the required token information, complete authorization, and reliably revert to its own identity in a guaranteed cleanup path. It must not execute privileged resource operations while accidentally remaining under a client impersonation token.

The exact impersonation level and client-side Quality of Service flags remain to be specified in T8.2-B and tested. The Service must request no delegation to remote systems.

### 4.3 Token information

Windows exposes token information including user SID, groups, privileges, session ID, integrity level, logon SID, AppContainer status, and capabilities. These fields can help determine whether a caller belongs to an allowed interactive session and whether the caller is an AppContainer Worker.

These fields do not prove that the caller is the WDS Host executable. In particular, same-user processes can share the user SID and logon SID.

### 4.4 Client PID

Windows can report the client PID associated with a Named Pipe instance. This may be useful for diagnostics, rate limiting, and correlation. A PID is not an authentication credential and must not independently authorize privileged operations. Any diagnostic process inspection must account for PID reuse and races.

## 5. Threat scenarios and required controls

| ID | Scenario | Required design response |
|---|---|---|
| IPC-A1 | Same-user process connects to the pipe | Treat it as a user-session client, not as proven WDS Host; expose only bounded safe operations |
| IPC-A2 | Worker connects to management pipe | Deny at DACL and verify Worker token cannot open it |
| IPC-A3 | Remote client connects | Reject remote clients at pipe creation and verify network access is denied |
| IPC-A4 | Anonymous/Everyone client connects | Explicit DACL; never rely on default pipe security |
| IPC-A5 | Impersonation fails | Reject request; perform no privileged action |
| IPC-A6 | Service forgets to revert impersonation | Use a tightly scoped authorization routine with guaranteed revert; no privileged work under client context |
| IPC-A7 | Client spoofs PID/SID/path/command line in message | Ignore caller-supplied identity claims; derive identity from the OS pipe/token |
| IPC-A8 | Client supplies arbitrary paths, SIDs, commands, or executable names | Do not expose such fields or operations in the protocol |
| IPC-A9 | Client floods connections or provisions many runs | Bound pipe instances, message sizes, concurrent requests, per-session run count, aggregate capacity, and request rates |
| IPC-A10 | Client replays or duplicates a request | Protocol-level request IDs, state checks, idempotency, and replay handling in T8.2-C |
| IPC-A11 | Client sends malformed or oversized data | Strict framing, bounded buffers, schema allowlists, early rejection, and no unbounded allocation |
| IPC-A12 | Client attempts to create a pipe first and impersonate the Service | Service must create/own its endpoint securely; verify server PID/session where applicable and test pipe-name squatting/race scenarios |

## 6. Proposed client authorization model

The following is a proposal, not yet an accepted implementation decision.

### 6.1 Authenticate a user session, not a Host image

The Service should authorize a client only if OS-derived token inspection proves that it belongs to an allowed interactive user/session under the product's installation policy.

Candidate checks include:

- Expected interactive user SID, obtained from the Service's trusted installation/session policy rather than copied from the request.
- Expected logon SID or interactive logon session, where applicable.
- Expected Windows session ID.
- Caller is not LocalSystem, an unexpected service identity, or an AppContainer Worker.
- Caller token and integrity properties meet the explicitly approved policy.
- Connection is local and not remote.

The exact checks, multi-user behavior, fast-user-switching behavior, RDP behavior, and session-change handling remain unresolved.

These checks establish an allowed user/session context. They do **not** establish that the caller is the genuine WDS Host executable.

### 6.2 Constrain the Service so caller authenticity is not a security dependency

The Service must be safe even if any process in the authorized user session can invoke its public IPC operations.

In particular:

- Every operation is fixed and narrow; there is no generic command, path, process, account, ACL, quota, or Volume API.
- Resource IDs are unpredictable Service-generated identifiers looked up in Service-owned state.
- All executable paths, account names, resource roots, AppContainer configuration, Job limits, and quota policy are Service-owned constants or validated product policy.
- Host/client input cannot choose a SID, token, process image, command line, mount point, filesystem path, or security descriptor.
- A caller can affect only its own bounded runs; it cannot query, cancel, inspect, or release another user's or another run's private resources.
- The Service imposes strict per-session and aggregate concurrency/resource limits.
- A caller cannot cause the Service to access arbitrary files using its privileged identity.
- A caller cannot receive a privileged token, handle, credential, or unrestricted capability.
- The Worker remains restricted independently of which same-user process requested the run.

A hostile same-user process may still be able to request a sandboxed run and consume a bounded amount of the user's WDS allocation. This is an availability/policy issue to control with rate and capacity limits; it must not become a privilege-escalation path.

### 6.3 User consent boundary

The Host's plugin consent UI remains an application-level consent mechanism. A user-SID check at the Service cannot prove that the genuine Host displayed a consent dialog or that the user clicked Accept.

Therefore the Service must not treat a caller assertion such as `consent=true` as OS-authenticated proof of user consent. Before implementation, the product must decide whether consent is enforced exclusively by the Host UX under the existing threat model, or whether a separate OS-backed consent mechanism is required. No claim that the Service independently verifies user consent is permitted without such a mechanism.

The Service must still enforce the sandbox regardless of consent state. Consent never substitutes for OS isolation.

## 7. Candidate Named Pipe security requirements

The following are proposed implementation requirements for review:

1. Create the pipe with a non-default, explicit security descriptor.
2. Allow only the Service itself and the explicitly authorized interactive user/session principal(s) required by the product design.
3. Do not grant access to Everyone, Anonymous, broad application package groups, or Worker identities.
4. Reject remote clients using the appropriate Named Pipe creation mode and verify the resulting behavior.
5. Use a fixed product-owned pipe name and secure first-instance creation; test pipe-name squatting and pre-creation races.
6. Limit the number of pipe instances and concurrent connections.
7. Use message framing with strict maximum request and response sizes.
8. Require client token inspection for every new connection; do not rely solely on a successful DACL access check.
9. Treat PID as diagnostic/correlation data only.
10. Reject all requests if client-token inspection, impersonation, session validation, or authorization fails.
11. Keep privileged operations outside the client impersonation scope. Always revert to the Service identity before dispatching a validated operation, and verify cleanup behavior.
12. Never pass the management pipe handle to a Worker or inherit it into a child process.

The precise DACL SDDL, access masks, logon-SID handling, integrity policy, and whether a separate per-session pipe endpoint is needed are not yet selected.

## 8. Rejected or insufficient authentication ideas

| Idea | Why insufficient as the sole control |
|---|---|
| User SID only | Other processes under the same account share it |
| Logon SID only | Other processes in the same logon session can share it |
| Session ID only | Identifies a Windows session, not a particular executable |
| Pipe name secrecy | Names can be discovered or guessed; not an authentication factor |
| Client PID supplied in the message | Entirely caller-controlled |
| OS-reported client PID | Useful for correlation, but not a durable process identity or authorization credential |
| Executable path or command line | Can be spoofed in a message; path inspection is subject to races and replacement issues |
| Same-user DPAPI secret | Same-user processes may be able to use the same user protection context; not a robust same-user isolation boundary |
| Host-provided `consent=true` | Does not prove a trusted UI interaction |
| Successful pipe connection | Proves only that the DACL permitted the connection |

Code-signature or binary-image verification may be evaluated as defense in depth, but must not be presented as a complete same-user security boundary without a separate threat analysis covering process handles, injection, replacement, TOCTOU, and trust in the installation/update mechanism.

## 9. T8.2-A accepted decisions

**Accepted by the user — 2026-12-08.** The following eight decisions are now binding design constraints for subsequent T8.2 work and implementation, unless explicitly revisited:

| ID | Proposed decision |
|---|---|
| IPC-A-01 | **ACCEPTED** — The Service authenticates an allowed interactive Windows user/session, not the exact WDS Host executable. |
| IPC-A-02 | **ACCEPTED** — The Service API is designed to remain safe if any process in that authorized session invokes it. |
| IPC-A-03 | **ACCEPTED** — A same-user process may request only its own strictly bounded sandboxed runs; rate and aggregate limits prevent unbounded resource exhaustion. |
| IPC-A-04 | **ACCEPTED** — Named Pipe uses explicit DACL, rejects remote clients, rejects Worker/AppContainer clients, and never relies on default DACL. |
| IPC-A-05 | **ACCEPTED** — Client identity is derived from the pipe connection and OS token; caller-supplied identity fields are never trusted. |
| IPC-A-06 | **ACCEPTED** — Impersonation or token-inspection failure rejects the request; privileged work never proceeds on failure. |
| IPC-A-07 | **ACCEPTED** — Host UI consent is not treated as independently authenticated by the Service; the consent trust boundary must be documented separately. |
| IPC-A-08 | **ACCEPTED** — Client PID and executable verification are diagnostics/defense in depth only, not the authorization root. |

### 9.1 Decision implications

- The Service is a constrained broker for the authorized interactive user/session; it is not an authenticated oracle for the WDS Host binary.
- The Service must remain safe if another process in that same user/session invokes its IPC interface.
- User-session authorization does not prove that the WDS consent UI was displayed or accepted. The Service must not claim to verify that interaction.
- Same-user callers may consume only their own bounded run allocation, subject to strict per-session and aggregate caps. They cannot select arbitrary executables, commands, paths, SIDs, ACLs, volumes, or privileged handles.
- These decisions do not relax any Worker isolation, hard-quota, storage-coverage, lifecycle, or fail-closed requirement.
- Acceptance of this model is not evidence that the Named Pipe design is implemented, that any native test passed, or that the Service/Worker may be activated.

## 10. Acceptance tests required before IPC implementation is accepted

1. **Allowed interactive client:** expected user/session can connect and invoke only the approved bounded operations.
2. **Same-user non-Host process:** a separate process under the same account can connect if allowed by the session DACL, but cannot obtain privileged handles, choose arbitrary resources, execute commands, access another run, or exceed service-enforced limits.
3. **Worker denial:** Worker token cannot connect to or read/write the management pipe.
4. **Remote denial:** remote pipe connection is rejected.
5. **Anonymous/broad principal denial:** anonymous and unapproved principals cannot connect.
6. **Impersonation failure:** injected/native failure causes immediate rejection and no privileged side effect.
7. **Token spoofing:** caller-supplied SID/PID/session/path values have no authorization effect.
8. **Pipe squatting:** pre-created or maliciously substituted pipe endpoint is detected or cannot cause Host to send sensitive data to an untrusted server.
9. **Flood/resource exhaustion:** connection, buffer, request, and run limits remain effective under concurrent hostile clients.
10. **Consent boundary:** a caller cannot cause the Service to claim that OS-verified Host consent occurred merely by sending a boolean or copied UI state.

No acceptance test has been run. This document is analysis and proposal only.

## 11. References

- Microsoft Learn — [Named Pipes](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipes)
- Microsoft Learn — [Named Pipe Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
- Microsoft Learn — [CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew)
- Microsoft Learn — [Impersonating a Named Pipe Client](https://learn.microsoft.com/en-us/windows/win32/ipc/impersonating-a-named-pipe-client)
- Microsoft Learn — [ImpersonateNamedPipeClient](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-impersonatenamedpipeclient)
- Microsoft Learn — [GetNamedPipeClientProcessId](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getnamedpipeclientprocessid)
- Microsoft Learn — [TOKEN_INFORMATION_CLASS](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ne-winnt-token_information_class)

