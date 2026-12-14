"""Fail-closed assembly of per-run Windows sandbox resource owners.

The factory assembles ownership only. Workspace provisioning remains an
explicit injected dependency because this module must not imply ACL or hard
quota enforcement that has not been independently verified.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Protocol

from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_pipes import create_windows_host_pipe_endpoints
from .windows_run_resources import WindowsPreparedRunResources


class WorkspaceFactory(Protocol):
    def prepare(self, spec: object) -> object:
        """Return a per-run workspace owner exposing close()."""


@dataclass(frozen=True)
class RetainedPreparation:
    """References retained after an incomplete pre-return rollback.

    When recovery_owner is present, it must close successfully before any
    dependent owner in owners is released. owners are stored in acquisition
    order and are closed in reverse order.
    """

    owners: tuple[object, ...]
    failure: str
    recovery_owner: object | None = None


class WindowsRunResourceFactory:
    """Create IPC, AppContainer profile, and workspace owners for one run.

    No worker is launched or resumed here. A workspace factory must be
    explicitly injected; this class does not create directories or claim
    filesystem ACL, quota, or storage isolation enforcement.
    """

    def __init__(
        self,
        *,
        workspace_factory: WorkspaceFactory,
        profile_factory: Callable[[], object] = create_run_appcontainer_profile,
        ipc_factory: Callable[[], object] = create_windows_host_pipe_endpoints,
        require_windows: bool = True,
    ) -> None:
        if workspace_factory is None or not callable(
            getattr(workspace_factory, "prepare", None)
        ):
            raise TypeError("workspace_factory must provide prepare(spec).")
        if not callable(profile_factory):
            raise TypeError("profile_factory must be callable.")
        if not callable(ipc_factory):
            raise TypeError("ipc_factory must be callable.")
        self._workspace_factory = workspace_factory
        self._profile_factory = profile_factory
        self._ipc_factory = ipc_factory
        self._require_windows = bool(require_windows)
        self._lock = threading.RLock()
        self._retained: list[RetainedPreparation] = []

    @property
    def retained_preparations(self) -> tuple[RetainedPreparation, ...]:
        with self._lock:
            return tuple(self._retained)

    def prepare(self, spec: object) -> WindowsPreparedRunResources:
        """Acquire dependencies in order and return one aggregate owner."""
        import sys

        if self._require_windows and sys.platform != "win32":
            raise SandboxUnavailableError(
                "Windows run-resource preparation requires a Windows host."
            )

        workspace = profile = ipc = None
        acquired: list[object] = []
        try:
            workspace = self._workspace_factory.prepare(spec)
            self._require_owner("workspace", workspace)
            acquired.append(workspace)

            profile = self._profile_factory()
            self._require_owner("profile", profile)
            acquired.append(profile)

            ipc = self._ipc_factory()
            self._require_owner("ipc_endpoints", ipc)
            acquired.append(ipc)

            return WindowsPreparedRunResources(
                ipc_endpoints=ipc,
                profile=profile,
                workspace=workspace,
            )
        except BaseException as exc:
            cleanup_errors: list[str] = []
            retained: list[object] = []
            recovery_owner = getattr(exc, "recovery_owner", None)

            if recovery_owner is not None:
                # A provider may fail after acquiring a native resource but
                # before returning its owner (for example, AppContainer
                # profile creation). Do not release earlier dependencies
                # until this ambiguous partial resource has been recovered.
                try:
                    close = getattr(recovery_owner, "close", None)
                    if not callable(close):
                        raise TypeError(
                            "Provider exception recovery_owner must expose close()."
                        )
                    close()
                    recovery_owner = None
                except BaseException as cleanup_error:
                    cleanup_errors.append(
                        f"{type(cleanup_error).__name__}: {cleanup_error}"
                    )
                    record = RetainedPreparation(
                        owners=tuple(acquired),
                        failure="; ".join(cleanup_errors),
                        recovery_owner=recovery_owner,
                    )
                    with self._lock:
                        self._retained.append(record)
                    exc.add_note(
                        "Windows resource preparation recovery is incomplete; "
                        "the partial recovery owner and all previously acquired "
                        "dependencies remain retained by the factory: "
                        + record.failure
                    )
                    raise exc

            for owner in reversed(acquired):
                try:
                    owner.close()
                except BaseException as cleanup_error:
                    cleanup_errors.append(
                        f"{type(cleanup_error).__name__}: {cleanup_error}"
                    )
                    retained.append(owner)

            if retained:
                # The factory itself is a long-lived Coordinator collaborator.
                # Keep strong references here; never drop ambiguous ownership.
                record = RetainedPreparation(
                    owners=tuple(reversed(retained)),
                    failure="; ".join(cleanup_errors),
                )
                with self._lock:
                    self._retained.append(record)
                exc.add_note(
                    "Windows resource preparation rollback was incomplete; "
                    f"{len(retained)} owner(s) remain retained by the factory: "
                    + record.failure
                )
            raise

    @staticmethod
    def _require_owner(name: str, owner: object) -> None:
        if owner is None or not callable(getattr(owner, "close", None)):
            raise TypeError(
                f"{name} factory must return a non-null owner exposing close()."
            )

    def retry_retained_cleanup(self) -> None:
        """Retry pre-return rollback owners; retain any owner still failing."""
        with self._lock:
            pending = list(self._retained)
            self._retained.clear()

        still_retained: list[RetainedPreparation] = []
        errors: list[str] = []
        for record in pending:
            record_errors: list[str] = []
            recovery_owner = record.recovery_owner
            if recovery_owner is not None:
                try:
                    recovery_owner.close()
                except BaseException as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    errors.append(message)
                    still_retained.append(
                        RetainedPreparation(
                            owners=record.owners,
                            failure=message,
                            recovery_owner=recovery_owner,
                        )
                    )
                    # Dependent resources must remain alive until recovery
                    # has positively completed.
                    continue

            remaining: list[object] = []
            for owner in reversed(record.owners):
                try:
                    owner.close()
                except BaseException as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    remaining.append(owner)
                    record_errors.append(message)
                    errors.append(message)
            if remaining:
                still_retained.append(
                    RetainedPreparation(
                        owners=tuple(reversed(remaining)),
                        failure="; ".join(record_errors) or record.failure,
                    )
                )

        with self._lock:
            self._retained.extend(still_retained)
        if errors or still_retained:
            raise SandboxSetupError(
                "Windows resource-factory rollback remains incomplete: "
                + "; ".join(errors or [r.failure for r in still_retained])
            )
