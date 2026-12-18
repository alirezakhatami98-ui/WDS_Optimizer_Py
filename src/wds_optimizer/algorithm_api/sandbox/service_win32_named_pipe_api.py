"""Narrow, owner-thread-bound Win32 Named Pipe API adapter.

The adapter configures explicit ctypes signatures but never loads a DLL,
creates a pipe, or performs I/O during construction. A caller must inject the
Win32 API object and instantiate/use this adapter on the dedicated owner OS
thread. This module is an adapter foundation, not a native server.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from enum import Enum
import threading
from typing import Any


DWORD = ctypes.c_uint32
BOOL = ctypes.c_int
HANDLE = ctypes.c_void_p
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
HANDLE_FLAG_INHERIT = 0x00000001
PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008

ERROR_IO_PENDING = 997
ERROR_PIPE_CONNECTED = 535
ERROR_IO_INCOMPLETE = 996
ERROR_OPERATION_ABORTED = 995
ERROR_BROKEN_PIPE = 109
ERROR_NO_DATA = 232
ERROR_PIPE_NOT_CONNECTED = 233
ERROR_NOT_FOUND = 1168
WAIT_FAILED = 0xFFFFFFFF
_MAX_DWORD = 0xFFFFFFFF


class Win32NamedPipeApiError(OSError):
    """Stable Win32 adapter error retaining the captured last-error code."""

    def __init__(self, operation: str, error_code: int) -> None:
        self.operation = operation
        self.error_code = error_code
        super().__init__(f"{operation} failed with Win32 error {error_code}.")


class PipeIoStartStatus(str, Enum):
    COMPLETED = "COMPLETED"
    PENDING = "PENDING"


class PipeIoCompletionStatus(str, Enum):
    COMPLETED = "COMPLETED"
    PENDING = "PENDING"
    CANCELLED = "CANCELLED"
    TERMINAL_ERROR = "TERMINAL_ERROR"


@dataclass(frozen=True, slots=True)
class PipeIoCompletion:
    status: PipeIoCompletionStatus
    bytes_transferred: int | None
    error_code: int | None = None


@dataclass(frozen=True, slots=True)
class PipeIoStartResult:
    status: PipeIoStartStatus
    bytes_transferred: int | None


class OVERLAPPED(ctypes.Structure):
    """Windows OVERLAPPED layout (pointer-sized fields and event handle)."""

    class _OffsetUnion(ctypes.Union):
        _fields_ = [
            ("Offset", ctypes.c_uint32),
            ("OffsetHigh", ctypes.c_uint32),
            ("Pointer", ctypes.c_void_p),
        ]

    _anonymous_ = ("_offset_union",)
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("_offset_union", _OffsetUnion),
        ("hEvent", ctypes.c_void_p),
    ]


def _configure_prototypes(kernel32: object) -> None:
    signatures = {
        "GetHandleInformation": ([HANDLE, ctypes.POINTER(DWORD)], BOOL),
        "GetNamedPipeClientProcessId": ([HANDLE, ctypes.POINTER(DWORD)], BOOL),
        "CreateNamedPipeW": (
            [ctypes.c_wchar_p, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, HANDLE],
            HANDLE,
        ),
        "ConnectNamedPipe": ([HANDLE, ctypes.POINTER(OVERLAPPED)], BOOL),
        "ReadFile": (
            [HANDLE, ctypes.c_void_p, DWORD, ctypes.POINTER(DWORD), ctypes.POINTER(OVERLAPPED)],
            BOOL,
        ),
        "WriteFile": (
            [HANDLE, ctypes.c_void_p, DWORD, ctypes.POINTER(DWORD), ctypes.POINTER(OVERLAPPED)],
            BOOL,
        ),
        "GetOverlappedResult": (
            [HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(DWORD), BOOL],
            BOOL,
        ),
        "CancelIoEx": ([HANDLE, ctypes.POINTER(OVERLAPPED)], BOOL),
        "DisconnectNamedPipe": ([HANDLE], BOOL),
        "CloseHandle": ([HANDLE], BOOL),
        "CreateEventW": ([HANDLE, BOOL, BOOL, ctypes.c_wchar_p], HANDLE),
        "SetEvent": ([HANDLE], BOOL),
        "WaitForMultipleObjects": (
            [DWORD, ctypes.POINTER(HANDLE), BOOL, DWORD],
            DWORD,
        ),
    }
    for name, (argtypes, restype) in signatures.items():
        function = getattr(kernel32, name, None)
        if function is None:
            raise TypeError(f"Injected Win32 API is missing {name}.")
        function.argtypes = argtypes
        function.restype = restype


def _uint32(value: int, label: str, *, allow_zero: bool = True) -> int:
    if type(value) is not int or not 0 <= value <= _MAX_DWORD:
        raise ValueError(f"{label} must be an unsigned 32-bit integer.")
    if not allow_zero and value == 0:
        raise ValueError(f"{label} must be greater than zero.")
    return value


def _handle_value(value: Any, label: str) -> int:
    if isinstance(value, ctypes.c_void_p):
        value = value.value
    if type(value) is not int or value in (0, INVALID_HANDLE_VALUE):
        raise ValueError(f"{label} is not a valid handle.")
    return value


class Win32NamedPipeApi:
    """Injected Win32 API adapter bound to the constructing native thread.

    Construction configures function prototypes only. No native operation is
    invoked until an explicit method is called. No DLL loader is provided.
    """

    def __init__(self, kernel32: object, *, last_error: Any) -> None:
        if not callable(last_error):
            raise TypeError("last_error must be callable.")
        _configure_prototypes(kernel32)
        self._kernel32 = kernel32
        self._last_error = last_error
        self._owner_thread_id = threading.get_native_id()

    @property
    def owner_thread_id(self) -> int:
        return self._owner_thread_id

    def _assert_owner_thread(self) -> None:
        if threading.get_native_id() != self._owner_thread_id:
            raise RuntimeError("Win32 Named Pipe API called outside its owner OS thread.")

    def _failure(self, operation: str) -> Win32NamedPipeApiError:
        # Capture immediately after the failed Win32 call; do not make another
        # Win32 call between the operation and this callback.
        return Win32NamedPipeApiError(operation, int(self._last_error()))

    def is_handle_inheritable(self, handle_value: int) -> bool:
        """Read HANDLE_FLAG_INHERIT from a live handle; do not infer it from creation flags."""
        self._assert_owner_thread()
        handle = _handle_value(handle_value, "handle")
        flags = DWORD()
        if not self._kernel32.GetHandleInformation(handle, ctypes.byref(flags)):
            raise self._failure("GetHandleInformation")
        return bool(flags.value & HANDLE_FLAG_INHERIT)

    def get_named_pipe_client_process_id(self, pipe_handle: int) -> int:
        """Return the PID reported by the server-side pipe instance."""
        self._assert_owner_thread()
        handle = _handle_value(pipe_handle, "pipe_handle")
        process_id = DWORD()
        if not self._kernel32.GetNamedPipeClientProcessId(
            handle, ctypes.byref(process_id)
        ):
            raise self._failure("GetNamedPipeClientProcessId")
        if process_id.value == 0:
            raise RuntimeError("GetNamedPipeClientProcessId returned an invalid zero PID.")
        return int(process_id.value)


    def create_local_duplex_server(
        self, name: str, *, security_attributes: int,
        out_buffer_size: int = 4096, in_buffer_size: int = 4096,
    ) -> int:
        """Create one overlapped, first-instance, local-only duplex server.

        The caller owns the SECURITY_ATTRIBUTES/descriptor storage and must
        keep it alive for this synchronous call. The returned pipe handle is
        verified non-inheritable before it is exposed to the caller.
        """
        self._assert_owner_thread()
        prefix = "\\\\.\\pipe\\"
        if not isinstance(name, str) or not name.startswith(prefix):
            raise ValueError("name must be under the local named-pipe namespace.")
        leaf = name[len(prefix):]
        if not leaf or "\\" in leaf or "/" in leaf or "\x00" in name:
            raise ValueError("name must contain one non-empty local pipe name.")
        handle = self.create_named_pipe(
            name,
            open_mode=PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE | FILE_FLAG_OVERLAPPED,
            pipe_mode=PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
            max_instances=1,
            out_buffer_size=_uint32(out_buffer_size, "out_buffer_size"),
            in_buffer_size=_uint32(in_buffer_size, "in_buffer_size"),
            default_timeout_ms=0,
            security_attributes=security_attributes,
        )
        try:
            if self.is_handle_inheritable(handle):
                raise RuntimeError("New Named Pipe server handle is unexpectedly inheritable.")
        except BaseException as primary_error:
            try:
                self.close_handle(handle)
            except BaseException as cleanup_error:
                raise primary_error from cleanup_error
            raise
        return handle

    def create_named_pipe(
        self, name: str, *, open_mode: int, pipe_mode: int,
        max_instances: int, out_buffer_size: int, in_buffer_size: int,
        default_timeout_ms: int, security_attributes: int | None = None,
    ) -> int:
        self._assert_owner_thread()
        if not isinstance(name, str) or not name or "\x00" in name:
            raise ValueError("Pipe name must be a non-empty NUL-free string.")
        open_mode = _uint32(open_mode, "open_mode")
        if not open_mode & FILE_FLAG_OVERLAPPED:
            raise ValueError("open_mode must include FILE_FLAG_OVERLAPPED.")
        if security_attributes is None:
            raise ValueError("An explicit SECURITY_ATTRIBUTES pointer is required.")
        security_attributes = _handle_value(security_attributes, "security_attributes")
        max_instances = _uint32(max_instances, "max_instances", allow_zero=False)
        if max_instances > 255:
            raise ValueError("max_instances cannot exceed the Win32 limit of 255.")
        values = (
            open_mode,
            _uint32(pipe_mode, "pipe_mode"),
            max_instances,
            _uint32(out_buffer_size, "out_buffer_size"),
            _uint32(in_buffer_size, "in_buffer_size"),
            _uint32(default_timeout_ms, "default_timeout_ms"),
        )
        result = self._kernel32.CreateNamedPipeW(
            name, *values, security_attributes
        )
        handle = result.value if isinstance(result, ctypes.c_void_p) else result
        if handle in (None, 0, INVALID_HANDLE_VALUE):
            raise self._failure("CreateNamedPipeW")
        return int(handle)

    def connect_named_pipe(self, pipe_handle: int, overlapped: OVERLAPPED) -> PipeIoStartStatus:
        self._assert_owner_thread()
        handle = _handle_value(pipe_handle, "pipe_handle")
        if not isinstance(overlapped, OVERLAPPED):
            raise TypeError("overlapped must be an OVERLAPPED instance.")
        if self._kernel32.ConnectNamedPipe(handle, ctypes.byref(overlapped)):
            return PipeIoStartStatus.COMPLETED
        error = int(self._last_error())
        if error == ERROR_IO_PENDING:
            return PipeIoStartStatus.PENDING
        if error == ERROR_PIPE_CONNECTED:
            return PipeIoStartStatus.COMPLETED
        raise Win32NamedPipeApiError("ConnectNamedPipe", error)

    def _start_io(
        self, operation: str, pipe_handle: int, buffer: Any,
        size: int, overlapped: OVERLAPPED,
    ) -> PipeIoStartResult:
        self._assert_owner_thread()
        handle = _handle_value(pipe_handle, "pipe_handle")
        size = _uint32(size, "size", allow_zero=False)
        if not isinstance(overlapped, OVERLAPPED):
            raise TypeError("overlapped must be an OVERLAPPED instance.")
        if buffer is None:
            raise ValueError("I/O buffer cannot be None.")
        transferred = DWORD()
        function = getattr(self._kernel32, operation)
        if function(handle, ctypes.cast(buffer, ctypes.c_void_p), size,
                    ctypes.byref(transferred), ctypes.byref(overlapped)):
            return PipeIoStartResult(PipeIoStartStatus.COMPLETED, transferred.value)
        error = int(self._last_error())
        if error == ERROR_IO_PENDING:
            return PipeIoStartResult(PipeIoStartStatus.PENDING, None)
        raise Win32NamedPipeApiError(operation, error)

    def read_file(
        self, pipe_handle: int, buffer: Any, size: int, overlapped: OVERLAPPED,
    ) -> PipeIoStartResult:
        return self._start_io("ReadFile", pipe_handle, buffer, size, overlapped)

    def write_file(
        self, pipe_handle: int, buffer: Any, size: int, overlapped: OVERLAPPED,
    ) -> PipeIoStartResult:
        return self._start_io("WriteFile", pipe_handle, buffer, size, overlapped)

    def get_overlapped_result(
        self, pipe_handle: int, overlapped: OVERLAPPED,
    ) -> PipeIoCompletion:
        self._assert_owner_thread()
        handle = _handle_value(pipe_handle, "pipe_handle")
        if not isinstance(overlapped, OVERLAPPED):
            raise TypeError("overlapped must be an OVERLAPPED instance.")
        transferred = DWORD()
        if self._kernel32.GetOverlappedResult(
            handle, ctypes.byref(overlapped), ctypes.byref(transferred), False
        ):
            return PipeIoCompletion(PipeIoCompletionStatus.COMPLETED, transferred.value)
        error = int(self._last_error())
        if error == ERROR_IO_INCOMPLETE:
            return PipeIoCompletion(PipeIoCompletionStatus.PENDING, None)
        if error == ERROR_OPERATION_ABORTED:
            return PipeIoCompletion(PipeIoCompletionStatus.CANCELLED, None)
        if error in (ERROR_BROKEN_PIPE, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED):
            # The signaled OVERLAPPED operation has reached a terminal pipe
            # error. Preserve the Win32 code without confusing it with pending I/O.
            return PipeIoCompletion(PipeIoCompletionStatus.TERMINAL_ERROR, None, error)
        raise Win32NamedPipeApiError("GetOverlappedResult", error)

    def cancel_io(self, pipe_handle: int, overlapped: OVERLAPPED) -> bool:
        self._assert_owner_thread()
        handle = _handle_value(pipe_handle, "pipe_handle")
        if not isinstance(overlapped, OVERLAPPED):
            raise TypeError("overlapped must be an OVERLAPPED instance.")
        if self._kernel32.CancelIoEx(handle, ctypes.byref(overlapped)):
            return True
        error = int(self._last_error())
        if error == ERROR_NOT_FOUND:
            # The operation may already have completed. Caller MUST still
            # observe terminal completion before releasing OVERLAPPED/buffers.
            return False
        raise Win32NamedPipeApiError("CancelIoEx", error)

    def disconnect_named_pipe(self, pipe_handle: int) -> None:
        self._assert_owner_thread()
        handle = _handle_value(pipe_handle, "pipe_handle")
        if not self._kernel32.DisconnectNamedPipe(handle):
            raise self._failure("DisconnectNamedPipe")

    def close_handle(self, handle_value: int) -> None:
        self._assert_owner_thread()
        handle = _handle_value(handle_value, "handle")
        if not self._kernel32.CloseHandle(handle):
            raise self._failure("CloseHandle")

    def create_event(
        self, *, manual_reset: bool, initial_state: bool = False,
    ) -> int:
        self._assert_owner_thread()
        if type(manual_reset) is not bool or type(initial_state) is not bool:
            raise ValueError("Event reset and initial-state flags must be bool values.")
        result = self._kernel32.CreateEventW(
            None, manual_reset, initial_state, None
        )
        handle = result.value if isinstance(result, ctypes.c_void_p) else result
        if handle in (None, 0, INVALID_HANDLE_VALUE):
            raise self._failure("CreateEventW")
        return int(handle)

    def set_event(self, event_handle: int) -> None:
        self._assert_owner_thread()
        handle = _handle_value(event_handle, "event_handle")
        if not self._kernel32.SetEvent(handle):
            raise self._failure("SetEvent")

    def wait_for_multiple_objects(
        self, handles: tuple[int, ...], *, wait_all: bool, timeout_ms: int,
    ) -> int:
        self._assert_owner_thread()
        if not isinstance(handles, tuple) or not handles or len(handles) > 64:
            raise ValueError("handles must be a tuple containing 1 to 64 handles.")
        if type(wait_all) is not bool:
            raise ValueError("wait_all must be a bool.")
        timeout = _uint32(timeout_ms, "timeout_ms")
        native_handles = (HANDLE * len(handles))(
            *(_handle_value(item, "wait handle") for item in handles)
        )
        result = int(self._kernel32.WaitForMultipleObjects(
            len(handles), native_handles, bool(wait_all), timeout
        ))
        if result == WAIT_FAILED:
            raise self._failure("WaitForMultipleObjects")
        return result
