"""Prepared per-run resource ownership for the Windows sandbox.

This is an ownership bundle, not a production ResourceFactory. It does not
provision storage, configure ACLs, verify quotas, or authorize Worker resume.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from .errors import SandboxSetupError
from .windows_process import (
    WindowsPartialProcessOwner,
    WindowsPartialProcessRecoveryRegistry,
)


@dataclass
class WindowsPreparedRunResources:
    """Own IPC, AppContainer profile, workspace lease, and partial recovery.

    Partial process owners are drained before any dependency they may still
    need is released. If recovery is incomplete, close() stops immediately and
    retains every dependent resource. Successfully closed owners are removed
    individually so a later close() retries only unfinished cleanup.
    """

    ipc_endpoints: object
    profile: object
    workspace: object
    recovery_registry: WindowsPartialProcessRecoveryRegistry = field(
        default_factory=WindowsPartialProcessRecoveryRegistry
    )
    _closed: bool = field(default=False, init=False, repr=False)
    _lock: threading.RLock = field(
        default_factory=threading.RLock, init=False, repr=False
    )

    def __post_init__(self) -> None:
        for name, owner in (
            ("ipc_endpoints", self.ipc_endpoints),
            ("profile", self.profile),
            ("workspace", self.workspace),
        ):
            if owner is None or not callable(getattr(owner, "close", None)):
                raise TypeError(f"{name} must be a non-null owner exposing close().")
        if not isinstance(
            self.recovery_registry, WindowsPartialProcessRecoveryRegistry
        ):
            raise TypeError(
                "recovery_registry must be a WindowsPartialProcessRecoveryRegistry."
            )

    @property
    def is_closed(self) -> bool:
        return self._closed

    def retain_recovery_owner(self, owner: WindowsPartialProcessOwner) -> None:
        """Accept ownership of an ambiguous partial Worker setup."""
        with self._lock:
            if self._closed:
                raise SandboxSetupError(
                    "Cannot retain a recovery owner after resources are closed."
                )
            self.recovery_registry.retain(owner)

    def close(self) -> None:
        """Drain process recovery first, then release remaining dependencies."""
        with self._lock:
            if self._closed:
                return

            # Never release IPC/profile/workspace dependencies while a partial
            # process may still be alive or may still own inherited resources.
            self.recovery_registry.close_all()

            errors: list[str] = []
            # Reverse dependency order after process exit has been confirmed.
            for attribute in ("ipc_endpoints", "profile", "workspace"):
                owner = getattr(self, attribute)
                if owner is None:
                    continue
                try:
                    owner.close()
                except Exception as exc:
                    errors.append(f"{attribute} cleanup failed: {exc}")
                else:
                    setattr(self, attribute, None)

            if errors:
                raise SandboxSetupError(
                    "Prepared Windows run-resource cleanup remains incomplete: "
                    + "; ".join(errors)
                )
            self._closed = True
