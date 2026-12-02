"""Active Linux tmpfs hard-quota capability probe.

The probe runs only a trusted, fixed Python snippet inside Bubblewrap. It does
not execute plugin code. A successful result demonstrates that the configured
Bubblewrap invocation can mount a size-limited tmpfs and that writes are
rejected with ENOSPC at the filesystem boundary.
"""

from __future__ import annotations

import errno
import json
import math
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import SandboxUnavailableError


_MAX_PROBE_BYTES = 4 * 1024 * 1024


_PROBE_SCRIPT = r"""
import errno
import json
import os
import sys

limit = int(sys.argv[1])
fd = os.open("/workspace/quota-probe.bin", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
written = 0
chunk = b"x" * 65536
try:
    while True:
        try:
            count = os.write(fd, chunk)
        except OSError as exc:
            print(json.dumps({"bytes_written": written, "errno": exc.errno}))
            sys.exit(0 if exc.errno == errno.ENOSPC else 3)
        if count <= 0:
            print(json.dumps({"bytes_written": written, "errno": None}))
            sys.exit(4)
        written += count
        if written > limit:
            print(json.dumps({"bytes_written": written, "errno": None}))
            sys.exit(5)
finally:
    os.close(fd)
"""


@dataclass(frozen=True)
class LinuxTmpfsQuotaProbe:
    """Evidence returned by an active disposable tmpfs quota probe."""

    available: bool
    probe_bytes: int
    bytes_written: int | None
    errno_value: int | None
    returncode: int | None
    reason: str | None


def _positive_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be a positive integer.")
    if value <= 0:
        raise ValueError(f"{name} must be positive.")
    return value


def _normalize_runtime_paths(
    runtime_paths: Iterable[str | os.PathLike[str]],
    python_executable: Path,
) -> tuple[Path, ...]:
    normalized: list[Path] = []
    for value in runtime_paths:
        path = Path(value)
        if not path.is_absolute():
            raise ValueError("Every runtime path must be absolute.")
        resolved = path.resolve(strict=True)
        if not resolved.exists():
            raise ValueError(f"Runtime path does not exist: {resolved}")
        if resolved not in normalized:
            normalized.append(resolved)

    if not normalized:
        raise ValueError("runtime_paths must not be empty.")
    if not any(
        python_executable == root or python_executable.is_relative_to(root)
        for root in normalized
    ):
        raise ValueError(
            "runtime_paths must expose the Python executable inside the sandbox."
        )
    if any(path == Path(path.anchor) for path in normalized):
        raise ValueError("Binding the host root filesystem is not permitted.")
    return tuple(normalized)


def probe_linux_tmpfs_quota(
    *,
    bubblewrap_path: str | os.PathLike[str],
    python_executable: str | os.PathLike[str],
    runtime_paths: Iterable[str | os.PathLike[str]],
    probe_bytes: int,
    timeout_seconds: float = 10.0,
) -> LinuxTmpfsQuotaProbe:
    """Actively verify a hard Bubblewrap tmpfs quota using trusted code only.

    The caller must provide a minimal, trusted read-only runtime allowlist.
    The probe creates a fresh mount namespace, disables networking and nested
    user namespaces, mounts a bounded tmpfs, and writes until the kernel
    returns ENOSPC. No plugin source or application objects are involved.
    """

    quota = _positive_integer(probe_bytes, "probe_bytes")
    if quota > _MAX_PROBE_BYTES:
        raise ValueError(f"probe_bytes must not exceed {_MAX_PROBE_BYTES}.")
    if isinstance(timeout_seconds, bool) or not isinstance(
        timeout_seconds, (int, float)
    ):
        raise TypeError("timeout_seconds must be a finite positive number.")
    timeout = float(timeout_seconds)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout_seconds must be finite and positive.")

    bwrap = Path(bubblewrap_path)
    interpreter = Path(python_executable)
    if not bwrap.is_absolute() or not interpreter.is_absolute():
        raise ValueError("Bubblewrap and Python executable paths must be absolute.")
    bwrap = bwrap.resolve(strict=True)
    interpreter = interpreter.resolve(strict=True)
    if not bwrap.is_file() or not interpreter.is_file():
        raise ValueError("Bubblewrap and Python executable must be files.")
    roots = _normalize_runtime_paths(runtime_paths, interpreter)

    command = [str(bwrap)]
    command.extend(
        [
            "--unshare-user",
            "--unshare-pid",
            "--unshare-net",
            "--unshare-ipc",
            "--unshare-uts",
            "--disable-userns",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
        ]
    )
    for root in roots:
        command.extend(["--ro-bind", str(root), str(root)])
    # Bubblewrap's --size applies to the immediately following --tmpfs.
    command.extend(
        [
            "--size",
            str(quota),
            "--tmpfs",
            "/workspace",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--chdir",
            "/workspace",
            "--",
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            _PROBE_SCRIPT,
            str(quota),
        ]
    )

    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={"PATH": os.defpath, "LANG": "C"},
        )
    except subprocess.TimeoutExpired:
        return LinuxTmpfsQuotaProbe(
            False, quota, None, None, None, "Bubblewrap quota probe timed out."
        )
    except OSError as exc:
        return LinuxTmpfsQuotaProbe(
            False,
            quota,
            None,
            None,
            None,
            f"Bubblewrap quota probe could not start: {type(exc).__name__}.",
        )

    if completed.returncode != 0:
        detail = (completed.stderr or "").strip().splitlines()
        reason = detail[-1][:300] if detail else (
            f"Bubblewrap probe exited with status {completed.returncode}."
        )
        return LinuxTmpfsQuotaProbe(
            False, quota, None, None, completed.returncode, reason
        )

    try:
        payload = json.loads(completed.stdout)
        written = payload["bytes_written"]
        error_number = payload["errno"]
        if (
            isinstance(written, bool)
            or not isinstance(written, int)
            or written <= 0
            or written > quota
            or error_number != errno.ENOSPC
        ):
            raise ValueError("Probe did not demonstrate the expected quota.")
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return LinuxTmpfsQuotaProbe(
            False,
            quota,
            None,
            None,
            completed.returncode,
            "Probe output did not confirm an ENOSPC quota boundary.",
        )

    return LinuxTmpfsQuotaProbe(
        True, quota, written, error_number, completed.returncode, None
    )


def require_linux_tmpfs_quota(
    *,
    bubblewrap_path: str | os.PathLike[str],
    python_executable: str | os.PathLike[str],
    runtime_paths: Iterable[str | os.PathLike[str]],
    probe_bytes: int,
    timeout_seconds: float = 10.0,
) -> LinuxTmpfsQuotaProbe:
    """Return successful quota evidence or fail closed."""
    result = probe_linux_tmpfs_quota(
        bubblewrap_path=bubblewrap_path,
        python_executable=python_executable,
        runtime_paths=runtime_paths,
        probe_bytes=probe_bytes,
        timeout_seconds=timeout_seconds,
    )
    if not result.available:
        raise SandboxUnavailableError(
            "Linux hard workspace quota is unavailable: "
            + (result.reason or "the active quota probe failed.")
        )
    return result
