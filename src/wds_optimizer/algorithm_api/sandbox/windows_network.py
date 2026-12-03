"""Read-only AppContainer network-isolation diagnostics.

This module never changes Windows network policy. It only inspects the
OS-maintained loopback-exemption list for a specific AppContainer SID.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from typing import Protocol

from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import WindowsAppContainerProfile


_MAX_EXEMPTIONS = 4096


class _NetworkIsolationApi(Protocol):
    def get_loopback_exempt_sids(self) -> tuple[str, ...]:
        ...


class _CtypesNetworkIsolationApi:
    """Typed wrapper for NetworkIsolationGetAppContainerConfig."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError(
                "AppContainer network-isolation inspection requires Windows."
            )
        try:
            self._firewall = ctypes.WinDLL("FirewallAPI.dll", use_last_error=True)
            self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self._advapi = ctypes.WinDLL("advapi32", use_last_error=True)
            self._get_config = self._firewall.NetworkIsolationGetAppContainerConfig
            self._get_process_heap = self._kernel.GetProcessHeap
            self._heap_free = self._kernel.HeapFree
            self._convert_sid = self._advapi.ConvertSidToStringSidW
            self._local_free = self._kernel.LocalFree
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError(
                "Required Windows network-isolation inspection APIs are unavailable."
            ) from exc

        class SID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_ulong)]

        self._sid_and_attributes = SID_AND_ATTRIBUTES
        self._get_config.argtypes = (
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(SID_AND_ATTRIBUTES)),
        )
        self._get_config.restype = ctypes.c_ulong
        self._get_process_heap.argtypes = ()
        self._get_process_heap.restype = ctypes.c_void_p
        self._heap_free.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p)
        self._heap_free.restype = ctypes.c_int
        self._convert_sid.argtypes = (
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)
        )
        self._convert_sid.restype = ctypes.c_int
        self._local_free.argtypes = (ctypes.c_void_p,)
        self._local_free.restype = ctypes.c_void_p

    def get_loopback_exempt_sids(self) -> tuple[str, ...]:
        count = ctypes.c_ulong()
        entries = ctypes.POINTER(self._sid_and_attributes)()
        error = int(self._get_config(ctypes.byref(count), ctypes.byref(entries)))
        if error != 0:
            raise SandboxSetupError(
                "NetworkIsolationGetAppContainerConfig failed with "
                f"Win32 error {error}."
            )
        if count.value > _MAX_EXEMPTIONS:
            self._free_config(entries, count.value)
            raise SandboxSetupError(
                "The OS returned an unreasonable AppContainer exemption count."
            )

        values: list[str] = []
        try:
            for index in range(count.value):
                sid_text = ctypes.c_wchar_p()
                sid = entries[index].Sid
                if not sid or not self._convert_sid(sid, ctypes.byref(sid_text)):
                    raise SandboxSetupError(
                        "Unable to convert an OS-reported loopback-exemption SID."
                    )
                try:
                    values.append(str(sid_text.value))
                finally:
                    self._local_free(sid_text)
            return tuple(values)
        finally:
            self._free_config(entries, count.value)

    def _free_config(self, entries, count: int) -> None:
        heap = self._get_process_heap()
        if entries:
            for index in range(min(count, _MAX_EXEMPTIONS)):
                sid = entries[index].Sid
                if sid:
                    self._heap_free(heap, 0, sid)
            self._heap_free(heap, 0, ctypes.cast(entries, ctypes.c_void_p))


@dataclass(frozen=True)
class AppContainerLoopbackState:
    """OS-reported loopback exemption state for one AppContainer identity."""

    appcontainer_sid: str
    exempt: bool


def inspect_appcontainer_loopback_exemption(
    profile: WindowsAppContainerProfile,
    *,
    _api: _NetworkIsolationApi | None = None,
) -> AppContainerLoopbackState:
    """Read the OS loopback exemption list and match the supplied profile SID.

    This is observation only. It never calls NetworkIsolationSetAppContainerConfig
    or any firewall/policy mutation API. Failure to inspect is not interpreted
    as a non-exempt result.
    """
    if not isinstance(profile, WindowsAppContainerProfile) or profile.is_closed:
        raise SandboxSetupError("An open AppContainer profile is required.")
    api = _api if _api is not None else _CtypesNetworkIsolationApi()
    from .windows_probe import _sid_to_string

    expected_sid = _sid_to_string(profile.sid).casefold()
    configured = tuple(value.casefold() for value in api.get_loopback_exempt_sids())
    return AppContainerLoopbackState(
        appcontainer_sid=expected_sid,
        exempt=expected_sid in configured,
    )
