from __future__ import annotations
import os
from pathlib import Path
import sys
import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="The real AppContainer Worker launch probe requires Windows.",
)

def test_real_packaged_worker_is_created_suspended_and_closed_without_activation(tmp_path):
    if os.environ.get("WDS_RUN_WINDOWS_WORKER_LAUNCH_PROBE") != "1":
        pytest.skip("Set WDS_RUN_WINDOWS_WORKER_LAUNCH_PROBE=1 to opt in.")
    bundle_value = os.environ.get("WDS_WORKER_BUNDLE_ROOT")
    if not bundle_value:
        pytest.skip("Set WDS_WORKER_BUNDLE_ROOT to the prepared Worker bundle.")
    from wds_optimizer.algorithm_api.sandbox.config import SandboxLimits
    from wds_optimizer.algorithm_api.sandbox.worker_bundle import (
        create_suspended_packaged_worker,
    )
    from wds_optimizer.algorithm_api.sandbox.windows_appcontainer import (
        create_run_appcontainer_profile,
    )

    workspace = tmp_path / "worker-workspace"
    workspace.mkdir()
    profile = create_run_appcontainer_profile()
    worker = None
    worker_closed = False
    recovery_owner = None
    recovery_owner_closed = True
    try:
        try:
            worker = create_suspended_packaged_worker(
                Path(bundle_value).resolve(),
                workspace_root=workspace.resolve(),
                profile=profile,
                limits=SandboxLimits(
                    wall_clock_timeout_seconds=30,
                    cpu_time_seconds=20,
                    cpu_quota_us=50000,
                    cpu_period_us=100000,
                    memory_bytes=256 * 1024 * 1024,
                    max_processes=1,
                    max_frame_bytes=1024 * 1024,
                    max_stderr_bytes=64 * 1024,
                    workspace_bytes=16 * 1024 * 1024,
                ),
            )
        except BaseException as exc:
            recovery_owner = getattr(exc, "recovery_owner", None)
            if recovery_owner is not None:
                recovery_owner_closed = False
                try:
                    recovery_owner.close(timeout_ms=10000)
                    recovery_owner_closed = bool(recovery_owner.is_closed)
                except Exception:
                    recovery_owner_closed = False
            raise

        assert worker.process_id > 0
        assert worker.is_resumed is False
        worker.close(timeout_ms=10000)
        worker_closed = worker.is_closed
        assert worker_closed is True
    finally:
        if worker is not None and not worker.is_closed:
            try:
                worker.close(timeout_ms=10000)
                worker_closed = worker.is_closed
            except Exception:
                # Do not delete the AppContainer profile while a process might
                # still exist. The OS Job handle is released when pytest exits.
                worker_closed = False
        if (worker is None and recovery_owner_closed) or worker_closed:
            profile.close()
