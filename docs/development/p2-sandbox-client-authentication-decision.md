# P2 — Service Client Authentication Decision

**Status:** Architecture decision accepted for the current threat model; native implementation and verification remain NOT STARTED  
**Date:** 2026-12-17  
**Branch:** `work/p2-windows-sandbox`  
**Related:** `p2-ipc-threat-model.md`, `p2-sandbox-service-ipc-contract.md`, `p2-sandbox-create-run-preparation-contract.md`, `p2-native-evidence-provider-trust-boundary-review.md`

## 1. Decision

The Service authenticates and authorizes a bounded local Windows user/logon-session client. It does **not** claim to cryptographically identify the exact WDS Host executable against another process running with the same user's security context.

This selects the threat posture already recorded in the IPC threat model (T8.2-A): a hostile same-user process may be able to request work for its own user/session, but the Service must remain a constrained broker and must not grant that process Service privileges, arbitrary filesystem/process authority, control over another owner's Runs, or the ability to escape the fixed per-Run sandbox policy.

The requirement to distinguish the genuine Host binary from a hostile process under the same user is explicitly **not** part of the current security claim. If product requirements later require that stronger property, implementation must stop for a separate trust-boundary and feasibility review; a PID, path, command line, signature check alone, user-scoped DPAPI secret, or client-held nonce is not accepted as a sufficient substitute.

## 2. Authentication is not authorization

The future Service transport must independently enforce:
- a Service-created local-only Named Pipe with an explicit reviewed DACL and remote-client rejection;
- successful client-token impersonation and inspection, with immediate rejection on any failure and guaranteed revert before privileged Service work;
- the intended interactive user and logon-session binding, with session lifetime/reconnect/replay policy;
- rejection of Worker/AppContainer clients and any client outside the approved local session policy;
- a Service-issued connection identity only after authentication succeeds.

OS-reported client PID may be retained for diagnostics and race analysis, but it is not the authorization root. A user SID/logon SID authenticates the Windows security context, not the Host image.

The Service must authorize every operation separately. Run ownership is bound to the authenticated user/session owner derived by Service code, never to a caller-supplied owner string. Status queries must not enumerate another owner's Runs. Per-user/session and machine-wide rate, concurrency, storage, and capacity limits must be enforced by the Service itself.

## 3. Consent and source custody

Host UI consent remains a Host UX/product boundary; it is not independently authenticated by the Service under this threat model. The Service must not treat a request field such as `consent=true`, a Host-provided PID, or a client assertion as OS proof of user consent.

Because another process in the same session may invoke the Service, the Service must treat all client-supplied algorithm source and metadata as untrusted. A future ingress design must accept only bounded content or a narrowly defined source-transfer protocol, copy it into Service-controlled immutable storage, calculate and verify its digest itself, and bind the resulting snapshot to the authenticated owner and Run. It must not accept arbitrary client filesystem paths, import paths, executable names, or mutable source references. The exact ingress limits, retention, privacy, and consent UX policy remain open design items.

If the product instead requires that only the genuine Host UI can initiate a Run or that Service independently prove a consent click, the selected same-user threat model does not satisfy that requirement. Do not silently claim that it does.

## 4. Native verification gates

This decision is architectural only. Before a production Service accepts requests, target-Windows evidence is required for:
- protected Service identity, executable/dependency integrity, least-privilege token, and private data ACLs;
- Named Pipe creation DACL, local-only behavior, token impersonation, session binding, remote rejection, Worker/AppContainer rejection, and guaranteed revert;
- same-user non-Host client adversarial behavior, proving it receives only the same constrained per-session capability and cannot cross owner/resource boundaries;
- Service-side per-session and aggregate quotas/rate limits;
- protected immutable source ingress and digest verification;
- restart, reconnect, replay, and Service-instance binding.

No native Service, pipe, account, ACL, quota, workspace, or Worker operation is created or authorized by this document.

## 5. Required wording changes

Use **authenticated user/session client** or **authorized session owner** for the selected trust boundary. Do not use **authenticated Host identity** or **genuine Host authentication** as a release gate unless explicitly discussing the rejected stronger requirement. Keep native evidence-provider authenticity separate: an authenticated session client does not authenticate native resource observations, and valid native evidence does not authenticate the requesting client.

## 6. Acceptance

The decision is accepted as the current design posture because it matches the previously accepted IPC threat model. Implementation remains blocked on the native gates above, immutable source ingress, hard storage enforcement, Service deployment protection, authenticated native evidence, and all other CreateRun preparation requirements.
