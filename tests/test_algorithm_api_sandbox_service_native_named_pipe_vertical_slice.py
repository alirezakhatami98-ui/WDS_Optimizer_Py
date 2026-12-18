"""Opt-in, non-privileged local Windows Named Pipe transport smoke test.

This test exercises one real local pipe instance and overlapped server I/O.
It deliberately does not impersonate a client, inspect tokens, install a
Service, mutate machine-wide ACLs, or execute user-supplied code.

Run only on Windows with:
  $env:WDS_RUN_WINDOWS_NAMED_PIPE_VERTICAL_SLICE = "1"
  python -m pytest -vv -s tests/test_algorithm_api_sandbox_service_native_named_pipe_vertical_slice.py
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import (
    FILE_FLAG_OVERLAPPED,
    OVERLAPPED,
    PipeIoCompletionStatus,
    PipeIoStartStatus,
    Win32NamedPipeApi,
)
from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_security import (
    RestrictivePipeDacl,
    build_named_pipe_security_attributes,
)


pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows Named Pipes"),
    pytest.mark.skipif(
        os.environ.get("WDS_RUN_WINDOWS_NAMED_PIPE_VERTICAL_SLICE") != "1",
        reason="explicit opt-in native local-pipe test",
    ),
]

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
TOKEN_QUERY = 0x0008
TOKEN_USER = 1
ERROR_INSUFFICIENT_BUFFER = 122


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class TOKEN_USER_STRUCT(ctypes.Structure):
    _fields_ = [("User", SID_AND_ATTRIBUTES)]


def _current_user_sid() -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    advapi32.OpenProcessToken.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
    ]
    advapi32.OpenProcessToken.restype = ctypes.c_int
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)
    ]
    advapi32.GetTokenInformation.restype = ctypes.c_int
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)
    ]
    advapi32.ConvertSidToStringSidW.restype = ctypes.c_int
    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken failed")
    sid_string = ctypes.c_wchar_p()
    try:
        required = ctypes.c_uint32()
        ctypes.set_last_error(0)
        advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(required))
        if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER or not required.value:
            raise OSError(ctypes.get_last_error(), "GetTokenInformation sizing failed")
        storage = ctypes.create_string_buffer(required.value)
        if not advapi32.GetTokenInformation(
            token, TOKEN_USER, storage, required.value, ctypes.byref(required)
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation failed")
        token_user = ctypes.cast(storage, ctypes.POINTER(TOKEN_USER_STRUCT)).contents
        if not advapi32.ConvertSidToStringSidW(token_user.User.Sid, ctypes.byref(sid_string)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW failed")
        return sid_string.value
    finally:
        if sid_string:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(ctypes.cast(sid_string, ctypes.c_void_p))
        kernel32.CloseHandle(token)


def _client_exchange(pipe_name: str, release_client: threading.Event, result: dict) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p
    ]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.WriteFile.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p
    ]
    kernel32.WriteFile.restype = ctypes.c_int
    kernel32.ReadFile.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p
    ]
    kernel32.ReadFile.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    handle = kernel32.CreateFileW(
        pipe_name, GENERIC_READ | GENERIC_WRITE, 0, None,
        OPEN_EXISTING, 0, None
    )
    if handle in (None, ctypes.c_void_p(-1).value):
        result["error"] = OSError(ctypes.get_last_error(), "client CreateFileW failed")
        return
    try:
        payload = b"WDS-local-pipe-probe"
        written = ctypes.c_uint32()
        source = ctypes.create_string_buffer(payload)
        if not kernel32.WriteFile(handle, source, len(payload), ctypes.byref(written), None):
            raise OSError(ctypes.get_last_error(), "client WriteFile failed")
        if written.value != len(payload):
            raise AssertionError("client write was unexpectedly partial")
        response = ctypes.create_string_buffer(128)
        received = ctypes.c_uint32()
        if not kernel32.ReadFile(handle, response, len(response), ctypes.byref(received), None):
            raise OSError(ctypes.get_last_error(), "client ReadFile failed")
        result["response"] = response.raw[:received.value]
    except BaseException as exc:
        result["error"] = exc
    finally:
        result["response_read"] = True
        release_client.wait(10.0)
        kernel32.CloseHandle(handle)


def test_native_local_pipe_overlapped_exchange_cancel_and_cleanup():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    api = Win32NamedPipeApi(kernel32, last_error=ctypes.get_last_error)
    pipe_name = rf"\\.\pipe\wds-local-probe-{uuid.uuid4().hex}"
    pipe_handle = None
    connect_event = None
    read_event = None
    write_event = None
    cancel_event = None
    client_release = threading.Event()
    client_result: dict = {}
    client_thread = None
    connected = False
    connect_pending = False
    connect_ov = None
    try:
        user_sid = _current_user_sid()
        policy = RestrictivePipeDacl(
            service_sid="S-1-5-18",
            allowed_user_sids=(user_sid,),
        )
        with build_named_pipe_security_attributes(policy) as descriptor:
            pipe_handle = api.create_named_pipe(
                pipe_name,
                open_mode=PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED,
                pipe_mode=(
                    PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT
                    | PIPE_REJECT_REMOTE_CLIENTS
                ),
                max_instances=1,
                out_buffer_size=4096,
                in_buffer_size=4096,
                default_timeout_ms=0,
                security_attributes=ctypes.addressof(descriptor.security_attributes),
            )

        connect_event = api.create_event(manual_reset=True)
        connect_ov = OVERLAPPED()
        connect_ov.hEvent = connect_event
        client_thread = threading.Thread(
            target=_client_exchange,
            args=(pipe_name, client_release, client_result),
            name="WDS-local-pipe-test-client",
            daemon=True,
        )
        client_thread.start()
        connect_status = api.connect_named_pipe(pipe_handle, connect_ov)
        if connect_status is PipeIoStartStatus.PENDING:
            connect_pending = True
            wait_result = api.wait_for_multiple_objects(
                (connect_event,), wait_all=False, timeout_ms=5000
            )
            assert wait_result == WAIT_OBJECT_0, "client connection timed out"
            completion = api.get_overlapped_result(pipe_handle, connect_ov)
            connect_pending = False
            assert completion.status is PipeIoCompletionStatus.COMPLETED
        connected = True

        read_event = api.create_event(manual_reset=True)
        read_ov = OVERLAPPED()
        read_ov.hEvent = read_event
        read_buffer = ctypes.create_string_buffer(128)
        read_start = api.read_file(pipe_handle, read_buffer, len(read_buffer), read_ov)
        if read_start.status is PipeIoStartStatus.PENDING:
            assert api.wait_for_multiple_objects(
                (read_event,), wait_all=False, timeout_ms=5000
            ) == WAIT_OBJECT_0
            read_completion = api.get_overlapped_result(pipe_handle, read_ov)
            assert read_completion.status is PipeIoCompletionStatus.COMPLETED
            read_count = read_completion.bytes_transferred
        else:
            read_count = read_start.bytes_transferred
        assert read_count == len(b"WDS-local-pipe-probe")
        assert read_buffer.raw[:read_count] == b"WDS-local-pipe-probe"

        write_event = api.create_event(manual_reset=True)
        write_ov = OVERLAPPED()
        write_ov.hEvent = write_event
        response = b"WDS-local-pipe-ack"
        write_buffer = ctypes.create_string_buffer(response)
        write_start = api.write_file(pipe_handle, write_buffer, len(response), write_ov)
        if write_start.status is PipeIoStartStatus.PENDING:
            assert api.wait_for_multiple_objects(
                (write_event,), wait_all=False, timeout_ms=5000
            ) == WAIT_OBJECT_0
            write_completion = api.get_overlapped_result(pipe_handle, write_ov)
            assert write_completion.status is PipeIoCompletionStatus.COMPLETED
            write_count = write_completion.bytes_transferred
        else:
            write_count = write_start.bytes_transferred
        assert write_count == len(response)

        assert _wait_for_flag(client_result, "response_read", 5.0)
        assert client_result.get("error") is None
        assert client_result.get("response") == response

        cancel_event = api.create_event(manual_reset=True)
        cancel_ov = OVERLAPPED()
        cancel_ov.hEvent = cancel_event
        cancel_buffer = ctypes.create_string_buffer(64)
        pending = api.read_file(pipe_handle, cancel_buffer, len(cancel_buffer), cancel_ov)
        assert pending.status is PipeIoStartStatus.PENDING
        api.cancel_io(pipe_handle, cancel_ov)
        assert api.wait_for_multiple_objects(
            (cancel_event,), wait_all=False, timeout_ms=5000
        ) == WAIT_OBJECT_0
        cancelled = api.get_overlapped_result(pipe_handle, cancel_ov)
        assert cancelled.status is PipeIoCompletionStatus.CANCELLED

        api.disconnect_named_pipe(pipe_handle)
        connected = False
    finally:
        # Resolve a pending connect before releasing the pipe handle. Never
        # close an OVERLAPPED resource while the kernel may still reference it.
        if pipe_handle is not None and connect_pending and connect_ov is not None and connect_event is not None:
            try:
                api.cancel_io(pipe_handle, connect_ov)
                if api.wait_for_multiple_objects(
                    (connect_event,), wait_all=False, timeout_ms=5000
                ) == WAIT_OBJECT_0:
                    api.get_overlapped_result(pipe_handle, connect_ov)
                    connect_pending = False
            except Exception:
                # A still-pending operation makes cleanup uncertain; do not
                # close/reuse the pipe handle or its event in that case.
                pass
        if pipe_handle is not None and connected:
            try:
                api.disconnect_named_pipe(pipe_handle)
                connected = False
            except Exception:
                pass
        if pipe_handle is not None and not connect_pending:
            api.close_handle(pipe_handle)
            pipe_handle = None
        client_release.set()
        if client_thread is not None:
            client_thread.join(10.0)
            assert not client_thread.is_alive(), "client test thread did not exit"
        if not connect_pending:
            for event_handle in (cancel_event, write_event, read_event, connect_event):
                if event_handle is not None:
                    api.close_handle(event_handle)


def _wait_for_flag(mapping: dict, key: str, timeout: float) -> bool:
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if mapping.get(key):
            return True
        time.sleep(0.01)
    return bool(mapping.get(key))
