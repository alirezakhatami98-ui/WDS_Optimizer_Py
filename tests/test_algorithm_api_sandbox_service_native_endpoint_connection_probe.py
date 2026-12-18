"""Opt-in Native Windows probe for exact-child Named Pipe stream echo.

Run only on Windows:
  $env:WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE = "1"
  python -m pytest -vv -s tests/test_algorithm_api_sandbox_service_native_endpoint_connection_probe.py

This starts one fixed Python child in a private KILL_ON_JOB_CLOSE Job, connects
it to one local first-instance pipe, verifies the server-reported peer PID
against the exact CreateProcessW PID, and exchanges one fixed eight-byte
payload in both directions through bounded overlapped stream I/O. It does not
inspect/impersonate a client token, authorize a user, install a Service, or
execute user code.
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
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_stream_coordinator import (
    NativeEndpointStreamCoordinator,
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

def _extract_observed_peer_pid(error: BaseException) -> int | None:
    """Extract the numeric peer PID from the coordinator's fail-closed error."""
    match = re.search(r"observed=(\d+)", str(error))
    return int(match.group(1)) if match else None


def test_extract_observed_peer_pid_from_connection_error():
    assert _extract_observed_peer_pid(
        "Connected peer PID mismatch (expected=16560, observed=3636)."
    ) == 3636
    assert _extract_observed_peer_pid("No peer PID was reported.") is None


def _format_process_relationship(
    process_id: int, entries: dict[int, tuple[int, str]]
) -> str:
    """Format peer/parent metadata from one Toolhelp process snapshot."""
    peer = entries.get(process_id)
    if peer is None:
        return f"peer_process_tree(pid={process_id},entry=unavailable)"
    parent_pid, peer_name = peer
    parent = entries.get(parent_pid)
    parent_name = parent[1] if parent is not None else "<not_in_snapshot>"
    return (
        f"peer_process_tree(pid={process_id},name={peer_name!r},"
        f"parent_pid={parent_pid},parent_name={parent_name!r})"
    )


def _snapshot_process_relationship(kernel32, process_id: int) -> str:
    """Capture peer and parent image names immediately using Toolhelp32."""
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("cntUsage", ctypes.c_uint32),
            ("th32ProcessID", ctypes.c_uint32),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_uint32),
            ("cntThreads", ctypes.c_uint32),
            ("th32ParentProcessID", ctypes.c_uint32),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_uint32),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)
    ]
    kernel32.Process32FirstW.restype = ctypes.c_int
    kernel32.Process32NextW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)
    ]
    kernel32.Process32NextW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    invalid_handle = ctypes.c_void_p(-1).value
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot in (None, invalid_handle):
        return (
            f"peer_process_tree(pid={process_id},"
            f"snapshot_error={ctypes.get_last_error()})"
        )
    entries: dict[int, tuple[int, str]] = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return (
                f"peer_process_tree(pid={process_id},"
                f"first_error={ctypes.get_last_error()})"
            )
        while True:
            entries[int(entry.th32ProcessID)] = (
                int(entry.th32ParentProcessID), str(entry.szExeFile)
            )
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        if not kernel32.CloseHandle(snapshot):
            close_error = ctypes.get_last_error()
            return (
                _format_process_relationship(process_id, entries)
                + f",snapshot_close_error={close_error}"
            )
    return _format_process_relationship(process_id, entries)


def _describe_process(kernel32, process_id: int) -> str:
    """Best-effort, read-only process image, parent, and exit-state snapshot."""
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

    relationship = _snapshot_process_relationship(kernel32, process_id)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process_id)
    if not handle:
        error = ctypes.get_last_error()
        return f"{relationship},open_process_error={error}"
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
        f"{relationship},peer_process(pid={process_id},image={image!r},"
        f"exit_code={exit_status},query_handle={close_status})"
    )


def test_format_process_relationship_includes_parent_identity():
    entries = {
        17376: (14044, "python.exe"),
        14044: (900, "pytest.exe"),
    }
    diagnostic = _format_process_relationship(17376, entries)
    assert "pid=17376" in diagnostic
    assert "parent_pid=14044" in diagnostic
    assert "parent_name='pytest.exe'" in diagnostic


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE") != "1",
    reason="requires explicit opt-in on native Windows",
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
    # The fixed child opens the pipe, reads exactly eight bytes, echoes them,
    # then stays alive until the parent retires the private Job Object.
    child_code = (
        "import ctypes,sys,time\n"
        "k=ctypes.WinDLL('kernel32',use_last_error=True)\n"
        "k.CreateFileW.argtypes=[ctypes.c_wchar_p,ctypes.c_uint32,ctypes.c_uint32,"
        "ctypes.c_void_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p]\n"
        "k.CreateFileW.restype=ctypes.c_void_p\n"
        "k.ReadFile.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_uint32,"
        "ctypes.POINTER(ctypes.c_uint32),ctypes.c_void_p]\n"
        "k.ReadFile.restype=ctypes.c_int\n"
        "k.WriteFile.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_uint32,"
        "ctypes.POINTER(ctypes.c_uint32),ctypes.c_void_p]\n"
        "k.WriteFile.restype=ctypes.c_int\n"
        "k.CloseHandle.argtypes=[ctypes.c_void_p]\n"
        "k.CloseHandle.restype=ctypes.c_int\n"
        "h=k.CreateFileW(sys.argv[1],3,0,None,3,0,None)\n"
        "if h in (None,ctypes.c_void_p(-1).value):\n"
        " raise OSError(ctypes.get_last_error(),'probe CreateFileW failed')\n"
        "buf=ctypes.create_string_buffer(8); n=ctypes.c_uint32()\n"
        "if not k.ReadFile(h,buf,8,ctypes.byref(n),None):\n"
        " raise OSError(ctypes.get_last_error(),'probe ReadFile failed')\n"
        "if n.value != 8: raise RuntimeError('probe received a short payload')\n"
        "written=ctypes.c_uint32()\n"
        "if not k.WriteFile(h,buf,8,ctypes.byref(written),None):\n"
        " raise OSError(ctypes.get_last_error(),'probe WriteFile failed')\n"
        "if written.value != 8: raise RuntimeError('probe wrote a short echo')\n"
        "time.sleep(60)\n"
        "if not k.CloseHandle(h): raise OSError(ctypes.get_last_error(),'CloseHandle failed')\n"
    )
    compile(child_code, "<native endpoint probe child>", "exec")
    # Launch the base interpreter directly. On Windows, a virtual-environment
    # python.exe may be a redirector that starts the base interpreter as a
    # second process; the pipe server would then correctly report that child PID.
    # -I and -S keep the disposable client isolated from Python/site startup hooks.
    probe_executable = getattr(sys, "_base_executable", None) or sys.executable
    command_line = subprocess.list2cmdline(
        [probe_executable, "-I", "-S", "-c", child_code, pipe_name]
    )
    launch = NativeEndpointLaunchCoordinator(
        process_api=process_api,
        pipe_api=pipe_api,
        security_descriptor_api=security_api,
        token_identity_api=identity_api,
        security_descriptor_factory=build_named_pipe_security_attributes,
        pipe_name=pipe_name,
        application_name=probe_executable,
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

            stream = NativeEndpointStreamCoordinator(
                process_api=process_api, pipe_api=pipe_api
            )
            payload = b"WDS-PING"
            assert stream.write_all(
                prepared, payload, verified_peer=verified, timeout_ms=15000
            ) == len(payload)
            echoed = stream.read_exact(
                prepared, len(payload), verified_peer=verified, timeout_ms=15000
            )
            assert echoed == payload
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
