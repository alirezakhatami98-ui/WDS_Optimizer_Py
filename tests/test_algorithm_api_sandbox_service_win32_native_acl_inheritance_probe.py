from __future__ import annotations

import os
import shutil
import sys
import tempfile

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_raw_dacl_api import (
    Win32RawDaclApi,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_relative_handle_opener import (
    RelativeHandleWorkerAclOpener,
    Win32RelativeHandleApi,
    Win32WorkerAclLeaseBackend,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_lease import (
    WorkerAclTarget,
    append_worker_acl_aces,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_policy import (
    build_worker_file_acl_ace_plan,
)


pytestmark = pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_NATIVE_ACL_INHERITANCE_PROBE") != "1",
    reason="opt-in native Windows ACL inheritance probe",
)


def _capture(backend, target: WorkerAclTarget):
    handle, _identity = backend.open_validated_target(target)
    try:
        return backend.read_raw_dacl(handle)
    finally:
        backend.close_handle(handle)


def test_native_set_security_info_propagation_and_restore_on_nested_tree():
    """Prove whether a root DACL edit propagates to existing descendants and is reversible."""
    root = tempfile.mkdtemp(prefix="wds-acl-inheritance-probe-")
    runtime = os.path.join(root, "runtime")
    nested = os.path.join(runtime, "nested")
    deep = os.path.join(nested, "deep")
    os.mkdir(runtime)
    os.mkdir(nested)
    os.mkdir(deep)
    leaf = os.path.join(deep, "probe.txt")
    with open(leaf, "wb") as stream:
        stream.write(b"acl-inheritance-probe")

    root_target = WorkerAclTarget(runtime, "runtime", True)
    nested_target = WorkerAclTarget(nested, "runtime", True)
    deep_target = WorkerAclTarget(deep, "runtime", True)
    leaf_target = WorkerAclTarget(leaf, "runtime", False)

    appcontainer_sid = "S-1-15-2-123456789-234567890-345678901-456789012"
    opener = RelativeHandleWorkerAclOpener(Win32RelativeHandleApi())
    backend = Win32WorkerAclLeaseBackend(opener, Win32RawDaclApi.from_system())
    root_handle = None
    safe_to_delete = False
    original_root = None
    try:
        root_handle, _identity = backend.open_validated_target(root_target)
        original_root = backend.read_raw_dacl(root_handle)
        original_children = {
            nested: _capture(backend, nested_target),
            deep: _capture(backend, deep_target),
            leaf: _capture(backend, leaf_target),
        }

        expected_root_bytes = append_worker_acl_aces(
            original_root.dacl_bytes,
            build_worker_file_acl_ace_plan("runtime", appcontainer_sid),
        )
        backend.write_raw_dacl(
            root_handle,
            expected_root_bytes,
            protected=original_root.dacl_protected,
        )
        applied_root = backend.read_raw_dacl(root_handle)
        assert applied_root.dacl_bytes == expected_root_bytes

        applied_children = {
            nested: _capture(backend, nested_target),
            deep: _capture(backend, deep_target),
            leaf: _capture(backend, leaf_target),
        }
        # The probe is specifically intended to observe the Windows inheritance
        # operation, not to assume that only the target's descriptor changes.
        changed_while_applied = {
            path: applied_children[path].fingerprint != original_children[path].fingerprint
            for path in original_children
        }
        assert any(changed_while_applied.values()), (
            "The inheritable root ACEs did not change any existing descendant DACL."
        )

        backend.write_raw_dacl(
            root_handle,
            original_root.dacl_bytes,
            protected=original_root.dacl_protected,
        )
        restored_root = backend.read_raw_dacl(root_handle)
        assert restored_root.dacl_bytes == original_root.dacl_bytes

        restored_children = {
            nested: _capture(backend, nested_target),
            deep: _capture(backend, deep_target),
            leaf: _capture(backend, leaf_target),
        }
        mismatched = [
            path for path in original_children
            if restored_children[path].fingerprint != original_children[path].fingerprint
        ]
        assert not mismatched, (
            "Restoring the parent DACL did not restore descendant descriptors exactly; "
            f"changed_while_applied={changed_while_applied!r}; "
            f"mismatched_after_restore={mismatched!r}"
        )
        safe_to_delete = True
    finally:
        if root_handle is not None:
            backend.close_handle(root_handle)
        if not opener.quarantined_handles and safe_to_delete:
            shutil.rmtree(root, ignore_errors=False)
        elif not opener.quarantined_handles and original_root is None:
            # No security descriptor was changed before the first snapshot.
            shutil.rmtree(root, ignore_errors=False)
        # If mutation or restoration could not be proven, retain the tree for
        # explicit recovery. Never reset or recursively rewrite its ACLs here.
