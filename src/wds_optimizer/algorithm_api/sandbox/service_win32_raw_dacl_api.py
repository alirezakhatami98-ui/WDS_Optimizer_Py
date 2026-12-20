"""Bounded Win32 raw-DACL reader/writer for an already-open file handle.

This adapter never opens paths and never owns handle validation. Its caller
must supply the same persistent, validated file handle for read, write, and
read-back. Path opening and lease lifecycle are deliberately separate layers.
"""
from __future__ import annotations

import ctypes
import struct
import sys
from typing import Any

from .errors import SandboxUnavailableError
from .worker_file_access_acl_lease import (
    MAX_ACE_COUNT,
    MAX_ACL_SIZE,
    WorkerAclLeaseError,
    WorkerRawDaclSnapshot,
    _validate_acl,
)


SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
UNPROTECTED_DACL_SECURITY_INFORMATION = 0x20000000
ACL_SIZE_INFORMATION_CLASS = 2


class _ACL_HEADER(ctypes.Structure):
    _fields_ = [
        ("AclRevision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("AclSize", ctypes.c_ushort),
        ("AceCount", ctypes.c_ushort),
        ("Sbz2", ctypes.c_ushort),
    ]


class _ACL_SIZE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("AceCount", ctypes.c_uint32),
        ("AclBytesInUse", ctypes.c_uint32),
        ("AclBytesFree", ctypes.c_uint32),
    ]


def _configure(function: Any, argtypes: list[Any], restype: Any) -> None:
    if function is None:
        raise TypeError("A required Win32 raw-DACL function is missing.")
    function.argtypes = argtypes
    function.restype = restype


def _configure_apis(advapi32: object, kernel32: object) -> None:
    pvoid = ctypes.c_void_p
    pvoid_p = ctypes.POINTER(pvoid)
    dword = ctypes.c_uint32
    bool32 = ctypes.c_int
    _configure(
        getattr(advapi32, "GetSecurityInfo", None),
        [pvoid, ctypes.c_int, dword, pvoid_p, pvoid_p, pvoid_p, pvoid_p, pvoid_p],
        dword,
    )
    _configure(
        getattr(advapi32, "SetSecurityInfo", None),
        [pvoid, ctypes.c_int, dword, pvoid, pvoid, pvoid, pvoid],
        dword,
    )
    _configure(
        getattr(advapi32, "GetSecurityDescriptorOwner", None),
        [pvoid, pvoid_p, ctypes.POINTER(bool32)],
        bool32,
    )
    _configure(
        getattr(advapi32, "GetSecurityDescriptorDacl", None),
        [pvoid, ctypes.POINTER(bool32), pvoid_p, ctypes.POINTER(bool32)],
        bool32,
    )
    _configure(
        getattr(advapi32, "GetSecurityDescriptorControl", None),
        [pvoid, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(dword)],
        bool32,
    )
    _configure(
        getattr(advapi32, "GetAclInformation", None),
        [pvoid, pvoid, dword, ctypes.c_int],
        bool32,
    )
    _configure(
        getattr(advapi32, "IsValidSid", None),
        [pvoid],
        bool32,
    )
    _configure(
        getattr(advapi32, "GetLengthSid", None),
        [pvoid],
        dword,
    )
    _configure(
        getattr(advapi32, "ConvertSidToStringSidW", None),
        [pvoid, pvoid_p],
        bool32,
    )
    _configure(
        getattr(kernel32, "LocalFree", None),
        [pvoid],
        pvoid,
    )


class Win32RawDaclApi:
    """Injected Win32 adapter; every operation is performed on an open handle."""

    def __init__(
        self,
        advapi32: object,
        kernel32: object,
        *,
        last_error: Any,
    ) -> None:
        if not callable(last_error):
            raise TypeError("last_error must be callable.")
        _configure_apis(advapi32, kernel32)
        self._advapi32 = advapi32
        self._kernel32 = kernel32
        self._last_error = last_error

    @classmethod
    def from_system(cls) -> "Win32RawDaclApi":
        if sys.platform != "win32":
            raise SandboxUnavailableError("Native ACL mutation requires Windows.")
        try:
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError("Windows security APIs are unavailable.") from exc
        return cls(advapi32, kernel32, last_error=ctypes.get_last_error)

    def _error(self, operation: str, code: int | None = None) -> WorkerAclLeaseError:
        value = int(self._last_error()) if code is None else int(code)
        return WorkerAclLeaseError(f"{operation} failed with Win32 error {value}.")

    def _local_free(self, address: int, operation: str) -> None:
        if not address:
            return
        remaining = self._kernel32.LocalFree(ctypes.c_void_p(address))
        remaining_value = remaining.value if isinstance(remaining, ctypes.c_void_p) else remaining
        if remaining_value not in (None, 0):
            raise self._error(operation + " / LocalFree")

    def _owner_sid(self, descriptor: ctypes.c_void_p) -> str:
        owner = ctypes.c_void_p()
        defaulted = ctypes.c_int()
        if not self._advapi32.GetSecurityDescriptorOwner(
            descriptor, ctypes.byref(owner), ctypes.byref(defaulted)
        ):
            raise self._error("GetSecurityDescriptorOwner")
        if not owner.value or not self._advapi32.IsValidSid(owner):
            raise self._error("Validate security descriptor owner SID", 1337)
        sid_length = int(self._advapi32.GetLengthSid(owner))
        if not 8 <= sid_length <= 68:
            raise WorkerAclLeaseError("Security descriptor owner SID has an invalid length.")
        string_pointer = ctypes.c_void_p()
        converted = bool(self._advapi32.ConvertSidToStringSidW(
            owner, ctypes.byref(string_pointer)
        ))
        try:
            if not converted:
                raise self._error("ConvertSidToStringSidW")
            if not string_pointer.value:
                raise WorkerAclLeaseError("SID conversion returned a null string.")
            return ctypes.wstring_at(string_pointer.value)
        finally:
            self._local_free(int(string_pointer.value or 0), "Free owner SID string")

    def read_file_dacl(self, handle: int) -> WorkerRawDaclSnapshot:
        """Capture a bounded DACL from an already-open SE_FILE_OBJECT handle."""
        if type(handle) is not int or handle <= 0:
            raise ValueError("handle must be a positive native handle integer.")
        descriptor = ctypes.c_void_p()
        status = int(self._advapi32.GetSecurityInfo(
            ctypes.c_void_p(handle),
            SE_FILE_OBJECT,
            OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
            None,
            None,
            None,
            None,
            ctypes.byref(descriptor),
        ))
        if status != 0:
            primary = self._error("GetSecurityInfo", status)
            if descriptor.value:
                try:
                    self._local_free(int(descriptor.value), "Free failed security descriptor")
                except WorkerAclLeaseError as cleanup:
                    raise primary from cleanup
            raise primary
        if not descriptor.value:
            raise WorkerAclLeaseError("GetSecurityInfo returned a null descriptor.")
        try:
            owner_sid = self._owner_sid(descriptor)
            control = ctypes.c_ushort()
            revision = ctypes.c_uint32()
            if not self._advapi32.GetSecurityDescriptorControl(
                descriptor, ctypes.byref(control), ctypes.byref(revision)
            ):
                raise self._error("GetSecurityDescriptorControl")
            if revision.value != 1 or not (control.value & 0x0004):
                raise WorkerAclLeaseError("Security descriptor revision or DACL_PRESENT state is invalid.")
            present = ctypes.c_int()
            dacl = ctypes.c_void_p()
            defaulted = ctypes.c_int()
            if not self._advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl),
                ctypes.byref(defaulted)
            ):
                raise self._error("GetSecurityDescriptorDacl")
            if not present.value or not dacl.value or defaulted.value:
                raise WorkerAclLeaseError("Absent, NULL, or defaulted DACLs are not leaseable.")
            header = ctypes.cast(dacl, ctypes.POINTER(_ACL_HEADER)).contents
            acl_size = int(header.AclSize)
            header_count = int(header.AceCount)
            info = _ACL_SIZE_INFORMATION()
            if not self._advapi32.GetAclInformation(
                dacl, ctypes.byref(info), ctypes.sizeof(info),
                ACL_SIZE_INFORMATION_CLASS
            ):
                raise self._error("GetAclInformation")
            bytes_in_use = int(info.AclBytesInUse)
            bytes_free = int(info.AclBytesFree)
            ace_count = int(info.AceCount)
            if (
                acl_size < ctypes.sizeof(_ACL_HEADER)
                or acl_size > MAX_ACL_SIZE
                or bytes_in_use < ctypes.sizeof(_ACL_HEADER)
                or bytes_free < 0
                or bytes_in_use + bytes_free != acl_size
                or ace_count != header_count
                or ace_count > MAX_ACE_COUNT
            ):
                raise WorkerAclLeaseError("Native DACL size/count metadata is inconsistent.")
            raw = bytearray(ctypes.string_at(dacl.value, bytes_in_use))
            # The lease codec stores the semantically occupied ACL bytes only;
            # unused ACL capacity is not security state and is never replayed.
            struct_size = len(raw)
            raw[2:4] = struct_size.to_bytes(2, "little")
            dacl_bytes = bytes(raw)
            _validate_acl(dacl_bytes)
            return WorkerRawDaclSnapshot(
                owner_sid=owner_sid,
                descriptor_control=int(control.value),
                dacl_bytes=dacl_bytes,
                dacl_defaulted=False,
                dacl_present=True,
            )
        finally:
            self._local_free(int(descriptor.value), "Free security descriptor")

    def write_file_dacl(
        self, handle: int, dacl_bytes: bytes, *, protected: bool
    ) -> None:
        """Set only the DACL and its protection state on the supplied file handle."""
        if type(handle) is not int or handle <= 0:
            raise ValueError("handle must be a positive native handle integer.")
        if type(protected) is not bool:
            raise TypeError("protected must be bool.")
        _validate_acl(dacl_bytes)
        buffer = ctypes.create_string_buffer(dacl_bytes)
        security_information = DACL_SECURITY_INFORMATION
        security_information |= (
            PROTECTED_DACL_SECURITY_INFORMATION
            if protected else UNPROTECTED_DACL_SECURITY_INFORMATION
        )
        status = int(self._advapi32.SetSecurityInfo(
            ctypes.c_void_p(handle),
            SE_FILE_OBJECT,
            security_information,
            None,
            None,
            ctypes.cast(buffer, ctypes.c_void_p),
            None,
        ))
        if status != 0:
            raise self._error("SetSecurityInfo", status)
