"""Active cgroup v2 resource controls for one Linux sandbox worker.

The manager only operates inside an explicitly delegated subtree. It never
writes to the delegated root or changes controller delegation. The caller
must place the supervisor in a separate descendant cgroup before using it.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import SandboxLimits
from .errors import (
    SandboxResourceLimitError,
    SandboxSetupError,
    SandboxUnavailableError,
)

_REQUIRED_CONTROLLERS = frozenset({"cpu", "memory", "pids"})
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MIN_CPU_PERIOD_US = 1_000
_MAX_CPU_PERIOD_US = 1_000_000


def _is_cgroup2_path(
    path: Path, *, mountinfo_text: str | None = None
) -> bool:
    """Verify that path is below a mount reported as cgroup2 by the kernel."""
    if mountinfo_text is None:
        try:
            mountinfo_text = Path("/proc/self/mountinfo").read_text(
                encoding="utf-8"
            )
        except (OSError, UnicodeError):
            return False

    for line in mountinfo_text.splitlines():
        if " - " not in line:
            continue
        left, right = line.split(" - ", 1)
        fields = left.split()
        right_fields = right.split()
        if len(fields) < 5 or not right_fields or right_fields[0] != "cgroup2":
            continue
        mountpoint = re.sub(
            r"\\([0-7]{3})",
            lambda match: chr(int(match.group(1), 8)),
            fields[4],
        )
        try:
            relative = path.relative_to(Path(mountpoint))
        except ValueError:
            continue
        # The delegated root must be a subtree, not the system cgroup2 mount root.
        if relative.parts:
            return True
    return False


def _read_words(path: Path) -> frozenset[str]:
    try:
        return frozenset(path.read_text(encoding="ascii").split())
    except (OSError, UnicodeError) as exc:
        raise SandboxUnavailableError(
            f"Required cgroup v2 file is unavailable: {path.name}."
        ) from exc


def _read_scalar(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise SandboxUnavailableError(
            f"Could not inspect cgroup v2 {label}."
        ) from exc


def _read_process_ids(path: Path) -> frozenset[int]:
    try:
        raw = path.read_text(encoding="ascii")
        values = {int(item) for item in raw.split()}
    except (OSError, UnicodeError, ValueError) as exc:
        raise SandboxUnavailableError(
            f"Could not inspect cgroup process membership: {path.name}."
        ) from exc
    if any(pid <= 0 for pid in values):
        raise SandboxUnavailableError("Cgroup contains an invalid process ID.")
    return frozenset(values)


def _write_control(path: Path, value: str, label: str) -> None:
    try:
        path.write_text(value, encoding="ascii")
    except OSError as exc:
        raise SandboxSetupError(
            f"Could not apply cgroup v2 {label} control."
        ) from exc


def _parse_cpu_usage_usec(path: Path) -> int:
    try:
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError) as exc:
        raise SandboxResourceLimitError(
            "Could not read the worker's cumulative cgroup CPU usage."
        ) from exc

    for line in lines:
        fields = line.split()
        if len(fields) == 2 and fields[0] == "usage_usec":
            try:
                value = int(fields[1])
            except ValueError as exc:
                raise SandboxResourceLimitError(
                    "The cgroup CPU usage counter is malformed."
                ) from exc
            if value < 0:
                break
            return value
    raise SandboxResourceLimitError(
        "The cgroup CPU usage counter is missing or invalid."
    )


@dataclass
class LinuxRunCgroup:
    """A single configured worker cgroup owned by the supervisor."""

    path: Path
    limits: SandboxLimits
    _closed: bool = False

    def attach_process(self, pid: int) -> None:
        """Move a trusted, already-created worker PID into this cgroup.

        The process must still be paused and unable to execute untrusted code.
        The worker bootstrap must not be resumed until this call succeeds.
        """
        if self._closed:
            raise SandboxSetupError("Cannot attach a process to a closed cgroup.")
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            raise ValueError("pid must be a positive integer.")
        _write_control(self.path / "cgroup.procs", str(pid), "process placement")

    def cpu_usage_usec(self) -> int:
        if self._closed:
            raise SandboxResourceLimitError("The worker cgroup is already closed.")
        return _parse_cpu_usage_usec(self.path / "cpu.stat")

    def cpu_time_limit_exceeded(self) -> bool:
        """Return whether cumulative CPU use reached the configured hard limit.

        A supervisor must poll this counter and terminate the worker process
        immediately when this method returns True. cpu.max alone is only a
        rate limit; it does not enforce this cumulative budget.
        """
        limit_usec = self.limits.cpu_time_seconds * 1_000_000
        return self.cpu_usage_usec() >= limit_usec

    def cleanup(self) -> None:
        """Remove the run cgroup only after all worker processes have exited."""
        if self._closed:
            return
        if not self.path.exists():
            self._closed = True
            return
        remaining = _read_process_ids(self.path / "cgroup.procs")
        if remaining:
            raise SandboxSetupError(
                "Cannot remove a worker cgroup while processes remain attached."
            )
        try:
            self.path.rmdir()
        except OSError as exc:
            raise SandboxSetupError(
                "Could not remove the empty worker cgroup."
            ) from exc
        self._closed = True


def create_linux_run_cgroup(
    *,
    delegated_root: str | os.PathLike[str],
    supervisor_cgroup: str | os.PathLike[str],
    limits: SandboxLimits,
    run_id: str | None = None,
) -> LinuxRunCgroup:
    """Create and configure one child cgroup under a pre-delegated v2 root.

    Preconditions are intentionally strict:
    - all required controllers must already be enabled for children;
    - the delegated root must contain no processes (cgroup v2 domain rule);
    - the current supervisor PID must be in a separate descendant cgroup;
    - no parent controller or hierarchy setting is changed here.

    A worker must be created paused, attached with attach_process(), and
    only then resumed. Failure at any stage leaves no usable worker cgroup.
    """
    if not isinstance(limits, SandboxLimits):
        raise TypeError("limits must be a SandboxLimits instance.")
    if not (_MIN_CPU_PERIOD_US <= limits.cpu_period_us <= _MAX_CPU_PERIOD_US):
        raise ValueError(
            "cpu_period_us must be between 1000 and 1000000 microseconds."
        )
    if limits.cpu_quota_us < 1_000:
        raise ValueError("cpu_quota_us must be at least 1000 microseconds.")

    root_input = Path(delegated_root)
    supervisor_input = Path(supervisor_cgroup)
    if not root_input.is_absolute() or not supervisor_input.is_absolute():
        raise ValueError("Cgroup paths must be absolute.")

    try:
        root = root_input.resolve(strict=True)
        supervisor = supervisor_input.resolve(strict=True)
        supervisor_relative = supervisor.relative_to(root)
    except (OSError, ValueError) as exc:
        raise SandboxUnavailableError(
            "The supervisor cgroup must exist inside the delegated subtree."
        ) from exc

    if not supervisor_relative.parts:
        raise SandboxUnavailableError(
            "The supervisor must run in a separate child cgroup, not the delegated root."
        )
    if not _is_cgroup2_path(root):
        raise SandboxUnavailableError(
            "The delegated root is not inside a mounted cgroup v2 subtree."
        )

    if _read_scalar(root / "cgroup.type", "delegated root type") != "domain":
        raise SandboxUnavailableError(
            "The delegated cgroup root must be a domain cgroup."
        )
    if _read_scalar(supervisor / "cgroup.type", "supervisor cgroup type") != "domain":
        raise SandboxUnavailableError(
            "The supervisor must run in a domain child cgroup."
        )

    controllers = _read_words(root / "cgroup.controllers")
    subtree = frozenset(
        item.lstrip("+") for item in _read_words(root / "cgroup.subtree_control")
    )
    missing_available = _REQUIRED_CONTROLLERS - controllers
    missing_enabled = _REQUIRED_CONTROLLERS - subtree
    if missing_available or missing_enabled:
        missing = sorted(missing_available | missing_enabled)
        raise SandboxUnavailableError(
            "Required delegated cgroup v2 controllers are unavailable or disabled: "
            + ", ".join(missing)
            + "."
        )

    root_processes = _read_process_ids(root / "cgroup.procs")
    if root_processes:
        raise SandboxUnavailableError(
            "The delegated cgroup root must be process-free before creating worker cgroups."
        )

    supervisor_processes = _read_process_ids(supervisor / "cgroup.procs")
    if os.getpid() not in supervisor_processes:
        raise SandboxUnavailableError(
            "The current supervisor process is not in the declared supervisor cgroup."
        )

    if run_id is None:
        run_id = uuid.uuid4().hex
    if not isinstance(run_id, str) or not _RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("run_id must contain 1-64 ASCII letters, digits, '_' or '-'.")

    run_path = root / f"wds-run-{run_id}"
    try:
        run_path.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise SandboxSetupError("The requested worker cgroup already exists.") from exc
    except OSError as exc:
        raise SandboxSetupError("Could not create the worker cgroup.") from exc

    try:
        cpu_max = f"{limits.cpu_quota_us} {limits.cpu_period_us}"
        _write_control(run_path / "cpu.max", cpu_max, "CPU rate")
        _write_control(run_path / "memory.max", str(limits.memory_bytes), "memory")
        _write_control(run_path / "pids.max", str(limits.max_processes), "task count")

        try:
            actual_cpu_max = (run_path / "cpu.max").read_text(
                encoding="ascii"
            ).strip()
            actual_memory = (run_path / "memory.max").read_text(
                encoding="ascii"
            ).strip()
            actual_pids = (run_path / "pids.max").read_text(
                encoding="ascii"
            ).strip()
        except (OSError, UnicodeError) as exc:
            raise SandboxSetupError(
                "Could not verify the configured worker cgroup limits."
            ) from exc
        if (
            actual_cpu_max != cpu_max
            or actual_memory != str(limits.memory_bytes)
            or actual_pids != str(limits.max_processes)
        ):
            raise SandboxSetupError(
                "The worker cgroup did not retain the requested resource limits."
            )
    except Exception:
        try:
            run_path.rmdir()
        except OSError:
            pass
        raise

    return LinuxRunCgroup(path=run_path, limits=limits)
