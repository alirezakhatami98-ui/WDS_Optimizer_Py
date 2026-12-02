import os
import sys
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.config import SandboxLimits
from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxResourceLimitError,
    SandboxSetupError,
    SandboxUnavailableError,
)
from wds_optimizer.algorithm_api.sandbox import linux_cgroup
from wds_optimizer.algorithm_api.sandbox.linux_cgroup import (
    LinuxRunCgroup,
    create_linux_run_cgroup,
)


def make_limits(**overrides):
    values = {
        "wall_clock_timeout_seconds": 30.0,
        "cpu_time_seconds": 20,
        "cpu_quota_us": 50000,
        "cpu_period_us": 100000,
        "memory_bytes": 512 * 1024 * 1024,
        "max_processes": 4,
        "max_frame_bytes": 1024 * 1024,
        "max_stderr_bytes": 64 * 1024,
        "workspace_bytes": 64 * 1024 * 1024,
    }
    values.update(overrides)
    return SandboxLimits(**values)


def prepare_delegated_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(linux_cgroup, "_is_cgroup2_path", lambda path: True)
    root = tmp_path / "delegated"
    supervisor = root / "supervisor"
    root.mkdir()
    supervisor.mkdir()
    (root / "cgroup.type").write_text("domain\\n", encoding="ascii")
    (supervisor / "cgroup.type").write_text("domain\\n", encoding="ascii")
    (root / "cgroup.controllers").write_text(
        "cpu memory pids\n", encoding="ascii"
    )
    (root / "cgroup.subtree_control").write_text(
        "cpu memory pids\n", encoding="ascii"
    )
    (root / "cgroup.procs").write_text("", encoding="ascii")
    (supervisor / "cgroup.procs").write_text(
        f"{os.getpid()}\n", encoding="ascii"
    )

    original_mkdir = Path.mkdir
    original_rmdir = Path.rmdir

    def fake_mkdir(path, *args, **kwargs):
        result = original_mkdir(path, *args, **kwargs)
        if path.name.startswith("wds-run-"):
            for name, value in (
                ("cpu.max", ""),
                ("memory.max", ""),
                ("pids.max", ""),
                ("cgroup.procs", ""),
                ("cpu.stat", "usage_usec 0\n"),
            ):
                (path / name).write_text(value, encoding="ascii")
        return result

    def fake_rmdir(path):
        if path.name.startswith("wds-run-"):
            for child in path.iterdir():
                child.unlink()
        return original_rmdir(path)

    monkeypatch.setattr(Path, "mkdir", fake_mkdir)
    monkeypatch.setattr(Path, "rmdir", fake_rmdir)
    return root, supervisor


def test_create_configures_child_limits_without_mutating_parent(
    tmp_path, monkeypatch
):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    original_root_control = (root / "cgroup.subtree_control").read_text(
        encoding="ascii"
    )
    run = create_linux_run_cgroup(
        delegated_root=root,
        supervisor_cgroup=supervisor,
        limits=make_limits(),
        run_id="test-1",
    )

    assert run.path == root / "wds-run-test-1"
    assert (run.path / "cpu.max").read_text(encoding="ascii") == "50000 100000"
    assert (run.path / "memory.max").read_text(encoding="ascii") == str(
        512 * 1024 * 1024
    )
    assert (run.path / "pids.max").read_text(encoding="ascii") == "4"
    assert (root / "cgroup.subtree_control").read_text(
        encoding="ascii"
    ) == original_root_control
    assert (root / "cgroup.procs").read_text(encoding="ascii") == ""


def test_supervisor_must_be_in_separate_child_cgroup(tmp_path, monkeypatch):
    root, _ = prepare_delegated_tree(tmp_path, monkeypatch)
    with pytest.raises(SandboxUnavailableError, match="separate child"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=root,
            limits=make_limits(),
        )


def test_delegated_root_must_be_process_free(tmp_path, monkeypatch):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    (root / "cgroup.procs").write_text("123\n", encoding="ascii")
    with pytest.raises(SandboxUnavailableError, match="process-free"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(),
        )


def test_required_controllers_must_already_be_enabled(tmp_path, monkeypatch):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    (root / "cgroup.subtree_control").write_text(
        "cpu memory\n", encoding="ascii"
    )
    with pytest.raises(SandboxUnavailableError, match="pids"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(),
        )


def test_supervisor_pid_must_match_declared_supervisor_cgroup(
    tmp_path, monkeypatch
):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    (supervisor / "cgroup.procs").write_text("999999\n", encoding="ascii")
    with pytest.raises(SandboxUnavailableError, match="current supervisor"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(),
        )


def test_run_id_is_restricted_and_duplicate_is_rejected(tmp_path, monkeypatch):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="run_id"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(),
            run_id="../escape",
        )
    create_linux_run_cgroup(
        delegated_root=root,
        supervisor_cgroup=supervisor,
        limits=make_limits(),
        run_id="same",
    )
    with pytest.raises(SandboxSetupError, match="already exists"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(),
            run_id="same",
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"cpu_period_us": 999},
        {"cpu_period_us": 1_000_001},
        {"cpu_quota_us": 999},
    ],
)
def test_linux_cpu_rate_must_fit_kernel_cfs_bounds(
    tmp_path, monkeypatch, overrides
):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(**overrides),
        )


def test_attach_requires_positive_integer_pid(tmp_path, monkeypatch):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    run = create_linux_run_cgroup(
        delegated_root=root,
        supervisor_cgroup=supervisor,
        limits=make_limits(),
    )
    for pid in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            run.attach_process(pid)


def test_attach_process_and_cleanup_require_empty_cgroup(
    tmp_path, monkeypatch
):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    run = create_linux_run_cgroup(
        delegated_root=root,
        supervisor_cgroup=supervisor,
        limits=make_limits(),
    )
    run.attach_process(12345)
    assert (run.path / "cgroup.procs").read_text(encoding="ascii") == "12345"
    with pytest.raises(SandboxSetupError, match="processes remain"):
        run.cleanup()

    (run.path / "cgroup.procs").write_text("", encoding="ascii")
    run.cleanup()
    assert not run.path.exists()
    run.cleanup()


def test_cpu_time_limit_uses_cumulative_usage_counter(tmp_path):
    path = tmp_path / "cpu.stat"
    limits = make_limits(cpu_time_seconds=2)
    run = LinuxRunCgroup(path=tmp_path, limits=limits)
    path.write_text("usage_usec 1999999\nuser_usec 1\n", encoding="ascii")
    assert run.cpu_usage_usec() == 1_999_999
    assert not run.cpu_time_limit_exceeded()
    path.write_text("usage_usec 2000000\n", encoding="ascii")
    assert run.cpu_time_limit_exceeded()


def test_malformed_cpu_stat_fails_closed(tmp_path):
    (tmp_path / "cpu.stat").write_text("usage_usec invalid\n", encoding="ascii")
    run = LinuxRunCgroup(path=tmp_path, limits=make_limits())
    with pytest.raises(SandboxResourceLimitError):
        run.cpu_usage_usec()


def test_cleanup_rejects_nonempty_process_membership(tmp_path):
    (tmp_path / "cgroup.procs").write_text("42\n", encoding="ascii")
    run = LinuxRunCgroup(path=tmp_path, limits=make_limits())
    with pytest.raises(SandboxSetupError, match="processes remain"):
        run.cleanup()



@pytest.mark.skipif(
    sys.platform != "linux",
    reason="Linux cgroup v2 integration test",
)
def test_real_delegated_cgroup_v2_limits_are_applied_and_cleaned():
    delegated_root = os.environ.get("WDS_TEST_CGROUP_DELEGATED_ROOT")
    supervisor_cgroup = os.environ.get("WDS_TEST_CGROUP_SUPERVISOR")
    if not delegated_root or not supervisor_cgroup:
        pytest.skip(
            "Set WDS_TEST_CGROUP_DELEGATED_ROOT and "
            "WDS_TEST_CGROUP_SUPERVISOR for a delegated-host integration test."
        )

    run = create_linux_run_cgroup(
        delegated_root=delegated_root,
        supervisor_cgroup=supervisor_cgroup,
        limits=make_limits(
            cpu_quota_us=100_000,
            cpu_period_us=100_000,
            memory_bytes=256 * 1024 * 1024,
            max_processes=16,
        ),
    )
    try:
        assert (run.path / "cpu.max").read_text(encoding="ascii").strip() == (
            "100000 100000"
        )
        assert (run.path / "memory.max").read_text(
            encoding="ascii"
        ).strip() == str(256 * 1024 * 1024)
        assert (run.path / "pids.max").read_text(
            encoding="ascii"
        ).strip() == "16"
        assert run.cpu_usage_usec() >= 0
    finally:
        run.cleanup()



def test_cgroup_mount_verification_requires_a_descendant_of_cgroup2_mount():
    mountinfo = (
        "29 23 0:26 / /sys/fs/cgroup rw,nosuid - cgroup2 cgroup rw"
    )
    assert linux_cgroup._is_cgroup2_path(
        Path("/sys/fs/cgroup/user.slice"), mountinfo_text=mountinfo
    )
    assert not linux_cgroup._is_cgroup2_path(
        Path("/sys/fs/cgroup"), mountinfo_text=mountinfo
    )
    assert not linux_cgroup._is_cgroup2_path(
        Path("/tmp/fake-cgroup"), mountinfo_text=mountinfo
    )



def test_threaded_delegated_root_is_rejected(tmp_path, monkeypatch):
    root, supervisor = prepare_delegated_tree(tmp_path, monkeypatch)
    (root / "cgroup.type").write_text("threaded", encoding="ascii")
    with pytest.raises(SandboxUnavailableError, match="domain cgroup"):
        create_linux_run_cgroup(
            delegated_root=root,
            supervisor_cgroup=supervisor,
            limits=make_limits(),
        )
