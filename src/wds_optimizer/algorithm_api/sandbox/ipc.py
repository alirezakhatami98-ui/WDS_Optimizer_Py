"""Windows anonymous-pipe IPC endpoint helpers for the trusted Worker bootstrap.

Only inherited anonymous-pipe handles are accepted. This module does not
launch processes, execute plugins, or provide a security-sandbox claim.
"""
from __future__ import annotations

import os
import struct
import sys
from dataclasses import dataclass
from typing import BinaryIO

from .errors import SandboxProtocolError, SandboxUnavailableError
from .protocol import read_frame, write_frame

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
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
) -> None:
    """Perform the fixed directional hello/ready exchange; no plugin dispatch."""
    message = read_frame(endpoints.reader, max_frame_bytes=max_frame_bytes)
    if message["message_type"] != "hello" or message["payload"] != {
        "protocol_version": 1,
        "role": "host",
    }:
        raise SandboxProtocolError("Host-to-Worker IPC handshake was invalid.")
    write_frame(
        endpoints.writer,
        "ready",
        {"protocol_version": 1, "role": "worker"},
        max_frame_bytes=max_frame_bytes,
    )



def host_handshake(
    reader: BinaryIO,
    writer: BinaryIO,
    *,
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
) -> None:
    """Send the fixed Host hello and validate the Worker ready response."""
    write_frame(
        writer,
        "hello",
        {"protocol_version": 1, "role": "host"},
        max_frame_bytes=max_frame_bytes,
    )
    message = read_frame(reader, max_frame_bytes=max_frame_bytes)
    if message["message_type"] != "ready" or message["payload"] != {
        "protocol_version": 1,
        "role": "worker",
    }:
        raise SandboxProtocolError("Worker IPC handshake response was invalid.")
