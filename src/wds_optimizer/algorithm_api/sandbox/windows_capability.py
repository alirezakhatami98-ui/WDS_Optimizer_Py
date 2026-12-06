"""Test-only derivation of the stable WDS probe capability SID.

This module derives a SID from a fixed repository-owned capability name. It
does not grant permissions or alter any process token by itself.
"""
from __future__ import annotations

import ctypes
import re
import sys

from .errors import SandboxSetupError, SandboxUnavailableError

WDS_PROBE_CAPABILITY_NAME = "WDS.Optimizer.PluginWorker.LocalProbe"
_CAPABILITY_SID_PATTERN = re.compile(r"^S-1-15-3-(?:[0-9]+-){1,11}[0-9]+$", re.IGNORECASE)
_MAX_DERIVED_SIDS = 32


def _validate_derived_counts(group_count: int, capability_count: int) -> None:
    if (
        isinstance(group_count, bool)
        or not isinstance(group_count, int)
        or not 0 <= group_count <= _MAX_DERIVED_SIDS
    ):
        raise SandboxSetupError("DeriveCapabilitySidsFromName returned an invalid group SID count.")
    if (
        isinstance(capability_count, bool)
        or not isinstance(capability_count, int)
        or not 0 <= capability_count <= _MAX_DERIVED_SIDS
        or capability_count != 1
    ):
        raise SandboxSetupError(
            "DeriveCapabilitySidsFromName must return exactly one capability SID."
        )


def derive_wds_probe_capability_sid(*, _api=None) -> str:
    """Return the single deterministic capability SID for the test-only probe."""
    if sys.platform != "win32" and _api is None:
        raise SandboxUnavailableError("Capability SID derivation requires Windows.")

    api = _api if _api is not None else _CtypesCapabilityApi()
    group_array = ctypes.c_void_p()
    capability_array = ctypes.c_void_p()
    group_count = ctypes.c_uint32()
    capability_count = ctypes.c_uint32()
    allocated_groups: list[int] = []
    allocated_capabilities: list[int] = []
    result = None
    primary_error = None

    try:
        succeeded = api.derive(
            WDS_PROBE_CAPABILITY_NAME,
            ctypes.byref(group_array),
            ctypes.byref(group_count),
            ctypes.byref(capability_array),
            ctypes.byref(capability_count),
        )
        if not succeeded:
            raise api.last_error("DeriveCapabilitySidsFromName")
        _validate_derived_counts(int(group_count.value), int(capability_count.value))
        if group_count.value and not group_array.value:
            raise SandboxSetupError("Capability derivation returned a null group SID array.")
        if not capability_array.value:
            raise SandboxSetupError("Capability derivation returned a null capability SID array.")

        for index in range(group_count.value):
            sid = ctypes.c_void_p.from_address(
                group_array.value + index * ctypes.sizeof(ctypes.c_void_p)
            ).value
            if not sid:
                raise SandboxSetupError("Capability derivation returned a null group SID.")
            allocated_groups.append(sid)

        for index in range(capability_count.value):
            sid = ctypes.c_void_p.from_address(
                capability_array.value + index * ctypes.sizeof(ctypes.c_void_p)
            ).value
            if not sid:
                raise SandboxSetupError("Capability derivation returned a null capability SID.")
            allocated_capabilities.append(sid)

        result = api.sid_to_string(allocated_capabilities[0])
        if not isinstance(result, str) or not _CAPABILITY_SID_PATTERN.fullmatch(result):
            raise SandboxSetupError("Derived SID is not a valid AppContainer capability SID.")
    except BaseException as exc:
        primary_error = exc
    finally:
        cleanup_errors = []
        for sid in (*allocated_groups, *allocated_capabilities):
            try:
                api.local_free(sid)
            except Exception as exc:
                cleanup_errors.append(f"LocalFree(SID) failed: {exc}")
        for array in (group_array.value, capability_array.value):
            if array:
                try:
                    api.local_free(array)
                except Exception as exc:
                    cleanup_errors.append(f"LocalFree(SID array) failed: {exc}")

    if cleanup_errors:
        raise SandboxSetupError(
            "Capability SID derivation cleanup failed: " + "; ".join(cleanup_errors)
        ) from primary_error
    if primary_error is not None:
        if isinstance(primary_error, (SandboxSetupError, SandboxUnavailableError)):
            raise primary_error
        raise SandboxSetupError("Unable to derive the WDS probe capability SID.") from primary_error
    if result is None:
        raise SandboxSetupError("Capability SID derivation returned no result.")
    return result


class _CtypesCapabilityApi:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("Capability SID derivation requires Windows.")
        try:
            self._kernelbase = ctypes.WinDLL("kernelbase", use_last_error=True)
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            self._derive = self._kernelbase.DeriveCapabilitySidsFromName
            self._local_free = self._kernel32.LocalFree
            self._convert = self._advapi32.ConvertSidToStringSidW
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError(
                "Required Windows capability SID APIs are unavailable."
            ) from exc

        self._derive.argtypes = (
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint32),
        )
        self._derive.restype = ctypes.c_int
        self._local_free.argtypes = (ctypes.c_void_p,)
        self._local_free.restype = ctypes.c_void_p
        self._convert.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p))
        self._convert.restype = ctypes.c_int

    def derive(self, name, group_array, group_count, capability_array, capability_count):
        return bool(self._derive(name, group_array, group_count, capability_array, capability_count))

    @staticmethod
    def last_error(operation):
        code = ctypes.get_last_error()
        return SandboxSetupError(f"{operation} failed with Win32 error {code}.")

    def sid_to_string(self, sid):
        value = ctypes.c_wchar_p()
        if not self._convert(ctypes.c_void_p(sid), ctypes.byref(value)):
            raise self.last_error("ConvertSidToStringSidW")
        try:
            return str(value.value)
        finally:
            self.local_free(ctypes.cast(value, ctypes.c_void_p).value)

    def local_free(self, pointer):
        self._local_free(ctypes.c_void_p(pointer))
