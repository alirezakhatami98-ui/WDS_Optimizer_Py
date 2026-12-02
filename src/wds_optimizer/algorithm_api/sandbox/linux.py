"""Read-only Linux sandbox host diagnostics.

This module deliberately does not declare a host safe or launch a worker.
It reports prerequisites that a later active preflight must verify by
creating and exercising the actual namespaces, cgroup, seccomp filter, and
quota-limited workspace.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


_REQUIRED_BWRAP_OPTIONS = frozenset(
    {
        "--unshare-user",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
        "--unshare-uts",
        "--disable-userns",
        "--seccomp",
        "--block-fd",
        "--info-fd",
        "--as-pid-1",
        "--size",
        "--tmpfs",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        "--proc",
        "--dev",
        "--chdir",
    }
)
_REQUIRED_CGROUP_CONTROLLERS = frozenset({"cpu", "memory", "pids"})


@dataclass(frozen=True)
class LinuxHostCapabilities:
    """Observed host facts; not proof that sandbox creation will succeed."""

    is_linux: bool
    bubblewrap_path: Path | None
    bubblewrap_version: str | None
    bubblewrap_options: frozenset[str]
    missing_bubblewrap_options: frozenset[str]
    cgroup_v2_mount: Path | None
    cgroup_directory: Path | None
    cgroup_controllers: frozenset[str]
    cgroup_subtree_control: frozenset[str]
    cgroup_directory_writable: bool
    seccomp_filter_interface: bool
    user_namespace_limit: int | None
    issues: tuple[str, ...]
    libseccomp_path: str | None = None
    libseccomp_available: bool = False

    @property
    def has_required_bubblewrap_options(self) -> bool:
        return not self.missing_bubblewrap_options

    @property
    def has_required_cgroup_controllers(self) -> bool:
        return _REQUIRED_CGROUP_CONTROLLERS <= self.cgroup_controllers

    @property
    def has_required_delegated_controllers(self) -> bool:
        return _REQUIRED_CGROUP_CONTROLLERS <= self.cgroup_subtree_control


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def _decode_mount_field(value: str) -> str:
    return re.sub(
        r"\\([0-7]{3})",
        lambda match: chr(int(match.group(1), 8)),
        value,
    )


def _find_cgroup2_mount(mountinfo: str) -> tuple[Path, str] | None:
    for line in mountinfo.splitlines():
        if " - " not in line:
            continue
        left, right = line.split(" - ", 1)
        fields = left.split()
        right_fields = right.split()
        if len(fields) < 5 or not right_fields or right_fields[0] != "cgroup2":
            continue
        root = _decode_mount_field(fields[3])
        mountpoint = Path(_decode_mount_field(fields[4]))
        return mountpoint, root
    return None


def _resolve_process_cgroup(
    cgroup_text: str,
    mountinfo_text: str,
) -> tuple[Path, Path] | None:
    mount = _find_cgroup2_mount(mountinfo_text)
    if mount is None:
        return None
    mountpoint, mount_root = mount

    unified_path: str | None = None
    for line in cgroup_text.splitlines():
        if line.startswith("0::"):
            unified_path = line[3:]
            break
    if unified_path is None:
        return None

    try:
        relative = Path(unified_path.lstrip("/"))
        root = Path(mount_root)
        if mount_root != "/" and not Path(unified_path).is_relative_to(root):
            return None
        if mount_root != "/":
            relative = Path(unified_path).relative_to(root)
        return mountpoint, mountpoint / relative
    except (OSError, ValueError):
        return None


def _inspect_bubblewrap(
    executable: str | os.PathLike[str] | None,
) -> tuple[Path | None, str | None, frozenset[str], frozenset[str], str | None]:
    candidate = str(executable) if executable is not None else "bwrap"
    resolved = shutil.which(candidate)
    if resolved is None:
        return None, None, frozenset(), _REQUIRED_BWRAP_OPTIONS, (
            "Bubblewrap executable was not found."
        )

    path = Path(resolved)
    try:
        version_result = subprocess.run(
            [resolved, "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
        help_result = subprocess.run(
            [resolved, "--help"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return path, None, frozenset(), _REQUIRED_BWRAP_OPTIONS, (
            f"Bubblewrap could not be queried: {type(exc).__name__}."
        )

    version = (version_result.stdout or version_result.stderr).strip() or None
    help_text = (help_result.stdout or "") + "\n" + (help_result.stderr or "")
    options = frozenset(re.findall(r"(?m)^\s+(--[a-z][a-z0-9-]*)", help_text))
    missing = _REQUIRED_BWRAP_OPTIONS - options
    issue = None
    if version_result.returncode != 0 or help_result.returncode != 0:
        issue = "Bubblewrap version/help query did not exit successfully."
    elif missing:
        issue = "Bubblewrap is missing required options: " + ", ".join(sorted(missing))
    return path, version, options, missing, issue


def inspect_linux_host(
    bubblewrap_executable: str | os.PathLike[str] | None = None,
    *,
    proc_root: Path = Path("/proc"),
    sys_root: Path = Path("/sys"),
) -> LinuxHostCapabilities:
    """Collect non-mutating Linux prerequisites for later active preflight.

    This function is diagnostic only. In particular, filesystem visibility,
    namespace creation, cgroup delegation, seccomp installation, and the
    workspace hard quota must be exercised before a backend can be enabled.
    """

    is_linux = sys.platform.startswith("linux")
    issues: list[str] = []
    if not is_linux:
        return LinuxHostCapabilities(
            is_linux=False,
            bubblewrap_path=None,
            bubblewrap_version=None,
            bubblewrap_options=frozenset(),
            missing_bubblewrap_options=_REQUIRED_BWRAP_OPTIONS,
            cgroup_v2_mount=None,
            cgroup_directory=None,
            cgroup_controllers=frozenset(),
            cgroup_subtree_control=frozenset(),
            cgroup_directory_writable=False,
            seccomp_filter_interface=False,
            libseccomp_path=None,
            libseccomp_available=False,
            user_namespace_limit=None,
            issues=("Linux sandbox backend requires a Linux host.",),
        )

    bwrap_path, bwrap_version, bwrap_options, missing_options, bwrap_issue = (
        _inspect_bubblewrap(bubblewrap_executable)
    )
    if bwrap_issue:
        issues.append(bwrap_issue)

    mountinfo = _read_text(proc_root / "self" / "mountinfo") or ""
    cgroup_text = _read_text(proc_root / "self" / "cgroup") or ""
    resolved = _resolve_process_cgroup(cgroup_text, mountinfo)
    cgroup_mount: Path | None = None
    cgroup_directory: Path | None = None
    controllers = frozenset()
    subtree = frozenset()
    writable = False
    if resolved is None:
        issues.append("A unified cgroup v2 mount/process cgroup was not found.")
    else:
        cgroup_mount, cgroup_directory = resolved
        controller_text = _read_text(cgroup_directory / "cgroup.controllers")
        subtree_text = _read_text(cgroup_directory / "cgroup.subtree_control")
        if controller_text is None or subtree_text is None:
            issues.append("The process cgroup controller files are unreadable.")
        else:
            controllers = frozenset(controller_text.split())
            subtree = frozenset(
                item.lstrip("+") for item in subtree_text.split()
            )
        writable = os.access(cgroup_directory, os.W_OK | os.X_OK)
        if not writable:
            issues.append("The process cgroup directory is not writable.")
        missing_controllers = _REQUIRED_CGROUP_CONTROLLERS - controllers
        if missing_controllers:
            issues.append(
                "Required cgroup v2 controllers are unavailable: "
                + ", ".join(sorted(missing_controllers))
            )
        missing_subtree = _REQUIRED_CGROUP_CONTROLLERS - subtree
        if missing_subtree:
            issues.append(
                "Required cgroup v2 controllers are not delegated to child cgroups: "
                + ", ".join(sorted(missing_subtree))
            )

    seccomp_actions = _read_text(
        sys_root / "kernel" / "seccomp" / "actions_avail"
    )
    seccomp_interface = bool(
        seccomp_actions and "allow" in seccomp_actions.split()
    )
    if not seccomp_interface:
        issues.append("The kernel seccomp filter action interface was not detected.")

    libseccomp_path = ctypes.util.find_library("seccomp")
    libseccomp_available = False
    if libseccomp_path:
        try:
            library = ctypes.CDLL(libseccomp_path)
            required_symbols = (
                "seccomp_init",
                "seccomp_release",
                "seccomp_syscall_resolve_name",
                "seccomp_rule_add",
                "seccomp_export_bpf",
                "seccomp_arch_native",
            )
            libseccomp_available = all(
                hasattr(library, symbol) for symbol in required_symbols
            )
        except OSError:
            libseccomp_available = False
    if not libseccomp_available:
        issues.append(
            "The system libseccomp library or required symbols are unavailable."
        )

    userns_text = _read_text(proc_root / "sys" / "user" / "max_user_namespaces")
    try:
        userns_limit = int(userns_text) if userns_text is not None else None
    except ValueError:
        userns_limit = None
    if userns_limit == 0:
        issues.append("The user namespace limit is zero.")

    return LinuxHostCapabilities(
        is_linux=True,
        bubblewrap_path=bwrap_path,
        bubblewrap_version=bwrap_version,
        bubblewrap_options=bwrap_options,
        missing_bubblewrap_options=missing_options,
        cgroup_v2_mount=cgroup_mount,
        cgroup_directory=cgroup_directory,
        cgroup_controllers=controllers,
        cgroup_subtree_control=subtree,
        cgroup_directory_writable=writable,
        seccomp_filter_interface=seccomp_interface,
        libseccomp_path=libseccomp_path,
        libseccomp_available=libseccomp_available,
        user_namespace_limit=userns_limit,
        issues=tuple(issues),
    )
