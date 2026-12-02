from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox import linux


def test_cgroup2_mount_is_found_and_mount_escapes_are_decoded():
    mountinfo = (
        "29 23 0:26 / /sys/fs/cgroup/my\\040group rw,nosuid - "
        "cgroup2 cgroup rw"
    )
    assert linux._find_cgroup2_mount(mountinfo) == (
        Path("/sys/fs/cgroup/my group"),
        "/",
    )


def test_process_cgroup_is_resolved_relative_to_mount_root():
    mountinfo = (
        "29 23 0:26 /delegated /sys/fs/cgroup/delegated rw - "
        "cgroup2 cgroup rw"
    )
    cgroup = "0::/delegated/user.slice/session-1.scope"
    assert linux._resolve_process_cgroup(cgroup, mountinfo) == (
        Path("/sys/fs/cgroup/delegated"),
        Path("/sys/fs/cgroup/delegated/user.slice/session-1.scope"),
    )


def test_process_cgroup_outside_mount_root_is_rejected():
    mountinfo = (
        "29 23 0:26 /delegated /sys/fs/cgroup/delegated rw - "
        "cgroup2 cgroup rw"
    )
    assert linux._resolve_process_cgroup(
        "0::/other/scope", mountinfo
    ) is None


def test_non_linux_host_is_reported_as_unsupported(monkeypatch):
    monkeypatch.setattr(linux.sys, "platform", "win32")
    capabilities = linux.inspect_linux_host()
    assert capabilities.is_linux is False
    assert capabilities.cgroup_directory is None
    assert capabilities.issues == (
        "Linux sandbox backend requires a Linux host.",
    )


def test_inspection_reports_missing_bubblewrap_and_cgroup_files(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(linux.sys, "platform", "linux")
    monkeypatch.setattr(linux.shutil, "which", lambda _: None)
    monkeypatch.setattr(linux.ctypes.util, "find_library", lambda _: None)
    proc = tmp_path / "proc"
    sys_root = tmp_path / "sys"
    proc.mkdir()
    sys_root.mkdir()
    (proc / "self").mkdir()
    (proc / "self" / "mountinfo").write_text("", encoding="utf-8")
    (proc / "self" / "cgroup").write_text("", encoding="utf-8")

    capabilities = linux.inspect_linux_host(
        proc_root=proc, sys_root=sys_root
    )
    assert capabilities.bubblewrap_path is None
    assert capabilities.missing_bubblewrap_options
    assert capabilities.cgroup_v2_mount is None
    assert not capabilities.seccomp_filter_interface
    assert capabilities.libseccomp_path is None
    assert not capabilities.libseccomp_available
    assert any("Bubblewrap" in issue for issue in capabilities.issues)
    assert any("cgroup v2" in issue for issue in capabilities.issues)


def test_required_controller_properties_are_conservative():
    capabilities = linux.LinuxHostCapabilities(
        is_linux=True,
        bubblewrap_path=Path("/usr/bin/bwrap"),
        bubblewrap_version="bubblewrap 0.9.0",
        bubblewrap_options=frozenset(),
        missing_bubblewrap_options=frozenset(),
        cgroup_v2_mount=Path("/sys/fs/cgroup"),
        cgroup_directory=Path("/sys/fs/cgroup/user.slice"),
        cgroup_controllers=frozenset({"cpu", "memory", "pids"}),
        cgroup_subtree_control=frozenset({"cpu", "memory"}),
        cgroup_directory_writable=True,
        seccomp_filter_interface=True,
        user_namespace_limit=1024,
        issues=(),
    )
    assert capabilities.has_required_cgroup_controllers
    assert not capabilities.has_required_delegated_controllers



def test_bubblewrap_option_parser_recognizes_required_flags(monkeypatch):
    class Completed:
        returncode = 0

        def __init__(self, stdout):
            self.stdout = stdout
            self.stderr = ""

    help_text = "\n".join(
        "  " + option for option in sorted(linux._REQUIRED_BWRAP_OPTIONS)
    )
    monkeypatch.setattr(linux.shutil, "which", lambda _: "/usr/bin/bwrap")

    def fake_run(args, **kwargs):
        if args[1] == "--version":
            return Completed("bubblewrap 0.9.0")
        if args[1] == "--help":
            return Completed(help_text)
        raise AssertionError(args)

    monkeypatch.setattr(linux.subprocess, "run", fake_run)
    path, version, options, missing, issue = linux._inspect_bubblewrap(None)

    assert path == Path("/usr/bin/bwrap")
    assert version == "bubblewrap 0.9.0"
    assert linux._REQUIRED_BWRAP_OPTIONS <= options
    assert missing == frozenset()
    assert issue is None



def test_inspection_reports_loadable_libseccomp_symbols(tmp_path, monkeypatch):
    class CompleteLibrary:
        seccomp_init = object()
        seccomp_release = object()
        seccomp_syscall_resolve_name = object()
        seccomp_rule_add = object()
        seccomp_export_bpf = object()
        seccomp_arch_native = object()

    monkeypatch.setattr(linux.sys, "platform", "linux")
    monkeypatch.setattr(linux.shutil, "which", lambda _: None)
    monkeypatch.setattr(
        linux.ctypes.util, "find_library", lambda _: "libseccomp.so.2"
    )
    monkeypatch.setattr(
        linux.ctypes, "CDLL", lambda *args, **kwargs: CompleteLibrary()
    )
    proc = tmp_path / "proc"
    sys_root = tmp_path / "sys"
    (proc / "self").mkdir(parents=True)
    (proc / "self" / "mountinfo").write_text("", encoding="utf-8")
    (proc / "self" / "cgroup").write_text("", encoding="utf-8")
    (sys_root / "kernel" / "seccomp").mkdir(parents=True)
    (sys_root / "kernel" / "seccomp" / "actions_avail").write_text(
        "kill_process kill_thread trap errno user_notif trace log allow",
        encoding="utf-8",
    )
    capabilities = linux.inspect_linux_host(proc_root=proc, sys_root=sys_root)
    assert capabilities.libseccomp_path == "libseccomp.so.2"
    assert capabilities.libseccomp_available
