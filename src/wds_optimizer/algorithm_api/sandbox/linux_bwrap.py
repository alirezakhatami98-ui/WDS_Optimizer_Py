"""Trusted Bubblewrap launch handshake for the Linux sandbox.

Starts Bubblewrap behind a pre-execution gate, obtains the sandbox child PID
from its info descriptor, attaches that paused process to its delegated cgroup,
and releases it only after placement succeeds. This is not the full supervisor.
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .errors import (
    SandboxProcessError,
    SandboxProtocolError,
    SandboxSetupError,
    SandboxTimeoutError,
    SandboxUnavailableError,
)
from .linux_cgroup import LinuxRunCgroup
from .linux_seccomp import SeccompFilter

_MAX_INFO_BYTES = 4096
_DEFAULT_LAUNCH_TIMEOUT_SECONDS = 10.0
_TERMINATE_WAIT_SECONDS = 1.0
_RESERVED_OPTIONS = frozenset(
    {"--seccomp", "--block-fd", "--info-fd", "--as-pid-1", "--die-with-parent"}
)
_REQUIRED_SANDBOX_FLAGS = frozenset(
    {
        "--unshare-user",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
        "--unshare-uts",
        "--clearenv",
        "--new-session",
        "--size",
        "--ro-bind",
        "--tmpfs",
        "--proc",
        "--dev",
        "--chdir",
    }
)


@dataclass(frozen=True)
class LinuxBubblewrapLaunch:
    """Successful launch handoff; the caller owns subsequent supervision."""

    process: subprocess.Popen[bytes]
    sandbox_pid: int


def _validate_tokens(values: Sequence[str], name: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of strings.")
    normalized = tuple(values)
    if not normalized or any(not isinstance(item, str) or not item for item in normalized):
        raise ValueError(f"{name} must contain non-empty strings.")
    if any("\x00" in item for item in normalized):
        raise ValueError(f"{name} must not contain NUL characters.")
    return normalized


def _pid_max() -> int:
    try:
        value = int(Path("/proc/sys/kernel/pid_max").read_text(encoding="ascii").strip())
    except (OSError, UnicodeError, ValueError) as exc:
        raise SandboxUnavailableError("Could not determine the host PID range.") from exc
    if value <= 1:
        raise SandboxUnavailableError("The host reported an invalid PID range.")
    return value


def _read_proc_parent_pid(pid: int) -> int:
    """Read PPid from /proc/<pid>/stat despite spaces in the comm field."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    except (OSError, UnicodeError) as exc:
        raise SandboxProcessError(
            "The Bubblewrap sandbox child disappeared before cgroup placement."
        ) from exc
    closing = raw.rfind(")")
    if closing < 0:
        raise SandboxProtocolError("The sandbox child /proc stat record is malformed.")
    fields = raw[closing + 1 :].split()
    if len(fields) < 2:
        raise SandboxProtocolError("The sandbox child /proc stat record is truncated.")
    try:
        return int(fields[1])
    except ValueError as exc:
        raise SandboxProtocolError("The sandbox child PPid is malformed.") from exc


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_info_record(
    fd: int,
    *,
    process: subprocess.Popen[bytes],
    deadline: float,
    max_bytes: int = _MAX_INFO_BYTES,
) -> dict[str, object]:
    chunks = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SandboxTimeoutError("Timed out waiting for Bubblewrap info descriptor.")
        readable, _, _ = select.select([fd], [], [], remaining)
        if not readable:
            raise SandboxTimeoutError("Timed out waiting for Bubblewrap info descriptor.")
        chunk = os.read(fd, min(1024, max_bytes + 1 - len(chunks)))
        if not chunk:
            break
        chunks.extend(chunk)
        if len(chunks) > max_bytes:
            raise SandboxProtocolError("Bubblewrap info record exceeds its size limit.")
        # Bubblewrap emits a complete JSON document ending in a newline.
        # Do not wait for EOF: the sandbox child may inherit this descriptor.
        if chunks.endswith(b"}\n") or chunks.endswith(b"}\r\n"):
            break
    if not chunks:
        if process.poll() is not None:
            raise SandboxProcessError(
                "Bubblewrap exited before reporting its sandbox child PID."
            )
        raise SandboxProtocolError("Bubblewrap returned an empty info record.")
    try:
        decoded = chunks.decode("utf-8", errors="strict")
        payload = json.loads(decoded, object_pairs_hook=_unique_json_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise SandboxProtocolError("Bubblewrap info descriptor returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise SandboxProtocolError("Bubblewrap info JSON must be an object.")
    return payload


def _validate_sandbox_pid(
    payload: dict[str, object],
    *,
    launcher_pid: int,
    pid_max: int | None = None,
    parent_pid_reader: Callable[[int], int] = _read_proc_parent_pid,
) -> int:
    pid = payload.get("child-pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1:
        raise SandboxProtocolError("Bubblewrap reported an invalid child-pid.")
    upper_bound = _pid_max() if pid_max is None else pid_max
    if pid >= upper_bound:
        raise SandboxProtocolError("Bubblewrap child-pid is outside the host PID range.")
    if parent_pid_reader(pid) != launcher_pid:
        raise SandboxProtocolError(
            "The reported sandbox child is not a child of the Bubblewrap launcher."
        )
    return pid


def _stop_launcher(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except OSError:
        pass
    try:
        process.wait(timeout=_TERMINATE_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=_TERMINATE_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            pass


def _cleanup_run_cgroup(run_cgroup: LinuxRunCgroup) -> None:
    """Wait briefly for parent-death cleanup, then remove the empty cgroup."""
    deadline = time.monotonic() + _TERMINATE_WAIT_SECONDS
    while True:
        try:
            run_cgroup.cleanup()
            return
        except SandboxSetupError as exc:
            if "processes remain attached" not in str(exc):
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def _launch_bubblewrap_worker_impl(
    *,
    bubblewrap_executable: str | os.PathLike[str],
    sandbox_args: Sequence[str],
    worker_command: Sequence[str],
    seccomp_filter: SeccompFilter,
    run_cgroup: LinuxRunCgroup,
    launch_timeout_seconds: float = _DEFAULT_LAUNCH_TIMEOUT_SECONDS,
    popen_factory: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
) -> LinuxBubblewrapLaunch:
    """Launch behind Bubblewrap's gate and attach the sandbox PID before release.

    sandbox_args must be trusted arguments from the sandbox command builder and
    include --unshare-pid. The caller retains cgroup ownership after success.
    On failure this function terminates Bubblewrap and attempts to remove the
    now-empty run cgroup. The Seccomp descriptor is consumed by this one-shot
    launch and closed on every path.
    """
    if not sys.platform.startswith("linux"):
        raise SandboxUnavailableError("Bubblewrap launch requires a Linux host.")
    if not isinstance(seccomp_filter, SeccompFilter):
        raise TypeError("seccomp_filter must be a SeccompFilter instance.")
    if not isinstance(run_cgroup, LinuxRunCgroup):
        raise TypeError("run_cgroup must be a LinuxRunCgroup instance.")
    if (
        isinstance(launch_timeout_seconds, bool)
        or not isinstance(launch_timeout_seconds, (int, float))
        or not 0 < launch_timeout_seconds < float("inf")
    ):
        raise ValueError("launch_timeout_seconds must be finite and positive.")

    trusted_args = _validate_tokens(sandbox_args, "sandbox_args")
    command = _validate_tokens(worker_command, "worker_command")
    missing_flags = _REQUIRED_SANDBOX_FLAGS - set(trusted_args)
    if missing_flags:
        raise ValueError(
            "sandbox_args are missing mandatory isolation flags: "
            + ", ".join(sorted(missing_flags))
        )
    if any(
        item == "--" or item.split("=", 1)[0] in _RESERVED_OPTIONS
        for item in trusted_args
    ):
        raise ValueError("sandbox_args must not override launch-owned Bubblewrap options.")
    size_positions = [
        index for index, item in enumerate(trusted_args) if item == "--size"
    ]
    tmpfs_positions = [
        index for index, item in enumerate(trusted_args) if item == "--tmpfs"
    ]
    if (
        len(size_positions) != 1
        or len(tmpfs_positions) != 1
        or size_positions[0] + 2 != tmpfs_positions[0]
        or trusted_args[size_positions[0] + 1]
        != str(run_cgroup.limits.workspace_bytes)
    ):
        raise ValueError(
            "sandbox_args must place one tmpfs immediately after --size and set "
            "that size to the configured workspace_bytes."
        )
    if not Path(command[0]).is_absolute():
        raise ValueError("worker executable must be an absolute path.")

    executable = Path(bubblewrap_executable)
    if not executable.is_absolute():
        raise ValueError("bubblewrap_executable must be an absolute path.")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise SandboxUnavailableError(
            "The configured Bubblewrap executable is missing or not executable."
        )

    deadline = time.monotonic() + float(launch_timeout_seconds)
    block_read = block_write = info_read = info_write = -1
    process: subprocess.Popen[bytes] | None = None
    try:
        block_read, block_write = os.pipe()
        info_read, info_write = os.pipe()
        seccomp_fd = seccomp_filter.fd
        argv = [
            str(executable), "--die-with-parent", "--as-pid-1",
            "--seccomp", str(seccomp_fd),
            "--block-fd", str(block_read),
            "--info-fd", str(info_write),
            *trusted_args, "--", *command,
        ]
        process = popen_factory(
            argv,
            pass_fds=(seccomp_fd, block_read, info_write),
            close_fds=True,
            cwd="/",
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        os.close(block_read)
        block_read = -1
        os.close(info_write)
        info_write = -1
        seccomp_filter.close()

        payload = _read_info_record(info_read, process=process, deadline=deadline)
        sandbox_pid = _validate_sandbox_pid(payload, launcher_pid=process.pid)
        if process.poll() is not None:
            raise SandboxProcessError(
                "Bubblewrap exited before the sandbox child could be released."
            )

        run_cgroup.attach_process(sandbox_pid)
        try:
            members = {
                int(value)
                for value in (run_cgroup.path / "cgroup.procs")
                .read_text(encoding="ascii")
                .split()
            }
        except (OSError, UnicodeError, ValueError) as exc:
            raise SandboxSetupError(
                "Could not verify sandbox child cgroup placement."
            ) from exc
        if sandbox_pid not in members or os.getpid() in members:
            raise SandboxSetupError(
                "Cgroup placement verification failed or included the supervisor."
            )

        if time.monotonic() >= deadline:
            raise SandboxTimeoutError("Bubblewrap launch handshake exceeded its deadline.")
        if os.write(block_write, b"\x01") != 1:
            raise SandboxSetupError("Could not release the Bubblewrap pre-execution gate.")
        os.close(block_write)
        block_write = -1
        return LinuxBubblewrapLaunch(process=process, sandbox_pid=sandbox_pid)

    except Exception as launch_error:
        if process is not None:
            _stop_launcher(process)
        try:
            _cleanup_run_cgroup(run_cgroup)
        except Exception as cleanup_error:
            launch_error.add_note(
                "Run-cgroup cleanup also failed: "
                + f"{type(cleanup_error).__name__}: {cleanup_error}"
            )
        raise
    finally:
        for fd in (block_read, block_write, info_read, info_write):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        seccomp_filter.close()



def launch_bubblewrap_worker(
    *,
    bubblewrap_executable: str | os.PathLike[str],
    sandbox_args: Sequence[str],
    worker_command: Sequence[str],
    seccomp_filter: SeccompFilter,
    run_cgroup: LinuxRunCgroup,
    launch_timeout_seconds: float = _DEFAULT_LAUNCH_TIMEOUT_SECONDS,
    popen_factory: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
) -> LinuxBubblewrapLaunch:
    """Perform one launch attempt and consume the Seccomp descriptor.

    The filter descriptor is closed even when trusted arguments or host paths
    fail validation before Bubblewrap is spawned.
    """
    if not isinstance(seccomp_filter, SeccompFilter):
        raise TypeError("seccomp_filter must be a SeccompFilter instance.")
    try:
        return _launch_bubblewrap_worker_impl(
            bubblewrap_executable=bubblewrap_executable,
            sandbox_args=sandbox_args,
            worker_command=worker_command,
            seccomp_filter=seccomp_filter,
            run_cgroup=run_cgroup,
            launch_timeout_seconds=launch_timeout_seconds,
            popen_factory=popen_factory,
        )
    except Exception as launch_error:
        if isinstance(run_cgroup, LinuxRunCgroup):
            try:
                _cleanup_run_cgroup(run_cgroup)
            except Exception as cleanup_error:
                launch_error.add_note(
                    "Run-cgroup cleanup also failed: "
                    + f"{type(cleanup_error).__name__}: {cleanup_error}"
                )
        raise
    finally:
        seccomp_filter.close()
