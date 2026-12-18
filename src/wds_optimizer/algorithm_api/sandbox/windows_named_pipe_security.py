"""Native Named Pipe DACL construction helpers.

This module creates no named pipe and modifies no ACL. It validates and builds
an explicit SDDL security descriptor for a caller-provided set of principals;
native transport integration must supply an allowed-principal policy and perform
post-connect token inspection separately.
"""
from __future__ import annotations

import ctypes
import re
import sys
from dataclasses import dataclass

from .errors import SandboxSetupError, SandboxUnavailableError


_SID_RE = re.compile(r"^S-\d+(?:-\d+)+$")


@dataclass(frozen=True, slots=True)
class RestrictivePipeDacl:
    service_sid: str
    allowed_user_sids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not _SID_RE.fullmatch(self.service_sid):
            raise SandboxSetupError("service_sid is not a canonical SID.")
        if not self.allowed_user_sids:
            raise SandboxSetupError("At least one allowed user SID is required.")
        if len(set(self.allowed_user_sids)) != len(self.allowed_user_sids):
            raise SandboxSetupError("allowed_user_sids contains duplicates.")
        for sid in self.allowed_user_sids:
            if not _SID_RE.fullmatch(sid):
                raise SandboxSetupError("allowed_user_sids contains an invalid SID.")

    @property
    def sddl(self) -> str:
        # The pipe creator needs the access represented by the duplex server
        # handle. GRGW is narrower than FA, but GENERIC_WRITE for named pipes
        # includes FILE_CREATE_PIPE_INSTANCE (0x4).
        service = f"(A;;GRGW;;;{self.service_sid})"
        # A connecting client needs only the data rights used by ReadFile and
        # WriteFile. Do not grant FRFW: FILE_GENERIC_WRITE also grants the
        # FILE_CREATE_PIPE_INSTANCE right.
        users = "".join(f"(A;;0x00000003;;;{sid})" for sid in self.allowed_user_sids)
        return f"D:P{service}{users}"


def _local_free_security_descriptor(descriptor_address: int) -> None:
    """Release a LocalAlloc-family security descriptor and surface failure."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    local_free = kernel32.LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p
    result = local_free(ctypes.c_void_p(descriptor_address))
    if result:
        raise SandboxSetupError(
            "LocalFree failed while releasing the Named Pipe security descriptor."
        )


class NamedPipeSecurityDescriptor:
    def __init__(self, descriptor_address: int, security_attributes: object) -> None:
        self.descriptor_address = descriptor_address
        self.security_attributes = security_attributes
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        if sys.platform != "win32":
            self._closed = True
            return
        _local_free_security_descriptor(self.descriptor_address)
        self._closed = True

    def __enter__(self) -> "NamedPipeSecurityDescriptor":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        # Finalization is best-effort only. Call close() explicitly when
        # cleanup failure must be observed and handled deterministically.
        try:
            self.close()
        except Exception:
            pass


def build_named_pipe_security_attributes(
    policy: RestrictivePipeDacl,
) -> NamedPipeSecurityDescriptor:
    """Convert explicit SDDL to a SECURITY_ATTRIBUTES and descriptor.

    The returned object owns the converted descriptor and must remain alive
    while a pipe is created. Close it after CreateNamedPipeW returns.
    """
    if sys.platform != "win32":
        raise SandboxUnavailableError(
            "Native Named Pipe SDDL conversion requires Windows."
        )

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_ulong),
    )
    convert.restype = ctypes.c_int

    descriptor = ctypes.c_void_p()
    descriptor_length = ctypes.c_ulong()
    converted = convert(
        policy.sddl,
        1,  # SDDL_REVISION_1
        ctypes.byref(descriptor),
        ctypes.byref(descriptor_length),
    )
    if not converted:
        # Capture the API error before any cleanup call can overwrite it.
        error_code = ctypes.get_last_error()
        primary = SandboxSetupError(
            "ConvertStringSecurityDescriptorToSecurityDescriptorW failed "
            f"with Win32 error {error_code}."
        )
        if descriptor.value:
            try:
                _local_free_security_descriptor(int(descriptor.value))
            except Exception as cleanup_error:
                raise primary from cleanup_error
        raise primary

    if not descriptor.value or descriptor_length.value <= 0:
        primary = SandboxSetupError(
            "SDDL conversion succeeded without a valid descriptor pointer and length."
        )
        if descriptor.value:
            try:
                _local_free_security_descriptor(int(descriptor.value))
            except Exception as cleanup_error:
                raise primary from cleanup_error
        raise primary

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", ctypes.c_ulong),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", ctypes.c_int),
        ]

    security_attributes = SECURITY_ATTRIBUTES(
        ctypes.sizeof(SECURITY_ATTRIBUTES),
        descriptor,
        0,
    )
    return NamedPipeSecurityDescriptor(
        int(descriptor.value),
        security_attributes,
    )
