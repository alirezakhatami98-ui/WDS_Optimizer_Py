"""Trusted, validated configuration for one sandbox execution."""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Integral, Real
from pathlib import Path


def _positive_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{name} must be a positive integer.")
    normalized = int(value)
    if normalized <= 0:
        raise ValueError(f"{name} must be positive.")
    return normalized


@dataclass(frozen=True)
class SandboxLimits:
    """Finite resource and transport limits supplied by trusted code.

    Numeric defaults are deliberately omitted until representative Python,
    NumPy, and algorithm workloads have been measured on supported hosts.
    Every limit is therefore explicit at construction time.
    """

    wall_clock_timeout_seconds: float
    cpu_time_seconds: int
    cpu_quota_us: int
    cpu_period_us: int
    memory_bytes: int
    max_processes: int
    max_frame_bytes: int
    max_stderr_bytes: int
    workspace_bytes: int

    def __post_init__(self) -> None:
        timeout = self.wall_clock_timeout_seconds
        if isinstance(timeout, bool) or not isinstance(timeout, Real):
            raise TypeError(
                "wall_clock_timeout_seconds must be a finite positive number."
            )
        timeout = float(timeout)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(
                "wall_clock_timeout_seconds must be finite and positive."
            )
        object.__setattr__(self, "wall_clock_timeout_seconds", timeout)

        for name in (
            "cpu_time_seconds",
            "cpu_quota_us",
            "cpu_period_us",
            "memory_bytes",
            "max_processes",
            "max_frame_bytes",
            "max_stderr_bytes",
            "workspace_bytes",
        ):
            object.__setattr__(
                self, name, _positive_integer(getattr(self, name), name)
            )


@dataclass(frozen=True)
class SandboxConfig:
    """Trusted configuration for a single one-shot worker.

    Paths are normalized to absolute paths. This object contains no plugin-
    controlled values and does not itself create or weaken an OS sandbox.
    """

    limits: SandboxLimits
    worker_entrypoint: Path
    runtime_paths: tuple[Path, ...]
    dependency_paths: tuple[Path, ...] = ()
    workspace_root: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.limits, SandboxLimits):
            raise TypeError("limits must be a SandboxLimits instance.")

        worker = Path(self.worker_entrypoint)
        if not worker.is_absolute():
            raise ValueError("worker_entrypoint must be an absolute path.")
        object.__setattr__(self, "worker_entrypoint", worker.resolve())

        runtime = self._normalize_paths(self.runtime_paths, "runtime_paths")
        dependencies = self._normalize_paths(
            self.dependency_paths, "dependency_paths"
        )
        if not runtime:
            raise ValueError("runtime_paths must not be empty.")
        object.__setattr__(self, "runtime_paths", runtime)
        object.__setattr__(self, "dependency_paths", dependencies)

        if self.workspace_root is not None:
            workspace = Path(self.workspace_root)
            if not workspace.is_absolute():
                raise ValueError("workspace_root must be an absolute path.")
            object.__setattr__(self, "workspace_root", workspace.resolve())

    @staticmethod
    def _normalize_paths(
        values: tuple[Path, ...], name: str
    ) -> tuple[Path, ...]:
        if not isinstance(values, tuple):
            raise TypeError(f"{name} must be a tuple of paths.")
        normalized: list[Path] = []
        for value in values:
            path = Path(value)
            if not path.is_absolute():
                raise ValueError(f"Every {name} entry must be absolute.")
            normalized.append(path.resolve())
        return tuple(normalized)
