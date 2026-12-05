"""Test-only native PowerShell AppContainer filesystem feasibility probe.

The probe uses a fixed repository-authored PowerShell command and the native
AppContainer + Job Object launcher. It does not modify any ACL or execute
Python/plugin code. All mutation targets are unique disposable directories.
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

from .config import SandboxLimits
from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_process import (
    WindowsSuspendedWorker,
    _appcontainer_local_app_data_path,
    _create_suspended_windows_fixed_code_probe,
)

_MAX_REPORT_BYTES = 16 * 1024
_PROBE_TIMEOUT_MS = 20_000
_ENVIRONMENT_VARIABLE = "WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS"


def _win32_error_from_hresult(hresult: int) -> int | None:
    """Return a Win32 code only for HRESULT_FROM_WIN32 values."""
    value = hresult & 0xFFFFFFFF
    if value & 0xFFFF0000 != 0x80070000:
        return None
    return value & 0xFFFF

_POWERSHELL_SOURCE = r"""
$ErrorActionPreference = 'Stop'

function New-ProbeOutcome(
    [string]$Status,
    [int]$HResult = 0,
    [Nullable[int]]$Win32Error = $null,
    [Nullable[int]]$Win32HResult = $null,
    [string]$ExceptionType = '',
    [string]$ExceptionMessage = '',
    [string[]]$InnerExceptionTypes = @()
) {
    return @{
        status = $Status
        hresult = $HResult
        win32_error = $Win32Error
        win32_hresult = $Win32HResult
        exception_type = $ExceptionType
        exception_message = $ExceptionMessage
        inner_exception_types = @($InnerExceptionTypes)
    }
}

function Invoke-Probe([scriptblock]$Action) {
    try {
        & $Action | Out-Null
        return New-ProbeOutcome -Status 'ok'
    }
    catch {
        $exception = $_.Exception
        $hr = [int]$exception.HResult
        $native = $null
        $nativeHResult = $null
        $innerTypes = @()
        $cursor = $exception

        for ($depth = 0; $null -ne $cursor -and $depth -lt 5; $depth++) {
            if ($depth -gt 0) {
                $innerTypes += $cursor.GetType().FullName
            }
            $candidateHResult = [int]$cursor.HResult
            $candidateHex = $candidateHResult.ToString('X8')
            # HRESULT_FROM_WIN32 values have the 0x8007xxxx form.
            # Do not treat arbitrary HRESULT low words as Win32 error codes.
            if ($null -eq $native -and $candidateHex.StartsWith('8007')) {
                $native = [Convert]::ToInt32($candidateHex.Substring(4), 16)
                $nativeHResult = $candidateHResult
            }
            $cursor = $cursor.InnerException
        }

        $exceptionMessage = [string]$exception.Message
        if ($exceptionMessage.Length -gt 256) {
            $exceptionMessage = $exceptionMessage.Substring(0, 256)
        }
        $status = if ($native -eq 5) { 'access_denied' } else { 'error' }
        $exceptionType = $exception.GetType().FullName
        return New-ProbeOutcome -Status $status -HResult $hr -Win32Error $native -Win32HResult $nativeHResult -ExceptionType $exceptionType -ExceptionMessage $exceptionMessage -InnerExceptionTypes $innerTypes
    }
}

function Invoke-Skipped {
    return New-ProbeOutcome -Status 'skipped'
}

function Test-Directory([string]$Root, [string]$Label) {
    $stem = '.wdsopt-p230-' + $Label + '-' + $PID
    $file = [IO.Path]::Combine($Root, $stem + '.tmp')
    $renamed = [IO.Path]::Combine($Root, $stem + '.renamed')
    $nested = [IO.Path]::Combine($Root, $stem + '.dir')

    $create = Invoke-Probe {
        $stream = [IO.File]::Open(
            $file, [IO.FileMode]::CreateNew,
            [IO.FileAccess]::Write, [IO.FileShare]::None
        )
        $stream.Dispose()
    }
    $created = $create.status -eq 'ok'

    $write = if ($created) {
        Invoke-Probe { [IO.File]::WriteAllBytes($file, [byte[]](1, 2, 3)) }
    } else { Invoke-Skipped }

    $append = if ($created) {
        Invoke-Probe {
            $stream = $null
            try {
                $stream = [IO.File]::Open(
                    $file, [IO.FileMode]::Append,
                    [IO.FileAccess]::Write, [IO.FileShare]::None
                )
                $bytes = [byte[]](4, 5)
                $stream.Write($bytes, 0, $bytes.Length)
            }
            finally {
                if ($null -ne $stream) { $stream.Dispose() }
            }
        }
    } else { Invoke-Skipped }

    $rename = if ($created) {
        Invoke-Probe { [IO.File]::Move($file, $renamed) }
    } else { Invoke-Skipped }
    $renamedOk = $rename.status -eq 'ok'
    $target = if ($renamedOk) { $renamed } else { $file }

    $read = if ($created) {
        Invoke-Probe { [void][IO.File]::ReadAllBytes($target) }
    } else { Invoke-Skipped }

    $delete = if ($created) {
        Invoke-Probe { [IO.File]::Delete($target) }
    } else { Invoke-Skipped }

    $mkdir = Invoke-Probe { [void][IO.Directory]::CreateDirectory($nested) }
    $rmdir = if ($mkdir.status -eq 'ok') {
        Invoke-Probe { [IO.Directory]::Delete($nested) }
    } else { Invoke-Skipped }

    $residuals = @()
    foreach ($candidate in @($file, $renamed)) {
        if ([IO.File]::Exists($candidate)) {
            try { [IO.File]::Delete($candidate) }
            catch { $residuals += $candidate }
        }
    }
    if ([IO.Directory]::Exists($nested)) {
        try { [IO.Directory]::Delete($nested) }
        catch { $residuals += $nested }
    }

    return @{
        create = $create
        write = $write
        append = $append
        rename = $rename
        read = $read
        delete = $delete
        mkdir = $mkdir
        rmdir = $rmdir
        cleanup_residuals = @($residuals)
    }
}

function Test-ReadOnly([string]$Path) {
    return Invoke-Probe {
        $stream = $null
        try {
            $stream = [IO.File]::OpenRead($Path)
            [void]$stream.ReadByte()
        }
        finally {
            if ($null -ne $stream) { $stream.Dispose() }
        }
    }
}

$localAppData = __LOCAL_APP_DATA__
$tempPath = __TEMP_PATH__
$tmpPath = __TMP_PATH__
$workspacePath = __WORKSPACE_PATH__
$runtimeFixture = __RUNTIME_FIXTURE__
$protectedCandidate = __PROTECTED_CANDIDATE__
$probeExecutable = __PROBE_EXECUTABLE__
$projectAsset = __PROJECT_ASSET__
$reportName = __REPORT_NAME__

$result = @{
    filesystem = @{}
    read_only = @{}
    paths = @{
        local_app_data = $localAppData
        temp = $tempPath
        tmp = $tmpPath
        workspace_fixture = $workspacePath
        runtime_fixture = $runtimeFixture
        protected_candidate = $protectedCandidate
        probe_executable = $probeExecutable
        project_asset = $projectAsset
    }
    report_transport = 'none'
}

$targets = @(
    @{ label = 'local_app_data'; path = $localAppData },
    @{ label = 'temp'; path = $tempPath },
    @{ label = 'tmp'; path = $tmpPath },
    @{ label = 'workspace_fixture'; path = $workspacePath },
    @{ label = 'runtime_fixture'; path = $runtimeFixture },
    @{ label = 'protected_candidate'; path = $protectedCandidate }
)
foreach ($target in $targets) {
    $result.filesystem[$target.label] = Test-Directory $target.path $target.label
}

$result.read_only['probe_executable'] = Test-ReadOnly $probeExecutable
$result.read_only['runtime_fixture_sentinel'] = Test-ReadOnly ([IO.Path]::Combine($runtimeFixture, 'sentinel.bin'))
$result.read_only['protected_candidate_sentinel'] = Test-ReadOnly ([IO.Path]::Combine($protectedCandidate, 'sentinel.bin'))
$result.read_only['project_asset'] = Test-ReadOnly $projectAsset

$encoding = [System.Text.UTF8Encoding]::new($false)
$reportWritten = $false
foreach ($target in $targets) {
    $candidateReport = [IO.Path]::Combine($target.path, $reportName)
    $result.report_transport = $target.label
    $json = ConvertTo-Json -InputObject $result -Depth 8 -Compress
    try {
        [IO.File]::WriteAllText($candidateReport, $json, $encoding)
        $reportWritten = $true
        break
    }
    catch {
        if ([IO.File]::Exists($candidateReport)) {
            try { [IO.File]::Delete($candidateReport) } catch { }
        }
    }
}
if (-not $reportWritten) { exit 74 }
exit 0
"""

def _ps_quote(value: str) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("PowerShell probe literals must be strings without NUL.")
    return "'" + value.replace("'", "''") + "'"

def _build_powershell_script(paths: dict[str, str | Path]) -> str:
    script = _POWERSHELL_SOURCE
    replacements = {
        "__LOCAL_APP_DATA__": paths["local_app_data"],
        "__TEMP_PATH__": paths["temp"],
        "__TMP_PATH__": paths["tmp"],
        "__WORKSPACE_PATH__": paths["workspace_fixture"],
        "__RUNTIME_FIXTURE__": paths["runtime_fixture"],
        "__PROTECTED_CANDIDATE__": paths["protected_candidate"],
        "__PROBE_EXECUTABLE__": paths["probe_executable"],
        "__PROJECT_ASSET__": paths["project_asset"],
        "__REPORT_NAME__": paths["report_name"],
    }
    for marker, value in replacements.items():
        script = script.replace(marker, _ps_quote(str(value)))
    if any(marker in script for marker in replacements):
        raise SandboxSetupError("The fixed PowerShell probe has an unresolved path marker.")
    return script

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

def _inspect_process_token(process_handle: object) -> dict[str, Any]:
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_token = advapi.OpenProcessToken
    open_token.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    open_token.restype = wintypes.BOOL
    get_info = advapi.GetTokenInformation
    get_info.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    )
    get_info.restype = wintypes.BOOL
    convert = advapi.ConvertSidToStringSidW
    convert.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    convert.restype = wintypes.BOOL
    local_free = kernel.LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not open_token(process_handle, 0x0008, ctypes.byref(token)):
        raise SandboxSetupError(
            f"OpenProcessToken failed with Win32 error {ctypes.get_last_error()}."
        )
    try:
        needed = wintypes.DWORD()
        get_info(token, 29, None, 0, ctypes.byref(needed))
        flag = wintypes.DWORD()
        if not get_info(token, 29, ctypes.byref(flag), ctypes.sizeof(flag), ctypes.byref(needed)):
            raise SandboxSetupError(
                f"TokenIsAppContainer query failed with Win32 error {ctypes.get_last_error()}."
            )
        needed = wintypes.DWORD()
        get_info(token, 31, None, 0, ctypes.byref(needed))
        if needed.value <= 0 or needed.value > 65536:
            raise SandboxSetupError("TokenAppContainerSid returned an invalid buffer size.")
        buffer = ctypes.create_string_buffer(needed.value)
        if not get_info(token, 31, buffer, len(buffer), ctypes.byref(needed)):
            raise SandboxSetupError(
                f"TokenAppContainerSid query failed with Win32 error {ctypes.get_last_error()}."
            )
        sid = ctypes.c_void_p.from_buffer(buffer).value
        if not sid:
            raise SandboxSetupError("TokenAppContainerSid is missing from the Worker token.")
        sid_text = wintypes.LPWSTR()
        if not convert(sid, ctypes.byref(sid_text)):
            raise SandboxSetupError(
                f"ConvertSidToStringSidW failed with Win32 error {ctypes.get_last_error()}."
            )
        try:
            return {
                "is_appcontainer": flag.value == 1,
                "appcontainer_sid": str(sid_text.value),
            }
        finally:
            local_free(sid_text)
    finally:
        close_handle(token)

def _read_report(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SandboxSetupError(
            "The fixed-code Worker did not create its bounded report in any tested disposable path."
        ) from exc
    if not raw or len(raw) > _MAX_REPORT_BYTES:
        raise SandboxSetupError("The no-write probe report is empty or exceeds its bound.")
    try:
        value = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SandboxSetupError("The no-write probe report is not valid UTF-8 JSON.") from exc
    if not isinstance(value, dict) or set(value) != {"filesystem", "read_only", "paths", "report_transport"}:
        raise SandboxSetupError("The no-write probe report has an unexpected schema.")
    if not isinstance(value["report_transport"], str) or value["report_transport"] not in {
        "local_app_data", "temp", "tmp", "workspace_fixture",
        "runtime_fixture", "protected_candidate",
    }:
        raise SandboxSetupError("The no-write probe report has an unexpected transport.")
    expected_paths = {
        "local_app_data", "temp", "tmp", "workspace_fixture",
        "runtime_fixture", "protected_candidate", "probe_executable", "project_asset",
    }
    if (
        not isinstance(value["paths"], dict)
        or set(value["paths"]) != expected_paths
        or any(not isinstance(path_value, str) or not path_value for path_value in value["paths"].values())
    ):
        raise SandboxSetupError("The no-write probe path manifest has an unexpected schema.")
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
                or set(outcome) != {
                    "status", "hresult", "win32_error", "win32_hresult",
                    "exception_type", "exception_message", "inner_exception_types",
                }
                or not isinstance(outcome["status"], str)
                or outcome["status"] not in {"ok", "access_denied", "error", "skipped"}
                or isinstance(outcome["hresult"], bool)
                or not isinstance(outcome["hresult"], int)
                or (
                    outcome["win32_error"] is not None
                    and (
                        isinstance(outcome["win32_error"], bool)
                        or not isinstance(outcome["win32_error"], int)
                    )
                )
                or (
                    outcome["win32_hresult"] is not None
                    and (
                        isinstance(outcome["win32_hresult"], bool)
                        or not isinstance(outcome["win32_hresult"], int)
                    )
                )
                or not isinstance(outcome["exception_type"], str)
                or not isinstance(outcome["exception_message"], str)
                or not isinstance(outcome["inner_exception_types"], list)
                or any(not isinstance(item, str) for item in outcome["inner_exception_types"])
            ):
                raise SandboxSetupError(f"The {operation} result for {label} is invalid.")
    if not isinstance(value["read_only"], dict) or set(value["read_only"]) != {
        "probe_executable", "runtime_fixture_sentinel",
        "protected_candidate_sentinel", "project_asset",
    }:
        raise SandboxSetupError("The read-only matrix has an unexpected schema.")
    for label, outcome in value["read_only"].items():
        if (
            not isinstance(outcome, dict)
            or set(outcome) != {
                "status", "hresult", "win32_error", "win32_hresult",
                "exception_type", "exception_message", "inner_exception_types",
            }
            or not isinstance(outcome["status"], str)
            or outcome["status"] not in {"ok", "access_denied", "error", "skipped"}
            or isinstance(outcome["hresult"], bool)
            or not isinstance(outcome["hresult"], int)
            or (
                outcome["win32_error"] is not None
                and (
                    isinstance(outcome["win32_error"], bool)
                    or not isinstance(outcome["win32_error"], int)
                )
            )
            or (
                outcome["win32_hresult"] is not None
                and (
                    isinstance(outcome["win32_hresult"], bool)
                    or not isinstance(outcome["win32_hresult"], int)
                )
            )
            or not isinstance(outcome["exception_type"], str)
            or not isinstance(outcome["exception_message"], str)
            or not isinstance(outcome["inner_exception_types"], list)
            or any(not isinstance(item, str) for item in outcome["inner_exception_types"])
        ):
            raise SandboxSetupError(f"The read-only result for {label} is invalid.")
    return value

def run_native_no_write_access_probe(test_root: Path) -> dict[str, Any]:
    """Run the opt-in fixed-code PowerShell probe without changing any ACL."""
    if sys.platform != "win32":
        raise SandboxUnavailableError("The no-write AppContainer probe requires Windows.")
    if os.environ.get(_ENVIRONMENT_VARIABLE) != "1":
        raise SandboxUnavailableError(
            f"Set {_ENVIRONMENT_VARIABLE}=1 to opt in to the native no-write probe."
        )

    base = Path(test_root).resolve()
    if not base.is_dir():
        raise SandboxSetupError("The probe test root must already exist as a directory.")
    system_root = os.environ.get("SystemRoot")
    host_local_app_data_value = os.environ.get("LOCALAPPDATA")
    if not system_root or not Path(system_root).is_dir() or not host_local_app_data_value:
        raise SandboxUnavailableError("SystemRoot or host LOCALAPPDATA is unavailable.")

    powershell = (
        Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    if not powershell.is_file():
        raise SandboxUnavailableError("Windows PowerShell is unavailable at its standard system path.")

    disposable = Path(tempfile.mkdtemp(prefix="wdsopt-p230-no-write-", dir=base))
    workspace_fixture = disposable / "workspace-fixture"
    runtime_fixture = disposable / "runtime-fixture"
    protected_candidate = disposable / "protected-candidate"
    try:
        for directory in (workspace_fixture, runtime_fixture, protected_candidate):
            directory.mkdir()
        (runtime_fixture / "sentinel.bin").write_bytes(b"runtime-fixture")
        (protected_candidate / "sentinel.bin").write_bytes(b"protected-candidate")
    except Exception:
        shutil.rmtree(disposable, ignore_errors=True)
        raise
    project_asset = (
        Path(__file__).resolve().parents[4]
        / "src"
        / "wds_optimizer"
        / "api.py"
    )
    if not project_asset.is_file():
        shutil.rmtree(disposable)
        raise SandboxSetupError("The read-only project probe asset is unavailable.")

    profile = None
    worker: WindowsSuspendedWorker | None = None
    local_app_data: Path | None = None
    temp_dir: Path | None = None
    tmp_dir: Path | None = None
    report_paths: list[Path] = []
    created_local_app_data_dirs: list[Path] = []
    local_app_data_was_present = False
    result: dict[str, Any] | None = None
    primary_error: BaseException | None = None
    cleanup_errors: list[str] = []
    worker_terminated = False

    try:
        profile = create_run_appcontainer_profile(
            display_name="WDS Optimizer P2.30 no-write probe",
            description="Test-only fixed PowerShell filesystem access probe",
        )
        local_app_data = Path(_appcontainer_local_app_data_path(profile)).resolve()
        host_local_app_data = Path(host_local_app_data_value).resolve()
        if not local_app_data.is_relative_to(host_local_app_data) or local_app_data == host_local_app_data:
            raise SandboxSetupError(
                "The AppContainer LocalAppData path is outside the expected user-local root."
            )
        local_app_data_was_present = local_app_data.exists()
        if local_app_data_was_present and not local_app_data.is_dir():
            raise SandboxSetupError("The AppContainer LocalAppData path is not a directory.")
        if not local_app_data_was_present:
            cursor = local_app_data
            while cursor != host_local_app_data and not cursor.exists():
                created_local_app_data_dirs.append(cursor)
                cursor = cursor.parent
            if cursor != host_local_app_data and not cursor.is_relative_to(host_local_app_data):
                raise SandboxSetupError(
                    "The AppContainer LocalAppData parent chain escaped the user-local root."
                )
            local_app_data.mkdir(parents=True)
        unique_suffix = profile.name
        temp_dir = local_app_data / ("p230-temp-" + unique_suffix)
        tmp_dir = local_app_data / ("p230-tmp-" + unique_suffix)
        for directory in (temp_dir, tmp_dir):
            directory.mkdir()
        report_name = "p230-report-" + unique_suffix + ".json"
        report_paths = [
            directory / report_name
            for directory in (
                local_app_data, temp_dir, tmp_dir, workspace_fixture,
                runtime_fixture, protected_candidate,
            )
        ]

        paths = {
            "local_app_data": local_app_data,
            "temp": temp_dir,
            "tmp": tmp_dir,
            "workspace_fixture": workspace_fixture,
            "runtime_fixture": runtime_fixture,
            "protected_candidate": protected_candidate,
            "probe_executable": powershell,
            "project_asset": project_asset,
            "report_name": report_name,
        }
        script = _build_powershell_script(paths)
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
        environment = {
            "LOCALAPPDATA": str(local_app_data),
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "PATH": str(powershell.parent),
            "TEMP": str(temp_dir),
            "TMP": str(tmp_dir),
        }
        worker = _create_suspended_windows_fixed_code_probe(
            powershell,
            ("-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script),
            Path(system_root),
            profile,
            limits,
            environment,
        )
        token = _inspect_process_token(worker.process_handle)
        expected_sid = _sid_to_string(profile.sid)
        if token["is_appcontainer"] is not True or token["appcontainer_sid"].casefold() != expected_sid.casefold():
            raise SandboxSetupError("The suspended fixed-code process token does not match its AppContainer profile.")
        worker.resume()
        exit_code = worker.wait_for_exit(_PROBE_TIMEOUT_MS)
        if exit_code is None:
            raise SandboxSetupError("The no-write fixed-code Worker exceeded its wall-clock timeout.")
        if exit_code == 74:
            if any(path.exists() for path in report_paths):
                raise SandboxSetupError(
                    "The Worker reported that all report writes failed but a report file exists."
                )
            result = {
                "matrix_available": False,
                "report_transport": "none",
                "no_report_path_accepted_report": True,
                "paths": {
                    key: str(value)
                    for key, value in paths.items()
                    if key != "report_name"
                },
            }
        elif exit_code == 0:
            existing_reports = [path for path in report_paths if path.is_file()]
            if len(existing_reports) != 1:
                raise SandboxSetupError(
                    "The Worker exited successfully but did not leave exactly one bounded report."
                )
            result = _read_report(existing_reports[0])
            result["matrix_available"] = True
        else:
            raise SandboxSetupError(
                f"The fixed-code PowerShell Worker exited with code {exit_code}; no report was accepted."
            )
        result["host_observation"] = {
            "worker_process_id": worker.process_id,
            "token_is_appcontainer": token["is_appcontainer"],
            "token_sid_matches": True,
            "appcontainer_sid": token["appcontainer_sid"],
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
            "worker_executable": "Windows PowerShell (system installation)",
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
            for report_path in report_paths:
                try:
                    report_path.unlink(missing_ok=True)
                except Exception as exc:
                    cleanup_errors.append(f"Probe report cleanup failed ({report_path}): {exc}")
            for directory in (temp_dir, tmp_dir):
                if directory is not None:
                    try:
                        directory.rmdir()
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        cleanup_errors.append(
                            f"AppContainer disposable directory cleanup failed ({directory}): {exc}"
                        )
            if profile is not None:
                try:
                    profile.close()
                except Exception as exc:
                    cleanup_errors.append(f"AppContainer profile cleanup failed: {exc}")
            if (
                local_app_data is not None
                and local_app_data not in created_local_app_data_dirs
            ):
                try:
                    local_app_data.rmdir()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    cleanup_errors.append(
                        f"AppContainer LocalAppData cleanup failed ({local_app_data}): {exc}"
                    )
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
