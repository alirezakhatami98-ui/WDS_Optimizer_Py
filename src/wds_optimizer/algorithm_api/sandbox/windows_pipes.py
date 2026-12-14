"""Windows anonymous-pipe endpoints for the Host/Worker IPC transport.

The returned child handles are the only handles intended for the
PROC_THREAD_ATTRIBUTE_HANDLE_LIST. Host endpoints are non-inheritable.
This module does not launch or resume a process.
"""
from __future__ import annotations

import ctypes
import os
import sys
import uuid
from dataclasses import dataclass, field
from typing import BinaryIO

from .errors import SandboxSetupError, SandboxUnavailableError


_HANDLE_FLAG_INHERIT = 0x00000001


def _win_error(operation: str) -> SandboxSetupError:
    return SandboxSetupError(
        f"{operation} failed with Win32 error {ctypes.get_last_error()}."
    )


@dataclass
class WindowsHostPipeEndpoints:
    """Owns Host write/read streams and the two still-open child HANDLEs."""

    host_to_worker: BinaryIO
    worker_to_host: BinaryIO
    child_read_handle: int
    child_write_handle: int
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    _closed: bool = field(default=False, init=False, repr=False)
    _child_closed: bool = field(default=False, init=False, repr=False)
    _host_to_worker_closed: bool = field(default=False, init=False, repr=False)
    _worker_to_host_closed: bool = field(default=False, init=False, repr=False)
    _child_read_closed: bool = field(default=False, init=False, repr=False)
    _child_write_closed: bool = field(default=False, init=False, repr=False)

    @property
    def inherited_handles(self) -> tuple[int, int]:
        if self._closed or self._child_closed:
            raise SandboxSetupError("Child pipe handles are already closed.")
        return (self.child_read_handle, self.child_write_handle)

    def close_child_handles(self) -> None:
        """Close Host copies of child endpoints immediately after process creation."""
        if self._child_closed:
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        close = kernel32.CloseHandle
        close.argtypes = (ctypes.c_void_p,)
        close.restype = ctypes.c_int
        errors = []
        for attribute, handle in (
            ("_child_read_closed", self.child_read_handle),
            ("_child_write_closed", self.child_write_handle),
        ):
            if getattr(self, attribute):
                continue
            if not handle:
                setattr(self, attribute, True)
            elif close(ctypes.c_void_p(handle)):
                setattr(self, attribute, True)
            else:
                errors.append(_win_error("CloseHandle(child pipe)"))
        self._child_closed = (
            self._child_read_closed and self._child_write_closed
        )
        if errors:
            raise errors[0]

    def close(self) -> None:
        if self._closed:
            return
        errors = []
        for attribute, stream in (
            ("_worker_to_host_closed", self.worker_to_host),
            ("_host_to_worker_closed", self.host_to_worker),
        ):
            if getattr(self, attribute):
                continue
            try:
                stream.close()
            except OSError as exc:
                errors.append(exc)
            else:
                setattr(self, attribute, True)
        try:
            self.close_child_handles()
        except Exception as exc:
            errors.append(exc)
        self._closed = (
            self._worker_to_host_closed
            and self._host_to_worker_closed
            and self._child_closed
        )
        if errors:
            raise SandboxSetupError("Failed to close Host/Worker pipe endpoints.") from errors[0]


def create_windows_host_pipe_endpoints() -> WindowsHostPipeEndpoints:
    """Create two anonymous pipes with exactly two inheritable child endpoints.

    Host->Worker: child owns the read endpoint; Host owns the write endpoint.
    Worker->Host: Host owns the read endpoint; child owns the write endpoint.
    The two Host endpoints have inheritance explicitly disabled before return.
    """
    if sys.platform != "win32":
        raise SandboxUnavailableError("Native anonymous pipes require Windows.")
    from ctypes import wintypes
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_pipe = kernel32.CreatePipe
    create_pipe.argtypes = (
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    create_pipe.restype = wintypes.BOOL
    set_info = kernel32.SetHandleInformation
    set_info.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    set_info.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    security = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    # Host->Worker pipe
    h2w_read = wintypes.HANDLE()
    h2w_write = wintypes.HANDLE()
    # Worker->Host pipe
    w2h_read = wintypes.HANDLE()
    w2h_write = wintypes.HANDLE()
    created: list[int] = []
    host_fds: list[int] = []
    host_streams: list[BinaryIO] = []
    try:
        if not create_pipe(ctypes.byref(h2w_read), ctypes.byref(h2w_write),
                           ctypes.byref(security), 0):
            raise _win_error("CreatePipe(Host-to-Worker)")
        created.extend((int(h2w_read.value), int(h2w_write.value)))
        if not create_pipe(ctypes.byref(w2h_read), ctypes.byref(w2h_write),
                           ctypes.byref(security), 0):
            raise _win_error("CreatePipe(Worker-to-Host)")
        created.extend((int(w2h_read.value), int(w2h_write.value)))

        # Only the child-facing endpoints remain inheritable.
        for handle in (h2w_write.value, w2h_read.value):
            if not set_info(handle, _HANDLE_FLAG_INHERIT, 0):
                raise _win_error("SetHandleInformation(clear inherit)")

        host_write_fd = msvcrt.open_osfhandle(int(h2w_write.value), os.O_BINARY)
        created.remove(int(h2w_write.value))
        host_fds.append(host_write_fd)
        host_read_fd = msvcrt.open_osfhandle(int(w2h_read.value), os.O_BINARY)
        created.remove(int(w2h_read.value))
        host_fds.append(host_read_fd)

        host_to_worker = os.fdopen(host_write_fd, "wb", buffering=0)
        host_fds.remove(host_write_fd)
        host_streams.append(host_to_worker)
        worker_to_host = os.fdopen(host_read_fd, "rb", buffering=0)
        host_fds.remove(host_read_fd)
        host_streams.append(worker_to_host)

        return WindowsHostPipeEndpoints(
            host_to_worker=host_to_worker,
            worker_to_host=worker_to_host,
            child_read_handle=int(h2w_read.value),
            child_write_handle=int(w2h_write.value),
        )
    except Exception:
        for stream in host_streams:
            try:
                stream.close()
            except OSError:
                pass
        for fd in host_fds:
            try:
                os.close(fd)
            except OSError:
                pass
        for handle in created:
            close_handle(ctypes.c_void_p(handle))
        raise
