# M3.2b — Validated relative-handle opener design

**Status:** Initial implementation committed; injected/local verification and opt-in native Windows verification pending.  
**Branch:** `work/p2-windows-sandbox`

## 1. Security objective

Provide the ACL lease coordinator with a persistent handle to each trusted runtime/workspace target. The same target handle must be used for DACL capture, mutation, read-back, and restoration. Path inspection followed by a second, unrelated path open is prohibited because it creates a time-of-check/time-of-use (TOCTOU) substitution window.

The opener accepts only trusted `WorkerAclTarget` configuration. It never accepts plugin-controlled paths and never resolves paths supplied over IPC.

## 2. Required opening strategy

Use native relative opens:

1. Parse and normalize a local absolute drive path using the existing strict path grammar. Reject UNC/device/extended-device paths, alternate data streams, dot components after normalization, empty components, and volume roots as policy targets.
2. Open the drive root once with a typed `CreateFileW` call using `FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT`, requesting only the rights needed to inspect and retain the directory handle.
3. For each subsequent component, call `NtCreateFile` with `OBJECT_ATTRIBUTES.RootDirectory` set to the already-open parent directory handle and `ObjectName` containing exactly one path component. Do not pass a reconstructed absolute path to the native open.
4. Set `OBJ_CASE_INSENSITIVE | OBJ_DONT_REPARSE` where supported, and `FILE_OPEN_REPARSE_POINT` plus the appropriate directory/non-directory open option. Any unsupported flag, reparse status, or ambiguous native status is a hard failure.
5. Keep every successfully opened ancestor handle alive for the lifetime of the target handle. Do not close the parent chain after opening the leaf.
6. Do not permit delete sharing on retained path-component handles. If existing sharing state prevents a safe open, fail closed rather than weakening the share mode.
7. Validate every opened component from its handle before using it as the next parent. Reject reparse attributes, non-directory ancestors, a final path that differs from the expected canonical component, a volume change, and any non-NTFS or non-persistent-ACL volume.
8. Validate the final target's expected object type, volume serial, file ID, and link count. Files must have exactly one hard link. Directories must have a positive link count and must not alias another configured policy root.
9. Return an opaque backend-owned handle bundle. The public lease backend must not expose raw ancestor handles or allow callers to substitute them.

## 3. Native handle rights and lifetime

- Request `READ_CONTROL`, `FILE_READ_ATTRIBUTES`, `FILE_TRAVERSE` for directory handles, `SYNCHRONIZE`, and `WRITE_DAC` only on the leaf target. Do not request `WRITE_DAC` on ancestors.
- Do not request `WRITE_OWNER`, `WRITE_DAC` on ancestors, generic write, delete, or security privilege escalation.
- The leaf handle must remain stable and be passed unchanged to `Win32RawDaclApi.read_file_dacl` and `write_file_dacl`.
- Ancestor and leaf handles are owned by one backend object. Close in reverse order, exactly once.
- A close failure is a lease cleanup failure. Do not silently discard the handle bundle or report restoration complete.

## 4. Validation requirements

For each component and the final leaf, collect handle-derived facts:
- final normalized DOS path from `GetFinalPathNameByHandleW`;
- volume serial and filesystem name/flags from `GetVolumeInformationByHandleW`;
- file ID, attributes, and link count from `GetFileInformationByHandle` (or a stronger file-ID API if the implementation uses it consistently);
- reparse-point and directory attributes;
- DACL presence/non-null/defaulted state from the descriptor adapter.

All identity values must be compared against the expected values derived during this same open walk. Do not trust an earlier, closed-handle inventory as proof of the newly-opened object's identity. The inventory remains useful as a preflight diagnostic only.

## 5. Error handling

- Convert NTSTATUS using `RtlNtStatusToDosError` for diagnostics, while preserving the original status in internal error context.
- Treat unexpected success statuses, informational reparse statuses, partial handle creation, invalid native handles, and failed cleanup as errors.
- On any failure, close all handles already opened in reverse order. If any close fails, surface a cleanup error and retain enough backend state for explicit quarantine/recovery.
- No fallback to absolute-path `CreateFileW`, no fallback to the current read-only inspector, and no ACL mutation after an incomplete walk.
- Do not change any ACL until every target handle has been opened and validated and the lease coordinator has captured every original DACL required for rollback.

## 6. Concurrency and residual limits

Relative opens remove the unsafe gap between checking a parent path and opening its child. Retained handles plus restrictive share modes reduce rename/substitution opportunities during the lease. They do not defend against a local administrator, kernel compromise, or a privileged actor capable of changing filesystem state outside the product threat model. The implementation must not claim protection against those actors.

Windows DACL updates still lack compare-and-swap semantics. The lease must continue to compare fingerprints immediately before restore, refuse to overwrite divergence, and quarantine ambiguous states.

## 7. Test plan

### Injected tests
- every child open receives the exact previously-opened parent handle and one component name;
- parent handles remain open until leaf/backend close;
- reparse-point rejection at root, intermediate component, and leaf;
- non-directory ancestor, unexpected leaf type, path redirection, volume change, non-NTFS, missing persistent ACL support, hard-linked file, and duplicate target identity rejection;
- native status failures at every open step close all earlier handles in reverse order;
- close failures remain visible and do not mark the backend closed;
- no absolute-path reopen occurs after the root handle is acquired;
- the leaf handle passed to raw-DACL read/write is exactly the handle returned by the opener.

### Native probe
Use only a newly-created disposable NTFS temporary tree. Exercise directory and file targets, nested components, a deliberately-created reparse-point component, and cleanup. Do not mutate repository, project, installation, user-profile, or real Worker bundle ACLs.

The native probe must first prove the opener's identity and reparse checks without mutating ACLs. Only after that succeeds may a separate disposable-tree test exercise DACL apply/read-back/restore.

## 7.1 Short-name and long-name path handling

Windows may accept a configured component through its 8.3 short-name alias while GetFinalPathNameByHandleW reports the corresponding long-name spelling. Exact lexical comparison of the requested leaf path with the handle-reported path therefore rejects a valid relative open (for example, BANKJA~1 versus bank jame).

The opener now anchors each step to the already-validated parent handle and its handle-derived canonical path. For each child, NtCreateFile still receives exactly one configured component and the retained parent handle; after opening, validation requires the resulting handle path's parent directory to equal the previous handle-derived parent path, while the returned leaf must be a single non-empty component. This does not reopen or resolve an absolute path and does not accept a child reported under a different parent. The leaf's canonical handle path and volume/file identity remain the values recorded in the lease.

Injected tests cover both acceptance of a long-name result for an 8.3 alias and rejection of a result under a different parent. Native confirmation remains required.

## 8. Initial implementation

The first implementation is in `service_win32_relative_handle_opener.py`:
- `Win32RelativeHandleApi` opens the drive root with `CreateFileW`, then opens each child using `NtCreateFile` with `OBJECT_ATTRIBUTES.RootDirectory` set to the retained parent handle and a single-component `UNICODE_STRING`.
- `OBJ_CASE_INSENSITIVE | OBJ_DONT_REPARSE`, `FILE_OPEN_REPARSE_POINT`, synchronous I/O, and directory/non-directory open constraints are applied. Unexpected NTSTATUS values fail closed.
- `RelativeHandleWorkerAclOpener` validates every opened handle, including the volume root, against final path, NTFS/persistent-ACL support, volume identity, object type, reparse attributes, DACL state, and file identity. File leaves require one hard link.
- Ancestor and leaf handles remain in an opaque bundle. Share-delete is not granted. Cleanup is reverse-order; failed cleanup is retained in explicit quarantine state and can be retried. The backend exposes quarantine state to the lease coordinator so an opener cleanup failure cannot be misreported as a restored lease.
- `Win32WorkerAclLeaseBackend` sends the exact retained leaf handle to `Win32RawDaclApi` for DACL read/write/read-back/restore.
- `WorkerFileAccessAclLease.apply()` is now two-phase: all targets are opened and all original DACLs captured before the first ACL mutation. This prevents a later target-open failure from occurring after an earlier target has already been modified. If opener cleanup leaves native handles outstanding, the lease enters `QUARANTINED` rather than reporting successful rollback.
- Injected opener/backend tests and an opt-in native disposable-NTFS apply/read-back/restore + reparse-point probe have been added. Their local results are not yet available.

## 9. Exit criteria

The implementation is not yet verified evidence. M3.2b remains open until:
- the injected opener/backend tests pass;
- the Windows native opener probe passes on disposable NTFS objects;
- the raw-DACL adapter is connected to the exact persistent leaf handle;
- the disposable-tree ACL mutation probe proves apply/read-back/rollback/restore;
- the M3.2b regression suite and existing ACL/inventory suite pass;
- no plugin or Worker activation path can invoke the lease before M3.3–M3.6 are complete.


## 10. Local verification commands

Run the injected/unit regression first:

```powershell
python -m py_compile `
  src/wds_optimizer/algorithm_api/sandbox/worker_file_access_acl_lease.py `
  src/wds_optimizer/algorithm_api/sandbox/service_win32_raw_dacl_api.py `
  src/wds_optimizer/algorithm_api/sandbox/service_win32_relative_handle_opener.py `
  tests/test_algorithm_api_sandbox_worker_file_access_acl_lease.py `
  tests/test_algorithm_api_sandbox_service_win32_raw_dacl_api.py `
  tests/test_algorithm_api_sandbox_service_win32_relative_handle_opener.py `
  tests/test_algorithm_api_sandbox_service_win32_native_acl_lease_probe.py

python -m pytest -q `
  tests/test_algorithm_api_sandbox_worker_file_access_acl_lease.py `
  tests/test_algorithm_api_sandbox_service_win32_raw_dacl_api.py `
  tests/test_algorithm_api_sandbox_service_win32_relative_handle_opener.py `
  tests/test_algorithm_api_sandbox_service_win32_native_acl_lease_probe.py `
  tests/test_algorithm_api_sandbox_worker_file_access_acl_policy.py `
  tests/test_algorithm_api_sandbox_worker_file_access_policy.py `
  tests/test_algorithm_api_sandbox_worker_file_access_inventory.py `
  tests/test_algorithm_api_sandbox_windows_acl.py
```

Then run the native probe separately, only on a Windows machine with an NTFS temporary directory:

```powershell
$env:WDS_RUN_WINDOWS_NATIVE_ACL_LEASE_PROBE = "1"
python -m pytest -q tests/test_algorithm_api_sandbox_service_win32_native_acl_lease_probe.py
Remove-Item Env:WDS_RUN_WINDOWS_NATIVE_ACL_LEASE_PROBE
```

The native probe mutates ACLs only on two newly-created child directories under a disposable temporary tree and restores their original DACLs before cleanup. If restoration fails, the test must fail and the lease remains quarantined; do not manually delete or alter the test directory until the failure state has been inspected.
