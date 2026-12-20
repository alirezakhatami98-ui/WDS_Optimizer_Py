"""Pure path classification for the initial Windows Worker file policy.

This module performs syntax and relationship checks only. It does not inspect
or mutate filesystem objects, calculate Windows access masks, or claim that an
AppContainer can or cannot access a path. Native handle inspection and actual
in-container probes are separate mandatory M3 gates.
"""
from __future__ import annotations

import ntpath
from dataclasses import dataclass

from .errors import SandboxSetupError


def _normalize_local_path(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"{label} must be a non-empty NUL-free Windows path.")
    if value.startswith("\\\\"):
        raise SandboxSetupError(
            f"{label} must not be a UNC, extended-device, or device path."
        )

    drive, tail = ntpath.splitdrive(value)
    if (
        len(drive) != 2
        or drive[1] != ":"
        or not tail.startswith("\\")
        or ":" in tail
    ):
        raise SandboxSetupError(
            f"{label} must be a local absolute drive path without an alternate stream."
        )

    components = tail.split("\\")
    if any(component in {".", ".."} for component in components):
        raise SandboxSetupError(f"{label} must not contain dot path components.")
    if any(component.endswith((" ", ".")) for component in components if component):
        raise SandboxSetupError(
            f"{label} contains a Windows path component with a trailing space or dot."
        )

    normalized = ntpath.normpath(value)
    if ntpath.dirname(normalized) == normalized:
        raise SandboxSetupError(f"{label} must not be a volume root.")
    return normalized


def _key(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path))


def _contains(parent: str, child: str) -> bool:
    try:
        common = ntpath.commonpath((parent, child))
    except ValueError:
        return False
    return _key(common) == _key(parent)


def _require_disjoint(paths: tuple[str, ...], label: str) -> None:
    keys = [_key(path) for path in paths]
    if len(set(keys)) != len(keys):
        raise SandboxSetupError(f"{label} contains duplicate paths.")
    for index, left in enumerate(paths):
        for right in paths[index + 1 :]:
            if _contains(left, right) or _contains(right, left):
                raise SandboxSetupError(
                    f"{label} contains overlapping or nested paths."
                )


@dataclass(frozen=True, slots=True)
class WorkerFileAccessPolicy:
    """Trusted classification of paths relevant to one Worker execution.

    runtime_roots are the only installation subtrees granted read/execute.
    workspace_root is the only Host-created run directory granted write access.
    protected_paths are denial-probe targets; they are not ACL mutation targets.
    A protected installation root may contain an explicitly allowlisted runtime
    subtree, but a runtime root may never contain a protected path.
    """

    runtime_roots: tuple[str, ...]
    workspace_root: str
    protected_paths: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.runtime_roots, tuple) or not self.runtime_roots:
            raise TypeError("runtime_roots must be a non-empty tuple of paths.")
        if not isinstance(self.protected_paths, tuple) or not self.protected_paths:
            raise TypeError("protected_paths must be a non-empty tuple of paths.")

        runtime = tuple(
            _normalize_local_path(path, f"runtime_roots[{index}]")
            for index, path in enumerate(self.runtime_roots)
        )
        workspace = _normalize_local_path(self.workspace_root, "workspace_root")
        protected = tuple(
            _normalize_local_path(path, f"protected_paths[{index}]")
            for index, path in enumerate(self.protected_paths)
        )

        _require_disjoint(runtime, "runtime_roots")
        _require_disjoint(protected, "protected_paths")

        for runtime_root in runtime:
            if _contains(runtime_root, workspace) or _contains(workspace, runtime_root):
                raise SandboxSetupError(
                    "The Worker workspace must be disjoint from every runtime root."
                )
            for protected_path in protected:
                if _contains(runtime_root, protected_path):
                    raise SandboxSetupError(
                        "A protected path cannot be nested inside an allowlisted runtime root."
                    )

        for protected_path in protected:
            if _contains(protected_path, workspace) or _contains(workspace, protected_path):
                raise SandboxSetupError(
                    "The Worker workspace must be disjoint from protected Host paths."
                )

        object.__setattr__(self, "runtime_roots", runtime)
        object.__setattr__(self, "workspace_root", workspace)
        object.__setattr__(self, "protected_paths", protected)

    def runtime_contains(self, path: str) -> bool:
        """Return whether a normalized candidate is inside an approved runtime root."""
        candidate = _normalize_local_path(path, "candidate path")
        return any(_contains(root, candidate) for root in self.runtime_roots)

    def workspace_contains(self, path: str) -> bool:
        """Return whether a normalized candidate is inside the run workspace."""
        candidate = _normalize_local_path(path, "candidate path")
        return _contains(self.workspace_root, candidate)

    def protected_contains(self, path: str) -> bool:
        """Return whether a candidate is protected and not runtime-allowlisted."""
        candidate = _normalize_local_path(path, "candidate path")
        inside_protected = any(
            _contains(root, candidate) for root in self.protected_paths
        )
        return inside_protected and not self.runtime_contains(candidate)


def build_worker_file_access_policy(
    *,
    runtime_roots: tuple[str, ...],
    workspace_root: str,
    protected_paths: tuple[str, ...],
) -> WorkerFileAccessPolicy:
    """Construct a validated policy from trusted Host configuration.

    Callers must still validate each path against an opened native handle before
    changing any ACL. This constructor is not an authorization decision.
    """
    return WorkerFileAccessPolicy(
        runtime_roots=runtime_roots,
        workspace_root=workspace_root,
        protected_paths=protected_paths,
    )
