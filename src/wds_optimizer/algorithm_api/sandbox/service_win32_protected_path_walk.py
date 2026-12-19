"""Handle-relative traversal contract for a fixed protected registry path.

This module deliberately contains no path-based open implementation. Its API
contract requires each component to be opened relative to an already validated
directory handle, as a single name, without following a reparse point, and
without granting write/delete access. A native implementation is a separate
Windows acceptance gate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from .service_win32_protected_file_api import (
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    FILE_TYPE_DISK,
    FileAttributeTagInfo,
    FileStandardInfo,
    ProtectedFileHandleSnapshot,
    read_protected_file_handle_snapshot,
)

MAX_PATH_COMPONENTS = 16
MAX_COMPONENT_CHARS = 64
_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z", re.ASCII)
_RESERVED_DOS_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


class ProtectedPathError(OSError):
    """A fixed relative path could not be opened without ambiguity."""


class ProtectedPathCleanupError(ProtectedPathError):
    """One or more opened handles could not be safely closed."""

    def __init__(self, message: str, retained_handles: tuple[int, ...]) -> None:
        super().__init__(message)
        self.retained_handles = retained_handles


class ProtectedPathApi(Protocol):
    """Required semantics for a future native handle-relative opener.

    open_directory_relative must use one component relative to parent_handle,
    FILE_OPEN, FILE_OPEN_REPARSE_POINT, FILE_DIRECTORY_FILE, read/traverse/
    attribute access only, and FILE_SHARE_READ only. It must not follow a
    reparse point and must return the handle to the component itself.

    open_file_relative has the same relative-name and no-follow requirements,
    with FILE_NON_DIRECTORY_FILE and read-data/read-attributes access only.
    Both methods must deny write/delete sharing and must never create objects.
    close_handle raises on failure and does not silently report success.
    """

    def get_file_type(self, handle: int) -> int: ...
    def get_file_id_info(self, handle: int) -> tuple[int, bytes]: ...
    def get_file_standard_info(self, handle: int) -> FileStandardInfo: ...
    def get_file_attribute_tag_info(self, handle: int) -> FileAttributeTagInfo: ...
    def set_file_pointer(self, handle: int, offset: int) -> int: ...
    def read_file(self, handle: int, size: int) -> bytes: ...
    def open_directory_relative(self, parent_handle: int, component: str) -> int: ...
    def open_file_relative(self, parent_handle: int, component: str) -> int: ...
    def close_handle(self, handle: int) -> None: ...


@dataclass(frozen=True, slots=True)
class DirectoryHandleObservation:
    volume_serial_number: int
    file_id: bytes
    number_of_links: int


@dataclass(slots=True)
class ProtectedPathHandleSet:
    """Owns opened child-directory and file handles, but never the root handle."""

    root_handle: int
    directory_handles: tuple[int, ...]
    file_handle: int
    directory_observations: tuple[DirectoryHandleObservation, ...]
    file_snapshot: ProtectedFileHandleSnapshot
    _closed: bool = field(default=False, init=False, repr=False)
    _quarantined: bool = field(default=False, init=False, repr=False)
    _retained_handles: tuple[int, ...] = field(default=(), init=False, repr=False)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def quarantined(self) -> bool:
        return self._quarantined

    @property
    def retained_handles(self) -> tuple[int, ...]:
        return self._retained_handles

    def close(self, api: ProtectedPathApi) -> None:
        if self._closed:
            return
        if self._quarantined:
            raise ProtectedPathCleanupError(
                "Path handle set is quarantined; native close must not be retried.",
                self._retained_handles,
            )
        ordered = (self.file_handle, *reversed(self.directory_handles))
        retained: list[int] = []
        failures: list[BaseException] = []
        for handle in ordered:
            try:
                result = api.close_handle(handle)
                if result is not None:
                    raise ProtectedPathError("close_handle must return None on success.")
            except BaseException as exc:
                retained.append(handle)
                failures.append(exc)
        if failures:
            self._quarantined = True
            self._retained_handles = tuple(retained)
            raise ProtectedPathCleanupError(
                "One or more path handles could not be closed; retained handles are quarantined.",
                self._retained_handles,
            ) from failures[0]
        self._closed = True


def _validate_component(component: object) -> str:
    if type(component) is not str or not component or len(component) > MAX_COMPONENT_CHARS:
        raise ValueError("Each path component must be a bounded non-empty string.")
    if component in {".", ".."} or not _COMPONENT.fullmatch(component):
        raise ValueError("Path components must be single canonical ASCII names.")
    if component.endswith((".", " ")):
        raise ValueError("Path components may not end in a dot or space.")
    stem = component.split(".", 1)[0].upper()
    if stem in _RESERVED_DOS_NAMES:
        raise ValueError("Reserved DOS device names are not accepted.")
    return component


def _inspect_directory(api: ProtectedPathApi, handle: int) -> DirectoryHandleObservation:
    file_type = api.get_file_type(handle)
    if type(file_type) is not int or file_type != FILE_TYPE_DISK:
        raise ProtectedPathError("A path component is not a disk directory.")
    identity = api.get_file_id_info(handle)
    standard = api.get_file_standard_info(handle)
    attributes = api.get_file_attribute_tag_info(handle)
    if (
        not isinstance(identity, tuple)
        or len(identity) != 2
        or type(identity[0]) is not int
        or not 0 <= identity[0] <= (1 << 64) - 1
        or type(identity[1]) is not bytes
        or len(identity[1]) != 16
    ):
        raise ProtectedPathError("Directory FILE_ID_INFO is malformed.")
    if type(standard) is not FileStandardInfo or type(attributes) is not FileAttributeTagInfo:
        raise ProtectedPathError("Directory metadata structures are malformed.")
    if (
        type(standard.end_of_file) is not int
        or type(standard.end_of_file) is not int
        or standard.end_of_file < 0
        or type(standard.number_of_links) is not int
        or standard.number_of_links < 1
        or type(standard.delete_pending) is not bool
        or type(standard.directory) is not bool
        or type(attributes.file_attributes) is not int
        or type(attributes.reparse_tag) is not int
    ):
        raise ProtectedPathError("Directory metadata fields are invalid.")
    if not standard.directory or not (attributes.file_attributes & FILE_ATTRIBUTE_DIRECTORY):
        raise ProtectedPathError("A path component is not a directory.")
    if attributes.file_attributes & FILE_ATTRIBUTE_REPARSE_POINT:
        raise ProtectedPathError("A path component is a reparse point.")
    if standard.delete_pending:
        raise ProtectedPathError("A path component is pending deletion.")
    return DirectoryHandleObservation(identity[0], identity[1], standard.number_of_links)


def _close_after_failure(api: ProtectedPathApi, handles: list[int], primary: BaseException) -> None:
    retained: list[int] = []
    first_cleanup_error: BaseException | None = None
    for handle in reversed(handles):
        try:
            result = api.close_handle(handle)
            if result is not None:
                raise ProtectedPathError("close_handle must return None on success.")
        except BaseException as exc:
            retained.append(handle)
            if first_cleanup_error is None:
                first_cleanup_error = exc
    if retained:
        raise ProtectedPathCleanupError(
            "Path opening failed and cleanup was uncertain; handles are quarantined.",
            tuple(retained),
        ) from primary
    if first_cleanup_error is not None:
        raise ProtectedPathCleanupError(
            "Path opening failed and cleanup reported an error.",
            tuple(retained),
        ) from primary


def open_fixed_relative_registry_file(
    api: ProtectedPathApi,
    root_handle: int,
    components: tuple[str, ...],
) -> ProtectedPathHandleSet:
    """Open a fixed path one component at a time from a trusted root handle.

    The root handle is borrowed and never closed. Every newly opened directory
    and the final file handle are owned by the returned handle set. All child
    handles remain open together so the validated parent chain stays pinned
    while the registry snapshot is consumed.
    """
    if type(root_handle) is not int or root_handle <= 0:
        raise ValueError("root_handle must be a positive integer.")
    if type(components) is not tuple or not 1 <= len(components) <= MAX_PATH_COMPONENTS:
        raise ValueError("components must be a bounded non-empty tuple.")
    names = tuple(_validate_component(item) for item in components)

    root_observation = _inspect_directory(api, root_handle)
    observations = [root_observation]
    identities = {(root_observation.volume_serial_number, root_observation.file_id)}
    opened_directories: list[int] = []
    opened_file: int | None = None
    parent = root_handle
    try:
        for component in names[:-1]:
            handle = api.open_directory_relative(parent, component)
            if type(handle) is not int or handle <= 0 or handle == root_handle or handle in opened_directories:
                raise ProtectedPathError("Directory open returned an invalid or aliased handle.")
            opened_directories.append(handle)
            observation = _inspect_directory(api, handle)
            identity = (observation.volume_serial_number, observation.file_id)
            if observation.volume_serial_number != root_observation.volume_serial_number:
                raise ProtectedPathError("A path component crossed to a different volume.")
            if identity in identities:
                raise ProtectedPathError("A path component aliases an ancestor directory.")
            identities.add(identity)
            observations.append(observation)
            parent = handle

        opened_file = api.open_file_relative(parent, names[-1])
        if (
            type(opened_file) is not int
            or opened_file <= 0
            or opened_file == root_handle
            or opened_file in opened_directories
        ):
            raise ProtectedPathError("File open returned an invalid or aliased handle.")
        snapshot = read_protected_file_handle_snapshot(api, opened_file)
        if snapshot.volume_serial_number != root_observation.volume_serial_number:
            raise ProtectedPathError("The registry file is on a different volume from its trusted root.")
        if (snapshot.volume_serial_number, snapshot.file_id) in identities:
            raise ProtectedPathError("The registry file aliases a directory in its parent chain.")
        return ProtectedPathHandleSet(
            root_handle=root_handle,
            directory_handles=tuple(opened_directories),
            file_handle=opened_file,
            directory_observations=tuple(observations),
            file_snapshot=snapshot,
        )
    except BaseException as primary:
        acquired = [*opened_directories]
        if opened_file is not None and type(opened_file) is int and opened_file > 0 and opened_file not in acquired:
            acquired.append(opened_file)
        if acquired:
            _close_after_failure(api, acquired, primary)
        raise


__all__ = [
    "DirectoryHandleObservation",
    "ProtectedPathApi",
    "ProtectedPathCleanupError",
    "ProtectedPathError",
    "ProtectedPathHandleSet",
    "open_fixed_relative_registry_file",
]
