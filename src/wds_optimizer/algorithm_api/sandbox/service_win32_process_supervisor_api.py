"""Injected Win32 process/Job Object primitives for the disposable supervisor prototype.

This module is a narrow adapter, not a production supervisor. It never loads
WinDLL or performs native work during construction. The caller supplies the
kernel32 API object and must use the adapter from its constructing OS thread.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import threading
import math
import time
from typing import Any, Iterator
from contextlib import contextmanager


DWORD = ctypes.c_uint32
BOOL = ctypes.c_int
HANDLE = ctypes.c_void_p
SIZE_T = ctypes.c_size_t
ULONG_PTR = ctypes.c_size_t
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

ERROR_INSUFFICIENT_BUFFER = 122
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
WAIT_FAILED = 0xFFFFFFFF
STILL_ACTIVE = 259

CREATE_SUSPENDED = 0x00000004
CREATE_NO_WINDOW = 0x08000000
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
HANDLE_FLAG_INHERIT = 0x00000001
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
_MAX_DWORD = 0xFFFFFFFF


class Win32ProcessSupervisorApiError(OSError):
    """Stable Win32 adapter error retaining the immediately captured code."""

    def __init__(self, operation: str, error_code: int) -> None:
        self.operation = operation
        self.error_code = error_code
        super().__init__(f"{operation} failed with Win32 error {error_code}.")


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", BOOL),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", DWORD),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", DWORD),
        ("dwY", DWORD),
        ("dwXSize", DWORD),
        ("dwYSize", DWORD),
        ("dwXCountChars", DWORD),
        ("dwYCountChars", DWORD),
        ("dwFillAttribute", DWORD),
        ("dwFlags", DWORD),
        ("wShowWindow", ctypes.c_uint16),
        ("cbReserved2", ctypes.c_uint16),
        ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
        ("hStdInput", HANDLE),
        ("hStdOutput", HANDLE),
        ("hStdError", HANDLE),
    ]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ("StartupInfo", STARTUPINFOW),
        ("lpAttributeList", ctypes.c_void_p),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", HANDLE),
        ("hThread", HANDLE),
        ("dwProcessId", DWORD),
        ("dwThreadId", DWORD),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", DWORD),
        ("MinimumWorkingSetSize", SIZE_T),
        ("MaximumWorkingSetSize", SIZE_T),
        ("ActiveProcessLimit", DWORD),
        ("Affinity", ULONG_PTR),
        ("PriorityClass", DWORD),
        ("SchedulingClass", DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", SIZE_T),
        ("JobMemoryLimit", SIZE_T),
        ("PeakProcessMemoryUsed", SIZE_T),
        ("PeakJobMemoryUsed", SIZE_T),
    ]


@dataclass(frozen=True, slots=True)
class CreatedProcess:
    process_handle: int
    thread_handle: int
    process_id: int
    thread_id: int


def _handle_value(value: Any, label: str) -> int:
    if isinstance(value, ctypes.c_void_p):
        value = value.value
    if type(value) is not int or value in (0, INVALID_HANDLE_VALUE):
        raise ValueError(f"{label} is not a valid handle.")
    return value


def _configure_prototypes(kernel32: object) -> None:
    signatures = {
        "InitializeProcThreadAttributeList": (
            [ctypes.c_void_p, DWORD, DWORD, ctypes.POINTER(SIZE_T)], BOOL
        ),
        "UpdateProcThreadAttribute": (
            [
                ctypes.c_void_p, DWORD, ULONG_PTR, ctypes.c_void_p, SIZE_T,
                ctypes.c_void_p, ctypes.POINTER(SIZE_T),
            ],
            BOOL,
        ),
        "DeleteProcThreadAttributeList": ([ctypes.c_void_p], None),
        "CreateProcessW": (
            [
                ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_wchar),
                ctypes.c_void_p, ctypes.c_void_p, BOOL, DWORD, ctypes.c_void_p,
                ctypes.c_wchar_p, ctypes.POINTER(STARTUPINFOW),
                ctypes.POINTER(PROCESS_INFORMATION),
            ],
            BOOL,
        ),
        "CreateJobObjectW": ([ctypes.c_void_p, ctypes.c_wchar_p], HANDLE),
        "SetInformationJobObject": ([HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD], BOOL),
        "IsProcessInJob": ([HANDLE, HANDLE, ctypes.POINTER(BOOL)], BOOL),
        "ResumeThread": ([HANDLE], DWORD),
        "WaitForSingleObject": ([HANDLE, DWORD], DWORD),
        "TerminateProcess": ([HANDLE, ctypes.c_uint32], BOOL),
        "GetExitCodeProcess": ([HANDLE, ctypes.POINTER(DWORD)], BOOL),
        "CreatePipe": (
            [ctypes.POINTER(HANDLE), ctypes.POINTER(HANDLE),
             ctypes.POINTER(SECURITY_ATTRIBUTES), DWORD],
            BOOL,
        ),
        "SetHandleInformation": ([HANDLE, DWORD, DWORD], BOOL),
        "GetHandleInformation": ([HANDLE, ctypes.POINTER(DWORD)], BOOL),
        "CreateEventW": (
            [ctypes.POINTER(SECURITY_ATTRIBUTES), BOOL, BOOL, ctypes.c_wchar_p],
            HANDLE,
        ),
        "SetEvent": ([HANDLE], BOOL),
        "ReadFile": (
            [HANDLE, ctypes.c_void_p, DWORD, ctypes.POINTER(DWORD), ctypes.c_void_p],
            BOOL,
        ),
        "WriteFile": (
            [HANDLE, ctypes.c_void_p, DWORD, ctypes.POINTER(DWORD), ctypes.c_void_p],
            BOOL,
        ),
        "PeekNamedPipe": (
            [HANDLE, ctypes.c_void_p, DWORD, ctypes.c_void_p,
             ctypes.POINTER(DWORD), ctypes.POINTER(DWORD)],
            BOOL,
        ),
        "CloseHandle": ([HANDLE], BOOL),
    }
    for name, (argtypes, restype) in signatures.items():
        function = getattr(kernel32, name, None)
        if function is None:
            raise TypeError(f"Injected Win32 API is missing {name}.")
        function.argtypes = argtypes
        function.restype = restype


class Win32ProcessSupervisorApi:
    """Owner-thread-bound Win32 process and Job Object adapter."""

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
            raise RuntimeError("Win32 process supervisor API called outside its owner OS thread.")

    def _failure(self, operation: str) -> Win32ProcessSupervisorApiError:
        return Win32ProcessSupervisorApiError(operation, int(self._last_error()))

    @staticmethod
    def _dword(value: int, label: str, *, allow_zero: bool = True) -> int:
        if type(value) is not int or not 0 <= value <= _MAX_DWORD:
            raise ValueError(f"{label} must be an unsigned 32-bit integer.")
        if not allow_zero and value == 0:
            raise ValueError(f"{label} must be greater than zero.")
        return value

    def create_job_kill_on_close(self) -> int:
        self._assert_owner_thread()
        job = self._kernel32.CreateJobObjectW(None, None)
        value = job.value if isinstance(job, ctypes.c_void_p) else job
        if value in (None, 0, INVALID_HANDLE_VALUE):
            raise self._failure("CreateJobObjectW")
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self._kernel32.SetInformationJobObject(
            int(value),
            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            error = self._failure("SetInformationJobObject")
            try:
                self.close_handle(int(value))
            except BaseException as cleanup_error:
                raise error from cleanup_error
            raise error
        try:
            job_is_inheritable = self.is_handle_inheritable(int(value))
        except BaseException as primary_error:
            try:
                self.close_handle(int(value))
            except BaseException as cleanup_error:
                raise primary_error from cleanup_error
            raise
        if job_is_inheritable:
            primary_error = RuntimeError(
                "The private Job Object handle must be non-inheritable."
            )
            try:
                self.close_handle(int(value))
            except BaseException as cleanup_error:
                raise primary_error from cleanup_error
            raise primary_error
        return int(value)

    def create_pipe(self) -> tuple[int, int]:
        """Return (read_handle, write_handle), both initially inheritable."""
        self._assert_owner_thread()
        attributes = SECURITY_ATTRIBUTES()
        attributes.nLength = ctypes.sizeof(attributes)
        attributes.bInheritHandle = 1
        read_handle, write_handle = HANDLE(), HANDLE()
        if not self._kernel32.CreatePipe(
            ctypes.byref(read_handle), ctypes.byref(write_handle),
            ctypes.byref(attributes), 0,
        ):
            raise self._failure("CreatePipe")
        read_value = read_handle.value
        write_value = write_handle.value
        if not read_value or not write_value:
            if read_value:
                self._kernel32.CloseHandle(read_value)
            if write_value:
                self._kernel32.CloseHandle(write_value)
            raise RuntimeError("CreatePipe returned an invalid handle pair.")
        return int(read_value), int(write_value)

    def create_event(self, *, inheritable: bool = False) -> int:
        self._assert_owner_thread()
        attributes = SECURITY_ATTRIBUTES()
        attributes.nLength = ctypes.sizeof(attributes)
        attributes.bInheritHandle = int(bool(inheritable))
        handle = self._kernel32.CreateEventW(
            ctypes.byref(attributes), True, False, None
        )
        value = handle.value if isinstance(handle, ctypes.c_void_p) else handle
        if value in (None, 0, INVALID_HANDLE_VALUE):
            raise self._failure("CreateEventW")
        return int(value)

    def set_handle_inheritable(self, handle: int, inheritable: bool) -> None:
        self._assert_owner_thread()
        value = _handle_value(handle, "handle")
        flags = HANDLE_FLAG_INHERIT if inheritable else 0
        if not self._kernel32.SetHandleInformation(value, HANDLE_FLAG_INHERIT, flags):
            raise self._failure("SetHandleInformation")

    def is_handle_inheritable(self, handle: int) -> bool:
        self._assert_owner_thread()
        value = _handle_value(handle, "handle")
        flags = DWORD()
        if not self._kernel32.GetHandleInformation(value, ctypes.byref(flags)):
            raise self._failure("GetHandleInformation")
        return bool(flags.value & HANDLE_FLAG_INHERIT)

    @contextmanager
    def _attribute_list(
        self, handle_list: tuple[int, ...] | None, job_handle: int,
    ) -> Iterator[tuple[ctypes.Array, ctypes.c_void_p]]:
        attribute_count = 2 if handle_list is not None else 1
        size = SIZE_T()
        initialized = self._kernel32.InitializeProcThreadAttributeList(
            None, attribute_count, 0, ctypes.byref(size)
        )
        if initialized or size.value == 0:
            raise RuntimeError("InitializeProcThreadAttributeList sizing call returned an invalid result.")
        sizing_error = int(self._last_error())
        if sizing_error != ERROR_INSUFFICIENT_BUFFER:
            raise Win32ProcessSupervisorApiError(
                "InitializeProcThreadAttributeList(size)", sizing_error
            )
        storage = ctypes.create_string_buffer(size.value)
        pointer = ctypes.cast(storage, ctypes.c_void_p)
        if not self._kernel32.InitializeProcThreadAttributeList(
            pointer, attribute_count, 0, ctypes.byref(size)
        ):
            raise self._failure("InitializeProcThreadAttributeList")

        handles_array = (
            (HANDLE * len(handle_list))(*handle_list)
            if handle_list is not None else None
        )
        job_array = (HANDLE * 1)(job_handle)
        try:
            if handles_array is not None and not self._kernel32.UpdateProcThreadAttribute(
                pointer, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                ctypes.cast(handles_array, ctypes.c_void_p),
                ctypes.sizeof(handles_array), None, None,
            ):
                raise self._failure("UpdateProcThreadAttribute(HANDLE_LIST)")
            if not self._kernel32.UpdateProcThreadAttribute(
                pointer, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                ctypes.cast(job_array, ctypes.c_void_p),
                ctypes.sizeof(job_array), None, None,
            ):
                raise self._failure("UpdateProcThreadAttribute(JOB_LIST)")
            yield storage, pointer
        finally:
            self._kernel32.DeleteProcThreadAttributeList(pointer)

    def create_suspended_process_in_job(
        self,
        application_name: str,
        command_line: str,
        *,
        inherited_handles: tuple[int, ...],
        job_handle: int,
    ) -> CreatedProcess:
        """Create a suspended child with an explicit handle list and creation-time Job assignment."""
        self._assert_owner_thread()
        if not isinstance(application_name, str) or not application_name or "\x00" in application_name:
            raise ValueError("application_name must be a non-empty NUL-free string.")
        if not isinstance(command_line, str) or not command_line or "\x00" in command_line:
            raise ValueError("command_line must be a non-empty NUL-free string.")
        if not isinstance(inherited_handles, tuple) or len(inherited_handles) != 2:
            raise ValueError("inherited_handles must contain exactly the two directional child pipe handles.")
        handles = tuple(_handle_value(item, "inherited handle") for item in inherited_handles)
        if len(set(handles)) != len(handles):
            raise ValueError("inherited_handles cannot contain duplicates.")
        job = _handle_value(job_handle, "job_handle")
        if job in handles:
            raise ValueError("The Job Object handle must not be inherited by the child.")
        if self.is_handle_inheritable(job):
            raise ValueError("The private Job Object handle must be non-inheritable.")
        for handle in handles:
            if not self.is_handle_inheritable(handle):
                raise ValueError("Every explicitly inherited handle must be inheritable.")

        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        process_info = PROCESS_INFORMATION()
        mutable_command_line = ctypes.create_unicode_buffer(command_line)
        with self._attribute_list(handles, job) as (_, attribute_pointer):
            startup.lpAttributeList = attribute_pointer
            flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW
            if not self._kernel32.CreateProcessW(
                application_name,
                mutable_command_line,
                None,
                None,
                True,
                flags,
                None,
                None,
                ctypes.cast(ctypes.byref(startup), ctypes.POINTER(STARTUPINFOW)),
                ctypes.byref(process_info),
            ):
                raise self._failure("CreateProcessW")

        process_handle = process_info.hProcess
        thread_handle = process_info.hThread
        if not process_handle or not thread_handle:
            if process_handle:
                self._kernel32.CloseHandle(process_handle)
            if thread_handle:
                self._kernel32.CloseHandle(thread_handle)
            raise RuntimeError("CreateProcessW returned incomplete PROCESS_INFORMATION.")
        return CreatedProcess(
            process_handle=int(process_handle),
            thread_handle=int(thread_handle),
            process_id=int(process_info.dwProcessId),
            thread_id=int(process_info.dwThreadId),
        )

    def create_suspended_process_in_job_without_inherited_handles(
        self,
        application_name: str,
        command_line: str,
        *,
        job_handle: int,
    ) -> CreatedProcess:
        """Create a suspended Job child with handle inheritance disabled.

        The extended startup attribute list contains JOB_LIST only. This is
        the process-creation primitive for the no-inheritance named-pipe
        prototype; the child must open its own control-channel endpoint.
        """
        self._assert_owner_thread()
        if not isinstance(application_name, str) or not application_name or "\x00" in application_name:
            raise ValueError("application_name must be a non-empty NUL-free string.")
        if not isinstance(command_line, str) or not command_line or "\x00" in command_line:
            raise ValueError("command_line must be a non-empty NUL-free string.")
        job = _handle_value(job_handle, "job_handle")
        if self.is_handle_inheritable(job):
            raise ValueError("The private Job Object handle must be non-inheritable.")

        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        process_info = PROCESS_INFORMATION()
        mutable_command_line = ctypes.create_unicode_buffer(command_line)
        with self._attribute_list(None, job) as (_, attribute_pointer):
            startup.lpAttributeList = attribute_pointer
            flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW
            if not self._kernel32.CreateProcessW(
                application_name,
                mutable_command_line,
                None,
                None,
                False,
                flags,
                None,
                None,
                ctypes.cast(ctypes.byref(startup), ctypes.POINTER(STARTUPINFOW)),
                ctypes.byref(process_info),
            ):
                raise self._failure("CreateProcessW")

        process_handle = process_info.hProcess
        thread_handle = process_info.hThread
        if not process_handle or not thread_handle:
            if process_handle:
                self._kernel32.CloseHandle(process_handle)
            if thread_handle:
                self._kernel32.CloseHandle(thread_handle)
            raise RuntimeError("CreateProcessW returned incomplete PROCESS_INFORMATION.")
        return CreatedProcess(
            process_handle=int(process_handle),
            thread_handle=int(thread_handle),
            process_id=int(process_info.dwProcessId),
            thread_id=int(process_info.dwThreadId),
        )

    def is_process_in_job(self, process_handle: int, job_handle: int) -> bool:
        self._assert_owner_thread()
        result = BOOL()
        if not self._kernel32.IsProcessInJob(
            _handle_value(process_handle, "process_handle"),
            _handle_value(job_handle, "job_handle"),
            ctypes.byref(result),
        ):
            raise self._failure("IsProcessInJob")
        return bool(result.value)

    def resume_thread(self, thread_handle: int) -> int:
        self._assert_owner_thread()
        previous_count = int(self._kernel32.ResumeThread(
            _handle_value(thread_handle, "thread_handle")
        ))
        if previous_count == _MAX_DWORD:
            raise self._failure("ResumeThread")
        if previous_count != 1:
            raise RuntimeError(
                f"Expected one CREATE_SUSPENDED count before ResumeThread; got {previous_count}."
            )
        return previous_count

    def wait_for_single_object(self, handle: int, timeout_ms: int) -> int:
        self._assert_owner_thread()
        timeout = self._dword(timeout_ms, "timeout_ms")
        result = int(self._kernel32.WaitForSingleObject(
            _handle_value(handle, "handle"), timeout
        ))
        if result == WAIT_FAILED:
            raise self._failure("WaitForSingleObject")
        return result

    def terminate_process(self, process_handle: int, exit_code: int) -> None:
        self._assert_owner_thread()
        code = self._dword(exit_code, "exit_code")
        if not self._kernel32.TerminateProcess(
            _handle_value(process_handle, "process_handle"), code
        ):
            raise self._failure("TerminateProcess")

    def get_exit_code_process(self, process_handle: int) -> int:
        self._assert_owner_thread()
        exit_code = DWORD()
        if not self._kernel32.GetExitCodeProcess(
            _handle_value(process_handle, "process_handle"),
            ctypes.byref(exit_code),
        ):
            raise self._failure("GetExitCodeProcess")
        return int(exit_code.value)

    def read_exact(self, handle: int, size: int, *, timeout_seconds: float = 5.0) -> bytes:
        """Read a small frame without allowing an unbounded synchronous pipe wait."""
        self._assert_owner_thread()
        count = self._dword(size, "size", allow_zero=False)
        if count > 65536:
            raise ValueError("size cannot exceed the 64 KiB prototype frame cap.")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a finite positive number.")
        pipe_handle = _handle_value(handle, "handle")
        deadline = time.monotonic() + float(timeout_seconds)
        chunks = bytearray()
        while len(chunks) < count:
            remaining = count - len(chunks)
            available = DWORD()
            if not self._kernel32.PeekNamedPipe(
                pipe_handle, None, 0, None, ctypes.byref(available), None
            ):
                raise self._failure("PeekNamedPipe")
            if available.value == 0:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for the complete pipe frame.")
                time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))
                continue
            requested = min(remaining, int(available.value))
            buffer = ctypes.create_string_buffer(requested)
            transferred = DWORD()
            if not self._kernel32.ReadFile(
                pipe_handle, buffer, requested, ctypes.byref(transferred), None
            ):
                raise self._failure("ReadFile")
            if transferred.value == 0:
                raise EOFError("ReadFile returned zero bytes before the frame was complete.")
            chunks.extend(buffer.raw[:transferred.value])
        return bytes(chunks)

    def write_all(self, handle: int, payload: bytes) -> None:
        self._assert_owner_thread()
        if not isinstance(payload, bytes) or not payload:
            raise ValueError("payload must be non-empty bytes.")
        if len(payload) > 65536:
            raise ValueError("payload cannot exceed the 64 KiB prototype frame cap.")
        offset = 0
        while offset < len(payload):
            chunk = payload[offset:]
            buffer = ctypes.create_string_buffer(chunk, len(chunk))
            transferred = DWORD()
            if not self._kernel32.WriteFile(
                _handle_value(handle, "handle"), buffer, len(chunk),
                ctypes.byref(transferred), None,
            ):
                raise self._failure("WriteFile")
            if transferred.value == 0:
                raise OSError("WriteFile completed without transferring bytes.")
            offset += int(transferred.value)

    def set_event(self, handle: int) -> None:
        self._assert_owner_thread()
        if not self._kernel32.SetEvent(_handle_value(handle, "handle")):
            raise self._failure("SetEvent")

    def close_handle(self, handle: int) -> None:
        self._assert_owner_thread()
        if not self._kernel32.CloseHandle(_handle_value(handle, "handle")):
            raise self._failure("CloseHandle")
