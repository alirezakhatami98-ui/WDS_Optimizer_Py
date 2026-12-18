"""Opt-in Native Windows probe for exact-child Named Pipe connection.

Run only on Windows:
  $env:WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE = "1"
  python -m pytest -vv -s tests/test_algorithm_api_sandbox_service_native_endpoint_connection_probe.py

This starts one fixed Python child in a private KILL_ON_JOB_CLOSE Job, connects
it to one local first-instance pipe, verifies the server-reported peer PID
against the exact CreateProcessW PID, and confirms the retained process handle
is unsignaled. It does not exchange application frames, inspect/impersonate a
client token, authorize a user, install a Service, or execute user code.
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_connection_coordinator import (
    NativeEndpointConnectionCoordinator,
)
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_launch_coordinator import (
    NativeEndpointLaunchCoordinator,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import Win32NamedPipeApi
from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import (
    Win32ProcessSupervisorApi,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
    Win32SecurityDescriptorApi,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_token_identity_api import (
    Win32TokenIdentityApi,
)
from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_security import (
    build_named_pipe_security_attributes,
)

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows"),
    pytest.mark.skipif(
        os.environ.get("WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE") != "1",
        reason="explicit opt-in native endpoint connection probe",
    ),
]


def _extract_observed_peer_pid(error: BaseException) -> int | None:
    """Extract the numeric peer PID from the coordinator's fail-closed error."""
    match = re.search(r"observed=(\d+)", str(error))
    return int(match.group(1)) if match else None


def test_extract_observed_peer_pid_from_connection_error():
    assert _extract_observed_peer_pid(
        "Connected peer PID mismatch (expected=16560, observed=3636)."
    ) == 3636
    assert _extract_observed_peer_pid("No peer PID was reported.") is None


def _describe_process(kernel32, process_id: int) -> str:
    """Best-effort, read-only identity snapshot for an unexpected pipe peer."""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process_id)
    if not handle:
        error = ctypes.get_last_error()
        return f"peer_process(pid={process_id},open_process_error={error})"
    capacity = ctypes.c_uint32(32768)
    image_path = ctypes.create_unicode_buffer(capacity.value)
    if kernel32.QueryFullProcessImageNameW(handle, 0, image_path, ctypes.byref(capacity)):
        image = image_path.value
    else:
        image = f"<query_image_error:{ctypes.get_last_error()}>"
    exit_code = ctypes.c_uint32()
    if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
        exit_status = str(exit_code.value)
    else:
        exit_status = f"<query_exit_error:{ctypes.get_last_error()}>"
    close_status = "closed" if kernel32.CloseHandle(handle) else (
        f"<close_error:{ctypes.get_last_error()}>"
    )
    return (
        f"peer_process(pid={process_id},image={image!r},"
        f"exit_code={exit_status},query_handle={close_status})"
    )


def test_native_child_connects_and_server_verifies_exact_process_pid():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    last_error = ctypes.get_last_error

    process_api = Win32ProcessSupervisorApi(kernel32, last_error=last_error)
    pipe_api = Win32NamedPipeApi(kernel32, last_error=last_error)
    security_api = Win32SecurityDescriptorApi(
        advapi32, kernel32, last_error=last_error
    )
    identity_api = Win32TokenIdentityApi(
        kernel32, advapi32, last_error=last_error
    )

    pipe_name = rf"\\.\pipe\wds-native-endpoint-{uuid.uuid4().hex}"
    # This fixed probe child only opens the named pipe and stays alive until
    # the parent terminates it through the private Job Object.
    child_code = (
        "import ctypes,sys,time\n"
        "k=ctypes.WinDLL('kernel32',use_last_error=True)\n"
        "k.CreateFileW.argtypes=[ctypes.c_wchar_p,ctypes.c_uint32,ctypes.c_uint32,"
        "ctypes.c_void_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p]\n"
        "k.CreateFileW.restype=ctypes.c_void_p\n"
        "h=k.CreateFileW(sys.argv[1],3,0,None,3,0,None)\n"
        "if h in (None,ctypes.c_void_p(-1).value):\n"
        " raise OSError(ctypes.get_last_error(),'probe CreateFileW failed')\n"
        "time.sleep(60)\n"
        "k.CloseHandle.argtypes=[ctypes.c_void_p]\n"
        "k.CloseHandle.restype=ctypes.c_int\n"
        "if not k.CloseHandle(h): raise OSError(ctypes.get_last_error(),'CloseHandle failed')\n"
    )
    command_line = subprocess.list2cmdline(
        [sys.executable, "-I", "-c", child_code, pipe_name]
    )
    launch = NativeEndpointLaunchCoordinator(
        process_api=process_api,
        pipe_api=pipe_api,
        security_descriptor_api=security_api,
        token_identity_api=identity_api,
        security_descriptor_factory=build_named_pipe_security_attributes,
        pipe_name=pipe_name,
        application_name=sys.executable,
        command_line=command_line,
    )

    prepared = launch.prepare()
    try:
        # Diagnostic only: independently bind PROCESS_INFORMATION's PID to
        # the retained process handle, and record the pytest parent PID.
        kernel32.GetProcessId.argtypes = [ctypes.c_void_p]
        kernel32.GetProcessId.restype = ctypes.c_uint32
        retained_handle_pid = int(kernel32.GetProcessId(prepared.process_handle))
        parent_pid = os.getpid()
        assert retained_handle_pid == prepared.process_id, (
            "PROCESS_INFORMATION PID does not match GetProcessId(retained hProcess): "
            f"created={prepared.process_id}, handle={retained_handle_pid}, parent={parent_pid}"
        )
        try:
            connection = NativeEndpointConnectionCoordinator(
                process_api=process_api, pipe_api=pipe_api
            )
            verified = connection.connect_and_verify(prepared, timeout_ms=15000)
            assert verified.process_id == prepared.process_id
        except Exception as exc:
            peer_pid = _extract_observed_peer_pid(exc)
            peer_snapshot = (
                _describe_process(kernel32, peer_pid)
                if peer_pid is not None else "peer_process_snapshot=unavailable"
            )
            raise AssertionError(
                "Native peer PID diagnostic: "
                f"parent_pid={parent_pid}, created_pid={prepared.process_id}, "
                f"retained_handle_pid={retained_handle_pid}, {peer_snapshot}; {exc}"
            ) from exc
    finally:
        prepared.close()
