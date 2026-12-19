"""Read-only Windows TPM 2.0 / TBS availability probe.

This bounded first-stage probe calls Tbsi_GetDeviceInfo and creates/closes a
TPM 2.0 TBS context. It submits NO TPM command, does not enumerate/read NV
indices, and never defines/increments/clears/reconfigures TPM state.

A successful result proves only that TBS reported TPM 2.0 and accepted a
TPM 2.0 context request for the current process identity. It does not prove
that a future NV_ReadPublic/NV_Read operation will be permitted.
"""
from __future__ import annotations

import ctypes
import os
import threading
from dataclasses import dataclass
from typing import Protocol

TBS_SUCCESS = 0
TPM_VERSION_12 = 1
TPM_VERSION_20 = 2
TBS_CONTEXT_VERSION_TWO = 2
TBS_CONTEXT_INCLUDE_TPM20 = 0x00000004


class TbsProbeError(RuntimeError):
    """The native TBS adapter could not be loaded or used safely."""


@dataclass(frozen=True, slots=True)
class TbsProbeResult:
    status: str
    tpm_version: int | None
    context_created: bool
    device_info_result: int | None
    context_create_result: int | None
    context_close_result: int | None
    reason: str


class TbsProbeApi(Protocol):
    def get_device_info(self) -> tuple[int, int | None]: ...
    def create_tpm20_context(self) -> tuple[int, int]: ...
    def close_context(self, handle: int) -> int: ...


def _uint32(value: object, label: str) -> int:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        raise TbsProbeError(f"{label} is not an unsigned 32-bit integer.")
    return value


def probe_tpm20_tbs(api: TbsProbeApi) -> TbsProbeResult:
    """Probe TPM 2.0 metadata and TBS context availability without TPM commands.

    The caller supplies an API adapter to keep orchestration testable. All
    native calls are synchronous; Microsoft does not publish a completion
    deadline for these APIs. Invoke the native probe only as an explicit
    diagnostic, not from application startup or an unbounded worker path.
    """
    try:
        device_result, tpm_version = api.get_device_info()
        device_result = _uint32(device_result, "Tbsi_GetDeviceInfo result")
    except Exception:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=None,
            context_created=False,
            device_info_result=None,
            context_create_result=None,
            context_close_result=None,
            reason="device_info_call_failed",
        )

    if device_result != TBS_SUCCESS:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=None,
            context_created=False,
            device_info_result=device_result,
            context_create_result=None,
            context_close_result=None,
            reason="device_info_unavailable",
        )

    try:
        tpm_version = _uint32(tpm_version, "TPM version")
    except Exception:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=None,
            context_created=False,
            device_info_result=device_result,
            context_create_result=None,
            context_close_result=None,
            reason="malformed_device_info",
        )

    if tpm_version != TPM_VERSION_20:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=tpm_version,
            context_created=False,
            device_info_result=device_result,
            context_create_result=None,
            context_close_result=None,
            reason="tpm20_not_reported",
        )

    try:
        context_result, handle = api.create_tpm20_context()
        context_result = _uint32(context_result, "Tbsi_Context_Create result")
        if type(handle) is not int or handle < 0:
            raise TbsProbeError("TBS context handle is malformed.")
    except Exception:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=tpm_version,
            context_created=False,
            device_info_result=device_result,
            context_create_result=None,
            context_close_result=None,
            reason="context_create_call_failed",
        )

    if context_result != TBS_SUCCESS:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=tpm_version,
            context_created=False,
            device_info_result=device_result,
            context_create_result=context_result,
            context_close_result=None,
            reason="context_create_rejected",
        )
    if handle == 0:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=tpm_version,
            context_created=False,
            device_info_result=device_result,
            context_create_result=context_result,
            context_close_result=None,
            reason="context_handle_missing",
        )

    try:
        close_result = _uint32(api.close_context(handle), "Tbsip_Context_Close result")
    except Exception:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=tpm_version,
            context_created=True,
            device_info_result=device_result,
            context_create_result=context_result,
            context_close_result=None,
            reason="context_close_call_failed",
        )

    if close_result != TBS_SUCCESS:
        return TbsProbeResult(
            status="UNAVAILABLE",
            tpm_version=tpm_version,
            context_created=True,
            device_info_result=device_result,
            context_create_result=context_result,
            context_close_result=close_result,
            reason="context_close_rejected",
        )

    return TbsProbeResult(
        status="TBS_TPM20_CONTEXT_AVAILABLE",
        tpm_version=tpm_version,
        context_created=True,
        device_info_result=device_result,
        context_create_result=context_result,
        context_close_result=close_result,
        reason="metadata_and_context_probe_succeeded",
    )


class _TBS_CONTEXT_PARAMS2(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("flags", ctypes.c_uint32)]


class _TPM_DEVICE_INFO(ctypes.Structure):
    _fields_ = [
        ("structVersion", ctypes.c_uint32),
        ("tpmVersion", ctypes.c_uint32),
        ("tpmInterfaceType", ctypes.c_uint32),
        ("tpmImpRevision", ctypes.c_uint32),
    ]


class WindowsTbsProbeApi:
    """Thin ctypes adapter for the documented Windows TBS metadata/context APIs."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("WindowsTbsProbeApi is available only on Windows.")
        self._tbs = ctypes.WinDLL("tbs.dll", use_last_error=True)
        self._owner_thread_id = threading.get_native_id()
        self._configure()

    def _configure(self) -> None:
        self._tbs.Tbsi_GetDeviceInfo.argtypes = [
            ctypes.c_uint32, ctypes.c_void_p
        ]
        self._tbs.Tbsi_GetDeviceInfo.restype = ctypes.c_uint32
        self._tbs.Tbsi_Context_Create.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        ]
        self._tbs.Tbsi_Context_Create.restype = ctypes.c_uint32
        self._tbs.Tbsip_Context_Close.argtypes = [ctypes.c_void_p]
        self._tbs.Tbsip_Context_Close.restype = ctypes.c_uint32

    def _assert_owner_thread(self) -> None:
        if threading.get_native_id() != self._owner_thread_id:
            raise RuntimeError("TBS probe called outside its constructing OS thread.")

    def get_device_info(self) -> tuple[int, int | None]:
        self._assert_owner_thread()
        info = _TPM_DEVICE_INFO()
        result = int(self._tbs.Tbsi_GetDeviceInfo(
            ctypes.sizeof(info), ctypes.byref(info)
        ))
        if result != TBS_SUCCESS:
            # Do not inspect output bytes after a failed native call.
            return result, None
        # structVersion has conflicting wording in the public structure page
        # and SDK header. Reserved fields are intentionally not interpreted.
        return result, int(info.tpmVersion)

    def create_tpm20_context(self) -> tuple[int, int]:
        self._assert_owner_thread()
        params = _TBS_CONTEXT_PARAMS2(
            TBS_CONTEXT_VERSION_TWO, TBS_CONTEXT_INCLUDE_TPM20
        )
        context = ctypes.c_void_p()
        result = int(self._tbs.Tbsi_Context_Create(
            ctypes.byref(params), ctypes.byref(context)
        ))
        return result, int(context.value or 0)

    def close_context(self, handle: int) -> int:
        self._assert_owner_thread()
        if type(handle) is not int or handle <= 0:
            raise ValueError("handle must be a positive TBS context handle.")
        return int(self._tbs.Tbsip_Context_Close(ctypes.c_void_p(handle)))


__all__ = [
    "TBS_SUCCESS",
    "TPM_VERSION_12",
    "TPM_VERSION_20",
    "TbsProbeError",
    "TbsProbeResult",
    "WindowsTbsProbeApi",
    "probe_tpm20_tbs",
]
