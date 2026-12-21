"""Limits for one sandboxed plugin run."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

_MiB = 1024 * 1024


@dataclass(frozen=True)
class SandboxLimits:
    """Resource limits enforced by the host process.

    ``max_evaluations`` counts candidate designs (columns) the plugin
    asks the host to evaluate.  ``None`` means "derive from the run
    configuration": ``evaluation_multiplier * NS * (MaxGen + 1)``,
    a generous runaway guard rather than a tight budget.
    """
    wall_timeout_s: float = 1800.0
    cancel_grace_s: float = 5.0
    max_evaluations: Optional[int] = None
    evaluation_multiplier: int = 5
    max_frame_bytes: int = 16 * _MiB
    max_batch: int = 50_000
    max_progress_bytes: int = 256 * 1024
    max_error_chars: int = 4000
    stderr_tail_bytes: int = 16 * 1024
    # Windows Job Object (ignored on other platforms). The memory cap is
    # per process (committed memory); ``None`` disables it.
    use_job_object: bool = True
    # Soft audit-hook guard inside the worker (no processes, network or
    # writes outside the work folder). Not a security boundary.
    guard_enabled: bool = True
    inspect_timeout_s: float = 30.0
    memory_limit_bytes: Optional[int] = 2 * 1024 * _MiB

    def resolve_max_evaluations(self, config) -> int:
        if self.max_evaluations is not None:
            return int(self.max_evaluations)
        ns = int(getattr(config, "NS", 100))
        max_gen = int(getattr(config, "MaxGen", 500))
        return max(1, self.evaluation_multiplier * ns * (max_gen + 1))

    @classmethod
    def from_env(cls) -> "SandboxLimits":
        """Defaults, overridable with WDS_SANDBOX_TIMEOUT_S,
        WDS_SANDBOX_MAX_EVALS and WDS_SANDBOX_MEMORY_MB (invalid values
        are ignored)."""
        kwargs = {}
        raw = os.environ.get("WDS_SANDBOX_TIMEOUT_S")
        if raw:
            try:
                value = float(raw)
                if value > 0:
                    kwargs["wall_timeout_s"] = value
            except ValueError:
                pass
        raw = os.environ.get("WDS_SANDBOX_MAX_EVALS")
        if raw:
            try:
                value = int(raw)
                if value > 0:
                    kwargs["max_evaluations"] = value
            except ValueError:
                pass
        raw = os.environ.get("WDS_SANDBOX_MEMORY_MB")
        if raw:
            try:
                value = int(raw)
                if value > 0:
                    kwargs["memory_limit_bytes"] = value * _MiB
            except ValueError:
                pass
        return cls(**kwargs)
