"""Test-only, no-ACL AppContainer filesystem feasibility probe.

This probe uses repository-authored fixed Python code only. It never changes
security descriptors and writes only inside unique AppContainer LocalAppData
and pytest-owned disposable fixtures. It is not a production worker.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from .config import SandboxConfig, SandboxLimits
from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_process import (
    WindowsSuspendedWorker,
    _appcontainer_local_app_data_path,
    create_suspended_windows_worker,
)

_MAX_REPORT_BYTES = 16 * 1024
_PROBE_TIMEOUT_MS = 20_000
_ENVIRONMENT_VARIABLE = "WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS"

# Fixed repository-authored source. All mutation targets are disposable:
# per-profile AppContainer LocalAppData or pytest-created temporary fixtures.
# The project asset and running interpreter are opened read-only only.
_PROBE_SOURCE = r"""
import ctypes
import json
import os
import pathlib
import sys

def token_identity():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    advapi.OpenProcessToken.argtypes = (
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)
    )
    advapi.OpenProcessToken.restype = ctypes.c_int
    advapi.GetTokenInformation.argtypes = (
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
        ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)
    )
    advapi.GetTokenInformation.restype = ctypes.c_int
    advapi.ConvertSidToStringSidW.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)
    )
    advapi.ConvertSidToStringSidW.restype = ctypes.c_int

    token = ctypes.c_void_p()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    try:
        needed = ctypes.c_ulong()
        advapi.GetTokenInformation(token, 29, None, 0, ctypes.byref(needed))
        flag = ctypes.c_ulong()
        if not advapi.GetTokenInformation(
            token, 29, ctypes.byref(flag), ctypes.sizeof(flag), ctypes.byref(needed)
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenIsAppContainer)")
        if flag.value != 1:
            raise RuntimeError("Worker token is not an AppContainer token")

        needed = ctypes.c_ulong()
        advapi.GetTokenInformation(token, 31, None, 0, ctypes.byref(needed))
        if needed.value <= 0 or needed.value > 65536:
            raise RuntimeError("Invalid TokenAppContainerSid buffer size")
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(
            token, 31, buffer, len(buffer), ctypes.byref(needed)
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenAppContainerSid)")
        sid = ctypes.c_void_p.from_buffer(buffer).value
        if not sid:
            raise RuntimeError("TokenAppContainerSid is missing")
        sid_text = ctypes.c_wchar_p()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW")
        try:
            return {"is_appcontainer": True, "appcontainer_sid": sid_text.value}
        finally:
            kernel.LocalFree(sid_text)
    finally:
        kernel.CloseHandle(token)

def outcome(operation):
    try:
        operation()
        return {"status": "ok", "winerror": 0, "errno": 0}
    except OSError as exc:
        winerror = int(getattr(exc, "winerror", 0) or 0)
        error_number = int(getattr(exc, "errno", 0) or 0)
        status = "access_denied" if winerror == 5 or error_number in (1, 13) else "error"
        return {"status": status, "winerror": winerror, "errno": error_number}
    except Exception:
        return {"status": "error", "winerror": -1, "errno": -1}

def read_only(path):
    path = pathlib.Path(path)
    try:
        with path.open("rb") as stream:
            stream.read(1)
        return {"status": "ok", "winerror": 0, "errno": 0}
    except OSError as exc:
        winerror = int(getattr(exc, "winerror", 0) or 0)
        error_number = int(getattr(exc, "errno", 0) or 0)
        status = "access_denied" if winerror == 5 or error_number in (1, 13) else "error"
        return {"status": status, "winerror": winerror, "errno": error_number}

def probe_directory(path, label):
    root = pathlib.Path(path)
    stem = ".wdsopt-p230-" + label + "-" + str(os.getpid())
    original = root / (stem + ".tmp")
    renamed = root / (stem + ".renamed")
    nested = root / (stem + ".dir")
    result = {}
    created = False
    renamed_ok = False

    result["create"] = outcome(lambda: original.open("xb").close())
    created = result["create"]["status"] == "ok"
    result["write"] = outcome(lambda: original.write_bytes(b"fixed-probe-data")) if created else {
        "status": "skipped", "winerror": 0, "errno": 0
    }
    result["append"] = outcome(lambda: original.open("ab").write(b"-append")) if created else {
        "status": "skipped", "winerror": 0, "errno": 0
    }
    if created:
        result["rename"] = outcome(lambda: original.rename(renamed))
        renamed_ok = result["rename"]["status"] == "ok"
    else:
        result["rename"] = {"status": "skipped", "winerror": 0, "errno": 0}
    target = renamed if renamed_ok else original
    result["read"] = outcome(lambda: target.read_bytes()) if (created or renamed_ok) else {
        "status": "skipped", "winerror": 0, "errno": 0
    }
    result["delete"] = outcome(lambda: target.unlink()) if (created or renamed_ok) else {
        "status": "skipped", "winerror": 0, "errno": 0
    }
    result["mkdir"] = outcome(lambda: nested.mkdir())
    result["rmdir"] = outcome(lambda: nested.rmdir()) if result["mkdir"]["status"] == "ok" else {
        "status": "skipped", "winerror": 0, "errno": 0
    }

    residuals = []
    for candidate in (original, renamed):
        try:
            if candidate.exists():
                candidate.unlink()
        except OSError:
            residuals.append(str(candidate))
    try:
        if nested.exists():
            nested.rmdir()
    except OSError:
        residuals.append(str(nested))
    result["cleanup_residuals"] = residuals
    return result

local_app_data, temp_path, tmp_path, workspace_path, runtime_fixture, protected_candidate, runtime_exe, project_asset, report_path, expected_sid = sys.argv[1:]
identity = token_identity()
result = {
    "token": identity,
    "token_sid_matches": identity["appcontainer_sid"].casefold() == expected_sid.casefold(),
    "filesystem": {},
    "read_only": {},
    "report_transport": "AppContainer LocalAppData",
}

for label, path in (
    ("local_app_data", local_app_data),
    ("temp", temp_path),
    ("tmp", tmp_path),
    ("workspace_fixture", workspace_path),
    ("runtime_fixture", runtime_fixture),
    ("protected_candidate", protected_candidate),
):
    result["filesystem"][label] = probe_directory(path, label)

result["read_only"]["running_python_executable"] = read_only(runtime_exe)
result["read_only"]["runtime_fixture_sentinel"] = read_only(pathlib.Path(runtime_fixture) / "sentinel.bin")
result["read_only"]["protected_candidate_sentinel"] = read_only(pathlib.Path(protected_candidate) / "sentinel.bin")
result["read_only"]["project_asset"] = read_only(project_asset)

payload = json.dumps(result, separators=(",", ":"), sort_keys=True).encode("utf-8")
if not payload or len(payload) > 12 * 1024:
    raise RuntimeError("fixed probe report exceeded its bound")
pathlib.Path(report_path).write_bytes(payload)
"""

def _sid_to_string(sid: object) -> str:
    if sys.platform != "win32":
        raise SandboxUnavailableError("AppContainer SID conversion requires Windows.")
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertSidToStringSidW
    convert.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    convert.restype = wintypes.BOOL
    local_free = kernel.LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p
    value = wintypes.LPWSTR()
    if not convert(sid, ctypes.byref(value)):
        raise SandboxSetupError(
            f"ConvertSidToStringSidW failed with Win32 error {ctypes.get_last_error()}."
        )
    try:
        return str(value.value)
    finally:
        local_free(value)

def _read_report(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SandboxSetupError(
            "The Worker did not create its bounded report in AppContainer LocalAppData; "
            "the remaining filesystem matrix is unavailable."
        ) from exc
    if not raw or len(raw) > _MAX_REPORT_BYTES:
        raise SandboxSetupError("The no-write probe report is empty or exceeds its bound.")
    try:
        value = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SandboxSetupError("The no-write probe report is not valid UTF-8 JSON.") from exc
    if not isinstance(value, dict) or set(value) != {
        "token", "token_sid_matches", "filesystem", "read_only", "report_transport"
    }:
        raise SandboxSetupError("The no-write probe report has an unexpected schema.")
    if value["report_transport"] != "AppContainer LocalAppData":
        raise SandboxSetupError("The no-write probe report has an unexpected transport.")
    token = value["token"]
    if (
        not isinstance(token, dict)
        or set(token) != {"is_appcontainer", "appcontainer_sid"}
        or token["is_appcontainer"] is not True
        or not isinstance(token["appcontainer_sid"], str)
        or value["token_sid_matches"] is not True
    ):
        raise SandboxSetupError("The probe did not verify the expected AppContainer token.")
    expected_filesystem = {
        "local_app_data", "temp", "tmp", "workspace_fixture",
        "runtime_fixture", "protected_candidate",
    }
    if not isinstance(value["filesystem"], dict) or set(value["filesystem"]) != expected_filesystem:
        raise SandboxSetupError("The filesystem matrix has an unexpected schema.")
    for label, operations in value["filesystem"].items():
        if not isinstance(operations, dict) or set(operations) != {
            "create", "write", "append", "rename", "read", "delete",
            "mkdir", "rmdir", "cleanup_residuals",
        }:
            raise SandboxSetupError(f"The filesystem result for {label} has an unexpected schema.")
        for operation, outcome in operations.items():
            if operation == "cleanup_residuals":
                if not isinstance(outcome, list) or any(not isinstance(item, str) for item in outcome):
                    raise SandboxSetupError(f"The cleanup result for {label} is invalid.")
                continue
            if (
                not isinstance(outcome, dict)
                or set(outcome) != {"status", "winerror", "errno"}
                or outcome["status"] not in {"ok", "access_denied", "error", "skipped"}
                or not isinstance(outcome["winerror"], int)
                or not isinstance(outcome["errno"], int)
            ):
                raise SandboxSetupError(f"The {operation} result for {label} is invalid.")
    if not isinstance(value["read_only"], dict) or set(value["read_only"]) != {
        "running_python_executable", "runtime_fixture_sentinel",
        "protected_candidate_sentinel", "project_asset",
    }:
        raise SandboxSetupError("The read-only matrix has an unexpected schema.")
    for label, outcome in value["read_only"].items():
        if (
            not isinstance(outcome, dict)
            or set(outcome) != {"status", "winerror", "errno"}
            or outcome["status"] not in {"ok", "access_denied", "error"}
            or not isinstance(outcome["winerror"], int)
            or not isinstance(outcome["errno"], int)
        ):
            raise SandboxSetupError(f"The read-only result for {label} is invalid.")
    return value

def run_native_no_write_access_probe(test_root: Path) -> dict[str, Any]:
    """Run the opt-in fixed-code probe without changing any filesystem ACL."""
    if sys.platform != "win32":
        raise SandboxUnavailableError("The no-write AppContainer probe requires Windows.")
    if os.environ.get(_ENVIRONMENT_VARIABLE) != "1":
        raise SandboxUnavailableError(
            f"Set {_ENVIRONMENT_VARIABLE}=1 to opt in to the native no-write probe."
        )

    base = Path(test_root).resolve()
    if not base.is_dir():
        raise SandboxSetupError("The probe test root must already exist as a directory.")
    executable = Path(sys.executable).resolve()
    if not executable.is_file():
        raise SandboxUnavailableError("The active Python executable is unavailable.")
    active_runtime = Path(sys.base_prefix).resolve()
    if base == active_runtime or base.is_relative_to(active_runtime) or active_runtime.is_relative_to(base):
        raise SandboxSetupError("The disposable test root must not overlap the active Python runtime.")

    disposable = Path(tempfile.mkdtemp(prefix="wdsopt-p230-no-write-", dir=base))
    workspace_fixture = disposable / "workspace-fixture"
    runtime_fixture = disposable / "runtime-fixture"
    protected_candidate = disposable / "protected-fixture"
    for directory in (workspace_fixture, runtime_fixture, protected_candidate):
        directory.mkdir()
    (runtime_fixture / "sentinel.bin").write_bytes(b"runtime-fixture")
    (protected_candidate / "sentinel.bin").write_bytes(b"protected-fixture")
    project_asset = Path(__file__).resolve().parents[4] / "pyproject.toml"
    if not project_asset.is_file():
        shutil.rmtree(disposable)
        raise SandboxSetupError("The read-only project probe asset is unavailable.")

    profile = None
    worker: WindowsSuspendedWorker | None = None
    local_app_data: Path | None = None
    temp_dir: Path | None = None
    tmp_dir: Path | None = None
    report_path: Path | None = None
    created_local_app_data_dirs: list[Path] = []
    result: dict[str, Any] | None = None
    primary_error: BaseException | None = None
    cleanup_errors: list[str] = []
    worker_terminated = False

    try:
        profile = create_run_appcontainer_profile(
            display_name="WDS Optimizer P2.30 no-write probe",
            description="Test-only fixed-code filesystem access feasibility probe",
        )
        local_app_data = Path(_appcontainer_local_app_data_path(profile)).resolve()
        host_local_app_data = Path(os.environ["LOCALAPPDATA"]).resolve()
        if not local_app_data.is_relative_to(host_local_app_data) or local_app_data == host_local_app_data:
            raise SandboxSetupError(
                "The AppContainer LocalAppData path is outside the expected user-local root."
            )
        if local_app_data.exists():
            raise SandboxSetupError(
                "The unique AppContainer LocalAppData path already exists; refusing to reuse it."
            )
        cursor = local_app_data
        while cursor != host_local_app_data and not cursor.exists():
            created_local_app_data_dirs.append(cursor)
            cursor = cursor.parent
        if cursor != host_local_app_data and not cursor.is_relative_to(host_local_app_data):
            raise SandboxSetupError(
                "The AppContainer LocalAppData parent chain escaped the user-local root."
            )
        local_app_data.mkdir(parents=True)
        temp_dir = local_app_data / "Temp"
        tmp_dir = local_app_data / "Tmp"
        for directory in (temp_dir, tmp_dir):
            directory.mkdir()
        report_path = local_app_data / "p230-no-write-report.json"

        system_root = os.environ.get("SystemRoot")
        if not system_root or not Path(system_root).is_dir():
            raise SandboxUnavailableError("SystemRoot is unavailable for the fixed-code probe.")
        limits = SandboxLimits(
            wall_clock_timeout_seconds=20,
            cpu_time_seconds=15,
            cpu_quota_us=100_000,
            cpu_period_us=100_000,
            memory_bytes=512 * 1024 * 1024,
            max_processes=1,
            max_frame_bytes=4096,
            max_stderr_bytes=4096,
            workspace_bytes=1024 * 1024,
        )
        config = SandboxConfig(
            limits=limits,
            worker_entrypoint=executable,
            runtime_paths=(active_runtime,),
            workspace_root=Path(system_root),
        )
        environment = {
            "LOCALAPPDATA": str(local_app_data),
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "PATH": str(executable.parent),
            "TEMP": str(temp_dir),
            "TMP": str(tmp_dir),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        arguments = (
            "-c", _PROBE_SOURCE,
            str(local_app_data),
            str(temp_dir),
            str(tmp_dir),
            str(workspace_fixture),
            str(runtime_fixture),
            str(protected_candidate),
            str(executable),
            str(project_asset),
            str(report_path),
            _sid_to_string(profile.sid),
        )
        worker = create_suspended_windows_worker(
            config, profile, arguments=arguments, environment=environment
        )
        worker.resume()
        exit_code = worker.wait_for_exit(_PROBE_TIMEOUT_MS)
        if exit_code is None:
            raise SandboxSetupError("The no-write probe exceeded its wall-clock timeout.")
        if exit_code != 0:
            raise SandboxSetupError(
                f"The no-write fixed-code Worker exited with code {exit_code}; "
                "no report was accepted."
            )
        result = _read_report(report_path)
        result["host_observation"] = {
            "worker_process_id": worker.process_id,
            "job_limits_verified_by_launcher": True,
            "job_limit_values": {
                "wall_clock_timeout_seconds": limits.wall_clock_timeout_seconds,
                "cpu_time_seconds": limits.cpu_time_seconds,
                "cpu_quota_us": limits.cpu_quota_us,
                "cpu_period_us": limits.cpu_period_us,
                "memory_bytes": limits.memory_bytes,
                "max_processes": limits.max_processes,
            },
            "workspace_bytes_note": (
                "Configuration value only; this probe does not enforce an OS disk quota."
            ),
            "acl_mutations": False,
            "user_code_executed": False,
        }
    except BaseException as exc:
        primary_error = exc
    finally:
        if worker is not None:
            try:
                worker.terminate_and_wait(5_000)
                worker_terminated = True
            except Exception as exc:
                cleanup_errors.append(f"Worker termination could not be verified: {exc}")
            if worker_terminated:
                try:
                    worker.close()
                except Exception as exc:
                    cleanup_errors.append(f"Worker handle cleanup failed: {exc}")
        else:
            worker_terminated = True

        if worker_terminated:
            if report_path is not None:
                try:
                    report_path.unlink(missing_ok=True)
                except Exception as exc:
                    cleanup_errors.append(f"Probe report cleanup failed: {exc}")
            for directory in (temp_dir, tmp_dir):
                if directory is not None:
                    try:
                        directory.rmdir()
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        cleanup_errors.append(f"AppContainer disposable directory cleanup failed ({directory}): {exc}")
            if profile is not None:
                try:
                    profile.close()
                except Exception as exc:
                    cleanup_errors.append(f"AppContainer profile cleanup failed: {exc}")
            for directory in created_local_app_data_dirs:
                try:
                    directory.rmdir()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    cleanup_errors.append(
                        f"AppContainer LocalAppData parent cleanup failed ({directory}): {exc}"
                    )
            try:
                shutil.rmtree(disposable)
            except Exception as exc:
                cleanup_errors.append(f"Disposable fixture cleanup failed: {exc}")
        else:
            cleanup_errors.append(
                "Worker may still be alive; AppContainer profile and disposable paths were retained."
            )

    if cleanup_errors:
        raise SandboxSetupError(
            "The no-write probe cleanup was incomplete: " + "; ".join(cleanup_errors)
        ) from primary_error
    if primary_error is not None:
        if isinstance(primary_error, (SandboxSetupError, SandboxUnavailableError)):
            raise primary_error
        raise SandboxSetupError("The native no-write probe failed.") from primary_error
    if result is None:
        raise SandboxSetupError("The no-write probe produced no result.")
    return result
