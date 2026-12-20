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
    WorkerAclLeaseState,
    WorkerAclTarget,
    WorkerFileAccessAclLease,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_policy import (
    build_worker_file_acl_ace_plan,
)


pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("WDS_RUN_WINDOWS_NATIVE_ACL_LEASE_PROBE") != "1",
    reason="opt-in native Windows ACL lease probe",
)


def test_native_relative_handle_acl_lease_apply_readback_and_restore_on_disposable_tree():
    root = tempfile.mkdtemp(prefix="wds-acl-lease-probe-")
    lease = None
    try:
        runtime = os.path.join(root, "runtime")
        workspace = os.path.join(root, "workspace")
        os.mkdir(runtime)
        os.mkdir(workspace)

        appcontainer_sid = "S-1-15-2-123456789-234567890-345678901-456789012"
        native_api = Win32RelativeHandleApi()
        opener = RelativeHandleWorkerAclOpener(native_api)
        backend = Win32WorkerAclLeaseBackend(opener, Win32RawDaclApi.from_system())
        lease = WorkerFileAccessAclLease(
            backend,
            appcontainer_sid=appcontainer_sid,
            targets=(
                (
                    WorkerAclTarget(runtime, "runtime", True),
                    build_worker_file_acl_ace_plan("runtime", appcontainer_sid),
                ),
                (
                    WorkerAclTarget(workspace, "workspace", True),
                    build_worker_file_acl_ace_plan("workspace", appcontainer_sid),
                ),
            ),
        )

        applied = lease.apply()
        assert applied.state is WorkerAclLeaseState.APPLIED
        assert len(applied.entries) == 2
        for entry in applied.entries:
            observed = backend.read_raw_dacl(entry.handle)
            assert observed.fingerprint == entry.applied.fingerprint

        restored = lease.restore_after_process_exit(process_exit_confirmed=True)
        assert restored.state is WorkerAclLeaseState.RESTORED
        assert lease.state is WorkerAclLeaseState.RESTORED
        assert not opener.quarantined_handles
    finally:
        # Never auto-delete a tree while a lease may still be applied or
        # quarantined. Preserve it for explicit recovery if restoration failed.
        if lease is None or lease.state in {WorkerAclLeaseState.NEW, WorkerAclLeaseState.RESTORED}:
            shutil.rmtree(root, ignore_errors=False)


def test_native_relative_opener_rejects_reparse_component_on_disposable_tree():
    with tempfile.TemporaryDirectory(prefix="wds-acl-reparse-probe-") as root:
        target = os.path.join(root, "real")
        link = os.path.join(root, "link")
        os.mkdir(target)
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"Windows directory symlink creation is unavailable: {exc}")

        opener = RelativeHandleWorkerAclOpener(Win32RelativeHandleApi())
        from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_lease import (
            WorkerAclLeaseError,
        )

        with pytest.raises(WorkerAclLeaseError, match="reparse|NtCreateFile"):
            opener.open(WorkerAclTarget(link, "runtime", True))
