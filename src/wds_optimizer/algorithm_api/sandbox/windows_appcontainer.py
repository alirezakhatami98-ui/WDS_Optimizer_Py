"""Per-execution AppContainer profile ownership for the Windows sandbox.

This module only creates and owns an AppContainer profile/SID. It does not
create a process, configure ACLs, or claim that a worker is sandboxed.
"""

from __future__ import annotations

import ctypes
import secrets
import sys
from dataclasses import dataclass, field
from typing import Protocol

from .errors import SandboxSetupError, SandboxUnavailableError


_HRESULT_ALREADY_EXISTS = 0x800700B7
_PROFILE_NAME_PREFIX = "wdsopt-run-"


class _AppContainerApi(Protocol):
    def create_profile(self, name: str, display_name: str, description: str):
        """Return an HRESULT and an API-allocated SID pointer."""

    def delete_profile(self, name: str) -> int:
        ...

    def free_sid(self, sid) -> None:
        ...


class _CtypesAppContainerApi:
    """Small, explicitly typed wrapper around the required Windows APIs."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError(
                "AppContainer profile management requires Windows."
            )
        try:
            userenv = ctypes.WinDLL("userenv", use_last_error=True)
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError(
                "Required Windows AppContainer libraries are unavailable."
            ) from exc

        self._userenv = userenv
        self._advapi32 = advapi32
        try:
            self._create = userenv.CreateAppContainerProfile
            self._delete = userenv.DeleteAppContainerProfile
            self._free_sid = advapi32.FreeSid
        except AttributeError as exc:
            raise SandboxUnavailableError(
                "A required AppContainer profile API is unavailable."
            ) from exc

        self._create.argtypes = (
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._create.restype = ctypes.c_int32
        self._delete.argtypes = (ctypes.c_wchar_p,)
        self._delete.restype = ctypes.c_int32
        self._free_sid.argtypes = (ctypes.c_void_p,)
        self._free_sid.restype = ctypes.c_void_p

    def create_profile(self, name: str, display_name: str, description: str):
        sid = ctypes.c_void_p()
        result = self._create(
            name,
            display_name,
            description,
            None,
            0,
            ctypes.byref(sid),
        )
        return result, sid

    def delete_profile(self, name: str) -> int:
        return int(self._delete(name))

    def free_sid(self, sid) -> None:
        self._free_sid(sid)


def _new_profile_name() -> str:
    # 43 characters, within the documented 64-character limit and alphabet.
    return f"{_PROFILE_NAME_PREFIX}{secrets.token_hex(16)}"


def _normalize_hresult(value: int) -> int:
    return int(value) & 0xFFFFFFFF


@dataclass
class WindowsAppContainerProfile:
    """Owns one newly-created profile and its API-allocated SID.

    The profile name is unique per execution. Existing profiles are never
    adopted or reused: an already-existing name is treated as a collision
    and fails closed. The SID is valid only until close() is called.
    """

    name: str
    _sid: ctypes.c_void_p
    _api: _AppContainerApi = field(repr=False)
    _profile_deleted: bool = field(default=False, init=False, repr=False)
    _sid_freed: bool = field(default=False, init=False, repr=False)

    @property
    def sid(self):
        """Return the borrowed SID pointer while this owner remains open."""
        if self._sid_freed or not self._sid:
            raise SandboxSetupError("The AppContainer SID is no longer available.")
        return self._sid

    @property
    def is_closed(self) -> bool:
        return self._profile_deleted and self._sid_freed

    def close(self) -> None:
        """Delete the owned profile and release its SID; safe to retry."""
        errors: list[str] = []

        if not self._profile_deleted:
            try:
                result = _normalize_hresult(self._api.delete_profile(self.name))
                if result != 0:
                    errors.append(
                        f"DeleteAppContainerProfile failed with HRESULT "
                        f"0x{result:08X}."
                    )
                else:
                    self._profile_deleted = True
            except Exception as exc:  # cleanup must still release the SID
                errors.append(f"DeleteAppContainerProfile raised: {exc}")

        if not self._sid_freed:
            try:
                self._api.free_sid(self._sid)
                self._sid_freed = True
                self._sid = ctypes.c_void_p()
            except Exception as exc:
                errors.append(f"FreeSid failed: {exc}")

        if errors:
            raise SandboxSetupError("AppContainer cleanup failed: " + " ".join(errors))

    def __enter__(self) -> "WindowsAppContainerProfile":
        if self.is_closed:
            raise SandboxSetupError("The AppContainer profile is already closed.")
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.close()
        return False


def create_run_appcontainer_profile(
    *,
    display_name: str = "WDS Optimizer algorithm worker",
    description: str = "Temporary isolated worker execution",
    _api: _AppContainerApi | None = None,
) -> WindowsAppContainerProfile:
    """Create a fresh, capability-free AppContainer profile for one run.

    _api is an internal test seam. Production callers must use the native
    Windows APIs. No existing profile is adopted if a name collision occurs.
    """
    if sys.platform != "win32" and _api is None:
        raise SandboxUnavailableError(
            "AppContainer profile management requires a Windows host."
        )
    if not isinstance(display_name, str) or not display_name or len(display_name) > 512:
        raise ValueError("display_name must contain 1..512 characters.")
    if not isinstance(description, str) or len(description) > 2048:
        raise ValueError("description must contain at most 2048 characters.")

    api = _api if _api is not None else _CtypesAppContainerApi()
    name = _new_profile_name()
    sid = None
    created = False
    try:
        result, sid = api.create_profile(name, display_name, description)
        normalized = _normalize_hresult(result)
        if normalized == _HRESULT_ALREADY_EXISTS:
            raise SandboxSetupError(
                "A generated AppContainer profile name already exists; "
                "refusing to reuse an existing identity."
            )
        if normalized != 0:
            raise SandboxSetupError(
                f"CreateAppContainerProfile failed with HRESULT "
                f"0x{normalized:08X}."
            )
        created = True
        if not sid:
            raise SandboxSetupError(
                "CreateAppContainerProfile succeeded without returning a SID."
            )
        return WindowsAppContainerProfile(name=name, _sid=sid, _api=api)
    except Exception as exc:
        cleanup_errors: list[str] = []
        profile_deleted = not created
        sid_freed = not bool(sid)

        if sid:
            try:
                api.free_sid(sid)
                sid_freed = True
            except Exception as cleanup_exc:
                cleanup_errors.append(f"FreeSid failed: {cleanup_exc}")

        if created:
            try:
                cleanup_result = _normalize_hresult(api.delete_profile(name))
                if cleanup_result == 0:
                    profile_deleted = True
                else:
                    cleanup_errors.append(
                        "DeleteAppContainerProfile failed with HRESULT "
                        f"0x{cleanup_result:08X}."
                    )
            except Exception as cleanup_exc:
                cleanup_errors.append(
                    f"DeleteAppContainerProfile raised: {cleanup_exc}"
                )

        if cleanup_errors:
            # Preserve a retryable owner for whichever native resource remains.
            # The profile and SID have independent lifetimes: either may have
            # been released successfully while the other cleanup failed.
            recovery = WindowsAppContainerProfile(
                name=name,
                _sid=sid if sid else ctypes.c_void_p(),
                _api=api,
            )
            recovery._profile_deleted = profile_deleted
            recovery._sid_freed = sid_freed
            if sid_freed:
                recovery._sid = ctypes.c_void_p()
            error = SandboxSetupError(
                "AppContainer creation failed and cleanup was incomplete: "
                + " ".join(cleanup_errors)
            )
            error.recovery_owner = recovery
            raise error from exc
        if isinstance(exc, SandboxSetupError):
            raise
        raise SandboxSetupError(
            "Unable to create the AppContainer profile safely."
        ) from exc
