# M3.2b — Native Handle-Bound ACL Lease Design

**Date:** 2026-12-20  
**Branch:** `work/p2-windows-sandbox`  
**Status:** Design recorded; pure lease/rollback coordinator and bounded raw-DACL Win32 read/write adapter added. A validated persistent-handle path opener, injected/native regression, and Windows disposable-NTFS probe remain pending.  
**Prerequisites:** M3.1 path policy/inventory and M3.2a pure ACE plan.

## 1. Decision

Do not extend the read-only path inventory or the existing descriptor snapshot reader into an ACL mutation owner. Add a separate native ACL lease whose lifetime spans validation, application, read-back, Worker execution, confirmed process exit, and restoration.

The lease is a Host-owned resource. It is not a Worker capability and is never exposed through plugin API or IPC.

## 2. Findings from the source audit

- `windows_acl.py` opens each path component with `OPEN_REPARSE_POINT`, inspects it, and closes the handle. Its access mask is read-only (`READ_CONTROL | FILE_READ_ATTRIBUTES`). It is suitable for inventory, not mutation.
- `worker_file_access_inventory.py` stores path and file identity metadata only; it deliberately does not retain native handles. An inventory entry is not a mutation lease.
- `service_win32_security_descriptor_api.py` obtains a descriptor with `GetSecurityInfo`, parses bounded ACE metadata, and frees the descriptor. Its `SecurityDescriptorSnapshot` does not retain the raw ACL bytes, so it cannot be used to reconstruct an arbitrary pre-existing DACL without losing opaque ACE data.
- `service_win32_token_identity_api.py` currently reads only token owner and logon SID. It does not establish `TokenIsAppContainer`, exact package SID, capability list, restricted SID set, integrity level, or privilege policy.
- `worker_file_access_acl_policy.py` correctly supplies a pure, immutable allowlist plan, but no native code consumes it yet.

## 3. Native lease contract

A lease implementation must satisfy all of the following before it can be used by product composition:

1. Open each mutation target once through a validated native handle. The handle must request only the rights required for identity inspection, DACL read, and DACL update. The handle remains owned until restoration or quarantine.
2. Validate every path component without following reparse points. Confirm final path, object type, NTFS volume, volume serial, file ID, link count, and expected directory/file role on the same target handle used for the DACL operation.
3. Reject device/UNC/extended paths, alternate data streams, reparse points, volume crossings, unsupported filesystems, hard-linked file targets, missing/null DACLs, and duplicate object identities.
4. Capture the original DACL as its bounded raw byte representation plus descriptor control state. Do not rebuild it from `AceSnapshot` objects. Preserve all pre-existing ACE bytes, ACE order, ACL revision, owner, and DACL protected/unprotected state.
5. Add only the three exact ACEs from the pure policy plan for the exact fresh AppContainer package SID. Do not grant broad AppContainer groups, `Everyone`, `Users`, or `Authenticated Users`.
6. Apply the descriptor only to the already-open target handle. Read the DACL back from that same handle and verify the exact original ACE byte sequence remains present and the requested ACEs are present with exact masks and flags.
7. Record the target volume/file identity, original raw DACL/control state, applied raw DACL/control fingerprint, AppContainer SID, and lease state in an immutable recovery record. Never store plugin-controlled data in this record.
8. Keep the lease and native handles alive until the process supervisor confirms process termination (not merely that a termination request was issued).
9. Before restoration, re-read the current DACL from the same handle. Restore only if the current descriptor still matches the descriptor installed by this lease. If it differs, do not overwrite it; transition to quarantine and retain the recovery record.
10. Restore the exact original DACL and protection state, read it back, verify exact equality, then close handles. Any failure remains visible and retryable; it must not be reported as a successful cleanup.
11. If application of a later target fails, roll back already-applied targets in reverse order. If any rollback cannot be verified, quarantine the complete lease and prevent process resume.
12. The launcher must remain suspended until every target has passed apply/read-back verification and the independent workspace-quota gate is satisfied. There is no in-process fallback.

## 4. Important concurrency limitation

Windows `SetSecurityInfo` does not provide a compare-and-swap operation for DACL updates. A read/compare followed by a write therefore cannot mathematically exclude a privileged external writer racing between those calls.

The implementation must:
- minimize the compare/write window;
- use one persistent validated handle per target;
- serialize this application's own ACL lease operations;
- verify the applied descriptor immediately after mutation and again before restoration;
- refuse restoration on any detected divergence;
- document that local administrators, kernel compromise, and a hostile device owner are outside the product threat model.

Do not claim that a user-mode mutex makes external ACL writers impossible. If the required threat model is later expanded to include a concurrent privileged writer, this mutation strategy is insufficient and must be replaced rather than weakened.

## 5. Native API separation

Keep three layers separate:

- **Path/object opener:** owns the native handle and validates final path, volume/file identity, object type, and reparse status.
- **Descriptor codec/mutator:** captures raw descriptor/DACL bytes, appends the reviewed ACE encoding without dropping opaque ACEs, applies DACL/protection flags, and reads back exact state.
- **Lease coordinator:** owns multiple targets, records state transitions, performs rollback, waits for confirmed process exit, restores in reverse order, and quarantines any ambiguous state.

The existing read-only inventory and descriptor snapshot APIs remain useful for diagnostics and independent verification. They must not be repurposed as the lease's ownership mechanism.

## 6. Test strategy

### Pure and injected tests

- raw DACL capture and byte-for-byte preservation of allow, deny, audit, object-specific, callback, and unknown ACE payloads;
- ACL size/count arithmetic, alignment, revision bounds, and malformed/truncated descriptor rejection;
- exact package SID/mask/flags insertion and no broad trustees;
- preservation of DACL protected/unprotected state and unrelated descriptor control bits;
- apply/read-back mismatch, API failure, partial output allocation, and cleanup failure;
- reverse-order rollback after a later target fails;
- no restoration before confirmed process exit;
- no restoration when current DACL differs from the applied fingerprint;
- successful exact restore and idempotent retry;
- quarantine and retained recovery data when restore is incomplete;
- handle closure only after verified restore or explicit quarantine ownership transfer.

### Native Windows probe

Run only against a newly-created disposable NTFS temporary tree owned by the probe. Never change ACLs on the repository, project directory, installed application, user profile, or actual Worker bundle during the mutation probe.

The probe must create a temporary runtime directory, workspace directory, and protected canary; apply a fresh AppContainer SID's plan; read back every descriptor; exercise rollback; and verify exact original DACL restoration. Actual AppContainer access-denial/access-grant tests are a later M3.4 gate and must use fixed trusted probe code only.

## 7. Implementation progress

The first implementation slice now exists:

- `worker_file_access_acl_lease.py` contains bounded raw-ACL validation, exact AppContainer SID encoding, append-only ACE construction that preserves every existing ACE byte and order, target identity checks, an injected lease coordinator, reverse-order rollback, process-exit gating, divergence detection, and quarantine records.
- `service_win32_raw_dacl_api.py` contains an injected Win32 adapter that reads the occupied raw DACL bytes from an already-open file handle and applies only DACL/protection changes through `SetSecurityInfo`. It validates native ACL size/count metadata and frees returned descriptors and SID strings.
- The Win32 adapter deliberately does not open paths. It cannot yet be used by product code because the validated persistent-handle opener is not implemented.
- The lease coordinator's backend contract requires all reads and writes to use the same persistent handle. A fake backend proves state-machine behavior only; it is not evidence of native Windows ACL behavior.
- The adapter normalizes unused ACL capacity to `AclBytesInUse`; unused free capacity is not replayed. All occupied ACE bytes, including opaque/unknown ACEs, are retained. The complete original occupied DACL and descriptor control state are retained for restoration.

**Important remaining gate:** implement a Windows target opener that validates each path component and retains the required handles, confirms final path/object type/volume/file identity and NTFS semantics, and supplies the exact same target handle to this adapter for capture, mutation, read-back, and restore. Do not connect the adapter to the current path inventory by reopening a path after inspection.

## 8. Exit criteria for M3.2b

M3.2b is not complete until:
- injected tests cover preservation, mutation, read-back, rollback, concurrency divergence, quarantine, and confirmed-exit ordering;
- the opt-in native Windows probe passes on disposable NTFS objects;
- no test mutates real project or installation ACLs;
- source and docs clearly state the external privileged-writer limitation;
- the lease cannot be called by user plugin code and is not wired to Worker resume until M3.3–M3.6 gates are complete.

No user plugin execution is enabled by this milestone.
