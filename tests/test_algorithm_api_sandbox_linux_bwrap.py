import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox import linux_bwrap
from wds_optimizer.algorithm_api.sandbox.config import SandboxLimits
from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxProtocolError,
    SandboxSetupError,
)
from wds_optimizer.algorithm_api.sandbox.linux_cgroup import (
    LinuxRunCgroup,
    create_linux_run_cgroup,
)
from wds_optimizer.algorithm_api.sandbox.linux_seccomp import (
    SeccompFilter,
    create_seccomp_filter,
)

SANDBOX_ARGS = (
    "--unshare-user",
    "--unshare-pid",
    "--unshare-net",
    "--unshare-ipc",
    "--unshare-uts",
    "--clearenv",
    "--ro-bind", "/usr", "/usr",
    "--size", "1048576",
    "--tmpfs", "/tmp",
    "--proc", "/proc",
    "--dev", "/dev",
    "--chdir", "/tmp",
    "--new-session",
)


def make_limits():
    return SandboxLimits(
        wall_clock_timeout_seconds=10,
        cpu_time_seconds=5,
        cpu_quota_us=50000,
        cpu_period_us=100000,
        memory_bytes=64 * 1024 * 1024,
        max_processes=4,
        max_frame_bytes=4096,
        max_stderr_bytes=4096,
        workspace_bytes=1024 * 1024,
    )


def make_filter():
    return SeccompFilter(tempfile.TemporaryFile(mode="w+b"), "x86_64")


def make_cgroup(tmp_path):
    path = tmp_path / "run-cgroup"
    path.mkdir()
    (path / "cgroup.procs").write_text("", encoding="ascii")
    cgroup = LinuxRunCgroup(path=path, limits=make_limits())

    # A regular temporary directory cannot emulate cgroupfs pseudo-files:
    # remove the fixture file before rmdir when failure cleanup is exercised.
    def cleanup_fixture():
        if cgroup._closed:
            return
        (path / "cgroup.procs").unlink(missing_ok=True)
        path.rmdir()
        cgroup._closed = True

    cgroup.cleanup = cleanup_fixture
    return cgroup


class FakeProcess:
    pid = 1234

    def __init__(self):
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.waited = True
        return self.returncode


def install_fake_launch(monkeypatch, *, info=b'{"child-pid": 4321}\n'):
    process = FakeProcess()
    captured = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        info_fd = int(argv[argv.index("--info-fd") + 1])
        if len(info) > linux_bwrap._MAX_INFO_BYTES:
            # Do not synchronously fill a real OS pipe before the reader starts:
            # Windows pipe capacity may be smaller than this oversized fixture.
            # Feed bounded chunks through the mocked read side instead.
            original_read = os.read
            offset = 0

            def fake_read(fd, size):
                nonlocal offset
                if fd != info_fd:
                    return original_read(fd, size)
                chunk = info[offset : offset + size]
                offset += len(chunk)
                return chunk

            monkeypatch.setattr(linux_bwrap.os, "read", fake_read)
        else:
            os.write(info_fd, info)
        return process

    monkeypatch.setattr(linux_bwrap.sys, "platform", "linux")
    # Windows select() cannot wait on anonymous pipes; the mocked info pipe
    # is immediately readable in these platform-independent unit tests.
    monkeypatch.setattr(
        linux_bwrap.select, "select", lambda readers, writers, errors, timeout: (readers, [], [])
    )
    monkeypatch.setattr(linux_bwrap, "_pid_max", lambda: 100000)
    monkeypatch.setattr(
        linux_bwrap, "_read_proc_parent_pid", lambda pid: process.pid
    )
    return process, captured, fake_popen


def test_launch_attaches_reported_child_before_releasing_gate(tmp_path, monkeypatch):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    executable.chmod(0o755)
    cgroup = make_cgroup(tmp_path)
    attached = []
    original_attach = LinuxRunCgroup.attach_process

    def attach(run, pid):
        attached.append(pid)
        original_attach(run, pid)

    monkeypatch.setattr(LinuxRunCgroup, "attach_process", attach)
    process, captured, fake_popen = install_fake_launch(monkeypatch)
    original_write = os.write
    released = []

    def guarded_write(fd, data):
        if data == b"\x01":
            assert attached == [4321]
            released.append(data)
            return 1
        return original_write(fd, data)

    monkeypatch.setattr(linux_bwrap.os, "write", guarded_write)
    seccomp = make_filter()

    result = linux_bwrap.launch_bubblewrap_worker(
        bubblewrap_executable=executable,
        sandbox_args=SANDBOX_ARGS,
        worker_command=("/usr/bin/python3", "-I", "/worker.py"),
        seccomp_filter=seccomp,
        run_cgroup=cgroup,
        popen_factory=fake_popen,
    )

    assert result.process is process
    assert result.sandbox_pid == 4321
    assert attached == [4321]
    assert released == [b"\x01"]
    assert seccomp._file.closed
    argv = captured["argv"]
    assert argv[1:3] == ["--die-with-parent", "--as-pid-1"]
    assert argv[argv.index("--seccomp") + 1].isdigit()
    assert argv[argv.index("--block-fd") + 1].isdigit()
    assert argv[argv.index("--info-fd") + 1].isdigit()
    assert argv[-4:] == ["--", "/usr/bin/python3", "-I", "/worker.py"]
    kwargs = captured["kwargs"]
    assert kwargs["close_fds"] is True
    assert kwargs["cwd"] == "/"
    assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    assert len(kwargs["pass_fds"]) == 3


@pytest.mark.parametrize(
    "info",
    [
        b"",
        b"not-json",
        b'{"child-pid": true}',
        b'{"child-pid": -4}',
        b'{"child-pid": 4321, "child-pid": 4322}',
        b'{"child-pid": 100000}',
        b"x" * 4097,
    ],
)
def test_invalid_info_record_fails_closed(tmp_path, monkeypatch, info):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    executable.chmod(0o755)
    cgroup = make_cgroup(tmp_path)
    process, _, fake_popen = install_fake_launch(monkeypatch, info=info)
    seccomp = make_filter()

    with pytest.raises(SandboxProtocolError):
        linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable=executable,
            sandbox_args=SANDBOX_ARGS,
            worker_command=("/usr/bin/python3", "/worker.py"),
            seccomp_filter=seccomp,
            run_cgroup=cgroup,
            popen_factory=fake_popen,
        )

    assert process.terminated
    assert seccomp._file.closed
    # Failure cleanup removes the temporary cgroup directory itself; unlike
    # real cgroupfs, this regular-directory fixture cannot retain pseudo-files.
    assert cgroup._closed
    assert not cgroup.path.exists()


def test_cgroup_attachment_failure_never_releases_worker(
    tmp_path, monkeypatch
):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    executable.chmod(0o755)
    cgroup = make_cgroup(tmp_path)
    process, _, fake_popen = install_fake_launch(monkeypatch)
    writes = []
    original_write = os.write

    def fail_attach(run, pid):
        raise SandboxSetupError("injected cgroup failure")

    def record_write(fd, data):
        if data == b"\x01":
            writes.append(data)
            return 1
        return original_write(fd, data)

    monkeypatch.setattr(LinuxRunCgroup, "attach_process", fail_attach)
    monkeypatch.setattr(linux_bwrap.os, "write", record_write)
    seccomp = make_filter()

    with pytest.raises(SandboxSetupError, match="injected"):
        linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable=executable,
            sandbox_args=SANDBOX_ARGS,
            worker_command=("/usr/bin/python3", "/worker.py"),
            seccomp_filter=seccomp,
            run_cgroup=cgroup,
            popen_factory=fake_popen,
        )

    assert writes == []
    assert process.terminated
    assert seccomp._file.closed


def test_info_record_does_not_wait_for_inherited_writer_eof(monkeypatch):
    read_fd, write_fd = os.pipe()
    monkeypatch.setattr(
        linux_bwrap.select,
        "select",
        lambda readers, writers, errors, timeout: (readers, [], []),
    )
    try:
        os.write(write_fd, b'{"child-pid": 4321}\n')
        payload = linux_bwrap._read_info_record(
            read_fd,
            process=FakeProcess(),
            deadline=linux_bwrap.time.monotonic() + 1,
        )
        assert payload == {"child-pid": 4321}
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_reported_pid_must_belong_to_launcher():
    with pytest.raises(SandboxProtocolError, match="not a child"):
        linux_bwrap._validate_sandbox_pid(
            {"child-pid": 4321},
            launcher_pid=1234,
            pid_max=100000,
            parent_pid_reader=lambda _: 999,
        )


def test_reserved_bubblewrap_options_cannot_be_overridden(
    tmp_path, monkeypatch
):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    seccomp = make_filter()
    cgroup = make_cgroup(tmp_path)
    monkeypatch.setattr(linux_bwrap.sys, "platform", "linux")

    with pytest.raises(ValueError, match="override"):
        linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable=executable,
            sandbox_args=(*SANDBOX_ARGS, "--seccomp", "5"),
            worker_command=("/usr/bin/python3", "/worker.py"),
            seccomp_filter=seccomp,
            run_cgroup=cgroup,
            popen_factory=lambda *_args, **_kwargs: pytest.fail("must not spawn"),
        )
    assert seccomp._file.closed


def test_workspace_tmpfs_size_must_match_cgroup_limit(tmp_path, monkeypatch):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    executable.chmod(0o755)
    seccomp = make_filter()
    cgroup = make_cgroup(tmp_path)
    monkeypatch.setattr(linux_bwrap.sys, "platform", "linux")
    wrong_size = tuple(
        "2097152" if item == "1048576" else item for item in SANDBOX_ARGS
    )

    with pytest.raises(ValueError, match="workspace_bytes"):
        linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable=executable,
            sandbox_args=wrong_size,
            worker_command=("/usr/bin/python3", "/worker.py"),
            seccomp_filter=seccomp,
            run_cgroup=cgroup,
            popen_factory=lambda *_args, **_kwargs: pytest.fail("must not spawn"),
        )
    assert seccomp._file.closed


def test_missing_network_namespace_flag_is_rejected(tmp_path, monkeypatch):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    executable.chmod(0o755)
    seccomp = make_filter()
    cgroup = make_cgroup(tmp_path)
    monkeypatch.setattr(linux_bwrap.sys, "platform", "linux")
    unsafe_args = tuple(item for item in SANDBOX_ARGS if item != "--unshare-net")

    with pytest.raises(ValueError, match="mandatory isolation flags"):
        linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable=executable,
            sandbox_args=unsafe_args,
            worker_command=("/usr/bin/python3", "/worker.py"),
            seccomp_filter=seccomp,
            run_cgroup=cgroup,
            popen_factory=lambda *_args, **_kwargs: pytest.fail("must not spawn"),
        )
    assert seccomp._file.closed


def test_worker_command_and_executable_are_validated(tmp_path, monkeypatch):
    executable = tmp_path / "bwrap"
    executable.write_text("", encoding="ascii")
    seccomp = make_filter()
    cgroup = make_cgroup(tmp_path)
    monkeypatch.setattr(linux_bwrap.sys, "platform", "linux")

    with pytest.raises(ValueError, match="absolute"):
        linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable="bwrap",
            sandbox_args=SANDBOX_ARGS,
            worker_command=("/usr/bin/python3", "/worker.py"),
            seccomp_filter=seccomp,
            run_cgroup=cgroup,
        )
    assert seccomp._file.closed


@pytest.mark.skipif(
    sys.platform != "linux",
    reason="Linux Bubblewrap/Seccomp/cgroup integration test",
)
def test_real_bubblewrap_installs_seccomp_before_exec_and_cgroup_is_applied():
    bubblewrap = os.environ.get("WDS_TEST_BWRAP_EXECUTABLE") or shutil.which("bwrap")
    delegated_root = os.environ.get("WDS_TEST_CGROUP_DELEGATED_ROOT")
    supervisor_cgroup = os.environ.get("WDS_TEST_CGROUP_SUPERVISOR")
    if not bubblewrap:
        pytest.skip("Bubblewrap executable is not installed.")
    if not delegated_root or not supervisor_cgroup:
        pytest.skip(
            "Set WDS_TEST_CGROUP_DELEGATED_ROOT and "
            "WDS_TEST_CGROUP_SUPERVISOR for a real delegated-host test."
        )

    limits = SandboxLimits(
        wall_clock_timeout_seconds=10,
        cpu_time_seconds=5,
        cpu_quota_us=100_000,
        cpu_period_us=100_000,
        memory_bytes=512 * 1024 * 1024,
        max_processes=4,
        max_frame_bytes=4096,
        max_stderr_bytes=4096,
        workspace_bytes=16 * 1024 * 1024,
    )
    run_cgroup = create_linux_run_cgroup(
        delegated_root=delegated_root,
        supervisor_cgroup=supervisor_cgroup,
        limits=limits,
    )
    seccomp = None
    launch = None
    try:
        seccomp = create_seccomp_filter()
        runtime_paths = [Path("/usr")]
        for optional_path in (Path("/lib"), Path("/lib64")):
            if optional_path.exists():
                runtime_paths.append(optional_path)

        sandbox_args = [
            "--unshare-user",
            "--unshare-pid",
            "--unshare-net",
            "--unshare-ipc",
            "--unshare-uts",
            "--clearenv",
            "--new-session",
        ]
        for runtime_path in runtime_paths:
            sandbox_args.extend(("--ro-bind", str(runtime_path), str(runtime_path)))
        loader_cache = Path("/etc/ld.so.cache")
        if loader_cache.is_file():
            sandbox_args.extend(("--dir", "/etc"))
            sandbox_args.extend(("--ro-bind", str(loader_cache), str(loader_cache)))
        sandbox_args.extend(
            (
                "--size",
                str(limits.workspace_bytes),
                "--tmpfs",
                "/tmp",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--chdir",
                "/tmp",
            )
        )

        python_executable = str(Path("/usr/bin/python3").resolve())
        if not Path(python_executable).is_file():
            pytest.skip("The system Python executable /usr/bin/python3 is unavailable.")
        replacement_code = (
            "import errno, os, socket, time\n"
            "try:\n socket.socket()\n"
            "except OSError as exc:\n assert exc.errno == errno.EPERM\n"
            "else:\n raise SystemExit(41)\n"
            "try:\n os.fork()\n"
            "except OSError as exc:\n assert exc.errno == errno.EPERM\n"
            "else:\n raise SystemExit(42)\n"
            "for fd in os.listdir('/proc/self/fd'):\n"
            " target = os.readlink('/proc/self/fd/' + fd)\n"
            " if target.startswith('pipe:'): raise SystemExit(43)\n"
            "time.sleep(0.2)\n"
        )
        bootstrap_code = (
            "import os\n"
            f"os.execve({python_executable!r}, "
            f"[{python_executable!r}, '-I', '-c', {replacement_code!r}], {{}})\n"
        )

        launch = linux_bwrap.launch_bubblewrap_worker(
            bubblewrap_executable=bubblewrap,
            sandbox_args=tuple(sandbox_args),
            worker_command=(python_executable, "-I", "-c", bootstrap_code),
            seccomp_filter=seccomp,
            run_cgroup=run_cgroup,
            launch_timeout_seconds=10,
        )
        assert launch.sandbox_pid > 1
        assert launch.process.wait(timeout=10) == 0
    finally:
        if seccomp is not None:
            seccomp.close()
        if launch is not None and launch.process.poll() is None:
            launch.process.terminate()
            launch.process.wait(timeout=2)
        run_cgroup.cleanup()
