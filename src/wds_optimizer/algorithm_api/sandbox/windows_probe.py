"""Opt-in native AppContainer effective-access probe for disposable test paths.

This module is test-only. It copies the active base Python runtime into a fresh
temporary directory, grants a fresh AppContainer SID read/execute access to
that copy and read/write access to one workspace, then runs fixed trusted probe
code under the existing suspended AppContainer + Job Object launcher.

It must never be used for production plugin execution or against non-disposable
paths. The production worker remains suspended by default.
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
from .windows_acl_experiment import (
    _apply_experimental_runtime_read_execute_grant,
    _apply_experimental_workspace_deny,
    _apply_experimental_workspace_grant,
)
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_process import WindowsSuspendedWorker, create_suspended_windows_worker
from .windows_quota_probe import inspect_created_file_owner_sid, inspect_volume_quota_capability


_MAX_RUNTIME_BYTES = 1024 * 1024 * 1024
_MAX_REPORT_BYTES = 4096
_PROBE_TIMEOUT_MS = 15_000

# Fixed trusted source. It accepts only paths and an expected SID as arguments;
# it does not evaluate, import, or execute caller-provided Python code.
_PROBE_SOURCE = r"""
import ctypes
import errno
import json
import os
import pathlib
import sys

def current_token_identity():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = ()
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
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

    def read_sid(information_class, label):
        needed = ctypes.c_ulong()
        advapi.GetTokenInformation(token, information_class, None, 0, ctypes.byref(needed))
        if needed.value <= 0 or needed.value > 65536:
            raise RuntimeError("invalid token information size for " + label)
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(
            token, information_class, buffer, len(buffer), ctypes.byref(needed)
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation(" + label + ")")
        sid = ctypes.c_void_p.from_buffer(buffer).value
        if not sid:
            raise RuntimeError("missing SID in " + label)
        sid_text = ctypes.c_wchar_p()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW(" + label + ")")
        try:
            return sid_text.value
        finally:
            kernel.LocalFree(sid_text)

    try:
        needed = ctypes.c_ulong()
        advapi.GetTokenInformation(token, 29, None, 0, ctypes.byref(needed))
        flag = ctypes.c_ulong()
        if not advapi.GetTokenInformation(
            token, 29, ctypes.byref(flag), ctypes.sizeof(flag), ctypes.byref(needed)
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenIsAppContainer)")
        if flag.value != 1:
            raise RuntimeError("process token is not an AppContainer token")
        return {
            "token_user_sid": read_sid(1, "TokenUser"),
            "token_owner_sid": read_sid(4, "TokenOwner"),
            "token_appcontainer_sid": read_sid(31, "TokenAppContainerSid"),
        }
    finally:
        kernel.CloseHandle(token)

def denied(operation):
    try:
        operation()
    except OSError as exc:
        if getattr(exc, "winerror", None) == 5 or exc.errno in (errno.EACCES, errno.EPERM):
            # Normalize Python's errno.EACCES/EPERM mapping to the underlying
            # Win32 ERROR_ACCESS_DENIED code used by the parent verifier.
            return {"denied": True, "error": 5}
        return {"denied": False, "error": int(getattr(exc, "winerror", None) or exc.errno or -1)}
    except Exception:
        return {"denied": False, "error": -2}
    return {"denied": False, "error": 0}

own, other, protected, runtime_exe, report, expected_sid = sys.argv[1:]
own = pathlib.Path(own)
other = pathlib.Path(other)
protected = pathlib.Path(protected)
runtime_exe = pathlib.Path(runtime_exe)
report = pathlib.Path(report)

identity = current_token_identity()
result = {
    "token_is_appcontainer": True,
    **identity,
    "token_sid_matches": identity["token_appcontainer_sid"] == expected_sid,
}

nested = own / "nested-probe-dir"
nested.mkdir()
sample = nested / "probe.txt"
sample.write_text("first", encoding="utf-8")
created = sample.read_text(encoding="utf-8") == "first"
sample.write_text("second", encoding="utf-8")
modified = sample.read_text(encoding="utf-8") == "second"
sample.unlink()
nested.rmdir()
result["own_workspace"] = bool(created and modified and not sample.exists() and not nested.exists())

owner_probe_file = own / "quota-owner-probe.bin"
owner_probe_file.write_bytes(b"fixed quota identity probe")
result["owner_probe_file"] = str(owner_probe_file)

result["protected_read"] = denied(lambda: protected.read_bytes())
result["protected_write"] = denied(lambda: protected.write_bytes(b"must-not-change"))
result["other_workspace"] = denied(lambda: list(other.iterdir()))
result["runtime_write"] = denied(lambda: (runtime_exe.parent / "must-not-write.txt").write_bytes(b"x"))

payload = json.dumps(result, separators=(",", ":"), sort_keys=True).encode("utf-8")
if len(payload) > 2048:
    raise RuntimeError("probe result exceeded its fixed size bound")
report.write_bytes(payload)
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


def _copy_disposable_python_runtime(destination: Path) -> Path:
    source = Path(sys.base_prefix).resolve()
    executable = source / "python.exe"
    if not executable.is_file():
        raise SandboxUnavailableError(
            "The active base Python installation does not contain python.exe."
        )
    if destination.exists():
        raise SandboxSetupError("The disposable runtime destination already exists.")

    total_bytes = 0
    for root, dirs, files in os.walk(source, followlinks=False):
        root_path = Path(root)
        for name in list(dirs) + files:
            candidate = root_path / name
            try:
                metadata = candidate.lstat()
            except OSError as exc:
                raise SandboxUnavailableError(
                    "Unable to inspect every base Python runtime path before copying."
                ) from exc
            if candidate.is_symlink() or (
                getattr(metadata, "st_file_attributes", 0) & 0x400
            ):
                raise SandboxUnavailableError(
                    "The base Python runtime contains a symlink or reparse point; "
                    "refusing an ambiguous runtime copy."
                )
        dirs[:] = [name for name in dirs if name not in {"__pycache__", "tests", "Tests"}]
        for name in files:
            candidate = root_path / name
            if candidate.suffix.lower() == ".pyc":
                continue
            try:
                total_bytes += candidate.stat(follow_symlinks=False).st_size
            except OSError as exc:
                raise SandboxUnavailableError(
                    "Unable to inspect the complete base Python runtime before copying."
                ) from exc
            if total_bytes > _MAX_RUNTIME_BYTES:
                raise SandboxUnavailableError(
                    "The base Python runtime exceeds the 1 GiB disposable-copy safety bound."
                )

    try:
        shutil.copytree(
            source,
            destination,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "Tests"),
        )
    except Exception as exc:
        raise SandboxUnavailableError(
            "Unable to prepare a complete disposable copy of the base Python runtime."
        ) from exc

    copied_executable = destination / "python.exe"
    if not copied_executable.is_file():
        raise SandboxSetupError("The copied Python runtime is missing python.exe.")
    return copied_executable


def _read_bounded_report(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SandboxSetupError("The AppContainer probe did not create its result report.") from exc
    if not raw or len(raw) > _MAX_REPORT_BYTES:
        raise SandboxSetupError("The AppContainer probe report is empty or exceeds its size bound.")
    try:
        result = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SandboxSetupError("The AppContainer probe report is not valid UTF-8 JSON.") from exc
    if not isinstance(result, dict):
        raise SandboxSetupError("The AppContainer probe report must be a JSON object.")
    return result


def run_native_appcontainer_access_probe(test_root: Path) -> dict[str, Any]:
    """Run the opt-in fixed-code native access probe under a disposable root.

    The caller must explicitly gate invocation. No production worker or
    user-supplied code is run. All ACL mutations are limited to fresh children
    of the supplied temporary test root.
    """
    if sys.platform != "win32":
        raise SandboxUnavailableError("The native AppContainer probe requires Windows.")
    if os.environ.get("WDS_RUN_WINDOWS_APPCONTAINER_PROBE_TESTS") != "1":
        raise SandboxUnavailableError(
            "Set WDS_RUN_WINDOWS_APPCONTAINER_PROBE_TESTS=1 to opt in to the native probe."
        )

    base = Path(test_root).resolve()
    if not base.is_dir():
        raise SandboxSetupError("The probe test root must already exist as a directory.")
    active_runtime = Path(sys.base_prefix).resolve()
    if base == active_runtime or base.is_relative_to(active_runtime) or active_runtime.is_relative_to(base):
        raise SandboxSetupError(
            "The disposable probe root must not overlap the active base Python runtime."
        )
    disposable = Path(tempfile.mkdtemp(prefix="wdsopt-appcontainer-probe-", dir=base))
    runtime_root = disposable / "runtime"
    own_workspace = disposable / "run-a"
    other_workspace = disposable / "run-b"
    protected_root = disposable / "protected"
    report_path = own_workspace / "probe-report.json"

    profile = None
    runtime_grant = None
    workspace_grant = None
    protected_deny = None
    worker: WindowsSuspendedWorker | None = None
    worker_setup_cleanup_unverified = False
    result: dict[str, Any] | None = None
    primary_error: BaseException | None = None
    cleanup_errors: list[str] = []

    try:
        own_workspace.mkdir()
        other_workspace.mkdir()
        protected_root.mkdir()
        protected_file = protected_root / "sentinel.bin"
        protected_file.write_bytes(b"protected-sentinel")
        runtime_executable = _copy_disposable_python_runtime(runtime_root)

        profile = create_run_appcontainer_profile(
            display_name="WDS Optimizer disposable access probe",
            description="Test-only effective filesystem access verification",
        )
        runtime_grant = _apply_experimental_runtime_read_execute_grant(
            str(runtime_root), profile.sid
        )
        workspace_grant = _apply_experimental_workspace_grant(
            str(own_workspace), profile.sid
        )
        protected_deny = _apply_experimental_workspace_deny(
            str(protected_root), profile.sid
        )

        limits = SandboxLimits(
            wall_clock_timeout_seconds=15,
            cpu_time_seconds=10,
            cpu_quota_us=50_000,
            cpu_period_us=100_000,
            memory_bytes=512 * 1024 * 1024,
            max_processes=1,
            max_frame_bytes=4096,
            max_stderr_bytes=4096,
            workspace_bytes=16 * 1024 * 1024,
        )
        config = SandboxConfig(
            limits=limits,
            worker_entrypoint=runtime_executable,
            runtime_paths=(runtime_root,),
            workspace_root=own_workspace,
        )
        expected_sid = _sid_to_string(profile.sid)
        arguments = (
            "-c",
            _PROBE_SOURCE,
            str(own_workspace),
            str(other_workspace),
            str(protected_file),
            str(runtime_executable),
            str(report_path),
            expected_sid,
        )
        try:
            worker = create_suspended_windows_worker(config, profile, arguments=arguments)
        except SandboxSetupError as exc:
            if "cleanup was incomplete" in str(exc):
                worker_setup_cleanup_unverified = True
            raise
        worker.resume()
        exit_code = worker.wait_for_exit(_PROBE_TIMEOUT_MS)
        if exit_code is None:
            raise SandboxSetupError("The AppContainer access probe exceeded its wall-clock timeout.")
        if exit_code != 0:
            raise SandboxSetupError(
                f"The AppContainer access probe exited with unexpected code {exit_code}."
            )
        result = _read_bounded_report(report_path)
        required = {
            "token_is_appcontainer",
            "token_sid_matches",
            "token_user_sid",
            "token_owner_sid",
            "token_appcontainer_sid",
            "owner_probe_file",
            "own_workspace",
            "protected_read",
            "protected_write",
            "other_workspace",
            "runtime_write",
        }
        if set(result) != required:
            raise SandboxSetupError("The AppContainer probe report has an unexpected schema.")
        for key in ("token_is_appcontainer", "token_sid_matches", "own_workspace"):
            if result.get(key) is not True:
                raise SandboxSetupError(f"The AppContainer probe prerequisite failed: {key}.")
        for key in ("token_user_sid", "token_owner_sid", "token_appcontainer_sid"):
            value = result.get(key)
            if not isinstance(value, str) or not value.startswith("S-1-") or len(value) > 184:
                raise SandboxSetupError(f"The AppContainer probe returned an invalid {key}.")
        owner_probe_file = result.get("owner_probe_file")
        expected_owner_file = str(own_workspace / "quota-owner-probe.bin")
        if owner_probe_file != expected_owner_file:
            raise SandboxSetupError("The AppContainer probe reported an unexpected owner-probe path.")
        file_owner_sid = inspect_created_file_owner_sid(Path(owner_probe_file))
        result["created_file_owner_sid"] = file_owner_sid
        result["created_file_owner_matches_token_owner"] = (
            file_owner_sid.casefold() == result["token_owner_sid"].casefold()
        )
        result["created_file_owner_matches_token_user"] = (
            file_owner_sid.casefold() == result["token_user_sid"].casefold()
        )
        result["created_file_owner_matches_appcontainer_sid"] = (
            file_owner_sid.casefold() == result["token_appcontainer_sid"].casefold()
        )
        if result["created_file_owner_matches_token_owner"] is not True:
            raise SandboxSetupError("The created file owner does not match the token's default owner SID.")
        quota_capability = inspect_volume_quota_capability(own_workspace)
        result["volume_quota_capability"] = {
            "volume_root": quota_capability.volume_root,
            "filesystem": quota_capability.filesystem,
            "supports_quotas": quota_capability.supports_quotas,
            "filesystem_flags": quota_capability.filesystem_flags,
        }
        result["quota_state"] = "not_queried"
        result["quota_entries"] = "not_queried"
        for key in ("protected_read", "protected_write", "other_workspace", "runtime_write"):
            outcome = result.get(key)
            if not isinstance(outcome, dict) or set(outcome) != {"denied", "error"}:
                raise SandboxSetupError(f"The AppContainer probe returned an invalid {key} result.")
            if outcome["denied"] is not True or outcome["error"] != 5:
                raise SandboxSetupError(
                    f"The AppContainer probe did not observe a recognized access denial for {key}."
                )
    except BaseException as exc:
        primary_error = exc
    finally:
        # Never restore ACLs or delete the test tree until process exit is proven.
        worker_terminated = worker is None and not worker_setup_cleanup_unverified
        if worker is not None:
            try:
                worker.terminate_and_wait(5_000)
                worker_terminated = True
            except Exception as exc:
                cleanup_errors.append(f"worker termination could not be verified: {exc}")
            if worker_terminated:
                try:
                    worker.close()
                except Exception as exc:
                    cleanup_errors.append(f"worker handle cleanup failed: {exc}")
        if worker_terminated:
            acl_cleanup_ok = True
            for label, grant in (
                ("protected sentinel deny ACL", protected_deny),
                ("workspace ACL", workspace_grant),
                ("runtime ACL", runtime_grant),
            ):
                if grant is not None:
                    try:
                        grant.close()
                    except Exception as exc:
                        acl_cleanup_ok = False
                        cleanup_errors.append(f"{label} restoration failed: {exc}")
            if acl_cleanup_ok and profile is not None:
                try:
                    profile.close()
                except Exception as exc:
                    acl_cleanup_ok = False
                    cleanup_errors.append(f"AppContainer profile cleanup failed: {exc}")
            if acl_cleanup_ok:
                try:
                    shutil.rmtree(disposable)
                except Exception as exc:
                    cleanup_errors.append(f"disposable probe tree cleanup failed: {exc}")
            else:
                cleanup_errors.append(
                    f"probe tree retained for ACL/profile recovery at {disposable}"
                )
        else:
            cleanup_errors.append(
                f"worker may still be alive; ACLs/profile intentionally retained at {disposable}"
            )

    if cleanup_errors:
        raise SandboxSetupError(
            "The AppContainer probe cleanup was incomplete: " + "; ".join(cleanup_errors)
        ) from primary_error
    if primary_error is not None:
        if isinstance(primary_error, (SandboxSetupError, SandboxUnavailableError)):
            raise primary_error
        raise SandboxSetupError("The native AppContainer access probe failed.") from primary_error
    if result is None:
        raise SandboxSetupError("The native AppContainer access probe produced no result.")
    return result
