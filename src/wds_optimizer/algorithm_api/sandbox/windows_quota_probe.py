"""Read-only Windows NTFS quota feasibility observations for disposable probes.

This module never changes quota policy or entries. It reports the owner SID
of a probe-created file and whether the containing volume advertises the
FILE_VOLUME_QUOTAS capability bit. It is not a quota enforcement mechanism.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .errors import SandboxSetupError, SandboxUnavailableError


_OWNER_SECURITY_INFORMATION = 0x00000001
_SE_FILE_OBJECT = 1
_FILE_VOLUME_QUOTAS = 0x00000020


@dataclass(frozen=True)
class WindowsVolumeQuotaCapability:
    """Read-only filesystem capability facts for one local volume."""

    volume_root: str
    filesystem: str
    supports_quotas: bool
    filesystem_flags: int


class _QuotaProbeApi(Protocol):
    def get_file_owner_sid(self, path: str) -> str: ...
    def get_volume_information(self, path: str) -> tuple[str, str, int]: ...


class _CtypesQuotaProbeApi:
    """Typed wrappers for read-only owner and volume capability queries."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("Windows quota feasibility inspection requires Windows.")
        from ctypes import wintypes

        try:
            self._advapi = ctypes.WinDLL("advapi32", use_last_error=True)
            self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError("Required Windows security/volume APIs are unavailable.") from exc

        self._get_named_security_info = self._advapi.GetNamedSecurityInfoW
        self._get_named_security_info.argtypes = (
            wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._get_named_security_info.restype = wintypes.DWORD
        self._convert_sid = self._advapi.ConvertSidToStringSidW
        self._convert_sid.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
        self._convert_sid.restype = wintypes.BOOL
        self._local_free = self._kernel.LocalFree
        self._local_free.argtypes = (ctypes.c_void_p,)
        self._local_free.restype = ctypes.c_void_p
        self._get_volume_path = self._kernel.GetVolumePathNameW
        self._get_volume_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        self._get_volume_path.restype = wintypes.BOOL
        self._get_volume_info = self._kernel.GetVolumeInformationW
        self._get_volume_info.argtypes = (
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
        )
        self._get_volume_info.restype = wintypes.BOOL

    def get_file_owner_sid(self, path: str) -> str:
        from ctypes import wintypes

        owner = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        result = int(
            self._get_named_security_info(
                path,
                _SE_FILE_OBJECT,
                _OWNER_SECURITY_INFORMATION,
                ctypes.byref(owner),
                None,
                None,
                None,
                ctypes.byref(descriptor),
            )
        )
        if result != 0:
            raise SandboxSetupError(
                f"GetNamedSecurityInfoW(owner) failed with Win32 error {result}."
            )
        if not owner or not descriptor:
            if descriptor:
                self._local_free(descriptor)
            raise SandboxSetupError("The created probe file has no readable owner SID.")
        sid_text = wintypes.LPWSTR()
        try:
            if not self._convert_sid(owner, ctypes.byref(sid_text)):
                raise SandboxSetupError(
                    "ConvertSidToStringSidW(file owner) failed with Win32 error "
                    f"{ctypes.get_last_error()}."
                )
            return str(sid_text.value)
        finally:
            if sid_text:
                self._local_free(sid_text)
            self._local_free(descriptor)

    def get_volume_information(self, path: str) -> tuple[str, str, int]:
        from ctypes import wintypes

        volume_root = ctypes.create_unicode_buffer(32768)
        if not self._get_volume_path(path, volume_root, len(volume_root)):
            raise SandboxSetupError(
                f"GetVolumePathNameW failed with Win32 error {ctypes.get_last_error()}."
            )
        root = volume_root.value
        # The feasibility probe intentionally refuses network and non-drive
        # roots; it must not query or imply support for remote quota semantics.
        if len(root) < 3 or root[1:3] != ":\\":
            raise SandboxUnavailableError(
                "Quota feasibility probe requires a local drive-letter volume."
            )

        filesystem = ctypes.create_unicode_buffer(64)
        serial = wintypes.DWORD()
        max_component = wintypes.DWORD()
        flags = wintypes.DWORD()
        if not self._get_volume_info(
            root,
            None,
            0,
            ctypes.byref(serial),
            ctypes.byref(max_component),
            ctypes.byref(flags),
            filesystem,
            len(filesystem),
        ):
            raise SandboxSetupError(
                f"GetVolumeInformationW failed with Win32 error {ctypes.get_last_error()}."
            )
        return root, str(filesystem.value), int(flags.value)


def inspect_created_file_owner_sid(
    path: Path, *, _api: _QuotaProbeApi | None = None
) -> str:
    """Return the actual owner SID of a probe-created file (read-only)."""
    if _api is None and sys.platform != "win32":
        raise SandboxUnavailableError("Windows file-owner inspection requires Windows.")
    candidate = Path(path)
    if not candidate.is_absolute() or not candidate.is_file():
        raise SandboxSetupError("The owner probe target must be an existing absolute file.")
    api = _api if _api is not None else _CtypesQuotaProbeApi()
    owner_sid = api.get_file_owner_sid(str(candidate))
    if not isinstance(owner_sid, str) or not owner_sid.startswith("S-1-") or len(owner_sid) > 184:
        raise SandboxSetupError("Windows returned an invalid file owner SID.")
    return owner_sid


def inspect_volume_quota_capability(
    path: Path, *, _api: _QuotaProbeApi | None = None
) -> WindowsVolumeQuotaCapability:
    """Report filesystem type and FILE_VOLUME_QUOTAS support without mutation."""
    if _api is None and sys.platform != "win32":
        raise SandboxUnavailableError("Windows volume quota inspection requires Windows.")
    candidate = Path(path)
    if not candidate.is_absolute() or not candidate.exists():
        raise SandboxSetupError("The quota capability target must be an existing absolute path.")
    api = _api if _api is not None else _CtypesQuotaProbeApi()
    volume_root, filesystem, flags = api.get_volume_information(str(candidate))
    if not isinstance(filesystem, str) or not filesystem:
        raise SandboxSetupError("Windows returned an invalid filesystem name.")
    if not isinstance(flags, int) or flags < 0:
        raise SandboxSetupError("Windows returned invalid filesystem capability flags.")
    if not isinstance(volume_root, str) or not volume_root:
        raise SandboxSetupError("Windows returned an invalid volume root.")
    return WindowsVolumeQuotaCapability(
        volume_root=volume_root,
        filesystem=filesystem,
        supports_quotas=bool(flags & _FILE_VOLUME_QUOTAS),
        filesystem_flags=flags,
    )
