# M3 Native DACL Inheritance Probe

Status: diagnostic probe added; native execution and its result are pending.

## Why this probe exists

The native lease read-back currently reports a control-field difference:

- expected descriptor control: `0x8004`
- observed descriptor control: `0x8404`
- differing bit: `SE_DACL_AUTO_INHERITED` (`0x0400`)

Windows documents that `SetSecurityInfo` applies inheritable ACEs to existing descendants and imposes the current inheritance model on objects below the target. Therefore, the control-bit difference cannot safely be treated as harmless metadata without observing the descendant DACLs.

## Probe scope

`tests/test_algorithm_api_sandbox_service_win32_native_acl_inheritance_probe.py` creates a disposable nested NTFS tree containing:

- a runtime root directory;
- a nested directory;
- a deeper directory;
- a leaf file.

It captures the original raw DACL snapshots for the root and descendants, applies the reviewed runtime ACE plan to the root through the existing validated relative-handle backend, captures descendant snapshots while the change is active, restores the original root DACL, and then compares every descendant snapshot with its original fingerprint.

The probe uses a separate opt-in variable:

```powershell
$env:WDS_RUN_WINDOWS_NATIVE_ACL_INHERITANCE_PROBE = "1"
try {
    python -m pytest -q tests/test_algorithm_api_sandbox_service_win32_native_acl_inheritance_probe.py
}
finally {
    Remove-Item Env:WDS_RUN_WINDOWS_NATIVE_ACL_INHERITANCE_PROBE -ErrorAction SilentlyContinue
}
```

## Safety behavior

- This is a fixed-policy diagnostic probe; it does not execute plugin code or start a Worker.
- It does not relax the lease fingerprint comparison.
- It does not recursively rewrite descendant ACLs.
- It does not use `icacls /reset` or any broad ACL repair.
- The disposable tree is deleted only after the probe has proved exact descendant restoration and closed the retained handle chain.
- If mutation or restoration cannot be proven, the tree is intentionally retained for explicit recovery. Do not delete it or manually reset its ACLs.

## Interpretation

A passing result demonstrates that, on the tested Windows/NTFS configuration, applying the inheritable root ACEs and restoring the original root DACL returns the tested descendants to their exact original snapshots.

A failure must be treated as a security-relevant restoration defect. Preserve the reported temporary tree and all output. Do not rerun repeatedly on the same tree and do not weaken exact restoration checks.

This probe does not by itself qualify the production lease. The lease's handling of `SE_DACL_AUTO_INHERITED`, exact root descriptor restoration, and descendant restoration must be reconciled before M3.2b can be accepted.
