# M3 — Protected-File Access Policy and Native Verification Design

**Date:** 2026-12-20  
**Branch:** `work/p2-windows-sandbox`  
**Status:** M3.1 path classification and handle-backed inventory are implemented; focused policy/inventory/ACL tests were user-verified (51 passed), and the inventory modules passed local py_compile. M3.2 now has a pure least-privilege ACE plan; native handle-bound ACL mutation, read-back, ownership/restore, token inspection, and AppContainer access probes remain pending.
**Scope authority:** `desktop-worker-minimum-scope-rebaseline-2026-12-20.md`  
**Prerequisite evidence:** M1 legacy Host plugin execution disabled; M2 curated Worker bundle built and native suspended AppContainer launch verified.  
**Security rule:** No user plugin is imported or executed during M3.

## 1. Objective

M3 establishes an operating-system-enforced filesystem boundary for the exact AppContainer identity used by one Worker run.

The required result is not merely that the Host can create an AppContainer profile, inspect a path, or read a security descriptor. A fixed, repository-authored probe running under the actual Worker token must demonstrate all of the following before M3 can exit:

1. It can load the pinned CPython runtime and the curated runtime dependencies.
2. It can read only the explicitly approved runtime and input paths needed by the probe.
3. It can create, read, modify, and remove files inside its per-run workspace.
4. It cannot read representative protected WDS Host installation files.
5. It cannot write to representative locations outside the approved workspace.
6. It has no inherited Host handles other than a future, explicitly reviewed IPC allowlist. M3 currently expects **zero inherited handles**.
7. The Host can read back and validate the effective filesystem security descriptors after policy application.
8. Any setup, verification, rollback, or cleanup failure prevents product Worker activation and is surfaced as an incomplete/quarantined security setup rather than silently bypassed.

The M3 probe is fixed trusted code. It is not a user algorithm, plugin, or general-purpose command facility. Passing this probe does not authorize plugin execution; that remains gated by M4 and later release criteria.

## 2. Existing implementation audit

The following components already exist on `work/p2-windows-sandbox`:

| Component | Existing behavior | M3 disposition |
|---|---|---|
| `windows_appcontainer.py` | Creates a fresh, capability-free AppContainer profile/SID and owns its cleanup. It does not configure filesystem ACLs. | Reuse profile ownership; extend only if lifecycle coordination requires it. |
| `windows_process.py` | Creates a suspended AppContainer process, configures and verifies its Job Object, supplies a restricted environment, and uses no inherited handles when IPC is absent. | Reuse the suspended-launch backend. Do not add a resume bypass. |
| `worker_bundle.py` | Resolves the fixed runtime bundle and constructs the suspended Worker using the two runtime directories and a per-run workspace. | Keep the fixed layout; route launch through the M3 policy owner before process creation. |
| `windows_acl.py` | Read-only path inspection: local absolute path checks, component-by-component handle opens, reparse-point rejection, NTFS/persistent-ACL checks, volume consistency, and basic DACL metadata. | Reuse path-hardening concepts; it does not mutate ACLs or prove access. |
| `service_win32_security_descriptor_api.py` | Reads owner/DACL from an already-open file or kernel handle, parses bounded ACE data, and provides an exact allow-list verifier. | Reuse only after a focused audit. Its current exact verifier is designed for protected non-inherited allow lists and is not by itself a complete AppContainer policy engine. |
| `service_win32_token_identity_api.py` | Reads the current process token owner and logon SID. | Does not yet prove AppContainer token state, package SID, restricted SIDs, capabilities, or privilege policy. Add a dedicated, bounded token-inspection contract for the M3 probe. |

### Confirmed gaps

- There is no production filesystem ACL mutation API in the reviewed Worker path.
- The current path inspector is explicitly read-only.
- No current M3 component grants the exact per-run AppContainer SID read/execute access to the curated runtime.
- No current M3 component grants workspace-only write access.
- No fixed probe currently demonstrates runtime reads and protected-file denial from inside the AppContainer process.
- The existing native M2 probe intentionally closes the process while still suspended; it does not test filesystem access.
- The current Worker launcher does not inherit IPC handles when no IPC endpoints are supplied. M3 must preserve that zero-handle behavior.

The existence of these helpers is useful groundwork, not evidence that the file boundary already exists.

## 3. Security model

### 3.1 Identities

- **Host principal:** the interactive user running WDS Optimizer, plus the normal Windows system/administrator principals already required by the installation.
- **Worker principal:** the unique AppContainer SID created for one run. The profile is not reused between runs.
- **No capabilities:** the Worker receives no optional AppContainer capability SIDs unless a later, separately reviewed requirement demonstrates that one is essential. The current baseline remains capability-free.

The policy must be bound to the exact AppContainer SID from the newly created profile. It must not use a fixed, guessed, cached, or previously existing package SID.

### 3.2 Path classes

Every filesystem path used by the Worker must be assigned to exactly one trusted class before launch:

| Class | Required Worker access | Examples |
|---|---|---|
| Curated runtime | Read and execute only | `worker-python/`, `worker-runtime/`, pinned CPython and NumPy files |
| Per-run workspace | Minimum read/write/create/delete operations required by the fixed bootstrap and algorithm API | One fresh run directory |
| Explicit input | Read-only, only if M4 proves an input cannot be serialized through IPC | A narrowly scoped immutable input artifact |
| Protected Host installation | No Worker read or write | Host executable, Host Python package/source, private configuration, trusted state |
| Unrelated user data | No Worker read or write where the Windows AppContainer model permits | Documents, Desktop, unrelated project files |
| OS runtime | Only the standard Windows access required to start CPython and load its system dependencies | Windows system DLLs and APIs |

M3 should prefer serialized inputs over granting access to arbitrary project/network files. The initial policy should not introduce an explicit-input allowlist unless the fixed Worker bootstrap actually needs it.

### 3.3 Runtime and workspace layout

The runtime remains the two fixed sibling directories already validated by `worker_bundle.py`:

- `worker-python/`
- `worker-runtime/`

The workspace is a fresh, trusted Host-created directory for one run. It must not be selected by plugin input, must not be a reparse point, and must not escape its approved root.

The exact workspace placement must be finalized against the native AppContainer probe. The design must not assume that the Host user's TEMP directory is writable by the AppContainer. The current Worker environment sets TEMP/TMP to the configured workspace and LOCALAPPDATA to the OS-resolved AppContainer folder; both locations must be included in the access test. If the OS-managed AppContainer data folder is used, it must be treated as a distinct, explicit writable class and bounded separately by the later hard-quota release gate.

### 3.4 ACL policy

The implementation should add only the exact per-run AppContainer SID permissions required by the two approved classes:

- Runtime: read/execute; no write, delete, or permission-change rights.
- Workspace: only the minimum create/read/write/rename/delete rights needed by the fixed Worker contract.
- Parent directories: only the traversal rights needed to reach an approved child; do not grant directory listing or broad read access merely to make path traversal work.
- Protected Host paths: no AppContainer package SID or broad AppContainer-group grant that permits the Worker to read them.
- Unrelated user data: no additional grants.

Do not replace an installation tree's entire DACL with a simplistic two-entry descriptor. Preserve the existing Host/system access policy and add only narrowly scoped Worker ACEs. Do not grant `Everyone`, `Users`, `Authenticated Users`, `ALL APPLICATION PACKAGES`, or `ALL RESTRICTED APPLICATION PACKAGES` access as a shortcut.

The final implementation must account for inherited ACEs and AppContainer restricted-token access checks. A deny/allow conclusion must not be inferred from a textual ACL listing alone. The real in-container file-open result is authoritative evidence for the tested path.

### 3.5 Temporary ACE ownership and rollback

Because the AppContainer SID is unique per run, any ACL entries added for that SID are temporary resources. M3 must introduce an explicit policy owner that:

1. Captures the original security descriptor for every object it will change.
2. Applies only the reviewed ACE changes to already-open, validated filesystem objects.
3. Reads the resulting descriptor back from the same object handle.
4. Verifies that the resulting descriptor matches the requested policy.
5. Retains ownership of the original and applied descriptor state until the Worker has exited.
6. Restores the original descriptor after confirmed process exit.
7. Before restoring, verifies that the current descriptor still matches the descriptor installed by this owner. If another actor changed it, do not overwrite that concurrent change; quarantine the cleanup and retain a recovery record.
8. Rolls back all earlier ACL changes if a later setup step fails.
9. Never deletes the AppContainer profile while a Worker may still be running or while ACL cleanup ownership is unresolved.

The owner must be retryable and idempotent. Partial rollback must remain observable. A cleanup error must not be converted into a successful close.

### 3.6 Path and object identity

Reuse the existing path-inspection protections and strengthen them where required:

- local absolute drive paths only for the initial Windows target;
- reject UNC/device/extended-device paths and alternate data streams;
- open each component by handle and reject reparse points;
- verify final path, volume identity, file identity, expected object type, and NTFS persistent ACL support;
- reject hard-linked files in the protected allowlist where identity ambiguity would invalidate the policy;
- keep handles open across inspection and ACL mutation where possible, avoiding a check-then-reopen path substitution;
- never accept a plugin-provided path as an ACL target.

ACL operations should be performed against validated handles, not by trusting a path string after an earlier inspection.

### M3.1 implementation record (2026-12-20)

User-verified pure path-policy tests: `tests/test_algorithm_api_sandbox_worker_file_access_policy.py` — **23 passed in 0.44s**. The first implementation slice is therefore limited to canonical path syntax and overlap classification. A follow-on handle-backed inventory module and injected tests now connect those policy roots to the existing native path inspector; no native ACL mutation or AppContainer access conclusion is claimed from these tests.

### M3.2a implementation record — pure filesystem ACE plan (2026-12-20)

`worker_file_access_acl_policy.py` now defines immutable root, descendant-file, and descendant-directory ACE plans for the exact per-run AppContainer package SID. Separate object/container inheritance prevents workspace files from receiving FILE_EXECUTE and prevents runtime objects from receiving write rights. Workspace root rights are separated from descendant deletion rights so the Worker is not granted DELETE on the workspace root. The plan rejects non-AppContainer/broad trustees and does not include WRITE_DAC or WRITE_OWNER. Protected paths have no allow-plan. This is pure policy data only: it does not open handles, change a DACL, establish inheritance behavior on NTFS, or prove effective access. The native adapter must consume this plan only after opening and validating the target object, and must verify actual inherited access in the later AppContainer probe.

## 4. Required M3 implementation slices

### M3.1 — Trusted path inventory and policy model

Create immutable policy records for runtime roots, workspace root, protected Host roots, and any explicitly required inputs. Validate canonical paths and reject duplicate/overlapping roots. The pure `worker_file_access_policy.py` model now performs this syntax/relationship layer. The new `worker_file_access_inventory.py` composes that policy with `inspect_trusted_windows_path` to inspect runtime/workspace directories and protected file-or-directory roots through native handles, checking final-path identity and duplicate filesystem object IDs. The underlying inspector rejects reparse points, non-NTFS/non-persistent-ACL volumes, cross-volume parent traversal, null DACLs, and multiply-linked files. This inventory does not mutate ACLs or authorize access; its native path must still be verified on the supported Windows installation.

### M3.2 — Native ACL mutation and read-back

Implement a narrowly scoped Win32 adapter for reading and updating DACLs on already-open handles. It must have typed API signatures, bounded allocations, explicit ownership of native buffers, deterministic cleanup, and injected API seams for unit tests.

The policy layer must:
- preserve pre-existing Host/system ACEs;
- add only the exact AppContainer SID ACEs required for runtime/workspace access;
- reject unsupported or ambiguous ACL structures rather than normalizing them silently;
- read back the effective descriptor after every update;
- verify the expected trustee, mask, inheritance behavior, and owner;
- detect unexpected broad AppContainer-group access;
- capture and restore the original descriptor safely.

Do not reuse the existing Named Pipe DACL policy as a filesystem policy. File and directory access masks and inheritance semantics are different.

### M3.3 — AppContainer token inspection

Add a fixed, bounded token-inspection result sufficient to prove, from inside the probe process, that:
- `TokenIsAppContainer` is true;
- the AppContainer package SID equals the per-run profile SID expected by the Host;
- optional capabilities are empty;
- restricted SID and integrity-level state match the accepted policy;
- no unexpected privilege or identity expansion is present.

The probe must not print or persist raw user-identifying SIDs. It may report equality checks and non-sensitive policy facts.

### M3.4 — Fixed native access probe

Add a repository-authored probe mode that uses only fixed arguments and performs no user-plugin import. Launch it through the same AppContainer/Job process backend.

After the Host has applied and read back the ACL policy, the probe may be resumed solely to perform the following checks:

- import/load the pinned runtime and NumPy from the curated paths;
- read a Host-created runtime sentinel;
- create, read, modify, rename, and delete a file inside the approved workspace;
- fail if it can read a Host-created canary inside a protected WDS Host directory;
- fail if it can read a Host-created canary in a representative unrelated user-data directory;
- fail if it can create or modify a canary outside the approved workspace;
- report token identity checks and a bounded structured result to the Host.

Canaries must be created by the test harness in disposable directories and removed by the Host after the process has exited. Do not use real secrets or personal files as denial probes.

The probe must use a fixed, versioned schema and bounded output. It must not accept arbitrary file paths from a caller or from user code. A test failure is a security failure, not a reason to weaken the policy.

### M3.5 — Lifecycle, rollback, and failure injection

Test every boundary:
- ACL update fails before changing the descriptor;
- ACL update partially succeeds;
- read-back differs from requested policy;
- a later path fails after earlier paths were updated;
- Worker creation fails after ACL setup;
- Worker exits normally or abnormally;
- Worker termination cannot be confirmed;
- descriptor changed concurrently before restoration;
- restoration fails transiently and is retried;
- AppContainer profile deletion fails;
- repeated runs do not accumulate stale AppContainer ACEs.

The process must not be resumed if ACL application, read-back, token policy preparation, or required cleanup ownership is incomplete.

### M3.6 — Product composition and evidence

Only after the preceding slices pass should the product's suspended Worker construction path require the M3 policy owner. No optional/disabled gate, default-allow policy, or in-process fallback is acceptable.

Record the exact Windows edition/build, filesystem, installation layout, packaged/unpackaged runtime paths, AppContainer token facts, ACL snapshots (with sensitive SIDs redacted), probe outcomes, and cleanup outcomes.

## 5. Test strategy and evidence levels

| Level | Required evidence | What it does not prove |
|---|---|---|
| Pure policy tests | Path overlap, ACL merge/verification, mask validation, rollback state machine, token-result validation | Native Windows behavior |
| Injected Win32 tests | API signatures, native buffer ownership, failure cleanup, exact call order, no mutation on invalid input | Actual NTFS access checks |
| Native ACL tests | ACL application and read-back on disposable NTFS files/directories | AppContainer token access by itself |
| Native AppContainer probe | Actual runtime read, workspace write, protected-file denial, unrelated-user-data denial, token identity, zero inherited handles | Protection from local administrator/kernel compromise |
| Packaged probe | Same checks using the packaged Host/Worker runtime layout | Arbitrary plugin safety or release qualification |

All native probes must be opt-in and must operate only on disposable test directories. They must never modify the repository's real installation ACLs or a user's real Documents/Desktop folders.

## 6. M3 exit criteria

M3 is complete only when all of the following are true:

- The path inventory and policy are fixed and reviewed.
- Runtime and workspace ACLs are applied to the exact per-run AppContainer SID.
- Every changed descriptor is read back and verified.
- A real AppContainer process proves runtime readability and workspace write access.
- The same process proves denial of protected Host canaries and an unrelated-user-data canary.
- The token probe confirms the expected AppContainer identity and absence of optional capabilities.
- The process receives no inherited handles in the M3 configuration.
- Every failure path is fail-closed and cleanup ownership is retryable.
- Repeated native runs leave no stale per-run ACEs or AppContainer profiles.
- The packaged layout passes the same access probe.

A unit-test pass, successful `SetSecurityInfo`, successful AppContainer creation, or a DACL read-back alone is insufficient.

## 7. Explicit non-goals and remaining independent gates

M3 does not:
- enable arbitrary plugin execution;
- integrate the Host Evaluator or algorithm dispatch (M4);
- claim protection against the device owner, local administrator, kernel malware, or a modified installation;
- claim network isolation;
- solve hard per-run or aggregate disk quotas. Those remain an independent release blocker and must be completed before untrusted execution is enabled;
- introduce a privileged Windows Service, TPM, Trust Registry, named-pipe Service authentication, or v2/v3 Service migration dependency;
- authorize inherited IPC handles. M3 expects zero; M4 must define and verify the exact minimal IPC handle list.

## 8. Immediate implementation order

1. Add pure path-policy and ACL-policy types plus tests; do not mutate any real ACL yet.
2. Implement and test a native ACL adapter using disposable NTFS test objects only.
3. Implement descriptor capture/apply/read-back/restore ownership and failure-injection tests.
4. Implement AppContainer token inspection and a fixed probe executable/entrypoint.
5. Add an opt-in native test that creates disposable canaries, applies the policy, launches the fixed probe, verifies actual access outcomes, and restores every descriptor.
6. Integrate the policy owner into the suspended Worker launcher only after the standalone probe matrix passes.
7. Run the same probe against the packaged PyInstaller layout.

Until these exit criteria are met, M3 remains in progress and the product Worker must remain suspended/unavailable for user-plugin execution.
