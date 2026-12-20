"""Handle-backed inventory of trusted paths for one Worker file policy.

This module validates filesystem object identity before any ACL mutation. It
does not change descriptors, grant access, or prove AppContainer access.
"""
from __future__ import annotations

import ntpath
from dataclasses import dataclass
from typing import Callable

from .errors import SandboxSetupError
from .windows_acl import (
    WindowsPathSecuritySnapshot,
    inspect_trusted_windows_path,
)
from .worker_file_access_policy import WorkerFileAccessPolicy


@dataclass(frozen=True, slots=True)
class WorkerFileAccessInventoryEntry:
    """Non-sensitive identity facts for one inspected policy root."""

    role: str
    configured_path: str
    final_path: str
    is_directory: bool
    volume_serial_number: int
    file_index: int
    link_count: int
    dacl_protected: bool


@dataclass(frozen=True, slots=True)
class WorkerFileAccessInventory:
    """Immutable, handle-inspected roots bound to a single policy."""

    entries: tuple[WorkerFileAccessInventoryEntry, ...]

    def entries_for(self, role: str) -> tuple[WorkerFileAccessInventoryEntry, ...]:
        if role not in {"runtime", "workspace", "protected"}:
            raise ValueError("role must be runtime, workspace, or protected.")
        return tuple(entry for entry in self.entries if entry.role == role)


_PathInspector = Callable[..., WindowsPathSecuritySnapshot]


def _path_key(value: str) -> str:
    return ntpath.normcase(ntpath.normpath(value))


def inspect_worker_file_access_policy(
    policy: WorkerFileAccessPolicy,
    *,
    _inspector: _PathInspector | None = None,
) -> WorkerFileAccessInventory:
    """Inspect every trusted root through the existing native handle walker.

    Runtime and workspace roots must be directories. Protected roots may be
    files or directories because the policy can protect either an installation
    tree or a specific Host artifact. The native inspector opens every path
    component without following reparse points and requires persistent NTFS
    ACL support.

    This is still an inventory operation, not an authorization decision. No
    security descriptor is changed and no Worker access is granted.
    """
    if not isinstance(policy, WorkerFileAccessPolicy):
        raise TypeError("policy must be a WorkerFileAccessPolicy.")

    inspector = _inspector or inspect_trusted_windows_path
    requested: list[tuple[str, str, bool | None]] = [
        ("runtime", path, True) for path in policy.runtime_roots
    ]
    requested.append(("workspace", policy.workspace_root, True))
    requested.extend(
        ("protected", path, None) for path in policy.protected_paths
    )

    entries: list[WorkerFileAccessInventoryEntry] = []
    seen_objects: dict[tuple[int, int], str] = {}
    for role, configured_path, expected_directory in requested:
        snapshot = inspector(
            configured_path,
            expected_directory=expected_directory,
        )
        if not isinstance(snapshot, WindowsPathSecuritySnapshot):
            raise TypeError(
                "The trusted path inspector must return WindowsPathSecuritySnapshot."
            )
        if _path_key(snapshot.path) != _path_key(configured_path):
            raise SandboxSetupError(
                "A trusted policy root resolved to a different filesystem path."
            )
        if expected_directory is not None and snapshot.is_directory is not expected_directory:
            expected = "directory" if expected_directory else "file"
            raise SandboxSetupError(
                f"The {role} policy root must identify a {expected}."
            )
        if (
            type(snapshot.volume_serial_number) is not int
            or snapshot.volume_serial_number < 0
            or type(snapshot.file_index) is not int
            or snapshot.file_index < 0
            or type(snapshot.link_count) is not int
            or snapshot.link_count < 1
        ):
            raise SandboxSetupError(
                "The trusted path inspector returned invalid filesystem identity metadata."
            )

        identity = (snapshot.volume_serial_number, snapshot.file_index)
        previous_path = seen_objects.get(identity)
        if previous_path is not None:
            raise SandboxSetupError(
                "Distinct Worker policy roots resolve to the same filesystem object."
            )
        seen_objects[identity] = snapshot.path

        entries.append(
            WorkerFileAccessInventoryEntry(
                role=role,
                configured_path=configured_path,
                final_path=snapshot.path,
                is_directory=snapshot.is_directory,
                volume_serial_number=snapshot.volume_serial_number,
                file_index=snapshot.file_index,
                link_count=snapshot.link_count,
                dacl_protected=snapshot.dacl_protected,
            )
        )

    return WorkerFileAccessInventory(entries=tuple(entries))
