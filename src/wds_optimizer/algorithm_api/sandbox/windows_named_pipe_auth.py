"""Native Named Pipe caller-token inspection adapter.

This module is an implementation seam, not evidence of native enforcement.
It impersonates only for token inspection and always attempts RevertToSelf.
A revert failure is fail-stop for the affected service process/thread.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

from .errors import SandboxSetupError, SandboxUnavailableError
from .service_security import NativeTokenSnapshot


_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_TOKEN_GROUPS = 2
_TOKEN_STATISTICS = 10
_TOKEN_SESSION_ID = 12
_TOKEN_TYPE = 8
_TOKEN_IMPERSONATION_LEVEL = 9
_TOKEN_IS_APP_CONTAINER = 29
_SE_GROUP_LOGON_ID = 0xC0000000
_MAX_TOKEN_BUFFER = 1024 * 1024


class NamedPipeCallerInspectionError(SandboxSetupError):
    def __init__(self, message: str, *, revert_failed: bool = False) -> None:
        super().__init__(message)
        self.revert_failed = revert_failed
        self.fail_stop = revert_failed


@dataclass(frozen=True, slots=True)
class NativeCallerInspectionResult:
    snapshot: NativeTokenSnapshot
    reverted: bool


def impersonate_named_pipe_client(kernel32: object, pipe_handle: int) -> None:
    if pipe_handle <= 0:
        raise NamedPipeCallerInspectionError("pipe_handle is invalid.")
    if not kernel32.ImpersonateNamedPipeClient(ctypes.c_void_p(pipe_handle)):
        raise NamedPipeCallerInspectionError(
            f"ImpersonateNamedPipeClient failed with Win32 error "
            f"{ctypes.get_last_error()}."
        )


def revert_named_pipe_thread(kernel32: object) -> None:
    if not kernel32.RevertToSelf():
        raise NamedPipeCallerInspectionError(
            "RevertToSelf failed; affected thread must not be reused.",
            revert_failed=True,
        )


class CtypesNamedPipeCallerTokenProvider:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError(
                "Named Pipe caller token inspection requires Windows."
            )
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self._configure()

    def _configure(self) -> None:
        kernel = self.kernel32
        kernel.ImpersonateNamedPipeClient.argtypes = (ctypes.c_void_p,)
        kernel.ImpersonateNamedPipeClient.restype = ctypes.c_int
        kernel.RevertToSelf.argtypes = ()
        kernel.RevertToSelf.restype = ctypes.c_int
        kernel.GetCurrentThread.argtypes = ()
        kernel.GetCurrentThread.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel.CloseHandle.restype = ctypes.c_int

        adv = self.advapi32
        adv.OpenThreadToken.argtypes = (
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        adv.OpenThreadToken.restype = ctypes.c_int
        adv.GetTokenInformation.argtypes = (
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
        )
        adv.GetTokenInformation.restype = ctypes.c_int
        adv.ConvertSidToStringSidW.argtypes = (
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_wchar_p),
        )
        adv.ConvertSidToStringSidW.restype = ctypes.c_int
        kernel.LocalFree.argtypes = (ctypes.c_void_p,)
        kernel.LocalFree.restype = ctypes.c_void_p

    @staticmethod
    def _error(operation: str) -> NamedPipeCallerInspectionError:
        return NamedPipeCallerInspectionError(
            f"{operation} failed with Win32 error {ctypes.get_last_error()}."
        )

    def _token_information(self, token: ctypes.c_void_p, information_class: int, label: str) -> bytes:
        needed = ctypes.c_ulong()
        self.advapi32.GetTokenInformation(
            token, information_class, None, 0, ctypes.byref(needed)
        )
        if needed.value <= 0 or needed.value > _MAX_TOKEN_BUFFER:
            raise NamedPipeCallerInspectionError(
                f"{label} returned an invalid token buffer size."
            )
        buffer = ctypes.create_string_buffer(needed.value)
        if not self.advapi32.GetTokenInformation(
            token, information_class, buffer, len(buffer), ctypes.byref(needed)
        ):
            raise self._error(f"GetTokenInformation({label})")
        return buffer.raw[:needed.value]

    def _sid_at(self, sid_address: int, buffer_address: int, buffer_size: int) -> str:
        if not sid_address or not buffer_address <= sid_address < buffer_address + buffer_size:
            raise NamedPipeCallerInspectionError("Token SID pointer is outside the token buffer.")
        self.advapi32.IsValidSid.argtypes = (ctypes.c_void_p,)
        self.advapi32.IsValidSid.restype = ctypes.c_int
        if not self.advapi32.IsValidSid(ctypes.c_void_p(sid_address)):
            raise NamedPipeCallerInspectionError("Token contains an invalid SID.")
        adv = self.advapi32
        text = ctypes.c_wchar_p()
        if not adv.ConvertSidToStringSidW(ctypes.c_void_p(sid_address), ctypes.byref(text)):
            raise self._error("ConvertSidToStringSidW")
        try:
            return text.value or ""
        finally:
            self.kernel32.LocalFree(text)

    def inspect(self, pipe_handle: int) -> NativeCallerInspectionResult:
        impersonate_named_pipe_client(self.kernel32, pipe_handle)

        token = ctypes.c_void_p()
        reverted = False
        try:
            thread = self.kernel32.GetCurrentThread()
            if not self.advapi32.OpenThreadToken(
                thread, _TOKEN_QUERY, False, ctypes.byref(token)
            ):
                raise self._error("OpenThreadToken")

            user_raw = self._token_information(token, _TOKEN_USER, "TokenUser")
            groups_raw = self._token_information(token, _TOKEN_GROUPS, "TokenGroups")
            stats_raw = self._token_information(token, _TOKEN_STATISTICS, "TokenStatistics")
            session_raw = self._token_information(token, _TOKEN_SESSION_ID, "TokenSessionId")
            type_raw = self._token_information(token, _TOKEN_TYPE, "TokenType")
            imp_raw = self._token_information(token, _TOKEN_IMPERSONATION_LEVEL, "TokenImpersonationLevel")
            app_raw = self._token_information(token, _TOKEN_IS_APP_CONTAINER, "TokenIsAppContainer")

            user_buffer = ctypes.create_string_buffer(user_raw)
            buffer_address = ctypes.addressof(user_buffer)
            pointer_size = ctypes.sizeof(ctypes.c_void_p)
            sid_address = ctypes.c_void_p.from_buffer(user_buffer, 0).value
            user_sid = self._sid_at(sid_address or 0, buffer_address, len(user_raw))

            groups_buffer = ctypes.create_string_buffer(groups_raw)
            group_count = ctypes.c_uint32.from_buffer(groups_buffer, 0).value
            if group_count > 4096:
                raise NamedPipeCallerInspectionError("TokenGroups count is invalid.")
            alignment = ctypes.sizeof(ctypes.c_void_p)
            entries_offset = (ctypes.sizeof(ctypes.c_uint32) + alignment - 1) & ~(alignment - 1)
            entry_size = (pointer_size + ctypes.sizeof(ctypes.c_uint32) + alignment - 1) & ~(alignment - 1)
            logon_sid = ""
            groups_address = ctypes.addressof(groups_buffer)
            for index in range(group_count):
                offset = entries_offset + index * entry_size
                sid_address = ctypes.c_void_p.from_buffer(groups_buffer, offset).value
                attributes = ctypes.c_uint32.from_buffer(
                    groups_buffer, offset + pointer_size
                ).value
                if attributes & _SE_GROUP_LOGON_ID == _SE_GROUP_LOGON_ID:
                    logon_sid = self._sid_at(sid_address or 0, groups_address, len(groups_raw))
                    break
            if not logon_sid:
                raise NamedPipeCallerInspectionError("TokenGroups contains no logon SID.")

            stats = ctypes.create_string_buffer(stats_raw)
            class LUID(ctypes.Structure):
                _fields_ = [("LowPart", ctypes.c_ulong), ("HighPart", ctypes.c_long)]

            class TOKEN_STATISTICS(ctypes.Structure):
                _fields_ = [
                    ("TokenId", LUID),
                    ("AuthenticationId", LUID),
                    ("ExpirationTime", ctypes.c_longlong),
                    ("TokenType", ctypes.c_ulong),
                    ("ImpersonationLevel", ctypes.c_ulong),
                    ("DynamicCharged", ctypes.c_ulong),
                    ("DynamicAvailable", ctypes.c_ulong),
                    ("GroupCount", ctypes.c_ulong),
                    ("PrivilegeCount", ctypes.c_ulong),
                    ("ModifiedId", LUID),
                ]

            statistics = TOKEN_STATISTICS.from_buffer_copy(stats_raw)
            auth = statistics.AuthenticationId
            token_type = ctypes.c_ulong.from_buffer_copy(type_raw).value
            impersonation_level = ctypes.c_ulong.from_buffer_copy(imp_raw).value
            session_id = ctypes.c_ulong.from_buffer_copy(session_raw).value
            is_app_container = bool(ctypes.c_ulong.from_buffer_copy(app_raw).value)
            snapshot = NativeTokenSnapshot(
                user_sid=user_sid,
                logon_sid=logon_sid,
                authentication_id_high=auth.HighPart & 0xFFFFFFFF,
                authentication_id_low=auth.LowPart,
                token_session_id=session_id,
                impersonation_level=impersonation_level,
                token_type=token_type,
                is_app_container=is_app_container,
            )
        finally:
            if token.value:
                self.kernel32.CloseHandle(token)
            revert_named_pipe_thread(self.kernel32)
            reverted = True
        return NativeCallerInspectionResult(snapshot=snapshot, reverted=reverted)
