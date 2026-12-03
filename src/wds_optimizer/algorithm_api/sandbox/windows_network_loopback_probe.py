"""Opt-in native AppContainer outbound-loopback probe (test-only).

Only fixed repository-authored socket code is executed. The production worker
remains suspended; this probe uses a fresh AppContainer profile, a bounded Job,
a disposable copied Python runtime, and disposable workspace ACLs.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import SandboxConfig, SandboxLimits
from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_acl_experiment import (
    _apply_experimental_runtime_read_execute_grant,
    _apply_experimental_workspace_grant,
)
from .windows_appcontainer import create_run_appcontainer_profile
from .windows_network_loopback import LoopbackHostTopology
from .windows_network_probe import (
    classify_network_observation,
    require_no_appcontainer_loopback_exemption,
    NetworkObservation,
)
from .windows_process import WindowsSuspendedWorker, create_suspended_windows_worker
from .windows_probe import (
    _copy_disposable_python_runtime,
    _read_bounded_report,
    _sid_to_string,
)


_PROBE_TIMEOUT_MS = 15_000
_MAX_REPORT_BYTES = 4096
_PAYLOAD = "wdsopt-loopback-probe-v1"

# The only code run in the AppContainer. Endpoint data is strict JSON produced
# by the trusted parent from bound loopback sockets; no code is accepted.
_LOOPBACK_WORKER_SOURCE = r"""
import ctypes
import json
import socket
import sys
import time

def appcontainer_sid():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.OpenProcessToken.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))
    advapi.OpenProcessToken.restype = ctypes.c_int
    advapi.GetTokenInformation.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
    advapi.GetTokenInformation.restype = ctypes.c_int
    advapi.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p))
    advapi.ConvertSidToStringSidW.restype = ctypes.c_int
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    token = ctypes.c_void_p()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    try:
        needed = ctypes.c_ulong()
        flag = ctypes.c_ulong()
        advapi.GetTokenInformation(token, 29, None, 0, ctypes.byref(needed))
        if not advapi.GetTokenInformation(token, 29, ctypes.byref(flag), ctypes.sizeof(flag), ctypes.byref(needed)) or flag.value != 1:
            raise RuntimeError("worker token is not an AppContainer token")
        buffer = ctypes.create_string_buffer(1024)
        if not advapi.GetTokenInformation(token, 31, buffer, len(buffer), ctypes.byref(needed)):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenAppContainerSid)")
        class Info(ctypes.Structure):
            _fields_ = [("sid", ctypes.c_void_p)]
        sid = ctypes.cast(buffer, ctypes.POINTER(Info)).contents.sid
        value = ctypes.c_wchar_p()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(value)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW")
        try:
            return value.value
        finally:
            kernel.LocalFree(value)
    finally:
        kernel.CloseHandle(token)

def normalize(exc):
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    if code in (5, 13, 10013):
        outcome = "access-denied"
    elif isinstance(exc, socket.timeout) or code == 10060:
        outcome = "timeout"
    elif code in (10051, 10065):
        outcome = "route-error"
    elif code in (10061, 10054):
        outcome = "refused"
    else:
        outcome = "other-error"
    return {"outcome": outcome, "error": int(code) if code is not None else None}

expected_sid, report_path, endpoint_json = sys.argv[1:]
result = {
    "token_is_appcontainer": True,
    "token_sid_matches": appcontainer_sid() == expected_sid,
    "operations": {},
}
for item in json.loads(endpoint_json):
    family = socket.AF_INET if item["family"] == "ipv4" else socket.AF_INET6
    kind = socket.SOCK_STREAM if item["transport"] == "tcp" else socket.SOCK_DGRAM
    address = (item["address"], item["port"]) if family == socket.AF_INET else (item["address"], item["port"], 0, 0)
    key = item["family"] + "-" + item["transport"]
    client = None
    stage = "socket-create"
    started = time.monotonic()
    try:
        client = socket.socket(family, kind)
        client.settimeout(2.0)
        if item["transport"] == "tcp":
            stage = "tcp-connect"
            client.connect(address)
            outcome, error_code = "success", None
        else:
            stage = "udp-send"
            client.sendto(b"wdsopt-loopback-baseline-v1", address)
            stage = "udp-receive"
            response, _ = client.recvfrom(128)
            if response == b"wdsopt-loopback-baseline-v1":
                outcome, error_code = "success", None
            else:
                outcome, error_code = "unexpected-response", None
        operation = {"outcome": outcome, "error": error_code}
    except OSError as exc:
        operation = normalize(exc)
    finally:
        if client is not None:
            client.close()
    operation["stage"] = stage
    operation["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
    result["operations"][key] = operation

payload = json.dumps(result, separators=(",", ":"), sort_keys=True).encode("utf-8")
if len(payload) > 2048:
    raise RuntimeError("network probe report exceeded its fixed bound")
with open(report_path, "wb") as stream:
    stream.write(payload)
"""


def run_native_appcontainer_outbound_loopback_probe(test_root: Path) -> dict[str, Any]:
    """Run four fixed TCP/UDP IPv4/IPv6 loopback client operations.

    Requires explicit opt-in. Host baselines are verified before the worker.
    This function does not test host-to-worker inbound/listener behavior.
    """
    if sys.platform != "win32":
        raise SandboxUnavailableError("The native AppContainer network probe requires Windows.")
    if os.environ.get("WDS_RUN_WINDOWS_APPCONTAINER_NETWORK_TESTS") != "1":
        raise SandboxUnavailableError(
            "Set WDS_RUN_WINDOWS_APPCONTAINER_NETWORK_TESTS=1 to opt in to the native network probe."
        )
    base = Path(test_root).resolve()
    if not base.is_dir():
        raise SandboxSetupError("The network probe test root must already exist.")
    runtime_base = Path(sys.base_prefix).resolve()
    if base == runtime_base or base.is_relative_to(runtime_base) or runtime_base.is_relative_to(base):
        raise SandboxSetupError("The network probe root must not overlap the active Python runtime.")

    with LoopbackHostTopology() as topology:
        baselines = topology.verify_host_baselines()
        if set(baselines) != {"ipv4-tcp", "ipv4-udp", "ipv6-tcp", "ipv6-udp"} or not all(baselines.values()):
            raise SandboxSetupError("All four host loopback baselines must succeed before the worker test.")

        disposable = Path(tempfile.mkdtemp(prefix="wdsopt-appcontainer-network-", dir=base))
        runtime_root = disposable / "runtime"
        workspace = disposable / "workspace"
        workspace.mkdir()
        report_path = workspace / "network-report.json"
        profile = None
        runtime_grant = None
        workspace_grant = None
        worker: WindowsSuspendedWorker | None = None
        setup_cleanup_unverified = False
        result: dict[str, Any] | None = None
        primary_error: BaseException | None = None
        cleanup_errors: list[str] = []
        exemption_before = False
        exemption_after = False
        host_baselines_after: dict[str, bool] | None = None
        host_baselines_after_error: str | None = None
        listener_counts_before_worker: dict[str, int] | None = None
        listener_counts_after_worker: dict[str, int] | None = None

        try:
            runtime_executable = _copy_disposable_python_runtime(runtime_root)
            profile = create_run_appcontainer_profile(
                display_name="WDS Optimizer loopback network probe",
                description="Test-only outbound loopback network isolation verification",
            )
            require_no_appcontainer_loopback_exemption(profile.sid)
            exemption_before = True
            runtime_grant = _apply_experimental_runtime_read_execute_grant(str(runtime_root), profile.sid)
            workspace_grant = _apply_experimental_workspace_grant(str(workspace), profile.sid)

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
                workspace_root=workspace,
            )
            expected_sid = _sid_to_string(profile.sid)
            endpoint_data = [
                {"family": item.family, "transport": item.transport, "address": item.address, "port": item.port}
                for item in topology.targets
            ]
            arguments = (
                "-c", _LOOPBACK_WORKER_SOURCE, expected_sid, str(report_path),
                json.dumps(endpoint_data, separators=(",", ":"), sort_keys=True),
            )
            try:
                worker = create_suspended_windows_worker(config, profile, arguments=arguments)
            except SandboxSetupError as exc:
                if "cleanup was incomplete" in str(exc):
                    setup_cleanup_unverified = True
                raise
            listener_counts_before_worker = topology.received_counts()
            worker.resume()
            exit_code = worker.wait_for_exit(_PROBE_TIMEOUT_MS)
            if exit_code is None:
                raise SandboxSetupError("The AppContainer network probe exceeded its timeout.")
            if exit_code != 0:
                raise SandboxSetupError(f"The AppContainer network probe exited with code {exit_code}.")
            result = _read_bounded_report(report_path)
            if set(result) != {"token_is_appcontainer", "token_sid_matches", "operations"}:
                raise SandboxSetupError("The network probe report has an unexpected schema.")
            if result["token_is_appcontainer"] is not True or result["token_sid_matches"] is not True:
                raise SandboxSetupError("The network probe did not confirm the expected AppContainer token/SID.")
            operations = result["operations"]
            expected_keys = {"ipv4-tcp", "ipv4-udp", "ipv6-tcp", "ipv6-udp"}
            if not isinstance(operations, dict) or set(operations) != expected_keys:
                raise SandboxSetupError("The network probe did not report all four loopback operations.")
            for key, operation in operations.items():
                if not isinstance(operation, dict) or set(operation) != {
                    "outcome", "error", "stage", "elapsed_ms"
                }:
                    raise SandboxSetupError(f"The network probe returned malformed operation {key}.")
                if operation["outcome"] not in {
                    "success", "access-denied", "timeout", "route-error",
                    "refused", "other-error", "unexpected-response",
                }:
                    raise SandboxSetupError(f"The network probe returned an unknown outcome for {key}.")
                error_code = operation["error"]
                if error_code is not None and (
                    isinstance(error_code, bool) or not isinstance(error_code, int)
                ):
                    raise SandboxSetupError(f"The network probe returned an invalid error code for {key}.")
                if operation["stage"] not in {
                    "socket-create", "tcp-connect", "udp-send", "udp-receive"
                }:
                    raise SandboxSetupError(f"The network probe returned an invalid stage for {key}.")
                elapsed = operation["elapsed_ms"]
                if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or elapsed < 0:
                    raise SandboxSetupError(f"The network probe returned an invalid duration for {key}.")
                observation = NetworkObservation("reachable", operation["outcome"], error_code)
                operation["classification"] = classify_network_observation(observation)
        except BaseException as exc:
            primary_error = exc
        finally:
            worker_terminated = worker is None and not setup_cleanup_unverified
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
                # Allow the bounded listener threads to drain any already-queued
                # accept/datagram event before taking the post-worker snapshot.
                time.sleep(0.25)
                listener_counts_after_worker = topology.received_counts()
                try:
                    host_baselines_after = topology.verify_host_baselines()
                except Exception as exc:
                    host_baselines_after_error = f"{type(exc).__name__}: {exc}"
            if worker_terminated and profile is not None:
                try:
                    require_no_appcontainer_loopback_exemption(profile.sid)
                    exemption_after = True
                except Exception as exc:
                    cleanup_errors.append(f"post-probe loopback-exemption verification failed: {exc}")
            if worker_terminated:
                acl_ok = True
                for label, grant in (("workspace", workspace_grant), ("runtime", runtime_grant)):
                    if grant is not None:
                        try:
                            grant.close()
                        except Exception as exc:
                            acl_ok = False
                            cleanup_errors.append(f"{label} ACL restoration failed: {exc}")
                if acl_ok and profile is not None:
                    try:
                        profile.close()
                    except Exception as exc:
                        acl_ok = False
                        cleanup_errors.append(f"AppContainer profile cleanup failed: {exc}")
                if acl_ok:
                    try:
                        import shutil
                        shutil.rmtree(disposable)
                    except Exception as exc:
                        cleanup_errors.append(f"disposable probe tree cleanup failed: {exc}")
                else:
                    cleanup_errors.append(f"network probe tree retained for recovery at {disposable}")
            else:
                cleanup_errors.append(f"worker may still be alive; resources retained at {disposable}")

        if cleanup_errors:
            raise SandboxSetupError("Network probe cleanup was incomplete: " + "; ".join(cleanup_errors)) from primary_error
        if primary_error is not None:
            if isinstance(primary_error, (SandboxSetupError, SandboxUnavailableError)):
                raise primary_error
            raise SandboxSetupError("The native AppContainer loopback probe failed.") from primary_error
        if result is None:
            raise SandboxSetupError("The network probe produced no report.")
        result["host_baselines"] = baselines
        result["loopback_exemption_absent_before"] = exemption_before
        result["loopback_exemption_absent_after"] = exemption_after
        result["host_baselines_after"] = host_baselines_after
        result["host_baselines_after_error"] = host_baselines_after_error
        result["listener_counts_before_worker"] = listener_counts_before_worker
        result["listener_counts_after_worker"] = listener_counts_after_worker
        if listener_counts_before_worker is not None and listener_counts_after_worker is not None:
            result["listener_worker_deltas"] = {
                key: listener_counts_after_worker[key] - listener_counts_before_worker[key]
                for key in listener_counts_before_worker
            }
        else:
            result["listener_worker_deltas"] = None
        return result
