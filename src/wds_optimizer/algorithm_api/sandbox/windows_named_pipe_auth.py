"""Native Named Pipe caller-token inspection adapter.

This module is an implementation seam, not evidence of native enforcement.
It requires a dedicated thread lease and quarantines that lease after uncertain
cleanup or revert failure. It does not claim OS/process-level fail-stop.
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


def validate_native_buffer_range(
    pointer: int,
    buffer_address: int,
    buffer_length: int,
    *,
    minimum_length: int = 1,
) -> None:
    if pointer <= 0 or buffer_address <= 0 or buffer_length < minimum_length:
        raise NamedPipeCallerInspectionError(
            "Token buffer pointer or length is invalid."
        )
    if pointer < buffer_address or pointer + minimum_length > buffer_address + buffer_length:
        raise NamedPipeCallerInspectionError(
            "Token SID pointer is outside the native buffer."
        )


def validate_sid_layout(
    sid_address: int,
    buffer_address: int,
    buffer_length: int,
) -> int:
    """Validate and return an SID's complete byte length."""
    validate_native_buffer_range(sid_address, buffer_address, buffer_length)
    if sid_address % ctypes.sizeof(ctypes.c_uint32) != 0:
        raise NamedPipeCallerInspectionError("Token SID is misaligned.")
    if sid_address + 8 > buffer_address + buffer_length:
        raise NamedPipeCallerInspectionError("Token SID header is truncated.")
    header = ctypes.string_at(ctypes.c_void_p(sid_address), 8)
    if header[0] != 1:
        raise NamedPipeCallerInspectionError("Token SID revision is invalid.")
    subauthority_count = header[1]
    if subauthority_count > 15:
        raise NamedPipeCallerInspectionError("Token SID subauthority count is invalid.")
    sid_length = 8 + subauthority_count * 4
    if sid_address + sid_length > buffer_address + buffer_length:
        raise NamedPipeCallerInspectionError("Token SID structure is truncated.")
    if subauthority_count == 0:
        raise NamedPipeCallerInspectionError("Token SID has no subauthorities.")
    return sid_length


def validate_token_groups_layout(
    buffer_length: int,
    group_count: int,
    *,
    pointer_size: int,
) -> tuple[int, int]:
    if buffer_length < 4:
        raise NamedPipeCallerInspectionError("TokenGroups buffer is truncated.")
    if group_count < 0 or group_count > 4096:
        raise NamedPipeCallerInspectionError("TokenGroups count is invalid.")
    alignment = pointer_size
    entries_offset = (4 + alignment - 1) & ~(alignment - 1)
    raw_entry_size = pointer_size + ctypes.sizeof(ctypes.c_uint32)
    entry_size = (raw_entry_size + alignment - 1) & ~(alignment - 1)
    entries_end = entries_offset + group_count * entry_size
    if entries_end > buffer_length:
        raise NamedPipeCallerInspectionError(
            "TokenGroups entries exceed the native buffer."
        )
    return entries_offset, entry_size


class NamedPipeCallerInspectionError(SandboxSetupError):
    def __init__(self, message: str, *, revert_failed: bool = False) -> None:
        super().__init__(message)
        self.revert_failed = revert_failed
        self.fail_stop = revert_failed


@dataclass(frozen=True, slots=True)
class NativeCallerInspectionResult:
    snapshot: NativeTokenSnapshot
    reverted: bool


class DedicatedNamedPipeInspectionThread:
    """One inspection callsite may use this lease; quarantines after uncertainty."""

    def __init__(self, owner_thread_id: int) -> None:
        if type(owner_thread_id) is not int or owner_thread_id <= 0:
            raise NamedPipeCallerInspectionError("Dedicated thread ID is invalid.")
        self.owner_thread_id = owner_thread_id
        self._quarantined = False

    @property
    def quarantined(self) -> bool:
        return self._quarantined

    def ensure_current(self, current_thread_id: int) -> None:
        if self._quarantined:
            raise NamedPipeCallerInspectionError(
                "Dedicated inspection thread is quarantined."
            )
        if current_thread_id != self.owner_thread_id:
            raise NamedPipeCallerInspectionError(
                "Native inspection used from a non-dedicated thread."
            )

    def quarantine(self) -> None:
        self._quarantined = True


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


def cleanup_impersonated_thread(
    kernel32: object,
    token_value: int,
    dedicated_thread: DedicatedNamedPipeInspectionThread,
) -> None:
    close_failed = False
    if token_value:
        try:
            if not kernel32.CloseHandle(ctypes.c_void_p(token_value)):
                close_failed = True
        except Exception:
            close_failed = True
    if close_failed:
        dedicated_thread.quarantine()
    try:
        revert_named_pipe_thread(kernel32)
    except NamedPipeCallerInspectionError:
        dedicated_thread.quarantine()
        raise
    if close_failed:
        raise NamedPipeCallerInspectionError("Token handle CloseHandle failed.")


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

    def _token_information(
        self, token: ctypes.c_void_p, information_class: int, label: str
    ) -> tuple[ctypes.Array, int]:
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
        if needed.value <= 0 or needed.value > len(buffer):
            raise NamedPipeCallerInspectionError(
                f"{label} returned an inconsistent token buffer length."
            )
        return buffer, needed.value

    def _sid_at(self, sid_address: int, buffer_address: int, buffer_size: int) -> str:
        validate_sid_layout(
            sid_address,
            buffer_address,
            buffer_size,
        )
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

    def inspect(
        self,
        pipe_handle: int,
        *,
        dedicated_thread: DedicatedNamedPipeInspectionThread,
        current_thread_id: int,
    ) -> NativeCallerInspectionResult:
        dedicated_thread.ensure_current(current_thread_id)
        impersonate_named_pipe_client(self.kernel32, pipe_handle)

        token = ctypes.c_void_p()
        reverted = False
        try:
            thread = self.kernel32.GetCurrentThread()
            if not self.advapi32.OpenThreadToken(
                thread, _TOKEN_QUERY, False, ctypes.byref(token)
            ):
                raise self._error("OpenThreadToken")

            user_buffer, user_length = self._token_information(
                token, _TOKEN_USER, "TokenUser"
            )
            groups_buffer, groups_length = self._token_information(
                token, _TOKEN_GROUPS, "TokenGroups"
            )
            stats_buffer, stats_length = self._token_information(
                token, _TOKEN_STATISTICS, "TokenStatistics"
            )
            session_buffer, session_length = self._token_information(
                token, _TOKEN_SESSION_ID, "TokenSessionId"
            )
            type_buffer, type_length = self._token_information(
                token, _TOKEN_TYPE, "TokenType"
            )
            imp_buffer, imp_length = self._token_information(
                token, _TOKEN_IMPERSONATION_LEVEL, "TokenImpersonationLevel"
            )
            app_buffer, app_length = self._token_information(
                token, _TOKEN_IS_APP_CONTAINER, "TokenIsAppContainer"
            )

            buffer_address = ctypes.addressof(user_buffer)
            pointer_size = ctypes.sizeof(ctypes.c_void_p)
            if user_length < pointer_size:
                raise NamedPipeCallerInspectionError("TokenUser buffer is truncated.")
            sid_address = ctypes.c_void_p.from_buffer(user_buffer, 0).value
            user_sid = self._sid_at(
                sid_address or 0, buffer_address, user_length
            )

            if groups_length < ctypes.sizeof(ctypes.c_uint32):
                raise NamedPipeCallerInspectionError("TokenGroups buffer is truncated.")
            group_count = ctypes.c_uint32.from_buffer(groups_buffer, 0).value
            alignment = ctypes.sizeof(ctypes.c_void_p)
            entries_offset, entry_size = validate_token_groups_layout(
                groups_length,
                group_count,
                pointer_size=alignment,
            )
            logon_sid = ""
            groups_address = ctypes.addressof(groups_buffer)
            for index in range(group_count):
                offset = entries_offset + index * entry_size
                sid_address = ctypes.c_void_p.from_buffer(groups_buffer, offset).value
                if offset + pointer_size + ctypes.sizeof(ctypes.c_uint32) > groups_length:
                    raise NamedPipeCallerInspectionError(
                        "TokenGroups entry exceeds the native buffer."
                    )
                attributes = ctypes.c_uint32.from_buffer(
                    groups_buffer, offset + pointer_size
                ).value
                if attributes & _SE_GROUP_LOGON_ID == _SE_GROUP_LOGON_ID:
                    logon_sid = self._sid_at(
                        sid_address or 0, groups_address, groups_length
                    )
                    break
            if not logon_sid:
                raise NamedPipeCallerInspectionError("TokenGroups contains no logon SID.")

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

            if stats_length < ctypes.sizeof(TOKEN_STATISTICS):
                raise NamedPipeCallerInspectionError("TokenStatistics buffer is truncated.")
            statistics = TOKEN_STATISTICS.from_buffer(stats_buffer)
            auth = statistics.AuthenticationId
            if session_length < ctypes.sizeof(ctypes.c_ulong):
                raise NamedPipeCallerInspectionError("TokenSessionId buffer is truncated.")
            if type_length < ctypes.sizeof(ctypes.c_ulong):
                raise NamedPipeCallerInspectionError("TokenType buffer is truncated.")
            if imp_length < ctypes.sizeof(ctypes.c_ulong):
                raise NamedPipeCallerInspectionError("TokenImpersonationLevel buffer is truncated.")
            if app_length < ctypes.sizeof(ctypes.c_ulong):
                raise NamedPipeCallerInspectionError("TokenIsAppContainer buffer is truncated.")
            token_type = ctypes.c_ulong.from_buffer(type_buffer).value
            impersonation_level = ctypes.c_ulong.from_buffer(imp_buffer).value
            session_id = ctypes.c_ulong.from_buffer(session_buffer).value
            is_app_container = bool(ctypes.c_ulong.from_buffer(app_buffer).value)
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
            cleanup_impersonated_thread(
                self.kernel32,
                token.value,
                dedicated_thread,
            )
            reverted = True
        return NativeCallerInspectionResult(snapshot=snapshot, reverted=reverted)
