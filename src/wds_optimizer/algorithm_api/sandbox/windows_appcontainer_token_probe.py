"""Test-only inspection of the actual suspended AppContainer token SID sets.

This probe does not resume the process, execute PowerShell/Python/plugin code,
change ACLs, or touch a real consent ledger. It inspects TokenGroups,
TokenRestrictedSids, and TokenCapabilities through the suspended process token.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Any

from .config import SandboxLimits
from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_capability import derive_wds_probe_capability_sid
from .windows_process import (
    WindowsSuspendedWorker,
    _appcontainer_local_app_data_path,
    _create_suspended_windows_fixed_code_probe,
)

_ENVIRONMENT_VARIABLE = "WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS"
_MAX_TOKEN_BUFFER = 1024 * 1024
_TOKEN_QUERY = 0x0008
_TOKEN_GROUPS = 2
_TOKEN_RESTRICTED_SIDS = 11
_TOKEN_CAPABILITIES = 30
_ALL_APPLICATION_PACKAGES = "S-1-15-2-1"


def _token_sid_entries(api: Any, process_handle: Any, information_class: int, label: str) -> list[dict[str, Any]]:
    """Read a TOKEN_GROUPS-shaped SID_AND_ATTRIBUTES array from a process token."""
    token = api.wintypes.HANDLE()
    if not api.open_process_token(process_handle, _TOKEN_QUERY, ctypes.byref(token)):
        raise api._last_error(f"OpenProcessToken({label})")
    try:
        needed = api.wintypes.DWORD()
        api.get_token_info(token, information_class, None, 0, ctypes.byref(needed))
        if needed.value < ctypes.sizeof(api.wintypes.DWORD) or needed.value > _MAX_TOKEN_BUFFER:
            raise SandboxSetupError(f"{label} returned an invalid token buffer size.")
        buffer = ctypes.create_string_buffer(needed.value)
        if not api.get_token_info(token, information_class, buffer, len(buffer), ctypes.byref(needed)):
            raise api._last_error(f"GetTokenInformation({label})")
        count = ctypes.c_uint32.from_buffer(buffer, 0).value
        pointer_size = ctypes.sizeof(ctypes.c_void_p)
        alignment = pointer_size
        entries_offset = (ctypes.sizeof(ctypes.c_uint32) + alignment - 1) & ~(alignment - 1)
        entry_size = ctypes.sizeof(ctypes.c_void_p) + ctypes.sizeof(ctypes.c_uint32)
        entry_size = (entry_size + alignment - 1) & ~(alignment - 1)
        if count > 4096 or entries_offset + count * entry_size > needed.value:
            raise SandboxSetupError(f"{label} contains an invalid SID entry count.")
        result = []
        buffer_start = ctypes.addressof(buffer)
        for index in range(count):
            offset = entries_offset + index * entry_size
            sid_address = ctypes.c_void_p.from_buffer(buffer, offset).value
            attributes = ctypes.c_uint32.from_buffer(
                buffer, offset + pointer_size
            ).value
            if not sid_address or not buffer_start <= sid_address < buffer_start + needed.value:
                raise SandboxSetupError(f"{label} contains a SID pointer outside its token buffer.")
            sid_length = int(api.get_sid_length(ctypes.c_void_p(sid_address)))
            if sid_length < 8 or sid_length > 68 or sid_address + sid_length > buffer_start + needed.value:
                raise SandboxSetupError(f"{label} contains an invalid SID length.")
            sid_bytes = ctypes.string_at(sid_address, sid_length)
            result.append({
                "sid": api.sid_to_string(sid_bytes),
                "attributes": attributes,
            })
        return result
    finally:
        api.close_handle(token)


def _inspect_token_sid_sets(api: Any, process_handle: Any) -> dict[str, Any]:
    groups = _token_sid_entries(api, process_handle, _TOKEN_GROUPS, "TokenGroups")
    restricted = _token_sid_entries(
        api, process_handle, _TOKEN_RESTRICTED_SIDS, "TokenRestrictedSids"
    )
    capabilities = _token_sid_entries(
        api, process_handle, _TOKEN_CAPABILITIES, "TokenCapabilities"
    )
    target = _ALL_APPLICATION_PACKAGES.casefold()

    def matches(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [entry for entry in entries if entry["sid"].casefold() == target]

    return {
        "token_groups": groups,
        "restricted_sids": restricted,
        "capabilities": capabilities,
        "all_application_packages": {
            "sid": _ALL_APPLICATION_PACKAGES,
            "token_groups": matches(groups),
            "restricted_sids": matches(restricted),
            "capabilities": matches(capabilities),
        },
    }


def run_native_token_sid_probe(test_root: Path) -> dict[str, Any]:
    """Inspect a fresh suspended AppContainer token; never resume its process."""
    if sys.platform != "win32":
        raise SandboxUnavailableError("The native AppContainer token probe requires Windows.")
    if os.environ.get(_ENVIRONMENT_VARIABLE) != "1":
        raise SandboxUnavailableError(
            f"Set {_ENVIRONMENT_VARIABLE}=1 to opt in to the native token probe."
        )
    base = Path(test_root).resolve()
    if not base.is_dir():
        raise SandboxSetupError("The token probe test root must already exist as a directory.")
    system_root = os.environ.get("SystemRoot")
    host_local_app_data = os.environ.get("LOCALAPPDATA")
    if not system_root or not Path(system_root).is_dir() or not host_local_app_data:
        raise SandboxUnavailableError("SystemRoot or LOCALAPPDATA is unavailable.")
    powershell = (
        Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    if not powershell.is_file():
        raise SandboxUnavailableError("Windows PowerShell is unavailable at its standard system path.")

    from .windows_acl_probe import _WindowsAclNative
    from .windows_no_write_probe import _inspect_process_token

    api = _WindowsAclNative()
    profile = None
    worker: WindowsSuspendedWorker | None = None
    local_app_data: Path | None = None
    worker_terminated = False
    primary_error: BaseException | None = None
    cleanup_errors: list[str] = []
    result: dict[str, Any] | None = None
    try:
        profile = create_run_appcontainer_profile(
            display_name="WDS Optimizer T1.3-C token SID probe",
            description="Test-only suspended AppContainer token inspection",
        )
        local_app_data = Path(_appcontainer_local_app_data_path(profile)).resolve()
        expected_root = Path(host_local_app_data).resolve()
        if not local_app_data.is_relative_to(expected_root) or local_app_data == expected_root:
            raise SandboxSetupError("The AppContainer LocalAppData path escaped the user-local root.")
        local_app_data.mkdir(parents=True, exist_ok=True)
        capability_sid = derive_wds_probe_capability_sid()
        repeated_capability_sid = derive_wds_probe_capability_sid()
        if repeated_capability_sid.casefold() != capability_sid.casefold():
            raise SandboxSetupError(
                "Repeated capability SID derivation returned different values."
            )
        limits = SandboxLimits(
            wall_clock_timeout_seconds=10,
            cpu_time_seconds=5,
            cpu_quota_us=100_000,
            cpu_period_us=100_000,
            memory_bytes=256 * 1024 * 1024,
            max_processes=1,
            max_frame_bytes=1024,
            max_stderr_bytes=1024,
            workspace_bytes=1024 * 1024,
        )
        environment = {
            "LOCALAPPDATA": str(local_app_data),
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "PATH": str(powershell.parent),
            "TEMP": str(local_app_data),
            "TMP": str(local_app_data),
        }
        # The command is deliberately inert. The primary thread remains
        # suspended and is never resumed; no command or user code executes.
        worker = _create_suspended_windows_fixed_code_probe(
            powershell,
            ("-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "exit 0"),
            Path(system_root),
            profile,
            limits,
            environment,
            capability_sids=(capability_sid,),
        )
        appcontainer = _inspect_process_token(worker.process_handle)
        expected_package_sid = api.sid_to_string(api._sid_bytes(profile.sid))
        if (
            appcontainer["is_appcontainer"] is not True
            or appcontainer["appcontainer_sid"].casefold() != expected_package_sid.casefold()
        ):
            raise SandboxSetupError("The suspended process token does not match the fresh AppContainer profile.")
        user_sid = api.sid_to_string(api.token_user_sid(worker.process_handle))
        supervisor_sid = api.sid_to_string(api._current_user_sid())
        if user_sid.casefold() != supervisor_sid.casefold():
            raise SandboxSetupError("The Worker token user SID differs from the Host user SID.")
        sid_sets = _inspect_token_sid_sets(api, worker.process_handle)
        capability_matches = [
            item for item in sid_sets["capabilities"]
            if item["sid"].casefold() == capability_sid.casefold()
        ]
        if len(capability_matches) != 1 or not (capability_matches[0]["attributes"] & 0x00000004):
            raise SandboxSetupError(
                "The suspended Worker token does not contain the exact enabled WDS probe capability SID."
            )
        result = {
            "worker_process_id": worker.process_id,
            "worker_user_sid": user_sid,
            "host_user_sid": supervisor_sid,
            "worker_user_matches_host": True,
            "token_is_appcontainer": True,
            "appcontainer_package_sid": appcontainer["appcontainer_sid"],
            "wds_probe_capability_name": "WDS.Optimizer.PluginWorker.LocalProbe",
            "wds_probe_capability_sid": capability_sid,
            "wds_probe_capability_derivation_stable": True,
            "wds_probe_capability_attributes": capability_matches[0]["attributes"],
            "all_application_packages": sid_sets["all_application_packages"],
            "token_groups": sid_sets["token_groups"],
            "restricted_sids": sid_sets["restricted_sids"],
            "capabilities": sid_sets["capabilities"],
            "worker_resumed": worker.is_resumed,
            "user_or_plugin_code_executed": False,
            "acl_mutations": False,
        }
    except BaseException as exc:
        primary_error = exc
    finally:
        if worker is not None:
            try:
                worker.terminate_and_wait(5_000)
                worker_terminated = True
            except Exception as exc:
                cleanup_errors.append(f"Suspended Worker termination could not be verified: {exc}")
            if worker_terminated:
                try:
                    worker.close()
                except Exception as exc:
                    cleanup_errors.append(f"Worker handle cleanup failed: {exc}")
        else:
            worker_terminated = True
        if worker_terminated:
            # Delete the uniquely-created AppContainer profile through the
            # owning Windows API. It also removes the profile's package data;
            # attempting Path.rmdir() first is incorrect because Windows may
            # create profile-managed contents beneath LocalAppData.
            if profile is not None:
                try:
                    profile.close()
                except Exception as exc:
                    cleanup_errors.append(f"AppContainer profile cleanup failed: {exc}")
            if local_app_data is not None:
                try:
                    local_app_data.stat()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    cleanup_errors.append(
                        f"AppContainer LocalAppData state could not be verified: {exc}"
                    )
                else:
                    cleanup_errors.append(
                        "AppContainer LocalAppData remains after deleting the owned profile; "
                        "contents were preserved for inspection."
                    )
    if cleanup_errors:
        raise SandboxSetupError(
            "The token probe cleanup was incomplete: " + "; ".join(cleanup_errors)
        ) from primary_error
    if primary_error is not None:
        if isinstance(primary_error, (SandboxSetupError, SandboxUnavailableError)):
            raise primary_error
        raise SandboxSetupError("The native AppContainer token SID probe failed.") from primary_error
    if result is None:
        raise SandboxSetupError("The token SID probe produced no result.")
    return result
