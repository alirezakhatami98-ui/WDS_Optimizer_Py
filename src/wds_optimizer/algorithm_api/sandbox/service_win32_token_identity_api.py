"""Read-only extraction of the current process token's owner and logon SID.

This injected adapter uses TOKEN_QUERY only. It does not mutate tokens,
impersonate, authorize clients, or create/inspect named pipes.
"""
from __future__ import annotations

import ctypes
import threading
from dataclasses import dataclass
from typing import Any

from .errors import SandboxSetupError


TOKEN_QUERY = 0x0008
TOKEN_GROUPS_CLASS = 2
TOKEN_OWNER_CLASS = 4
ERROR_INSUFFICIENT_BUFFER = 122
SE_GROUP_LOGON_ID = 0xC0000000
MAX_TOKEN_INFORMATION_BYTES = 1024 * 1024
MAX_TOKEN_GROUPS = 1024
MAX_SID_LENGTH = 68


class Win32TokenIdentityError(SandboxSetupError):
    """A token query, identity parse, or native cleanup failed."""


@dataclass(frozen=True, slots=True)
class TokenIdentity:
    owner_sid: str
    logon_sid: str


class _TOKEN_OWNER(ctypes.Structure):
    _fields_ = [("Owner", ctypes.c_void_p)]


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _TOKEN_GROUPS(ctypes.Structure):
    _fields_ = [
        ("GroupCount", ctypes.c_uint32),
        ("Groups", _SID_AND_ATTRIBUTES * 1),
    ]


def _configure_function(function: Any, argtypes: list[Any], restype: Any) -> None:
    if function is None:
        raise TypeError("Injected Win32 token API is missing a required function.")
    function.argtypes = argtypes
    function.restype = restype


def _configure_apis(kernel32: object, advapi32: object) -> None:
    handle = ctypes.c_void_p
    dword = ctypes.c_uint32
    bool32 = ctypes.c_int
    _configure_function(getattr(kernel32, "GetCurrentProcess", None), [], handle)
    _configure_function(
        getattr(kernel32, "CloseHandle", None), [handle], bool32
    )
    _configure_function(getattr(kernel32, "LocalFree", None), [handle], handle)
    _configure_function(
        getattr(advapi32, "OpenProcessToken", None),
        [handle, dword, ctypes.POINTER(handle)],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "GetTokenInformation", None),
        [handle, ctypes.c_int, handle, dword, ctypes.POINTER(dword)],
        bool32,
    )
    _configure_function(getattr(advapi32, "IsValidSid", None), [handle], bool32)
    _configure_function(getattr(advapi32, "GetLengthSid", None), [handle], dword)
    _configure_function(
        getattr(advapi32, "ConvertSidToStringSidW", None),
        [handle, ctypes.POINTER(handle)],
        bool32,
    )


class Win32TokenIdentityApi:
    """Injected, synchronous reader bound to the constructing OS thread."""

    def __init__(
        self, kernel32: object, advapi32: object, *, last_error: Any
    ) -> None:
        if not callable(last_error):
            raise TypeError("last_error must be callable.")
        _configure_apis(kernel32, advapi32)
        self._kernel32 = kernel32
        self._advapi32 = advapi32
        self._last_error = last_error
        self._owner_thread_id = threading.get_native_id()

    def _assert_owner_thread(self) -> None:
        if threading.get_native_id() != self._owner_thread_id:
            raise RuntimeError("Win32 token identity API called outside its owner OS thread.")

    def _error(self, operation: str, code: int | None = None) -> Win32TokenIdentityError:
        captured = int(self._last_error()) if code is None else int(code)
        return Win32TokenIdentityError(
            f"{operation} failed with Win32 error {captured}."
        )

    @staticmethod
    def _address(value: Any) -> int:
        if isinstance(value, ctypes.c_void_p):
            return int(value.value or 0)
        return int(value or 0)

    @staticmethod
    def _require_range(
        *, base: int, length: int, address: int, required: int, label: str
    ) -> None:
        end = base + length
        if (
            base <= 0 or length <= 0 or address < base or required < 0
            or address > end or required > end - address
        ):
            raise Win32TokenIdentityError(
                f"{label} points outside the returned token-information buffer."
            )

    def _read_information(self, token: int, information_class: int, label: str) -> ctypes.Array:
        required = ctypes.c_uint32()
        succeeded = bool(self._advapi32.GetTokenInformation(
            ctypes.c_void_p(token), information_class, None, 0,
            ctypes.byref(required),
        ))
        if succeeded:
            raise Win32TokenIdentityError(
                f"{label} sizing call unexpectedly succeeded."
            )
        error_code = int(self._last_error())
        if error_code != ERROR_INSUFFICIENT_BUFFER:
            raise self._error(f"GetTokenInformation({label}) sizing", error_code)
        size = int(required.value)
        minimum = (
            ctypes.sizeof(_TOKEN_OWNER)
            if information_class == TOKEN_OWNER_CLASS
            else _TOKEN_GROUPS.Groups.offset
        )
        if size < minimum or size > MAX_TOKEN_INFORMATION_BYTES:
            raise Win32TokenIdentityError(
                f"{label} required buffer length is outside supported bounds."
            )

        buffer = ctypes.create_string_buffer(size)
        returned = ctypes.c_uint32()
        if not self._advapi32.GetTokenInformation(
            ctypes.c_void_p(token), information_class,
            ctypes.cast(buffer, ctypes.c_void_p), size, ctypes.byref(returned),
        ):
            error_code = int(self._last_error())
            raise self._error(f"GetTokenInformation({label})", error_code)
        actual = int(returned.value)
        if actual < minimum or actual > size:
            raise Win32TokenIdentityError(
                f"{label} returned an inconsistent information length."
            )
        buffer._wds_returned_length = actual
        return buffer

    def _sid_to_string(self, sid_address: int) -> str:
        output = ctypes.c_void_p()
        converted = bool(self._advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(sid_address), ctypes.byref(output)
        ))
        try:
            if not converted:
                raise self._error("ConvertSidToStringSidW")
            if not output.value:
                raise Win32TokenIdentityError(
                    "ConvertSidToStringSidW succeeded with a NULL output."
                )
            value = ctypes.wstring_at(output.value)
            if not value.startswith("S-"):
                raise Win32TokenIdentityError(
                    "ConvertSidToStringSidW returned a non-canonical SID string."
                )
            return value
        finally:
            if output.value:
                remaining = self._kernel32.LocalFree(output)
                if self._address(remaining):
                    raise self._error("LocalFree converted SID string")

    def _validated_sid_string(
        self, *, buffer: ctypes.Array, address: int, label: str
    ) -> str:
        base = ctypes.addressof(buffer)
        length = int(buffer._wds_returned_length)
        self._require_range(
            base=base, length=length, address=address, required=8, label=label
        )
        header = ctypes.string_at(address, 8)
        revision, sub_authority_count = header[0], header[1]
        if revision != 1 or sub_authority_count > 15:
            raise Win32TokenIdentityError(f"{label} has an invalid SID header.")
        sid_length = 8 + 4 * sub_authority_count
        self._require_range(
            base=base, length=length, address=address,
            required=sid_length, label=label,
        )
        if not self._advapi32.IsValidSid(ctypes.c_void_p(address)):
            raise Win32TokenIdentityError(f"{label} is not a valid SID.")
        native_length = int(self._advapi32.GetLengthSid(ctypes.c_void_p(address)))
        if native_length != sid_length or not 8 <= native_length <= MAX_SID_LENGTH:
            raise Win32TokenIdentityError(f"{label} SID length is inconsistent.")
        return self._sid_to_string(address)

    def _owner_sid(self, token: int) -> str:
        buffer = self._read_information(token, TOKEN_OWNER_CLASS, "TokenOwner")
        if int(buffer._wds_returned_length) < ctypes.sizeof(_TOKEN_OWNER):
            raise Win32TokenIdentityError("TokenOwner structure is truncated.")
        owner = ctypes.cast(buffer, ctypes.POINTER(_TOKEN_OWNER)).contents
        address = self._address(owner.Owner)
        return self._validated_sid_string(
            buffer=buffer, address=address, label="TOKEN_OWNER.Owner"
        )

    def _logon_sid(self, token: int) -> str:
        buffer = self._read_information(token, TOKEN_GROUPS_CLASS, "TokenGroups")
        base = ctypes.addressof(buffer)
        length = int(buffer._wds_returned_length)
        header_size = _TOKEN_GROUPS.Groups.offset
        if length < header_size:
            raise Win32TokenIdentityError("TokenGroups header is truncated.")
        group_count = int(ctypes.c_uint32.from_buffer(buffer).value)
        if group_count > MAX_TOKEN_GROUPS:
            raise Win32TokenIdentityError("TokenGroups count exceeds the parser limit.")
        entry_size = ctypes.sizeof(_SID_AND_ATTRIBUTES)
        if group_count > (length - header_size) // entry_size:
            raise Win32TokenIdentityError(
                "TokenGroups entries exceed the returned information buffer."
            )

        logon_sids: list[str] = []
        for index in range(group_count):
            offset = header_size + index * entry_size
            entry = ctypes.cast(
                base + offset, ctypes.POINTER(_SID_AND_ATTRIBUTES)
            ).contents
            if (int(entry.Attributes) & SE_GROUP_LOGON_ID) == SE_GROUP_LOGON_ID:
                logon_sids.append(self._validated_sid_string(
                    buffer=buffer,
                    address=self._address(entry.Sid),
                    label=f"TokenGroups[{index}].Sid",
                ))
        if len(logon_sids) != 1:
            raise Win32TokenIdentityError(
                "TokenGroups must contain exactly one valid logon SID."
            )
        return logon_sids[0]

    def read_current_process_identity(self) -> TokenIdentity:
        """Return TOKEN_OWNER and the unique TokenGroups logon SID."""
        self._assert_owner_thread()
        process = self._kernel32.GetCurrentProcess()
        token = ctypes.c_void_p()
        if not self._advapi32.OpenProcessToken(
            process, TOKEN_QUERY, ctypes.byref(token)
        ):
            error_code = int(self._last_error())
            primary_error = self._error("OpenProcessToken", error_code)
            # The output is initialized to NULL, but defensively release an
            # unexpected partial handle before propagating the API failure.
            if token.value and not self._kernel32.CloseHandle(token):
                cleanup_code = int(self._last_error())
                raise primary_error from self._error(
                    "CloseHandle(partial token)", cleanup_code
                )
            raise primary_error
        if not token.value:
            raise Win32TokenIdentityError(
                "OpenProcessToken succeeded without returning a token handle."
            )

        try:
            owner_sid = self._owner_sid(int(token.value))
            logon_sid = self._logon_sid(int(token.value))
            return TokenIdentity(owner_sid=owner_sid, logon_sid=logon_sid)
        finally:
            if not self._kernel32.CloseHandle(token):
                error_code = int(self._last_error())
                raise self._error("CloseHandle(token)", error_code)
