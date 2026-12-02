"""Architecture-aware Linux Seccomp filter construction via system libseccomp.

This module compiles a filter to a private descriptor. Bubblewrap must install
it on the sandbox child before the worker bootstrap or plugin is executed.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import platform
import sys
import tempfile
from dataclasses import dataclass
from typing import Any

from .errors import SandboxSetupError, SandboxUnavailableError

_SCMP_ACT_ALLOW = 0x7FFF0000
_SCMP_ACT_ERRNO = 0x00050000
_SCMP_ARCH_X86_64 = 0xC000003E
_SCMP_ARCH_AARCH64 = 0xC00000B7

# Conservative single-threaded CPython/NumPy baseline. Filesystem access is
# still confined by Bubblewrap's mount namespace. Network and process-creation
# syscalls are intentionally absent; legacy clone is denied as well.
#
# execve is intentionally allowed because Bubblewrap installs this filter
# immediately before the initial execve() that starts the worker. Any later
# execve replacement inherits this same filter and remains inside the same
# namespaces/cgroup, but the replacement executable can be any executable
# visible inside the sandbox. execveat remains denied.
_COMMON_SYSCALLS = (
    "read", "write", "close", "fstat", "newfstatat", "lseek", "mmap",
    "mprotect", "munmap", "brk", "rt_sigaction", "rt_sigprocmask",
    "rt_sigreturn", "ioctl", "pread64", "pwrite64", "readv", "writev",
    "sched_yield", "mremap", "madvise", "mincore", "dup", "nanosleep",
    "getpid", "gettid", "fcntl", "flock", "fsync", "fdatasync",
    "ftruncate", "getcwd", "chdir", "fchdir", "getuid", "getgid",
    "geteuid", "getegid", "getppid", "getpgid",
    "umask", "getrusage", "sysinfo", "times", "gettimeofday", "getrandom",
    "clock_gettime", "clock_getres", "uname", "getdents64", "futex",
    "set_tid_address", "set_robust_list", "rseq", "prlimit64", "openat",
    "mkdirat", "mknodat", "fchownat", "unlinkat", "renameat", "linkat",
    "symlinkat", "readlinkat", "fchmodat", "faccessat", "pselect6",
    "ppoll", "statx", "execve", "exit", "exit_group",
)
# These are separate because syscall availability differs between the two
# supported ABIs. Every selected name is still resolved by libseccomp.
_ALLOWED_SYSCALLS_BY_ARCH = {
    "x86_64": _COMMON_SYSCALLS + (
        "access", "pipe", "select", "dup2", "rename", "mkdir", "rmdir",
        "unlink", "readlink",
        "getrlimit", "getdents", "arch_prctl", "futimesat",
    ),
    "aarch64": _COMMON_SYSCALLS + (
        "dup3", "pipe2", "fchmod", "fchown",
    ),
}
# clone3 cannot be safely inspected because its flags are behind a pointer.
# Return ENOSYS to permit runtime fallback; legacy clone remains default-denied.
_SPECIAL_DENIALS = ("clone3",)


@dataclass
class SeccompFilter:
    """Owns the exported BPF descriptor until Bubblewrap has inherited it."""

    _file: Any
    architecture: str

    @property
    def fd(self) -> int:
        if self._file.closed:
            raise SandboxSetupError("The Seccomp filter descriptor is closed.")
        return self._file.fileno()

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> "SeccompFilter":
        if self._file.closed:
            raise SandboxSetupError("The Seccomp filter descriptor is closed.")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


def _load_library(library_path: str | None = None) -> ctypes.CDLL:
    candidate = library_path or ctypes.util.find_library("seccomp")
    if not candidate:
        raise SandboxUnavailableError(
            "The system libseccomp shared library was not found."
        )
    try:
        library = ctypes.CDLL(candidate, use_errno=True)
    except OSError as exc:
        raise SandboxUnavailableError(
            "The system libseccomp shared library could not be loaded."
        ) from exc

    symbols = (
        "seccomp_init", "seccomp_release", "seccomp_syscall_resolve_name",
        "seccomp_rule_add", "seccomp_export_bpf", "seccomp_arch_native",
    )
    missing = [name for name in symbols if not hasattr(library, name)]
    if missing:
        raise SandboxUnavailableError(
            "The system libseccomp library is missing required symbols: "
            + ", ".join(missing)
        )

    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    library.seccomp_release.restype = None
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_syscall_resolve_name.restype = ctypes.c_int
    library.seccomp_rule_add.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
    ]
    library.seccomp_rule_add.restype = ctypes.c_int
    library.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    library.seccomp_export_bpf.restype = ctypes.c_int
    library.seccomp_arch_native.argtypes = []
    library.seccomp_arch_native.restype = ctypes.c_uint32
    return library


def _native_architecture(library: ctypes.CDLL) -> str:
    token = int(library.seccomp_arch_native())
    supported = {
        _SCMP_ARCH_X86_64: "x86_64",
        _SCMP_ARCH_AARCH64: "aarch64",
    }
    architecture = supported.get(token)
    if architecture is None:
        raise SandboxUnavailableError(
            f"Unsupported native Seccomp architecture token: 0x{token:08x}."
        )
    aliases = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}
    machine_name = platform.machine().lower()
    machine = aliases.get(machine_name, machine_name)
    if machine != architecture:
        raise SandboxUnavailableError(
            "The architecture reported by libseccomp does not match Python."
        )
    return architecture


def _resolve_syscall(library: ctypes.CDLL, name: str) -> int:
    number = int(library.seccomp_syscall_resolve_name(name.encode("ascii")))
    if number < 0:
        raise SandboxUnavailableError(
            f"libseccomp cannot resolve required syscall {name!r}."
        )
    return number


def _add_rule(
    library: ctypes.CDLL, context: int, action: int, syscall_name: str
) -> None:
    number = _resolve_syscall(library, syscall_name)
    result = int(library.seccomp_rule_add(context, action, number, 0))
    if result < 0:
        raise SandboxSetupError(
            f"libseccomp could not add the {syscall_name!r} rule "
            f"(error {-result})."
        )


def create_seccomp_filter(
    *, library_path: str | None = None
) -> SeccompFilter:
    """Compile the trusted default-deny policy to an owned BPF descriptor.

    The caller passes only the returned descriptor to Bubblewrap's --seccomp
    option and explicitly inherits it in the Bubblewrap launch. Keep it open
    until Bubblewrap has successfully started.
    """
    if not sys.platform.startswith("linux"):
        raise SandboxUnavailableError(
            "Seccomp filter construction requires a Linux host."
        )
    library = _load_library(library_path)
    architecture = _native_architecture(library)
    default_action = _SCMP_ACT_ERRNO | errno.EPERM
    context = library.seccomp_init(default_action)
    if not context:
        raise SandboxSetupError("libseccomp could not create a filter context.")

    exported_file = None
    try:
        exported_file = tempfile.TemporaryFile(mode="w+b")
        for name in _ALLOWED_SYSCALLS_BY_ARCH[architecture]:
            _add_rule(library, context, _SCMP_ACT_ALLOW, name)
        for name in _SPECIAL_DENIALS:
            _add_rule(
                library, context, _SCMP_ACT_ERRNO | errno.ENOSYS, name
            )

        result = int(library.seccomp_export_bpf(context, exported_file.fileno()))
        if result < 0:
            raise SandboxSetupError(
                f"libseccomp could not export the BPF filter (error {-result})."
            )
        exported_file.flush()
        exported_file.seek(0)
        if not exported_file.read(1):
            raise SandboxSetupError("libseccomp exported an empty BPF filter.")
        exported_file.seek(0)
        return SeccompFilter(_file=exported_file, architecture=architecture)
    except Exception:
        if exported_file is not None:
            exported_file.close()
        raise
    finally:
        library.seccomp_release(context)
