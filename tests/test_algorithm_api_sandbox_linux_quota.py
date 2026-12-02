import errno
import json
import shutil
import sys
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox import linux_quota
from wds_optimizer.algorithm_api.sandbox.errors import SandboxUnavailableError


def _probe_inputs(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    interpreter = runtime / "python"
    interpreter.write_text("trusted test placeholder", encoding="utf-8")
    bwrap = tmp_path / "bwrap"
    bwrap.write_text("trusted test placeholder", encoding="utf-8")
    return bwrap, interpreter, (runtime,)


def test_quota_probe_places_size_immediately_before_tmpfs_and_accepts_enospc(
    tmp_path, monkeypatch
):
    bwrap, interpreter, roots = _probe_inputs(tmp_path)
    observed = {}

    class Completed:
        returncode = 0
        stdout = json.dumps(
            {"bytes_written": 983040, "errno": errno.ENOSPC}
        )
        stderr = ""

    def fake_run(command, **kwargs):
        observed["command"] = command
        observed["kwargs"] = kwargs
        return Completed()

    monkeypatch.setattr(linux_quota.subprocess, "run", fake_run)
    result = linux_quota.probe_linux_tmpfs_quota(
        bubblewrap_path=bwrap,
        python_executable=interpreter,
        runtime_paths=roots,
        probe_bytes=1024 * 1024,
    )

    command = observed["command"]
    size_index = command.index("--size")
    assert command[size_index + 1] == str(1024 * 1024)
    assert command[size_index + 2 : size_index + 4] == [
        "--tmpfs",
        "/workspace",
    ]
    assert "--unshare-net" in command
    assert "--disable-userns" in command
    assert "--clearenv" in command
    assert result.available
    assert result.bytes_written == 983040
    assert result.errno_value == errno.ENOSPC
    assert observed["kwargs"]["timeout"] == 10.0


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        json.dumps({"bytes_written": 1024, "errno": None}),
        json.dumps({"bytes_written": 2048, "errno": errno.ENOSPC}),
        json.dumps({"bytes_written": 0, "errno": errno.ENOSPC}),
    ],
)
def test_quota_probe_rejects_output_that_does_not_prove_hard_limit(
    tmp_path, monkeypatch, stdout
):
    bwrap, interpreter, roots = _probe_inputs(tmp_path)

    class Completed:
        returncode = 0
        stderr = ""

    def fake_run(command, **kwargs):
        completed = Completed()
        completed.stdout = stdout
        return completed

    monkeypatch.setattr(linux_quota.subprocess, "run", fake_run)
    result = linux_quota.probe_linux_tmpfs_quota(
        bubblewrap_path=bwrap,
        python_executable=interpreter,
        runtime_paths=roots,
        probe_bytes=1024,
    )
    assert not result.available
    assert result.bytes_written is None


def test_quota_probe_reports_bubblewrap_setup_failure(tmp_path, monkeypatch):
    bwrap, interpreter, roots = _probe_inputs(tmp_path)

    class Completed:
        returncode = 1
        stdout = ""
        stderr = "No permissions to create namespace"

    monkeypatch.setattr(
        linux_quota.subprocess, "run", lambda *args, **kwargs: Completed()
    )
    result = linux_quota.probe_linux_tmpfs_quota(
        bubblewrap_path=bwrap,
        python_executable=interpreter,
        runtime_paths=roots,
        probe_bytes=4096,
    )
    assert not result.available
    assert "namespace" in result.reason


def test_quota_probe_timeout_is_unavailable(tmp_path, monkeypatch):
    import subprocess

    bwrap, interpreter, roots = _probe_inputs(tmp_path)

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(linux_quota.subprocess, "run", fake_run)
    result = linux_quota.probe_linux_tmpfs_quota(
        bubblewrap_path=bwrap,
        python_executable=interpreter,
        runtime_paths=roots,
        probe_bytes=4096,
    )
    assert not result.available
    assert "timed out" in result.reason


def test_require_quota_fails_closed_when_probe_fails(tmp_path, monkeypatch):
    bwrap, interpreter, roots = _probe_inputs(tmp_path)

    class Completed:
        returncode = 1
        stdout = ""
        stderr = "probe failed"

    monkeypatch.setattr(
        linux_quota.subprocess, "run", lambda *args, **kwargs: Completed()
    )
    with pytest.raises(SandboxUnavailableError, match="hard workspace quota"):
        linux_quota.require_linux_tmpfs_quota(
            bubblewrap_path=bwrap,
            python_executable=interpreter,
            runtime_paths=roots,
            probe_bytes=4096,
        )



def test_quota_probe_rejects_unbounded_probe_size(tmp_path):
    bwrap, interpreter, roots = _probe_inputs(tmp_path)
    with pytest.raises(ValueError, match="must not exceed"):
        linux_quota.probe_linux_tmpfs_quota(
            bubblewrap_path=bwrap,
            python_executable=interpreter,
            runtime_paths=roots,
            probe_bytes=4 * 1024 * 1024 + 1,
        )


def test_runtime_allowlist_must_not_bind_host_root(tmp_path):
    bwrap, interpreter, _ = _probe_inputs(tmp_path)
    filesystem_root = Path(Path.cwd().anchor)
    with pytest.raises(ValueError, match="root filesystem"):
        linux_quota.probe_linux_tmpfs_quota(
            bubblewrap_path=bwrap,
            python_executable=interpreter,
            runtime_paths=(filesystem_root,),
            probe_bytes=4096,
        )


@pytest.mark.skipif(sys.platform != "linux", reason="Linux-only Bubblewrap integration test")
def test_real_bubblewrap_tmpfs_quota_is_enforced():
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        pytest.skip("Bubblewrap executable is not installed.")

    interpreter = Path(sys.executable).resolve()
    # Read-only runtime roots required by the trusted Python probe. This test
    # never mounts the host root and never executes plugin-provided code.
    candidates = (
        interpreter.parent.parent,
        Path("/usr/lib"),
        Path("/lib"),
        Path("/lib64"),
    )
    runtime_roots = tuple(
        dict.fromkeys(path.resolve() for path in candidates if path.exists())
    )
    try:
        result = linux_quota.probe_linux_tmpfs_quota(
            bubblewrap_path=bwrap,
            python_executable=interpreter,
            runtime_paths=runtime_roots,
            probe_bytes=1024 * 1024,
            timeout_seconds=15,
        )
    except (OSError, ValueError) as exc:
        pytest.skip(f"Host runtime cannot be prepared for Bubblewrap probe: {exc}")
    if not result.available:
        pytest.skip(f"Bubblewrap hard-quota prerequisites unavailable: {result.reason}")

    assert result.errno_value == errno.ENOSPC
    assert 0 < result.bytes_written <= result.probe_bytes
