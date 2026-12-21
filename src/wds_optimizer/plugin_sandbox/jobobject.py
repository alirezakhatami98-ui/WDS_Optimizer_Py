"""Windows Job Object wrapper (``ctypes`` only, no extra dependency).

A Job Object lets the host

* kill the worker *and everything it started* (``KILL_ON_JOB_CLOSE``,
  also when the host itself crashes),
* cap the memory a plugin process may commit,
* forbid new child processes once the worker is up,
* read the peak memory afterwards.

On other platforms :func:`create_job` returns ``None`` and the host runs
without these limits (the logic is still testable with a fake job).

This is a resource guardrail, not a security boundary.
"""
from __future__ import annotations

import os
from typing import Optional

IS_WINDOWS = os.name == "nt"
CREATE_SUSPENDED = 0x00000004  # Popen creationflags value (Windows)

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    _JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _BASIC_ACCOUNTING_INFORMATION = 1
    _EXTENDED_LIMIT_INFORMATION = 9
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_SET_QUOTA = 0x0100

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount",
            "OtherOperationCount", "ReadTransferCount",
            "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_longlong),
            ("TotalKernelTime", ctypes.c_longlong),
            ("ThisPeriodTotalUserTime", ctypes.c_longlong),
            ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.QueryInformationJobObject.restype = wintypes.BOOL
    _k32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE,
                                              wintypes.HANDLE]
    _k32.TerminateJobObject.restype = wintypes.BOOL
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                 wintypes.DWORD]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]

    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.restype = ctypes.c_long
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _PROCESS_SUSPEND_RESUME = 0x0800

    def resume_process(pid: int):
        """Resume a process created with CREATE_SUSPENDED.

        The worker is started suspended, put in the job, and only then
        resumed.  This matters because on Windows a venv's ``python.exe``
        is a launcher that starts the real interpreter as a child; the
        child must be created *after* the launcher joined the job so that
        it inherits the job's limits.
        """
        handle = _k32.OpenProcess(_PROCESS_SUSPEND_RESUME, False, int(pid))
        if not handle:
            raise OSError(
                f"OpenProcess failed: {ctypes.WinError(ctypes.get_last_error())}")
        try:
            status = _ntdll.NtResumeProcess(handle)
            if status != 0:
                raise OSError(f"NtResumeProcess failed (status {status:#x})")
        finally:
            _k32.CloseHandle(handle)

    def _fail(what: str):
        return OSError(f"{what} failed: {ctypes.WinError(ctypes.get_last_error())}")

    class JobObject:
        """One job with kill-on-close and an optional memory cap."""

        def __init__(self, *, memory_limit_bytes: Optional[int] = None):
            self._handle = _k32.CreateJobObjectW(None, None)
            if not self._handle:
                raise _fail("CreateJobObject")
            self._memory_limit = memory_limit_bytes
            self._active_limit: Optional[int] = None
            try:
                self._apply()
            except Exception:
                self.close()
                raise

        def _apply(self):
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            flags = (_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                     | _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION)
            if self._memory_limit:
                flags |= _JOB_OBJECT_LIMIT_PROCESS_MEMORY
                info.ProcessMemoryLimit = int(self._memory_limit)
            if self._active_limit:
                flags |= _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                info.BasicLimitInformation.ActiveProcessLimit = \
                    int(self._active_limit)
            info.BasicLimitInformation.LimitFlags = flags
            if not _k32.SetInformationJobObject(
                    self._handle, _EXTENDED_LIMIT_INFORMATION,
                    ctypes.byref(info), ctypes.sizeof(info)):
                raise _fail("SetInformationJobObject")

        def assign(self, pid: int):
            proc = _k32.OpenProcess(
                _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, int(pid))
            if not proc:
                raise _fail("OpenProcess")
            try:
                if not _k32.AssignProcessToJobObject(self._handle, proc):
                    raise _fail("AssignProcessToJobObject")
            finally:
                _k32.CloseHandle(proc)

        def active_processes(self) -> int:
            info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
            if not _k32.QueryInformationJobObject(
                    self._handle, _BASIC_ACCOUNTING_INFORMATION,
                    ctypes.byref(info), ctypes.sizeof(info), None):
                raise _fail("QueryInformationJobObject")
            return int(info.ActiveProcesses)

        def limit_active_processes(self, n: int):
            """No process beyond the ``n`` that exist now may start."""
            self._active_limit = max(1, int(n))
            self._apply()

        def peak_process_memory(self) -> int:
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            if not _k32.QueryInformationJobObject(
                    self._handle, _EXTENDED_LIMIT_INFORMATION,
                    ctypes.byref(info), ctypes.sizeof(info), None):
                raise _fail("QueryInformationJobObject")
            return int(info.PeakProcessMemoryUsed)

        def terminate(self, exit_code: int = 1):
            if self._handle:
                _k32.TerminateJobObject(self._handle, exit_code)

        def close(self):
            handle, self._handle = self._handle, None
            if handle:
                _k32.CloseHandle(handle)  # KILL_ON_JOB_CLOSE fires here


if not IS_WINDOWS:
    def resume_process(pid: int):  # pragma: no cover - Windows only
        raise OSError("resume_process is only available on Windows")


def create_job(*, memory_limit_bytes: Optional[int] = None):
    """Return a configured job, or ``None`` when unsupported here."""
    if not IS_WINDOWS:
        return None
    return JobObject(memory_limit_bytes=memory_limit_bytes)
