import errno
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox import linux_seccomp
from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxSetupError,
    SandboxUnavailableError,
)


class FakeFunction:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


class FakeLibrary:
    def __init__(self, arch=linux_seccomp._SCMP_ARCH_X86_64):
        self.rules = []
        self.released = []
        self.default_action = None
        self.arch = arch
        self.seccomp_init = FakeFunction(self._init)
        self.seccomp_release = FakeFunction(self._release)
        self.seccomp_syscall_resolve_name = FakeFunction(self._resolve)
        self.seccomp_rule_add = FakeFunction(self._add)
        self.seccomp_export_bpf = FakeFunction(self._export)
        self.seccomp_arch_native = FakeFunction(lambda: self.arch)

    def _init(self, action):
        self.default_action = action
        return 123

    def _release(self, context):
        self.released.append(context)

    def _resolve(self, name):
        return abs(hash(name)) % 10000 + 1

    def _add(self, context, action, number, arg_count):
        self.rules.append((action, number, arg_count))
        return 0

    def _export(self, context, fd):
        with open(fd, "wb", closefd=False) as stream:
            stream.write(b"\x01\x02\x03\x04")
            stream.flush()
        return 0


def install_fake_library(monkeypatch, library):
    monkeypatch.setattr(
        linux_seccomp.ctypes.util, "find_library", lambda _: "libseccomp.so.2"
    )
    monkeypatch.setattr(
        linux_seccomp.ctypes, "CDLL", lambda *args, **kwargs: library
    )
    monkeypatch.setattr(linux_seccomp.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(linux_seccomp.sys, "platform", "linux")


def test_filter_construction_rejects_non_linux_host(monkeypatch):
    monkeypatch.setattr(linux_seccomp.sys, "platform", "win32")
    with pytest.raises(SandboxUnavailableError, match="requires a Linux host"):
        linux_seccomp.create_seccomp_filter()


def test_library_missing_fails_closed(monkeypatch):
    monkeypatch.setattr(linux_seccomp.ctypes.util, "find_library", lambda _: None)
    with pytest.raises(SandboxUnavailableError, match="not found"):
        linux_seccomp._load_library()


def test_library_load_failure_fails_closed(monkeypatch):
    monkeypatch.setattr(
        linux_seccomp.ctypes.util, "find_library", lambda _: "libseccomp.so.2"
    )

    def fail(*args, **kwargs):
        raise OSError("missing shared library")

    monkeypatch.setattr(linux_seccomp.ctypes, "CDLL", fail)
    with pytest.raises(SandboxUnavailableError, match="could not be loaded"):
        linux_seccomp._load_library()


def test_missing_required_symbol_fails_closed(monkeypatch):
    class Incomplete:
        seccomp_init = object()

    monkeypatch.setattr(
        linux_seccomp.ctypes.util, "find_library", lambda _: "libseccomp.so.2"
    )
    monkeypatch.setattr(
        linux_seccomp.ctypes, "CDLL", lambda *args, **kwargs: Incomplete()
    )
    with pytest.raises(SandboxUnavailableError, match="missing required symbols"):
        linux_seccomp._load_library()


@pytest.mark.parametrize(
    ("token", "machine", "expected"),
    [
        (linux_seccomp._SCMP_ARCH_X86_64, "x86_64", "x86_64"),
        (linux_seccomp._SCMP_ARCH_AARCH64, "aarch64", "aarch64"),
    ],
)
def test_supported_native_architectures_are_detected(
    monkeypatch, token, machine, expected
):
    library = FakeLibrary(arch=token)
    monkeypatch.setattr(linux_seccomp.platform, "machine", lambda: machine)
    assert linux_seccomp._native_architecture(library) == expected


def test_unknown_native_architecture_is_rejected(monkeypatch):
    library = FakeLibrary(arch=0xDEADBEEF)
    monkeypatch.setattr(linux_seccomp.platform, "machine", lambda: "x86_64")
    with pytest.raises(SandboxUnavailableError, match="Unsupported native"):
        linux_seccomp._native_architecture(library)


def test_architecture_mismatch_is_rejected(monkeypatch):
    library = FakeLibrary(arch=linux_seccomp._SCMP_ARCH_X86_64)
    monkeypatch.setattr(linux_seccomp.platform, "machine", lambda: "aarch64")
    with pytest.raises(SandboxUnavailableError, match="does not match"):
        linux_seccomp._native_architecture(library)


def test_unresolved_syscall_fails_closed():
    library = FakeLibrary()
    library.seccomp_syscall_resolve_name = FakeFunction(lambda _: -1)
    with pytest.raises(SandboxUnavailableError, match="cannot resolve"):
        linux_seccomp._add_rule(library, 123, 1, "read")


def test_rule_add_failure_is_reported():
    library = FakeLibrary()
    library.seccomp_rule_add = FakeFunction(lambda *args: -22)
    with pytest.raises(SandboxSetupError, match="error 22"):
        linux_seccomp._add_rule(library, 123, 1, "read")


def test_filter_uses_default_deny_and_explicit_allowlist(monkeypatch):
    library = FakeLibrary()
    install_fake_library(monkeypatch, library)
    result = linux_seccomp.create_seccomp_filter()
    try:
        assert result.architecture == "x86_64"
        assert library.default_action == (
            linux_seccomp._SCMP_ACT_ERRNO | errno.EPERM
        )
        assert len(library.rules) == len(
            linux_seccomp._ALLOWED_SYSCALLS_BY_ARCH["x86_64"]
        ) + 1
        assert all(
            action == linux_seccomp._SCMP_ACT_ALLOW
            for action, _, _ in library.rules[:-1]
        )
        assert library.rules[-1][0] == (
            linux_seccomp._SCMP_ACT_ERRNO | errno.ENOSYS
        )
        x86_syscalls = linux_seccomp._ALLOWED_SYSCALLS_BY_ARCH["x86_64"]
        assert "execve" in x86_syscalls
        for forbidden in (
            "clone", "fork", "vfork", "execveat", "socket", "socketpair",
        ):
            assert forbidden not in x86_syscalls
        assert "execve" in linux_seccomp._ALLOWED_SYSCALLS_BY_ARCH["aarch64"]
        for forbidden in (
            "clone", "fork", "vfork", "execveat", "socket", "socketpair",
        ):
            assert forbidden not in linux_seccomp._ALLOWED_SYSCALLS_BY_ARCH["aarch64"]
        assert result.fd >= 0
        assert result._file.read() == b"\x01\x02\x03\x04"
        assert library.released == [123]
    finally:
        result.close()


def test_filter_context_is_released_when_export_fails(monkeypatch):
    library = FakeLibrary()
    library.seccomp_export_bpf = FakeFunction(lambda *_: -5)
    install_fake_library(monkeypatch, library)
    with pytest.raises(SandboxSetupError, match="export"):
        linux_seccomp.create_seccomp_filter()
    assert library.released == [123]


def test_filter_context_is_released_when_rule_add_fails(monkeypatch):
    library = FakeLibrary()
    library.seccomp_rule_add = FakeFunction(lambda *_: -22)
    install_fake_library(monkeypatch, library)
    with pytest.raises(SandboxSetupError, match="error 22"):
        linux_seccomp.create_seccomp_filter()
    assert library.released == [123]


def test_filter_descriptor_close_is_idempotent_and_checked(monkeypatch):
    library = FakeLibrary()
    install_fake_library(monkeypatch, library)
    result = linux_seccomp.create_seccomp_filter()
    fd = result.fd
    result.close()
    result.close()
    assert result._file.closed
    with pytest.raises(SandboxSetupError, match="closed"):
        _ = result.fd
    assert not Path(f"/proc/self/fd/{fd}").exists()



def test_architecture_allowlists_contain_no_duplicate_syscalls():
    for architecture, syscalls in linux_seccomp._ALLOWED_SYSCALLS_BY_ARCH.items():
        assert syscalls
        assert len(syscalls) == len(set(syscalls)), architecture
