"""Relative-handle Windows opener and persistent-handle ACL lease backend.

All child components are opened relative to retained parent directory handles.
No checked absolute path is reopened after the volume root is acquired.
"""
from __future__ import annotations

import ctypes
import ntpath
import sys
from dataclasses import dataclass
from typing import Protocol

from .errors import SandboxSetupError, SandboxUnavailableError
from .service_win32_raw_dacl_api import Win32RawDaclApi
from .worker_file_access_acl_lease import (
    WorkerAclLeaseError,
    WorkerAclObjectIdentity,
    WorkerAclTarget,
)

# Native access/share/create constants.
_READ_CONTROL = 0x00020000
_WRITE_DAC = 0x00040000
_FILE_READ_ATTRIBUTES = 0x00000080
_FILE_TRAVERSE = 0x00000020
_SYNCHRONIZE = 0x00100000
_FILE_SHARE_READ = 0x1
_FILE_SHARE_WRITE = 0x2
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_OBJ_CASE_INSENSITIVE = 0x40
_OBJ_DONT_REPARSE = 0x1000
_FILE_DIRECTORY_FILE = 0x1
_FILE_SYNCHRONOUS_IO_NONALERT = 0x20
_FILE_NON_DIRECTORY_FILE = 0x40
_FILE_OPEN_REPARSE_POINT = 0x00200000
_FILE_OPEN = 1
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_PERSISTENT_ACLS = 0x8


@dataclass(frozen=True, slots=True)
class RelativeHandleFacts:
    final_path: str
    attributes: int
    volume_serial_number: int
    file_id: int
    filesystem: str
    filesystem_flags: int
    link_count: int
    dacl_present: bool
    dacl_nonnull: bool
    dacl_defaulted: bool = False


class RelativeHandleOpenError(WorkerAclLeaseError):
    """Open failed and cleanup left handles requiring recovery."""

    def __init__(self, message: str, *, remaining_handles: tuple[object, ...]) -> None:
        super().__init__(message)
        self.remaining_handles = remaining_handles


@dataclass(slots=True)
class _HandleBundle:
    handles: list[object]
    leaf: object
    identity: WorkerAclObjectIdentity
    closed: bool = False


class _RelativeHandleApi(Protocol):
    def open_volume_root(self, drive: str) -> object: ...
    def open_relative(self, parent: object, component: str, *, directory: bool, leaf: bool) -> object: ...
    def inspect(self, handle: object) -> RelativeHandleFacts: ...
    def close(self, handle: object) -> None: ...


def _canonical_target(path: str) -> tuple[str, tuple[str, ...]]:
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("ACL target path must be a non-empty NUL-free string.")
    if path.startswith("\\\\"):
        raise SandboxSetupError("UNC and device paths are not valid ACL targets.")
    drive, tail = ntpath.splitdrive(path)
    if len(drive) != 2 or drive[1] != ":" or not tail.startswith("\\") or ":" in tail:
        raise SandboxSetupError("ACL target must be a local absolute drive path without streams.")
    parts = tuple(part for part in tail.split("\\") if part)
    if not parts or any(part in {".", ".."} or part.endswith((" ", ".")) for part in parts):
        raise SandboxSetupError("ACL target contains an invalid path component.")
    return ntpath.normpath(drive + "\\" + "\\".join(parts)), parts


def _normalized_final(value: str) -> str:
    if value.startswith("\\\\?\\"):
        value = value[4:]
    return ntpath.normcase(ntpath.normpath(value))


class RelativeHandleWorkerAclOpener:
    """Open and retain a target by walking one component at a time."""

    def __init__(self, api: _RelativeHandleApi) -> None:
        if api is None:
            raise TypeError("api is required.")
        self._api = api
        self._quarantined_handles: list[object] = []

    @property
    def quarantined_handles(self) -> tuple[object, ...]:
        return tuple(self._quarantined_handles)

    def retry_quarantined_cleanup(self) -> None:
        failures: list[BaseException] = []
        while self._quarantined_handles:
            handle = self._quarantined_handles[-1]
            try:
                self._api.close(handle)
            except BaseException as exc:
                failures.append(exc)
                break
            else:
                self._quarantined_handles.pop()
        if failures:
            raise WorkerAclLeaseError("Quarantined relative handles remain open.") from failures[0]

    def open(self, target: WorkerAclTarget) -> _HandleBundle:
        if not isinstance(target, WorkerAclTarget):
            raise TypeError("target must be WorkerAclTarget.")
        expected_path, components = _canonical_target(target.path)
        drive, _ = ntpath.splitdrive(expected_path)
        handles: list[object] = []
        expected_volume: int | None = None
        try:
            current = self._api.open_volume_root(drive + "\\")
            handles.append(current)
            root_facts = self._api.inspect(current)
            self._validate_component(
                root_facts, drive + "\\", directory=True, expected_volume=None
            )
            expected_volume = root_facts.volume_serial_number
            # Continue from the handle-derived canonical parent path. Windows
            # may report a long name even when the configured component used
            # its valid 8.3 alias; the relative handle chain remains authoritative.
            current_path = _normalized_final(root_facts.final_path)

            for index, component in enumerate(components):
                is_leaf = index == len(components) - 1
                is_directory = target.expected_directory if is_leaf else True
                child = self._api.open_relative(
                    current, component, directory=is_directory, leaf=is_leaf
                )
                handles.append(child)
                current = child
                expected_child_path = ntpath.join(current_path, component)
                facts = self._api.inspect(child)
                self._validate_component(
                    facts, expected_child_path, directory=is_directory,
                    expected_volume=expected_volume,
                    expected_parent_path=current_path,
                )
                current_path = _normalized_final(facts.final_path)
                if is_leaf:
                    if not is_directory and facts.link_count != 1:
                        raise WorkerAclLeaseError("File ACL targets with multiple hard links are forbidden.")
                    identity = WorkerAclObjectIdentity(
                        final_path=facts.final_path,
                        volume_serial_number=facts.volume_serial_number,
                        file_id=facts.file_id,
                        is_directory=is_directory,
                        link_count=facts.link_count,
                    )
                    return _HandleBundle(handles=handles, leaf=child, identity=identity)
            raise WorkerAclLeaseError("ACL target walk did not produce a leaf handle.")
        except BaseException as primary:
            remaining: list[object] = []
            failures: list[BaseException] = []
            reverse_handles = list(reversed(handles))
            for index, handle in enumerate(reverse_handles):
                try:
                    self._api.close(handle)
                except BaseException as exc:
                    failures.append(exc)
                    remaining = handles[: len(handles) - index]
                    break
            if failures:
                self._quarantined_handles.extend(remaining)
                raise RelativeHandleOpenError(
                    "Relative handle walk failed and acquired handles remain quarantined.",
                    remaining_handles=tuple(remaining),
                ) from primary
            raise

    @staticmethod
    def _validate_component(
        facts: RelativeHandleFacts,
        expected_path: str,
        *,
        directory: bool,
        expected_volume: int | None,
        expected_parent_path: str | None = None,
    ) -> None:
        if not isinstance(facts, RelativeHandleFacts):
            raise WorkerAclLeaseError("Native handle inspection returned invalid facts.")
        if (
            not isinstance(facts.final_path, str)
            or not facts.final_path
            or "\\x00" in facts.final_path
            or type(facts.attributes) is not int
            or not 0 <= facts.attributes <= 0xFFFFFFFF
            or not isinstance(facts.filesystem, str)
            or not facts.filesystem
            or type(facts.filesystem_flags) is not int
            or not 0 <= facts.filesystem_flags <= 0xFFFFFFFF
            or type(facts.dacl_present) is not bool
            or type(facts.dacl_nonnull) is not bool
            or type(facts.dacl_defaulted) is not bool
        ):
            raise WorkerAclLeaseError("Native handle inspection returned malformed facts.")
        if facts.attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise WorkerAclLeaseError("Reparse-point components are forbidden in ACL targets.")
        if bool(facts.attributes & _FILE_ATTRIBUTE_DIRECTORY) is not directory:
            raise WorkerAclLeaseError("ACL target path component has an unexpected object type.")
        actual_final = _normalized_final(facts.final_path)
        if expected_parent_path is None:
            path_matches = actual_final == _normalized_final(expected_path)
        else:
            # NtCreateFile opened exactly one component relative to the already
            # validated parent handle. Compare the handle-derived parent path,
            # not the lexical leaf spelling: GetFinalPathNameByHandleW may
            # expand an 8.3 component to its long-name spelling.
            actual_parent = _normalized_final(ntpath.dirname(actual_final))
            path_matches = actual_parent == _normalized_final(expected_parent_path)
            actual_leaf = ntpath.basename(actual_final)
            path_matches = path_matches and bool(actual_leaf) and actual_leaf not in {".", ".."}
        if not path_matches:
            raise WorkerAclLeaseError("Relative handle resolved outside its expected parent path.")
        if facts.filesystem.upper() != "NTFS" or not facts.filesystem_flags & _FILE_PERSISTENT_ACLS:
            raise WorkerAclLeaseError("ACL targets require NTFS with persistent ACL support.")
        if expected_volume is not None and facts.volume_serial_number != expected_volume:
            raise WorkerAclLeaseError("ACL target path crossed a volume boundary.")
        if not facts.dacl_present or not facts.dacl_nonnull or facts.dacl_defaulted:
            raise WorkerAclLeaseError("Missing, NULL, or defaulted DACL is not a leaseable target.")
        if (
            type(facts.volume_serial_number) is not int
            or not 0 <= facts.volume_serial_number <= 0xFFFFFFFF
            or type(facts.file_id) is not int
            or not 0 <= facts.file_id <= 0xFFFFFFFFFFFFFFFF
            or type(facts.link_count) is not int
            or facts.link_count < 1
        ):
            raise WorkerAclLeaseError("Native filesystem identity metadata is invalid.")


class Win32RelativeHandleApi:
    """Native NtCreateFile relative opener with handle-derived inspection."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("Relative NT handle opening requires Windows.")
        from ctypes import wintypes
        self._wintypes = wintypes
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._ntdll = ctypes.WinDLL("ntdll")
        self._create_file = self._kernel32.CreateFileW
        self._create_file.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        )
        self._create_file.restype = wintypes.HANDLE
        self._close = self._kernel32.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL
        self._nt_create = self._ntdll.NtCreateFile
        self._nt_create.restype = ctypes.c_long
        self._status_to_error = self._ntdll.RtlNtStatusToDosError
        self._status_to_error.argtypes = (ctypes.c_long,)
        self._status_to_error.restype = wintypes.ULONG
        from .windows_acl import _CtypesWindowsAclApi
        self._inspector = _CtypesWindowsAclApi()
        self._dacl_probe = Win32RawDaclApi.from_system()

        class UNICODE_STRING(ctypes.Structure):
            _fields_ = [
                ("Length", wintypes.USHORT),
                ("MaximumLength", wintypes.USHORT),
                ("Buffer", wintypes.LPWSTR),
            ]

        class OBJECT_ATTRIBUTES(ctypes.Structure):
            _fields_ = [
                ("Length", wintypes.ULONG),
                ("RootDirectory", wintypes.HANDLE),
                ("ObjectName", ctypes.POINTER(UNICODE_STRING)),
                ("Attributes", wintypes.ULONG),
                ("SecurityDescriptor", ctypes.c_void_p),
                ("SecurityQualityOfService", ctypes.c_void_p),
            ]

        class IO_STATUS_BLOCK(ctypes.Structure):
            _fields_ = [
                ("Status", ctypes.c_void_p),
                ("Information", ctypes.c_size_t),
            ]

        self._unicode_string_type = UNICODE_STRING
        self._object_attributes_type = OBJECT_ATTRIBUTES
        self._io_status_type = IO_STATUS_BLOCK
        self._nt_create.argtypes = (
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.DWORD,
            ctypes.POINTER(OBJECT_ATTRIBUTES),
            ctypes.POINTER(IO_STATUS_BLOCK),
            ctypes.c_void_p,
            wintypes.ULONG,
            wintypes.ULONG,
            wintypes.ULONG,
            wintypes.ULONG,
            ctypes.c_void_p,
            wintypes.ULONG,
        )

    def open_volume_root(self, drive: str) -> object:
        access = _READ_CONTROL | _FILE_READ_ATTRIBUTES | _FILE_TRAVERSE | _SYNCHRONIZE
        handle = self._create_file(
            drive, access, _FILE_SHARE_READ | _FILE_SHARE_WRITE, None,
            _OPEN_EXISTING,
            _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        invalid = ctypes.c_void_p(-1).value
        handle_value = handle.value if isinstance(handle, ctypes.c_void_p) else handle
        if handle_value is None or handle_value == invalid:
            raise WorkerAclLeaseError(
                f"Opening volume root failed with Win32 error {ctypes.get_last_error()}."
            )
        return int(handle_value)

    def open_relative(self, parent: object, component: str, *, directory: bool, leaf: bool) -> object:
        if not isinstance(component, str) or not component or "\\" in component or "/" in component or ":" in component:
            raise WorkerAclLeaseError("Relative component must be one ordinary path name.")
        access = _READ_CONTROL | _FILE_READ_ATTRIBUTES | _SYNCHRONIZE
        if directory:
            access |= _FILE_TRAVERSE
        if leaf:
            access |= _WRITE_DAC
        name_buffer = ctypes.create_unicode_buffer(component)
        name = self._unicode_string_type(
            len(component.encode("utf-16-le")),
            len(component.encode("utf-16-le")) + 2,
            ctypes.cast(name_buffer, self._wintypes.LPWSTR),
        )
        attributes = self._object_attributes_type(
            ctypes.sizeof(self._object_attributes_type),
            self._wintypes.HANDLE(int(parent)),
            ctypes.pointer(name),
            _OBJ_CASE_INSENSITIVE | _OBJ_DONT_REPARSE,
            None,
            None,
        )
        io_status = self._io_status_type()
        output = self._wintypes.HANDLE()
        options = _FILE_OPEN_REPARSE_POINT | _FILE_SYNCHRONOUS_IO_NONALERT
        options |= _FILE_DIRECTORY_FILE if directory else _FILE_NON_DIRECTORY_FILE
        status = int(self._nt_create(
            ctypes.byref(output), access,
            ctypes.byref(attributes), ctypes.byref(io_status),
            None, 0, _FILE_SHARE_READ | _FILE_SHARE_WRITE,
            _FILE_OPEN, options, None, 0,
        ))
        if status != 0 or not output.value:
            close_error = 0
            if output.value and not self._close(output):
                close_error = int(ctypes.get_last_error())
            winerror = int(self._status_to_error(status)) if status < 0 else 0
            raise WorkerAclLeaseError(
                f"NtCreateFile(relative component) failed: NTSTATUS 0x{status & 0xFFFFFFFF:08X}, Win32 {winerror}; cleanup Win32 {close_error}."
            )
        return int(output.value)

    def inspect(self, handle: object) -> RelativeHandleFacts:
        values = self._inspector.inspect_handle(int(handle))
        (
            final_path, attributes, volume, file_id, filesystem, flags,
            links, dacl_present, dacl_nonnull, _ace_count, _acl_bytes, _protected,
        ) = values
        # The raw adapter also rejects absent, NULL, defaulted, malformed, or
        # over-bounded DACLs on every ancestor, not only on the final leaf.
        self._dacl_probe.read_file_dacl(int(handle))
        return RelativeHandleFacts(
            final_path=final_path,
            attributes=attributes,
            volume_serial_number=volume,
            file_id=file_id,
            filesystem=filesystem,
            filesystem_flags=flags,
            link_count=links,
            dacl_present=dacl_present,
            dacl_nonnull=dacl_nonnull,
            dacl_defaulted=False,
        )

    def close(self, handle: object) -> None:
        if not self._close(self._wintypes.HANDLE(int(handle))):
            raise WorkerAclLeaseError(
                f"CloseHandle failed with Win32 error {ctypes.get_last_error()}."
            )


class Win32WorkerAclLeaseBackend:
    """Adapts retained relative handles to the lease coordinator and raw DACL API."""

    def __init__(self, opener: RelativeHandleWorkerAclOpener, dacl_api: Win32RawDaclApi) -> None:
        if opener is None or dacl_api is None:
            raise TypeError("opener and dacl_api are required.")
        self._opener = opener
        self._dacl = dacl_api

    @property
    def has_quarantined_resources(self) -> bool:
        return bool(self._opener.quarantined_handles)

    def retry_quarantined_cleanup(self) -> None:
        self._opener.retry_quarantined_cleanup()

    def open_validated_target(self, target: WorkerAclTarget):
        bundle = self._opener.open(target)
        return bundle, bundle.identity

    @staticmethod
    def _leaf(handle: object) -> int:
        if not isinstance(handle, _HandleBundle) or handle.closed:
            raise WorkerAclLeaseError("ACL backend received an invalid or closed handle bundle.")
        return int(handle.leaf)

    def read_raw_dacl(self, handle: object) -> WorkerRawDaclSnapshot:
        return self._dacl.read_file_dacl(self._leaf(handle))

    def write_raw_dacl(self, handle: object, dacl_bytes: bytes, *, protected: bool) -> None:
        self._dacl.write_file_dacl(self._leaf(handle), dacl_bytes, protected=protected)

    def close_handle(self, handle: object) -> None:
        if not isinstance(handle, _HandleBundle) or handle.closed:
            raise WorkerAclLeaseError("ACL backend received an invalid or already-closed handle bundle.")
        failures: list[BaseException] = []
        while handle.handles:
            item = handle.handles[-1]
            try:
                self._opener._api.close(item)
            except BaseException as exc:
                failures.append(exc)
                break
            else:
                handle.handles.pop()
        if failures:
            raise WorkerAclLeaseError("One or more retained path handles could not be closed.") from failures[0]
        handle.closed = True
