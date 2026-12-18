"""Opt-in Native Windows probe for a correlated READY/STOP/STOPPED exchange.

Run only on Windows:
  $env:WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE = "1"
  python -m pytest -vv -s tests/test_algorithm_api_sandbox_service_native_endpoint_connection_probe.py

This starts one fixed Python child in a private KILL_ON_JOB_CLOSE Job, connects
it to one local first-instance pipe, verifies the server-reported peer PID
against the exact CreateProcessW PID, and exchanges three fixed-size correlated
control frames through bounded overlapped stream I/O. The control exchange is
probe-only; it does not authenticate a client, authorize a user, install a
Service, or execute user code.
"""
from __future__ import annotations

import ctypes
import os
import re
import secrets
import struct
import subprocess
import sys
import textwrap
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_connection_coordinator import (
    NativeEndpointConnectionCoordinator,
)
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_orchestrator import (
    NativeEndpointOrchestrator,
)
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_launch_coordinator import (
    NativeEndpointLaunchCoordinator,
)
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_stream_coordinator import (
    NativeEndpointStreamCoordinator,
    NativeEndpointStreamError,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import (
    Win32NamedPipeApi,
    Win32NamedPipeApiError,
)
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

_PROBE_MAGIC = b"WDSP"
_PROBE_VERSION = 1
_PROBE_FRAME = struct.Struct("!4sBBH16sQ")
_PROBE_MESSAGES = {"READY": (1, 1), "STOP": (2, 2), "STOPPED": (3, 3)}


def _encode_probe_frame(message_type: str, correlation_id: bytes) -> bytes:
    if message_type not in _PROBE_MESSAGES:
        raise ValueError("Unknown probe message type.")
    if not isinstance(correlation_id, bytes) or len(correlation_id) != 16:
        raise ValueError("correlation_id must be exactly 16 bytes.")
    kind, sequence = _PROBE_MESSAGES[message_type]
    return _PROBE_FRAME.pack(
        _PROBE_MAGIC, _PROBE_VERSION, kind, 0, correlation_id, sequence
    )


def _validate_probe_frame(
    frame: bytes, *, expected_type: str, correlation_id: bytes
) -> None:
    if expected_type not in _PROBE_MESSAGES:
        raise ValueError("Unknown expected probe message type.")
    if not isinstance(correlation_id, bytes) or len(correlation_id) != 16:
        raise ValueError("correlation_id must be exactly 16 bytes.")
    if not isinstance(frame, bytes) or len(frame) != _PROBE_FRAME.size:
        raise ValueError("Probe frame has an invalid fixed length.")
    magic, version, kind, reserved, received_id, sequence = _PROBE_FRAME.unpack(frame)
    expected_kind, expected_sequence = _PROBE_MESSAGES[expected_type]
    if (
        magic != _PROBE_MAGIC or version != _PROBE_VERSION
        or kind != expected_kind or reserved != 0
        or received_id != correlation_id or sequence != expected_sequence
    ):
        raise ValueError("Probe frame failed strict type/version/correlation validation.")


def test_probe_control_frames_validate_type_sequence_and_correlation():
    correlation_id = bytes(range(16))
    for message_type in ("READY", "STOP", "STOPPED"):
        frame = _encode_probe_frame(message_type, correlation_id)
        assert len(frame) == _PROBE_FRAME.size == 32
        _validate_probe_frame(
            frame, expected_type=message_type, correlation_id=correlation_id
        )


def test_probe_control_frames_reject_wrong_type_sequence_and_correlation():
    correlation_id = bytes(range(16))
    ready = _encode_probe_frame("READY", correlation_id)
    with pytest.raises(ValueError, match="strict"):
        _validate_probe_frame(ready, expected_type="STOP", correlation_id=correlation_id)
    with pytest.raises(ValueError, match="strict"):
        _validate_probe_frame(ready, expected_type="READY", correlation_id=b"x" * 16)
    with pytest.raises(ValueError, match="fixed length"):
        _validate_probe_frame(ready + b"!", expected_type="READY", correlation_id=correlation_id)
    reserved = bytearray(ready)
    reserved[6] = 1
    with pytest.raises(ValueError, match="strict"):
        _validate_probe_frame(bytes(reserved), expected_type="READY", correlation_id=correlation_id)
    bad_magic = bytearray(ready)
    bad_magic[0] ^= 1
    with pytest.raises(ValueError, match="strict"):
        _validate_probe_frame(bytes(bad_magic), expected_type="READY", correlation_id=correlation_id)
    bad_version = bytearray(ready)
    bad_version[4] = 2
    with pytest.raises(ValueError, match="strict"):
        _validate_probe_frame(bytes(bad_version), expected_type="READY", correlation_id=correlation_id)
    bad_sequence = bytearray(ready)
    bad_sequence[-1] = 2
    with pytest.raises(ValueError, match="strict"):
        _validate_probe_frame(bytes(bad_sequence), expected_type="READY", correlation_id=correlation_id)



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


@pytest.mark.parametrize(
    "behavior",
    [
        "valid-control-flow",
        "orchestrator-valid-control-flow",
        "reject-wrong-correlation",
        "peer-disconnect-before-ready",
        "child-exit-before-ready",
    ],
)
@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_NATIVE_ENDPOINT_CONNECTION_PROBE") != "1",
    reason="requires explicit opt-in on native Windows",
)
def test_native_child_connects_and_server_verifies_exact_process_pid(behavior):
    malformed_ready = behavior == "reject-wrong-correlation"
    use_orchestrator = behavior == "orchestrator-valid-control-flow"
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
    correlation_id = secrets.token_bytes(16)
    # The fixed child sends READY, accepts only the matching STOP frame, then
    # sends STOPPED. It remains idle afterward for parent-controlled Job cleanup.
    child_code = textwrap.dedent(
        """
        import ctypes, struct, sys, time

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                  ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                  ctypes.c_void_p]
        k.CreateFileW.restype = ctypes.c_void_p
        k.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                               ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        k.ReadFile.restype = ctypes.c_int
        k.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        k.WriteFile.restype = ctypes.c_int
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        k.CloseHandle.restype = ctypes.c_int

        def read_exact(handle, size):
            output = bytearray()
            while len(output) < size:
                buffer = ctypes.create_string_buffer(size - len(output))
                count = ctypes.c_uint32()
                if not k.ReadFile(handle, buffer, len(buffer), ctypes.byref(count), None):
                    raise OSError(ctypes.get_last_error(), "probe ReadFile failed")
                if count.value == 0 or count.value > len(buffer):
                    raise RuntimeError("probe received an invalid/empty read")
                output.extend(buffer.raw[:count.value])
            return bytes(output)

        def write_all(handle, payload):
            offset = 0
            while offset < len(payload):
                chunk = payload[offset:]
                buffer = ctypes.create_string_buffer(chunk, len(chunk))
                count = ctypes.c_uint32()
                if not k.WriteFile(handle, buffer, len(chunk), ctypes.byref(count), None):
                    raise OSError(ctypes.get_last_error(), "probe WriteFile failed")
                if count.value == 0 or count.value > len(chunk):
                    raise RuntimeError("probe produced an invalid/empty write")
                offset += count.value

        correlation_id = bytes.fromhex(sys.argv[2])
        if len(correlation_id) != 16:
            raise RuntimeError("probe correlation ID must be 16 bytes")
        behavior = sys.argv[3]
        malformed_ready = behavior == "malformed"
        wire_correlation_id = (
            bytes([correlation_id[0] ^ 1]) + correlation_id[1:]
            if malformed_ready else correlation_id
        )
        h = k.CreateFileW(sys.argv[1], 3, 0, None, 3, 0, None)
        if h in (None, ctypes.c_void_p(-1).value):
            raise OSError(ctypes.get_last_error(), "probe CreateFileW failed")
        if behavior in ("disconnect", "exit"):
            # Wait for the parent to verify this exact peer before closing the pipe.
            if read_exact(h, 1) != b"X":
                raise RuntimeError("probe lifecycle release byte was invalid")
            if not k.CloseHandle(h):
                raise OSError(ctypes.get_last_error(), "probe lifecycle CloseHandle failed")
            if behavior == "disconnect":
                time.sleep(60)
                raise SystemExit(0)
            raise SystemExit(0)

        def frame(kind, sequence):
            return struct.pack("!4sBBH16sQ", b"WDSP", 1, kind, 0,
                               wire_correlation_id, sequence)

        def require_frame(payload, kind, sequence):
            if struct.unpack("!4sBBH16sQ", payload) != (
                b"WDSP", 1, kind, 0, correlation_id, sequence
            ):
                raise RuntimeError("probe received an invalid control frame")

        write_all(h, frame(1, 1))              # READY
        require_frame(read_exact(h, 32), 2, 2)  # STOP
        write_all(h, frame(3, 3))              # STOPPED
        time.sleep(60)
        if not k.CloseHandle(h):
            raise OSError(ctypes.get_last_error(), "probe CloseHandle failed")
        """
    )
    compile(child_code, "<native endpoint probe child>", "exec")
    # Launch the base interpreter directly. On Windows, a virtual-environment
    # python.exe may be a redirector that starts the base interpreter as a
    # second process; the pipe server would then correctly report that child PID.
    # -I and -S keep the disposable client isolated from Python/site startup hooks.
    probe_executable = getattr(sys, "_base_executable", None) or sys.executable
    command_line = subprocess.list2cmdline(
        [
            probe_executable, "-I", "-S", "-c", child_code, pipe_name,
            correlation_id.hex(),
            (
                "malformed" if malformed_ready
                else "disconnect" if behavior == "peer-disconnect-before-ready"
                else "exit" if behavior == "child-exit-before-ready"
                else "normal"
            ),
        ]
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

    orchestrator = (
        NativeEndpointOrchestrator(
            launch_coordinator=launch,
            connection_coordinator=NativeEndpointConnectionCoordinator(
                process_api=process_api, pipe_api=pipe_api
            ),
            stream_coordinator=NativeEndpointStreamCoordinator(
                process_api=process_api, pipe_api=pipe_api
            ),
        )
        if use_orchestrator else None
    )
    prepared = orchestrator.prepare() if orchestrator is not None else launch.prepare()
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
            verified = (
                orchestrator.connect_and_verify(timeout_ms=15000)
                if orchestrator is not None
                else connection.connect_and_verify(prepared, timeout_ms=15000)
            )
            assert verified.process_id == prepared.process_id

            stream = NativeEndpointStreamCoordinator(
                process_api=process_api, pipe_api=pipe_api
            )

            def write_probe(payload: bytes) -> int:
                if orchestrator is not None:
                    return orchestrator.write_all(payload, timeout_ms=15000)
                return stream.write_all(
                    prepared, payload, verified_peer=verified, timeout_ms=15000
                )

            def read_probe(size: int) -> bytes:
                if orchestrator is not None:
                    return orchestrator.read_exact(size, timeout_ms=15000)
                return stream.read_exact(
                    prepared, size, verified_peer=verified, timeout_ms=15000
                )
            if behavior in (
                "peer-disconnect-before-ready",
                "child-exit-before-ready",
            ):
                # Release the already-verified peer to close its pipe handle.
                assert write_probe(b"X") == 1
                with pytest.raises(
                    (NativeEndpointStreamError, Win32NamedPipeApiError)
                ) as lifecycle_error:
                    read_probe(_PROBE_FRAME.size)
                if isinstance(lifecycle_error.value, Win32NamedPipeApiError):
                    assert lifecycle_error.value.error_code in (109, 232, 233)
                else:
                    message = str(lifecycle_error.value)
                    assert "EOF" in message or "Child exited" in message
                if behavior == "peer-disconnect-before-ready":
                    # Pipe closure is distinct from process exit.
                    assert process_api.wait_for_single_object(
                        prepared.process_handle, 0
                    ) == 0x00000102  # WAIT_TIMEOUT
                else:
                    # The fixed child closes the pipe and exits immediately.
                    assert process_api.wait_for_single_object(
                        prepared.process_handle, 5000
                    ) == 0x00000000  # WAIT_OBJECT_0
                return

            ready = read_probe(_PROBE_FRAME.size)
            if malformed_ready:
                with pytest.raises(ValueError, match="strict"):
                    _validate_probe_frame(
                        ready, expected_type="READY", correlation_id=correlation_id
                    )
                # The peer remains alive and waiting for STOP; rejection must
                # happen before any control response is sent.
                assert process_api.wait_for_single_object(
                    prepared.process_handle, 0
                ) == 0x00000102  # WAIT_TIMEOUT
                return

            _validate_probe_frame(
                ready, expected_type="READY", correlation_id=correlation_id
            )
            stop = _encode_probe_frame("STOP", correlation_id)
            assert write_probe(stop) == len(stop)
            stopped = read_probe(_PROBE_FRAME.size)
            _validate_probe_frame(
                stopped, expected_type="STOPPED", correlation_id=correlation_id
            )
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
        if orchestrator is not None:
            if orchestrator.state.value in {"PREPARED", "PEER_VERIFIED", "RETIRING"}:
                orchestrator.close()
        else:
            prepared.close()
