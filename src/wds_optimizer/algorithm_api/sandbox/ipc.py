"""Windows anonymous-pipe IPC endpoint helpers for the trusted Worker bootstrap.

Only inherited anonymous-pipe handles are accepted. This module does not
launch processes, execute plugins, or provide a security-sandbox claim.
"""
from __future__ import annotations

import os
import struct
import sys
import math
import time
from dataclasses import dataclass
from typing import BinaryIO

from .errors import SandboxIpcReadTimeout, SandboxProtocolError, SandboxUnavailableError
from .protocol import (
    encode_run_preamble, normalize_run_id, read_run_preamble,
    read_message_frame, write_message_frame,
)

DEFAULT_MAX_FRAME_BYTES = 1024 * 1024
_FILE_TYPE_PIPE = 0x0003
_HANDLE_FLAG_INHERIT = 0x00000001
_MAX_HANDLE_VALUE = min(sys.maxsize, (1 << (8 * struct.calcsize("P"))) - 1)


def parse_inherited_handle(value: str) -> int:
    """Parse a decimal Windows HANDLE value without accepting lossy forms."""
    if not isinstance(value, str) or not value or not value.isascii() or not value.isdecimal():
        raise SandboxProtocolError("Inherited pipe handle must be a decimal integer.")
    handle = int(value, 10)
    if handle <= 0 or handle > _MAX_HANDLE_VALUE or str(handle) != value:
        raise SandboxProtocolError("Inherited pipe handle is outside the canonical native handle range.")
    return handle


def _validate_pipe_handle(handle: int) -> None:
    if sys.platform != "win32":
        raise SandboxUnavailableError("Inherited Windows pipe handles require Windows.")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_file_type = kernel32.GetFileType
    get_file_type.argtypes = (wintypes.HANDLE,)
    get_file_type.restype = wintypes.DWORD
    get_handle_info = kernel32.GetHandleInformation
    get_handle_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    get_handle_info.restype = wintypes.BOOL

    native = wintypes.HANDLE(handle)
    if get_file_type(native) != _FILE_TYPE_PIPE:
        raise SandboxProtocolError("Inherited IPC handle is not a pipe.")
    flags = wintypes.DWORD()
    if not get_handle_info(native, ctypes.byref(flags)):
        raise SandboxProtocolError("Inherited IPC handle is invalid or unavailable.")
    if not flags.value & _HANDLE_FLAG_INHERIT:
        raise SandboxProtocolError("Inherited IPC handle is not marked inheritable.")


@dataclass
class WorkerPipeEndpoints:
    """Owns the Worker read/write streams created from inherited HANDLEs."""

    reader: BinaryIO
    writer: BinaryIO
    _closed: bool = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        errors = []
        for stream in (self.writer, self.reader):
            try:
                stream.close()
            except OSError as exc:
                errors.append(exc)
        if errors:
            raise SandboxProtocolError("Failed to close one or more Worker IPC pipe handles.") from errors[0]


def open_inherited_worker_pipes(read_handle: int, write_handle: int) -> WorkerPipeEndpoints:
    """Validate and take ownership of the two distinct inherited pipe handles.

    read_handle is Host->Worker; write_handle is Worker->Host. The OS validates
    that both are pipe handles. The directional handshake validates actual
    endpoint behavior before any application protocol is accepted.
    """
    if isinstance(read_handle, bool) or isinstance(write_handle, bool):
        raise SandboxProtocolError("IPC handles must be native integer values.")
    if not isinstance(read_handle, int) or not isinstance(write_handle, int):
        raise SandboxProtocolError("IPC handles must be native integer values.")
    if read_handle <= 0 or write_handle <= 0 or read_handle == write_handle:
        raise SandboxProtocolError("IPC handles must be distinct, non-zero values.")
    _validate_pipe_handle(read_handle)
    _validate_pipe_handle(write_handle)

    if sys.platform != "win32":
        raise SandboxUnavailableError("Worker inherited-pipe transport is Windows-only.")
    import msvcrt

    read_fd = write_fd = None
    reader = writer = None
    try:
        read_fd = msvcrt.open_osfhandle(read_handle, os.O_BINARY)
        read_handle = 0  # ownership transferred to the CRT descriptor
        write_fd = msvcrt.open_osfhandle(write_handle, os.O_BINARY)
        write_handle = 0
        reader = os.fdopen(read_fd, "rb", buffering=0)
        read_fd = None
        writer = os.fdopen(write_fd, "wb", buffering=0)
        write_fd = None
        return WorkerPipeEndpoints(reader=reader, writer=writer)
    except Exception:
        for stream in (writer, reader):
            if stream is not None:
                stream.close()
        for fd in (write_fd, read_fd):
            if fd is not None:
                os.close(fd)
        # Handles not yet transferred remain owned by the caller/bootstrap.
        raise


def worker_handshake(
    endpoints: WorkerPipeEndpoints,
    *,
    run_id: str,
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
) -> tuple[str, str]:
    """Validate the run preamble and return the hello/ready message IDs."""
    expected_run_id = normalize_run_id(run_id)
    if read_run_preamble(endpoints.reader) != expected_run_id:
        raise SandboxProtocolError("Worker IPC preamble run ID mismatch.")

    import uuid

    hello_id = str(uuid.uuid4())
    write_message_frame(
        endpoints.writer, run_id=expected_run_id, sequence=1,
        message_id=hello_id, correlation_id=None, message_type="hello",
        payload={"role": "worker", "bootstrap_version": 1},
        max_frame_bytes=max_frame_bytes,
    )
    ready = read_message_frame(
        endpoints.reader, run_id=expected_run_id,
        expected_direction="host_to_worker", expected_sequence=1,
        max_frame_bytes=max_frame_bytes,
    )
    if ready["type"] != "ready" or ready["correlation_id"] != hello_id:
        raise SandboxProtocolError("Host IPC ready response was invalid.")
    return hello_id, ready["message_id"]


def _read_frame_with_timeout(
    reader: BinaryIO,
    *,
    run_id: str,
    expected_direction: str,
    expected_sequence: int,
    max_frame_bytes: int,
    timeout_seconds: float,
) -> dict:
    """Wait for a complete bounded envelope on a Windows anonymous pipe."""
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise ValueError("timeout_seconds must be a finite positive number.")

    def read_validated():
        return read_message_frame(
            reader, run_id=run_id, expected_direction=expected_direction,
            expected_sequence=expected_sequence, max_frame_bytes=max_frame_bytes,
        )

    if sys.platform != "win32":
        return read_validated()

    import ctypes
    import msvcrt
    from ctypes import wintypes

    try:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(reader.fileno()))
    except (AttributeError, OSError, ValueError):
        return read_validated()

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    peek = kernel32.PeekNamedPipe
    peek.argtypes = (
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    )
    peek.restype = wintypes.BOOL
    deadline = time.monotonic() + float(timeout_seconds)
    while True:
        available = wintypes.DWORD()
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            error = ctypes.get_last_error()
            raise SandboxProtocolError(
                f"Worker IPC pipe closed or PeekNamedPipe failed (Win32 error {error})."
            )
        if available.value >= 4:
            header = ctypes.create_string_buffer(4)
            read_count = wintypes.DWORD()
            total_available = wintypes.DWORD()
            if not peek(
                handle, header, 4, ctypes.byref(read_count),
                ctypes.byref(total_available), None,
            ):
                error = ctypes.get_last_error()
                raise SandboxProtocolError(
                    f"Worker IPC pipe peek failed (Win32 error {error})."
                )
            if read_count.value == 4:
                (frame_size,) = struct.unpack("!I", header.raw)
                if frame_size == 0 or frame_size > max_frame_bytes:
                    raise SandboxProtocolError(
                        f"IPC frame size {frame_size} is outside the allowed range 1..{max_frame_bytes}."
                    )
                if total_available.value >= 4 + frame_size:
                    return read_validated()
        if time.monotonic() >= deadline:
            raise SandboxIpcReadTimeout(
                f"Worker IPC read poll expired after {timeout_seconds:g} seconds."
            )
        time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))


def host_handshake(
    reader: BinaryIO,
    writer: BinaryIO,
    *,
    run_id: str,
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
    timeout_seconds: float = 10.0,
) -> tuple[str, str]:
    """Send the run preamble and return the accepted hello/ready message IDs."""
    normalized_run_id = normalize_run_id(run_id)
    preamble = encode_run_preamble(normalized_run_id)
    view = memoryview(preamble)
    written = 0
    while written < len(view):
        count = writer.write(view[written:])
        if count is None or count <= 0:
            raise SandboxProtocolError("IPC stream failed to accept the complete run preamble.")
        written += count
    flush = getattr(writer, "flush", None)
    if callable(flush):
        flush()

    hello = _read_frame_with_timeout(
        reader, run_id=normalized_run_id,
        expected_direction="worker_to_host", expected_sequence=1,
        max_frame_bytes=max_frame_bytes, timeout_seconds=timeout_seconds,
    )
    if hello["type"] != "hello" or hello["correlation_id"] is not None:
        raise SandboxProtocolError("Worker IPC hello message was invalid.")

    import uuid

    ready_id = str(uuid.uuid4())
    write_message_frame(
        writer, run_id=normalized_run_id, sequence=1,
        message_id=ready_id, correlation_id=hello["message_id"],
        message_type="ready", payload={"role": "host"},
        max_frame_bytes=max_frame_bytes,
    )
    return hello["message_id"], ready_id
