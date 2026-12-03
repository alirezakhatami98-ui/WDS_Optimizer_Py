"""Read-only validation of trusted Windows filesystem paths.

No security descriptor is modified in this module. This is an initial
feasibility step; it does not grant access or prove isolation.
"""
from __future__ import annotations

import ctypes
import ntpath
import sys
from dataclasses import dataclass
from typing import Protocol

from .errors import SandboxSetupError, SandboxUnavailableError

_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_READ_CONTROL = 0x00020000
_FILE_READ_ATTRIBUTES = 0x80
_OPEN_EXISTING = 3
_FILE_SHARE_ALL = 0x7
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x4
_SE_DACL_PROTECTED = 0x1000
_ACL_SIZE_INFORMATION = 2


@dataclass(frozen=True)
class WindowsPathSecuritySnapshot:
    """Read-only facts collected from one opened filesystem object."""
    path: str
    is_directory: bool
    volume_serial_number: int
    file_index: int
    link_count: int
    ace_count: int
    acl_bytes_in_use: int
    dacl_protected: bool


class _WindowsAclApi(Protocol):
    def open_path(self, path: str): ...
    def inspect_handle(self, handle) -> tuple: ...
    def close_handle(self, handle) -> None: ...


def _raise_last_error(operation: str) -> None:
    code = ctypes.get_last_error()
    raise SandboxSetupError(f"{operation} failed with Win32 error {code}.")


class _CtypesWindowsAclApi:
    """Typed native wrapper; queries are performed against an opened handle."""
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("Windows ACL inspection requires Windows.")
        from ctypes import wintypes
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError("Required Windows ACL libraries are unavailable.") from exc

        self._create_file = kernel32.CreateFileW
        self._create_file.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        )
        self._create_file.restype = wintypes.HANDLE
        self._close = kernel32.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL
        self._final_path = kernel32.GetFinalPathNameByHandleW
        self._final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        self._final_path.restype = wintypes.DWORD
        self._volume_info = kernel32.GetVolumeInformationByHandleW
        self._volume_info.argtypes = (
            wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
        )
        self._volume_info.restype = wintypes.BOOL

        class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("dwFileAttributes", wintypes.DWORD),
                ("ftCreationTime", ctypes.c_byte * 8),
                ("ftLastAccessTime", ctypes.c_byte * 8),
                ("ftLastWriteTime", ctypes.c_byte * 8),
                ("dwVolumeSerialNumber", wintypes.DWORD),
                ("nFileSizeHigh", wintypes.DWORD),
                ("nFileSizeLow", wintypes.DWORD),
                ("nNumberOfLinks", wintypes.DWORD),
                ("nFileIndexHigh", wintypes.DWORD),
                ("nFileIndexLow", wintypes.DWORD),
            ]

        class ACL_SIZE_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("AceCount", wintypes.DWORD),
                ("AclBytesInUse", wintypes.DWORD),
                ("AclBytesFree", wintypes.DWORD),
            ]

        self._file_info_type = BY_HANDLE_FILE_INFORMATION
        self._acl_info_type = ACL_SIZE_INFORMATION
        self._file_info = kernel32.GetFileInformationByHandle
        self._file_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(BY_HANDLE_FILE_INFORMATION))
        self._file_info.restype = wintypes.BOOL
        self._get_security = advapi32.GetSecurityInfo
        self._get_security.argtypes = (
            wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._get_security.restype = wintypes.DWORD
        self._get_dacl = advapi32.GetSecurityDescriptorDacl
        self._get_dacl.argtypes = (
            ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL),
        )
        self._get_dacl.restype = wintypes.BOOL
        self._get_control = advapi32.GetSecurityDescriptorControl
        self._get_control.argtypes = (
            ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD),
        )
        self._get_control.restype = wintypes.BOOL
        self._get_acl_info = advapi32.GetAclInformation
        self._get_acl_info.argtypes = (ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int)
        self._get_acl_info.restype = wintypes.BOOL
        self._local_free = kernel32.LocalFree
        self._local_free.argtypes = (ctypes.c_void_p,)
        self._local_free.restype = ctypes.c_void_p

    def open_path(self, path: str):
        handle = self._create_file(
            path, _READ_CONTROL | _FILE_READ_ATTRIBUTES, _FILE_SHARE_ALL, None,
            _OPEN_EXISTING,
            _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        if handle == ctypes.c_void_p(-1).value:
            _raise_last_error("CreateFileW(ACL inspection)")
        return handle

    def inspect_handle(self, handle) -> tuple:
        info = self._file_info_type()
        if not self._file_info(handle, ctypes.byref(info)):
            _raise_last_error("GetFileInformationByHandle")
        final_buffer = ctypes.create_unicode_buffer(32768)
        final_length = self._final_path(handle, final_buffer, len(final_buffer), 0)
        if not final_length or final_length >= len(final_buffer):
            _raise_last_error("GetFinalPathNameByHandleW")

        volume_name = ctypes.create_unicode_buffer(261)
        filesystem_name = ctypes.create_unicode_buffer(64)
        serial, max_component, filesystem_flags = ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint32()
        if not self._volume_info(
            handle, volume_name, len(volume_name), ctypes.byref(serial),
            ctypes.byref(max_component), ctypes.byref(filesystem_flags),
            filesystem_name, len(filesystem_name),
        ):
            _raise_last_error("GetVolumeInformationByHandleW")

        owner, group, dacl, sacl, descriptor = (ctypes.c_void_p() for _ in range(5))
        result = self._get_security(
            handle, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION,
            ctypes.byref(owner), ctypes.byref(group), ctypes.byref(dacl),
            ctypes.byref(sacl), ctypes.byref(descriptor),
        )
        if result != 0:
            raise SandboxSetupError(f"GetSecurityInfo failed with Win32 error {result}.")
        try:
            present, dacl_ptr, defaulted = ctypes.c_int(), ctypes.c_void_p(), ctypes.c_int()
            if not self._get_dacl(descriptor, ctypes.byref(present), ctypes.byref(dacl_ptr), ctypes.byref(defaulted)):
                _raise_last_error("GetSecurityDescriptorDacl")
            control, revision = ctypes.c_ushort(), ctypes.c_uint32()
            if not self._get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                _raise_last_error("GetSecurityDescriptorControl")
            ace_count = acl_bytes = 0
            if present.value and dacl_ptr.value:
                acl_info = self._acl_info_type()
                if not self._get_acl_info(dacl_ptr, ctypes.byref(acl_info), ctypes.sizeof(acl_info), _ACL_SIZE_INFORMATION):
                    _raise_last_error("GetAclInformation")
                ace_count, acl_bytes = int(acl_info.AceCount), int(acl_info.AclBytesInUse)
            return (
                final_buffer.value, int(info.dwFileAttributes), int(serial.value),
                (int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow),
                filesystem_name.value, int(filesystem_flags.value),
                int(info.nNumberOfLinks), bool(present.value), bool(dacl_ptr.value),
                ace_count, acl_bytes, bool(control.value & _SE_DACL_PROTECTED),
            )
        finally:
            if descriptor:
                self._local_free(descriptor)

    def close_handle(self, handle) -> None:
        if handle and not self._close(handle):
            _raise_last_error("CloseHandle")


def _normalize_input_path(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise TypeError("path must be a non-empty Windows path string.")
    if value.startswith("\\\\"):
        raise SandboxSetupError("UNC, extended-device, and device paths are not allowed.")
    drive, tail = ntpath.splitdrive(value)
    if not drive or not tail.startswith("\\"):
        raise SandboxSetupError("A local absolute drive path is required.")
    if ":" in tail:
        raise SandboxSetupError("Alternate data stream paths are not allowed.")
    normalized = ntpath.normpath(value)
    if normalized.endswith(":") or ntpath.dirname(normalized) == normalized:
        raise SandboxSetupError("Volume roots are not valid sandbox allowlist entries.")
    return normalized


def _path_prefixes(path: str) -> tuple[str, ...]:
    drive, tail = ntpath.splitdrive(path)
    current = drive + "\\"
    prefixes = [current]
    for component in tail.split("\\"):
        if component:
            current = ntpath.join(current, component)
            prefixes.append(current)
    return tuple(prefixes)


def inspect_trusted_windows_path(
    path: str,
    *,
    expected_directory: bool | None = None,
    _api: _WindowsAclApi | None = None,
) -> WindowsPathSecuritySnapshot:
    """Inspect a trusted local NTFS path and every parent without changing ACLs.

    Paths must originate from trusted SandboxConfig data, never plugin input.
    Every component is opened with OPEN_REPARSE_POINT, and each handle is
    checked for redirection, reparse points, persistent NTFS ACL support,
    a non-null DACL, and a consistent volume identity.
    """
    if sys.platform != "win32" and _api is None:
        raise SandboxUnavailableError("Windows ACL inspection requires a Windows host.")
    normalized = _normalize_input_path(path)
    api = _api if _api is not None else _CtypesWindowsAclApi()
    expected_volume: int | None = None
    snapshot: WindowsPathSecuritySnapshot | None = None

    for index, component_path in enumerate(_path_prefixes(normalized)):
        handle = None
        try:
            handle = api.open_path(component_path)
            (
                final_path, attributes, volume_serial, file_index, filesystem,
                filesystem_flags, link_count, dacl_present, dacl_nonnull,
                ace_count, acl_bytes, dacl_protected,
            ) = api.inspect_handle(handle)

            final = final_path[4:] if final_path.startswith("\\\\?\\") else final_path
            final = ntpath.normpath(final)
            if ntpath.normcase(final) != ntpath.normcase(component_path):
                raise SandboxSetupError(
                    "A trusted path component resolves differently from its input path."
                )
            if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                raise SandboxSetupError(
                    f"Reparse-point path component is not allowed: {component_path}"
                )
            is_directory = bool(attributes & _FILE_ATTRIBUTE_DIRECTORY)
            is_target = index == len(_path_prefixes(normalized)) - 1
            if not is_target and not is_directory:
                raise SandboxSetupError("A parent path component is not a directory.")
            if is_target and expected_directory is not None and is_directory is not expected_directory:
                expected = "directory" if expected_directory else "file"
                raise SandboxSetupError(f"The trusted path must identify a {expected}.")
            if filesystem.upper() != "NTFS" or not (filesystem_flags & 0x8):
                raise SandboxUnavailableError(
                    "Every trusted path component must reside on a local NTFS volume with persistent ACL support."
                )
            if expected_volume is None:
                expected_volume = volume_serial
            elif volume_serial != expected_volume:
                raise SandboxSetupError(
                    "Trusted path components cross a volume boundary or mount point."
                )
            if not dacl_present or not dacl_nonnull:
                raise SandboxSetupError(
                    f"A missing or null DACL is unsafe: {component_path}"
                )
            if ace_count < 0 or acl_bytes < 8:
                raise SandboxSetupError(
                    f"Invalid DACL metadata was returned for {component_path}."
                )
            if is_target:
                if not is_directory and link_count != 1:
                    raise SandboxSetupError(
                        "Files with multiple hard links are not allowed in the trusted path allowlist."
                    )
                snapshot = WindowsPathSecuritySnapshot(
                    path=final,
                    is_directory=is_directory,
                    volume_serial_number=volume_serial,
                    file_index=file_index,
                    link_count=link_count,
                    ace_count=ace_count,
                    acl_bytes_in_use=acl_bytes,
                    dacl_protected=dacl_protected,
                )
        finally:
            if handle is not None:
                api.close_handle(handle)

    if snapshot is None:
        raise SandboxSetupError("The trusted path could not be inspected.")
    return snapshot
