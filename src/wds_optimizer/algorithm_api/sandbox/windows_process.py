"""Native suspended worker creation and Job Object ownership for Windows.

This module deliberately returns a suspended process. The caller must not
resume it until the separate filesystem ACL and hard-workspace-quota gates have
been established. It does not claim that a complete sandbox is available.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import uuid
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Protocol, Sequence

from .config import SandboxConfig, SandboxLimits
from .errors import SandboxSetupError, SandboxUnavailableError
from .windows_appcontainer import WindowsAppContainerProfile
from .protocol import ProtocolSession, ProtocolState


_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY = 0x0002000E
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_PROCESS_CREATION_CHILD_PROCESS_RESTRICTED = 0x00000001
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_CPU_RATE_CONTROL_INFORMATION = 15
_JOB_OBJECT_LIMIT_JOB_TIME = 0x00000004
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 0x00000001
_JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x00000004
_MAX_DWORD = 0xFFFFFFFF
_SE_GROUP_ENABLED = 0x00000004


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _WindowsProcessApi(Protocol):
    def create_job(self): ...
    def configure_job(self, job, limits) -> None: ...
    def create_suspended_process(
        self, executable: str, command_line: str, sid, cwd: str,
        environment: Mapping[str, str], capability_sids: Sequence[str] = (),
        inherited_handles: Sequence[int] = (),
    ): ...
    def assign_process(self, job, process) -> None: ...
    def verify_job(self, job, limits) -> None: ...
    def resume_thread(self, thread) -> int: ...
    def wait_process(self, process, timeout_ms: int) -> bool: ...
    def get_exit_code(self, process) -> int: ...
    def terminate_job(self, job) -> None: ...
    def terminate_process(self, process) -> None: ...
    def close_handle(self, handle) -> None: ...


def _raise_last_error(operation: str) -> None:
    code = ctypes.get_last_error()
    raise SandboxSetupError(f"{operation} failed with Win32 error {code}.")


def _validate_inherited_handle_list(handles: Sequence[int]) -> tuple[int, ...]:
    """Validate the exact child HANDLE allowlist used by PROC_THREAD_ATTRIBUTE_HANDLE_LIST."""
    if isinstance(handles, (str, bytes)):
        raise ValueError("inherited_handles must be a sequence of native HANDLE integers.")
    normalized = tuple(handles)
    if not normalized:
        return ()
    if len(normalized) != 2:
        raise ValueError("Worker IPC inheritance requires exactly two child pipe handles.")
    maximum = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
    if any(
        isinstance(handle, bool)
        or not isinstance(handle, int)
        or handle <= 0
        or handle > maximum
        for handle in normalized
    ):
        raise ValueError("Inherited HANDLE values must be non-zero native pointer integers.")
    if normalized[0] == normalized[1]:
        raise ValueError("Inherited Worker pipe HANDLE values must be distinct.")
    return normalized


def _environment_block(environment: Mapping[str, str]) -> str:
    if not isinstance(environment, Mapping):
        raise TypeError("environment must be a mapping of trusted strings.")
    items: list[tuple[str, str]] = []
    seen: set[str] = set()
    for key, value in environment.items():
        if not isinstance(key, str) or not key or "=" in key or "\x00" in key:
            raise ValueError("Environment variable names must be non-empty strings without '=' or NUL.")
        normalized_key = key.casefold()
        if normalized_key in seen:
            raise ValueError("Environment variable names must be unique case-insensitively.")
        seen.add(normalized_key)
        if not isinstance(value, str) or "\x00" in value:
            raise ValueError("Environment variable values must be strings without NUL.")
        items.append((key, value))
    items.sort(key=lambda item: item[0].casefold())
    return "\x00".join(f"{key}={value}" for key, value in items) + "\x00\x00"


def _appcontainer_local_app_data_path(profile: WindowsAppContainerProfile) -> str:
    """Resolve the OS-managed LOCALAPPDATA folder for this exact AppContainer SID."""
    if sys.platform != "win32":
        raise SandboxUnavailableError("AppContainer folder lookup requires Windows.")
    from ctypes import wintypes

    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        userenv = ctypes.WinDLL("userenv", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        convert = advapi.ConvertSidToStringSidW
        convert.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
        convert.restype = wintypes.BOOL
        local_free = kernel32.LocalFree
        local_free.argtypes = (ctypes.c_void_p,)
        local_free.restype = ctypes.c_void_p
        get_folder = userenv.GetAppContainerFolderPath
        get_folder.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPWSTR))
        get_folder.restype = ctypes.c_long
        task_mem_free = ole32.CoTaskMemFree
        task_mem_free.argtypes = (ctypes.c_void_p,)
        task_mem_free.restype = None
    except (OSError, AttributeError) as exc:
        raise SandboxUnavailableError(
            "Required AppContainer folder APIs are unavailable."
        ) from exc

    sid_text = wintypes.LPWSTR()
    if not convert(profile.sid, ctypes.byref(sid_text)):
        raise SandboxSetupError(
            f"ConvertSidToStringSidW failed with Win32 error {ctypes.get_last_error()}."
        )
    folder = wintypes.LPWSTR()
    try:
        result = int(get_folder(sid_text, ctypes.byref(folder))) & 0xFFFFFFFF
        if result != 0:
            raise SandboxSetupError(
                f"GetAppContainerFolderPath failed with HRESULT 0x{result:08X}."
            )
        if not folder.value:
            raise SandboxSetupError(
                "GetAppContainerFolderPath returned an empty AppContainer folder."
            )
        path = str(folder.value)
        if not Path(path).is_absolute():
            raise SandboxSetupError(
                "GetAppContainerFolderPath returned a non-absolute path."
            )
        return path
    finally:
        if folder:
            task_mem_free(folder)
        local_free(sid_text)


def _default_worker_environment(
    config: SandboxConfig, *, local_app_data: str
) -> dict[str, str]:
    if config.workspace_root is None:
        raise SandboxSetupError("A per-run workspace_root is required for a Windows worker.")
    if not isinstance(local_app_data, str) or not Path(local_app_data).is_absolute():
        raise SandboxSetupError("A valid AppContainer LOCALAPPDATA path is required.")
    workspace = str(config.workspace_root)
    system_root = os.environ.get("SystemRoot")
    if not system_root:
        raise SandboxUnavailableError("SystemRoot is unavailable; refusing to build a worker environment.")
    runtime_dir = str(config.worker_entrypoint.parent)
    return {
        "LOCALAPPDATA": local_app_data,
        "SystemRoot": system_root,
        "WINDIR": system_root,
        "PATH": runtime_dir,
        "TEMP": workspace,
        "TMP": workspace,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _command_line(executable: Path, arguments: Sequence[str]) -> str:
    if isinstance(arguments, (str, bytes)):
        raise TypeError("arguments must be a sequence of individual strings.")
    normalized: list[str] = [str(executable)]
    for value in arguments:
        if not isinstance(value, str) or "\x00" in value:
            raise ValueError("Every worker argument must be a string without NUL.")
        normalized.append(value)
    return subprocess.list2cmdline(normalized)


class _CtypesWindowsProcessApi:
    """Typed native API wrapper. Handles returned here are owned by the caller."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("The Windows worker backend requires Windows.")
        from ctypes import wintypes

        self.wintypes = wintypes
        try:
            self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError("kernel32 is unavailable.") from exc

        k = self.kernel32
        self._create_job = k.CreateJobObjectW
        self._create_job.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        self._create_job.restype = wintypes.HANDLE
        self._set_job = k.SetInformationJobObject
        self._set_job.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        self._set_job.restype = wintypes.BOOL
        self._query_job = k.QueryInformationJobObject
        self._query_job.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        self._query_job.restype = wintypes.BOOL
        self._assign = k.AssignProcessToJobObject
        self._assign.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self._assign.restype = wintypes.BOOL
        self._terminate_process = k.TerminateProcess
        self._terminate_process.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self._terminate_process.restype = wintypes.BOOL
        self._terminate = k.TerminateJobObject
        self._terminate.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self._terminate.restype = wintypes.BOOL
        self._close = k.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL
        self._resume = k.ResumeThread
        self._resume.argtypes = (wintypes.HANDLE,)
        self._resume.restype = wintypes.DWORD
        self._wait_process = k.WaitForSingleObject
        self._wait_process.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self._wait_process.restype = wintypes.DWORD
        self._get_exit_code = k.GetExitCodeProcess
        self._get_exit_code.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        self._get_exit_code.restype = wintypes.BOOL
        self._initialize_attributes = k.InitializeProcThreadAttributeList
        self._initialize_attributes.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t))
        self._initialize_attributes.restype = wintypes.BOOL
        self._update_attribute = k.UpdateProcThreadAttribute
        self._update_attribute.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p)
        self._update_attribute.restype = wintypes.BOOL
        self._delete_attributes = k.DeleteProcThreadAttributeList
        self._delete_attributes.argtypes = (ctypes.c_void_p,)
        self._delete_attributes.restype = None
        self._create_process = k.CreateProcessW
        self._create_process.argtypes = (
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.c_void_p, ctypes.c_void_p,
        )
        self._create_process.restype = wintypes.BOOL
        try:
            advapi = ctypes.WinDLL("advapi32", use_last_error=True)
            self._convert_string_sid = advapi.ConvertStringSidToSidW
            self._convert_string_sid.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))
            self._convert_string_sid.restype = wintypes.BOOL
            self._local_free = k.LocalFree
            self._local_free.argtypes = (ctypes.c_void_p,)
            self._local_free.restype = ctypes.c_void_p
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError(
                "Required Windows capability SID conversion APIs are unavailable."
            ) from exc

        self.SID_AND_ATTRIBUTES = _SID_AND_ATTRIBUTES

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
                ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
                ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
                ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
                ("hStdError", wintypes.HANDLE),
            ]

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

        class SECURITY_CAPABILITIES(ctypes.Structure):
            _fields_ = [
                ("AppContainerSid", ctypes.c_void_p),
                ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", wintypes.DWORD),
                ("Reserved", wintypes.DWORD),
            ]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
            ]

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

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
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

        class JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(ctypes.Structure):
            _fields_ = [("ControlFlags", wintypes.DWORD), ("CpuRate", wintypes.DWORD)]

        self.STARTUPINFOW = STARTUPINFOW
        self.STARTUPINFOEXW = STARTUPINFOEXW
        self.SECURITY_CAPABILITIES = SECURITY_CAPABILITIES
        self.PROCESS_INFORMATION = PROCESS_INFORMATION
        self.JOBOBJECT_EXTENDED_LIMIT_INFORMATION = JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        self.JOBOBJECT_CPU_RATE_CONTROL_INFORMATION = JOBOBJECT_CPU_RATE_CONTROL_INFORMATION

    def create_job(self):
        handle = self._create_job(None, None)
        if not handle:
            _raise_last_error("CreateJobObjectW")
        return handle

    def configure_job(self, job, limits) -> None:
        if limits.cpu_quota_us > limits.cpu_period_us:
            raise SandboxUnavailableError("Windows CPU hard-cap requires cpu_quota_us <= cpu_period_us.")
        cpu_rate = (limits.cpu_quota_us * 10_000) // limits.cpu_period_us
        if cpu_rate < 1:
            raise SandboxUnavailableError("The requested Windows CPU hard-cap is below the enforceable rate granularity.")
        if limits.max_processes > _MAX_DWORD:
            raise SandboxUnavailableError("max_processes exceeds the Windows Job Object range.")
        if limits.cpu_time_seconds > ((1 << 63) - 1) // 10_000_000:
            raise SandboxUnavailableError("cpu_time_seconds exceeds the Windows Job Object time range.")
        if limits.memory_bytes > (1 << (ctypes.sizeof(ctypes.c_size_t) * 8)) - 1:
            raise SandboxUnavailableError("memory_bytes exceeds the native Windows address-size range.")

        info = self.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            | _JOB_OBJECT_LIMIT_JOB_MEMORY
            | _JOB_OBJECT_LIMIT_JOB_TIME
        )
        info.BasicLimitInformation.ActiveProcessLimit = limits.max_processes
        info.BasicLimitInformation.PerJobUserTimeLimit = limits.cpu_time_seconds * 10_000_000
        info.JobMemoryLimit = limits.memory_bytes
        if not self._set_job(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info),
        ):
            _raise_last_error("SetInformationJobObject(ExtendedLimitInformation)")

        cpu = self.JOBOBJECT_CPU_RATE_CONTROL_INFORMATION()
        cpu.ControlFlags = _JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | _JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP
        cpu.CpuRate = cpu_rate
        if not self._set_job(
            job, _JOB_OBJECT_CPU_RATE_CONTROL_INFORMATION,
            ctypes.byref(cpu), ctypes.sizeof(cpu),
        ):
            _raise_last_error("SetInformationJobObject(CpuRateControlInformation)")

    def verify_job(self, job, limits) -> None:
        info = self.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        returned = self.wintypes.DWORD()
        if not self._query_job(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned),
        ):
            _raise_last_error("QueryInformationJobObject(ExtendedLimitInformation)")
        required = (
            _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            | _JOB_OBJECT_LIMIT_JOB_MEMORY
            | _JOB_OBJECT_LIMIT_JOB_TIME
        )
        if info.BasicLimitInformation.LimitFlags & required != required:
            raise SandboxSetupError("Windows Job Object did not retain all mandatory limit flags.")
        if (
            info.BasicLimitInformation.ActiveProcessLimit != limits.max_processes
            or info.BasicLimitInformation.PerJobUserTimeLimit != limits.cpu_time_seconds * 10_000_000
            or info.JobMemoryLimit != limits.memory_bytes
        ):
            raise SandboxSetupError("Windows Job Object limit read-back did not match the requested limits.")

        cpu = self.JOBOBJECT_CPU_RATE_CONTROL_INFORMATION()
        if not self._query_job(
            job, _JOB_OBJECT_CPU_RATE_CONTROL_INFORMATION,
            ctypes.byref(cpu), ctypes.sizeof(cpu), ctypes.byref(returned),
        ):
            _raise_last_error("QueryInformationJobObject(CpuRateControlInformation)")
        expected_rate = (limits.cpu_quota_us * 10_000) // limits.cpu_period_us
        expected_flags = _JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | _JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP
        if cpu.ControlFlags & expected_flags != expected_flags or cpu.CpuRate != expected_rate:
            raise SandboxSetupError("Windows Job Object CPU hard-cap read-back did not match.")

    def create_suspended_process(
        self, executable, command_line, sid, cwd, environment,
        capability_sids=(), inherited_handles=(),
    ):
        from ctypes import wintypes

        handles = _validate_inherited_handle_list(inherited_handles)
        attribute_count = 2 + (1 if handles else 0)
        startup = self.STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(self.STARTUPINFOEXW)
        size = ctypes.c_size_t()
        self._initialize_attributes(None, attribute_count, 0, ctypes.byref(size))
        if not size.value:
            _raise_last_error("InitializeProcThreadAttributeList(size)")
        storage = ctypes.create_string_buffer(size.value)
        attributes = ctypes.cast(storage, ctypes.c_void_p)
        if not self._initialize_attributes(attributes, attribute_count, 0, ctypes.byref(size)):
            _raise_last_error("InitializeProcThreadAttributeList")
        startup.lpAttributeList = attributes

        capability_pointers = []
        try:
            capability_entries = (self.SID_AND_ATTRIBUTES * len(capability_sids))()
            for index, capability_sid in enumerate(capability_sids):
                if not isinstance(capability_sid, str) or not capability_sid.startswith("S-1-15-3-"):
                    raise ValueError("Only validated AppContainer capability SID strings are accepted.")
                sid_pointer = ctypes.c_void_p()
                if not self._convert_string_sid(capability_sid, ctypes.byref(sid_pointer)):
                    if sid_pointer:
                        self._local_free(sid_pointer)
                    _raise_last_error("ConvertStringSidToSidW(capability)")
                capability_pointers.append(sid_pointer)
                capability_entries[index].Sid = sid_pointer
                capability_entries[index].Attributes = _SE_GROUP_ENABLED
            capabilities_pointer = (
                ctypes.cast(capability_entries, ctypes.c_void_p)
                if capability_sids else None
            )
            security = self.SECURITY_CAPABILITIES(
                sid, capabilities_pointer, len(capability_sids), 0
            )
            child_policy = wintypes.DWORD(_PROCESS_CREATION_CHILD_PROCESS_RESTRICTED)
            command = ctypes.create_unicode_buffer(command_line)
            env = ctypes.create_unicode_buffer(_environment_block(environment))
            info = self.PROCESS_INFORMATION()
            if not self._update_attribute(
                attributes, 0, _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                ctypes.byref(security), ctypes.sizeof(security), None, None,
            ):
                _raise_last_error("UpdateProcThreadAttribute(SecurityCapabilities)")
            if not self._update_attribute(
                attributes, 0, _PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY,
                ctypes.byref(child_policy), ctypes.sizeof(child_policy), None, None,
            ):
                _raise_last_error("UpdateProcThreadAttribute(ChildProcessPolicy)")
            inherited_array = None
            if handles:
                inherited_array = (ctypes.c_void_p * len(handles))(
                    *(ctypes.c_void_p(handle).value for handle in handles)
                )
                if not self._update_attribute(
                    attributes, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                    ctypes.cast(inherited_array, ctypes.c_void_p),
                    ctypes.sizeof(inherited_array), None, None,
                ):
                    _raise_last_error("UpdateProcThreadAttribute(HandleList)")
            if not self._create_process(
                executable, command, None, None, bool(handles),
                _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT | _EXTENDED_STARTUPINFO_PRESENT,
                ctypes.cast(env, ctypes.c_void_p), cwd,
                ctypes.byref(startup), ctypes.byref(info),
            ):
                _raise_last_error("CreateProcessW(AppContainer, suspended)")
            if not info.hProcess or not info.hThread:
                owner = WindowsPartialProcessOwner(
                    api=self,
                    process_handle=info.hProcess or None,
                    thread_handle=info.hThread or None,
                    process_creation_uncertain=True,
                )
                try:
                    owner.close(timeout_ms=5000)
                except Exception as cleanup_exc:
                    _raise_setup_error_with_recovery(
                        "CreateProcessW returned incomplete process handles and "
                        "safe cleanup could not be completed: " + str(cleanup_exc),
                        cleanup_exc,
                        owner,
                    )
                raise SandboxSetupError(
                    "CreateProcessW returned incomplete process handles; "
                    "available handles were safely released."
                )
            return info.hProcess, info.hThread, int(info.dwProcessId)
        finally:
            self._delete_attributes(attributes)
            for sid_pointer in capability_pointers:
                self._local_free(sid_pointer)

    def assign_process(self, job, process) -> None:
        if not self._assign(job, process):
            _raise_last_error("AssignProcessToJobObject")

    def resume_thread(self, thread) -> int:
        result = int(self._resume(thread))
        if result == _MAX_DWORD:
            _raise_last_error("ResumeThread")
        return result

    def wait_process(self, process, timeout_ms: int) -> bool:
        result = int(self._wait_process(process, timeout_ms))
        if result == 0x00000000:  # WAIT_OBJECT_0
            return True
        if result == 0x00000102:  # WAIT_TIMEOUT
            return False
        if result == 0xFFFFFFFF:  # WAIT_FAILED
            _raise_last_error("WaitForSingleObject(process)")
        raise SandboxSetupError(f"Unexpected WaitForSingleObject result 0x{result:08X}.")

    def get_exit_code(self, process) -> int:
        code = self.wintypes.DWORD()
        if not self._get_exit_code(process, ctypes.byref(code)):
            _raise_last_error("GetExitCodeProcess")
        return int(code.value)

    def terminate_job(self, job) -> None:
        if not self._terminate(job, 0xE0000001):
            _raise_last_error("TerminateJobObject")

    def terminate_process(self, process) -> None:
        if not self._terminate_process(process, 0xE0000001):
            _raise_last_error("TerminateProcess")

    def close_handle(self, handle) -> None:
        if handle and not self._close(handle):
            _raise_last_error("CloseHandle")


@dataclass(frozen=True)
class ResumeAuthorization:
    """Opaque, immutable, one-run capability issued by the trusted gate verifier.

    The seal is an in-process construction guard, not a security boundary
    against hostile code already executing in the Host process.
    """

    run_id: str
    process_id: int
    appcontainer_name: str
    workspace_root: str
    limits_fingerprint: tuple[object, ...]
    evidence_references: tuple[str, ...]
    verifier_version: str
    nonce: str
    _seal: object = field(repr=False, compare=False)


_RESUME_AUTHORIZATION_SEAL = object()
_RESUME_AUTHORIZATIONS: weakref.WeakValueDictionary[str, ResumeAuthorization] = (
    weakref.WeakValueDictionary()
)


def _limits_fingerprint(limits: SandboxLimits) -> tuple[object, ...]:
    return (
        limits.wall_clock_timeout_seconds,
        limits.cpu_time_seconds,
        limits.cpu_quota_us,
        limits.cpu_period_us,
        limits.memory_bytes,
        limits.max_processes,
        limits.max_frame_bytes,
        limits.max_stderr_bytes,
        limits.workspace_bytes,
    )


def _issue_resume_authorization(
    worker: "WindowsSuspendedWorker",
    *,
    evidence_references: Sequence[str],
    verifier_version: str,
) -> ResumeAuthorization:
    """Internal issuance seam for the future trusted gate verifier.

    This helper does not verify ACLs, quotas, tokens, or storage. Production
    code must not call it until a real verifier has independently established
    every mandatory gate. Tests use it only to exercise the resume boundary.
    """
    if not isinstance(worker, WindowsSuspendedWorker):
        raise TypeError("worker must be a WindowsSuspendedWorker.")
    if worker.is_closed or worker.is_resumed:
        raise SandboxSetupError("Resume authorization requires a live suspended worker.")
    references = tuple(evidence_references)
    if not references or any(not isinstance(item, str) or not item.strip() for item in references):
        raise ValueError("Resume authorization requires non-empty evidence references.")
    if not isinstance(verifier_version, str) or not verifier_version.strip():
        raise ValueError("verifier_version must be a non-empty string.")
    if worker.workspace_root is None or worker.limits is None:
        raise SandboxSetupError("Worker identity is incomplete for resume authorization.")
    authorization = ResumeAuthorization(
        run_id=worker.run_id,
        process_id=worker.process_id,
        appcontainer_name=worker.profile.name,
        workspace_root=worker.workspace_root,
        limits_fingerprint=_limits_fingerprint(worker.limits),
        evidence_references=references,
        verifier_version=verifier_version,
        nonce=uuid.uuid4().hex,
        _seal=_RESUME_AUTHORIZATION_SEAL,
    )
    _RESUME_AUTHORIZATIONS[authorization.nonce] = authorization
    return authorization


class WindowsPartialProcessOwner:
    """Retain native handles after failed setup until process exit is confirmed.

    The setup exception exposes this owner as recovery_owner when immediate
    rollback cannot prove exit or close every acquired resource. The caller
    must retain it and retry close(); dropping the exception is not successful
    cleanup.
    """

    def __init__(
        self, *, api, process_handle=None, thread_handle=None, job_handle=None,
        job_assigned=False, ipc_endpoints=None, process_creation_uncertain=False,
    ):
        self._api = api
        self._process = process_handle
        self._thread = thread_handle
        self._job = job_handle
        self._job_assigned = bool(job_assigned)
        self._ipc = ipc_endpoints
        self._process_creation_uncertain = bool(process_creation_uncertain)
        self._closed = False

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def retained_handles(self) -> tuple[object, ...]:
        return tuple(
            handle for handle in (self._thread, self._process, self._job)
            if handle
        )

    def adopt(self, *, job_handle=None, job_assigned=False, ipc_endpoints=None) -> None:
        """Adopt outer-factory resources when native creation raised mid-flight."""
        if self._closed:
            raise RuntimeError("Cannot add resources to a closed partial Worker owner.")
        if job_handle is not None:
            if self._job is not None:
                raise RuntimeError("Partial Worker owner already has a Job handle.")
            self._job = job_handle
            self._job_assigned = bool(job_assigned)
        if ipc_endpoints is not None:
            if self._ipc is not None:
                raise RuntimeError("Partial Worker owner already has IPC endpoints.")
            self._ipc = ipc_endpoints

    def close(self, *, timeout_ms: int = 5000) -> None:
        """Terminate if necessary, confirm exit, then close retained owners."""
        if self._closed:
            return
        if (
            isinstance(timeout_ms, bool)
            or not isinstance(timeout_ms, int)
            or not 0 <= timeout_ms <= _MAX_DWORD
        ):
            raise ValueError("timeout_ms must be a Windows DWORD.")

        if self._process_creation_uncertain and not self._process:
            raise SandboxSetupError(
                "CreateProcessW reported success without a process HANDLE; "
                "the remaining native handles are retained for manual recovery."
            )
        if self._process:
            exited = self._api.wait_process(self._process, 0)
            if not exited:
                try:
                    if self._job and self._job_assigned:
                        self._api.terminate_job(self._job)
                    else:
                        self._api.terminate_process(self._process)
                except Exception:
                    # A failed termination request is not proof the process
                    # remains alive; still perform the authoritative wait.
                    pass
                if not self._api.wait_process(self._process, timeout_ms):
                    raise SandboxSetupError(
                        "Partial Windows Worker process exit is not confirmed; "
                        "native handles remain retained for recovery."
                    )
            self._api.get_exit_code(self._process)

        errors: list[str] = []
        for attr in ("_thread", "_process", "_job"):
            handle = getattr(self, attr)
            if not handle:
                continue
            try:
                self._api.close_handle(handle)
                setattr(self, attr, None)
            except Exception as exc:
                errors.append(f"CloseHandle failed: {exc}")
        if self._ipc is not None:
            try:
                self._ipc.close()
                self._ipc = None
            except Exception as exc:
                errors.append(f"IPC pipe cleanup failed: {exc}")
        if errors:
            raise SandboxSetupError(
                "Partial Windows Worker cleanup remains incomplete: "
                + " ".join(errors)
            )
        self._closed = True


class WindowsPartialProcessRecoveryRegistry:
    """Durably retain partial Worker owners for a prepared-resource lifetime.

    Prepared resource bundles should call retain() when a setup exception
    carries recovery_owner, and drain this registry before releasing IPC,
    workspace, profile, or other provisioning resources.
    """

    def __init__(self) -> None:
        self._owners: list[WindowsPartialProcessOwner] = []
        self._lock = threading.RLock()

    @property
    def retained_owners(self) -> tuple[WindowsPartialProcessOwner, ...]:
        with self._lock:
            return tuple(self._owners)

    def retain(self, owner: WindowsPartialProcessOwner) -> None:
        if not isinstance(owner, WindowsPartialProcessOwner):
            raise TypeError("Only WindowsPartialProcessOwner instances may be retained.")
        with self._lock:
            if owner.is_closed:
                return
            if all(existing is not owner for existing in self._owners):
                self._owners.append(owner)

    def close_all(self, *, timeout_ms: int = 5000) -> None:
        """Retry every retained owner; remove only owners proven fully closed."""
        errors: list[str] = []
        with self._lock:
            for owner in tuple(self._owners):
                try:
                    owner.close(timeout_ms=timeout_ms)
                except Exception as exc:
                    errors.append(str(exc))
                if owner.is_closed:
                    self._owners.remove(owner)
            if self._owners:
                errors.append(
                    f"{len(self._owners)} partial Worker owner(s) remain retained."
                )
            if errors:
                raise SandboxSetupError(
                    "Partial Worker recovery remains incomplete: " + " ".join(errors)
                )


def _raise_setup_error_with_recovery(
    message: str, original: BaseException, owner: WindowsPartialProcessOwner
) -> None:
    error = SandboxSetupError(message)
    error.recovery_owner = owner
    raise error from original


@dataclass
class WindowsSuspendedWorker:
    """Owns a suspended AppContainer process and its configured Job Object."""

    job_handle: object
    process_handle: object
    thread_handle: object
    process_id: int
    profile: WindowsAppContainerProfile = field(repr=False)
    _api: _WindowsProcessApi = field(repr=False)
    pipe_endpoints: object | None = field(default=None, repr=False)
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    workspace_root: str | None = field(default=None, repr=False)
    limits: SandboxLimits | None = field(default=None, repr=False)
    protocol_session: ProtocolSession | None = field(default=None, init=False, repr=False)
    _resume_authorization_consumed: bool = field(default=False, init=False, repr=False)
    _resume_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _resumed: bool = field(default=False, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    @property
    def is_resumed(self) -> bool:
        return self._resumed

    @property
    def is_closed(self) -> bool:
        return self._closed

    def resume(self, authorization: ResumeAuthorization | None = None) -> None:
        # Serialize the one-time capability check/consume with the native call.
        with self._resume_lock:
            if self._closed:
                raise SandboxSetupError("Cannot resume a closed Windows worker.")
            if self._resumed:
                raise SandboxSetupError("The Windows worker has already been resumed.")
            if self._resume_authorization_consumed:
                raise SandboxSetupError("The Windows worker resume authorization has already been consumed.")
            if not isinstance(authorization, ResumeAuthorization):
                raise SandboxSetupError("A trusted run-bound resume authorization is required.")
            if (
                authorization._seal is not _RESUME_AUTHORIZATION_SEAL
                or _RESUME_AUTHORIZATIONS.get(authorization.nonce) is not authorization
            ):
                raise SandboxSetupError("Resume authorization was not issued by the trusted verifier.")
            if (
                authorization.run_id != self.run_id
                or authorization.process_id != self.process_id
                or authorization.appcontainer_name != self.profile.name
                or self.workspace_root is None
                or authorization.workspace_root != self.workspace_root
                or self.limits is None
                or authorization.limits_fingerprint != _limits_fingerprint(self.limits)
                or not authorization.evidence_references
                or not authorization.verifier_version
            ):
                raise SandboxSetupError("Resume authorization does not match this Worker run and security evidence.")
            # Consume before the native call: even a failed ResumeThread attempt
            # cannot make the same authorization replayable.
            _RESUME_AUTHORIZATIONS.pop(authorization.nonce, None)
            self._resume_authorization_consumed = True
            previous_count = self._api.resume_thread(self.thread_handle)
            if previous_count != 1:
                try:
                    self._api.terminate_job(self.job_handle)
                finally:
                    raise SandboxSetupError(
                        f"Unexpected primary-thread suspend count {previous_count}; worker was terminated."
                    )
            self._resumed = True

    def wait_for_exit(self, timeout_ms: int) -> int | None:
        """Wait for a resumed worker; return its exit code or None on timeout."""
        if self._closed:
            raise SandboxSetupError("Cannot wait for a closed Windows worker.")
        if not self._resumed:
            raise SandboxSetupError("Cannot wait for a Windows worker that is still suspended.")
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 0 <= timeout_ms <= _MAX_DWORD:
            raise ValueError("timeout_ms must be an integer in the Windows DWORD range.")
        if not self._api.wait_process(self.process_handle, timeout_ms):
            return None
        return self._api.get_exit_code(self.process_handle)

    def terminate_and_wait(self, timeout_ms: int) -> int:
        """Terminate the Job if needed and prove the primary process has exited."""
        if self._closed:
            raise SandboxSetupError("Cannot terminate a closed Windows worker.")
        if (
            isinstance(timeout_ms, bool)
            or not isinstance(timeout_ms, int)
            or not 0 <= timeout_ms <= _MAX_DWORD
        ):
            raise ValueError("timeout_ms must be an integer in the Windows DWORD range.")
        if self._api.wait_process(self.process_handle, 0):
            return self._api.get_exit_code(self.process_handle)
        self._api.terminate_job(self.job_handle)
        if not self._api.wait_process(self.process_handle, timeout_ms):
            raise SandboxSetupError(
                "The Windows worker did not exit after Job Object termination."
            )
        return self._api.get_exit_code(self.process_handle)

    def perform_ipc_handshake(self) -> ProtocolSession:
        """Complete hello/ready and attach the run-scoped application session."""
        if self._closed:
            raise SandboxSetupError("Cannot handshake with a closed Windows worker.")
        if not self._resumed:
            raise SandboxSetupError("Cannot handshake before the Windows worker is resumed.")
        if self.pipe_endpoints is None:
            raise SandboxSetupError("This Windows worker was created without IPC endpoints.")
        if self.protocol_session is not None:
            raise SandboxSetupError("The Windows worker IPC handshake has already completed.")
        from .ipc import host_handshake
        handshake_ids = host_handshake(
            self.pipe_endpoints.worker_to_host,
            self.pipe_endpoints.host_to_worker,
            run_id=self.pipe_endpoints.run_id,
        )
        self.protocol_session = ProtocolSession(
            self.pipe_endpoints.run_id,
            handshake_message_ids=handshake_ids,
        )
        return self.protocol_session

    def close(self, *, timeout_ms: int = 5000) -> None:
        """Terminate if necessary, confirm process exit, then release owned handles."""
        if self._closed:
            return

        # Never close the process, Job, or IPC handles while the Worker may
        # still be running. If exit cannot be confirmed, retain ownership so a
        # Supervisor can continue recovery rather than silently releasing it.
        self.terminate_and_wait(timeout_ms)

        errors: list[str] = []
        if self.protocol_session is not None:
            try:
                if self.protocol_session.state not in {
                    ProtocolState.CLOSED, ProtocolState.TERMINAL, ProtocolState.FAILED
                }:
                    self.protocol_session.mark_transport_failed()
                if self.protocol_session.state is not ProtocolState.CLOSED:
                    self.protocol_session.close()
            except Exception as exc:
                errors.append(f"Protocol session cleanup failed: {exc}")
        for handle in (self.thread_handle, self.process_handle, self.job_handle):
            try:
                self._api.close_handle(handle)
            except Exception as exc:
                errors.append(f"CloseHandle failed: {exc}")
        if self.pipe_endpoints is not None:
            try:
                self.pipe_endpoints.close()
            except Exception as exc:
                errors.append(f"IPC pipe cleanup failed: {exc}")
        self._closed = True
        if errors:
            raise SandboxSetupError("Windows worker cleanup was incomplete: " + " ".join(errors))


def create_suspended_windows_worker(
    config: SandboxConfig,
    profile: WindowsAppContainerProfile,
    *,
    arguments: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    ipc_endpoints: object | None = None,
    _api: _WindowsProcessApi | None = None,
) -> WindowsSuspendedWorker:
    """Create an AppContainer worker, configure/assign its Job, and keep it suspended.

    This function intentionally does not call ResumeThread. Filesystem ACLs and
    a genuine hard workspace quota are separate mandatory gates still pending.
    """
    if sys.platform != "win32" and _api is None:
        raise SandboxUnavailableError("The Windows worker backend requires Windows.")
    if not isinstance(config, SandboxConfig):
        raise TypeError("config must be a SandboxConfig.")
    if not isinstance(profile, WindowsAppContainerProfile) or profile.is_closed:
        raise SandboxSetupError("An open, owned AppContainer profile is required.")
    if config.workspace_root is None or not config.workspace_root.is_dir():
        raise SandboxSetupError("An existing per-run workspace directory is required.")
    if not config.worker_entrypoint.is_file():
        raise SandboxSetupError("The configured worker executable does not exist.")

    api = _api if _api is not None else _CtypesWindowsProcessApi()
    if environment is None:
        # The explicit lpEnvironment passed to CreateProcessW replaces the
        # broker environment. Windows AppContainer startup also expects the
        # container-specific LOCALAPPDATA path, not the host user's path.
        local_app_data = (
            str(config.workspace_root)
            if _api is not None
            else _appcontainer_local_app_data_path(profile)
        )
        env = _default_worker_environment(config, local_app_data=local_app_data)
    else:
        env = dict(environment)
    allowed_environment = {
        "localappdata", "systemroot", "windir", "path", "temp", "tmp",
        "pythonnousersite", "pythondontwritebytecode",
    }
    if any(not isinstance(key, str) or key.casefold() not in allowed_environment for key in env):
        raise ValueError("Worker environment contains a variable outside the explicit allowlist.")
    normalized_environment_keys = {key.casefold() for key in env}
    if not {"localappdata", "systemroot", "windir", "path", "temp", "tmp"} <= normalized_environment_keys:
        raise ValueError("Worker environment is missing a required AppContainer, runtime, or workspace variable.")
    _environment_block(env)  # validate duplicate names and NULs before native setup
    # Force isolated mode and disable site initialization. The trusted worker
    # bootstrap must explicitly load only approved dependency paths.
    inherited_handles = ()
    if ipc_endpoints is not None:
        inherited_handles = tuple(ipc_endpoints.inherited_handles)
        _validate_inherited_handle_list(inherited_handles)
        arguments = (
            *arguments, "--ipc-self-check", str(inherited_handles[0]),
            str(inherited_handles[1]), str(ipc_endpoints.run_id),
        )
    command = _command_line(config.worker_entrypoint, ("-I", "-S", *arguments))
    job = process = thread = None
    assigned = False
    try:
        job = api.create_job()
        if not job:
            raise SandboxSetupError("CreateJobObject returned an invalid handle.")
        api.configure_job(job, config.limits)
        api.verify_job(job, config.limits)
        process, thread, process_id = api.create_suspended_process(
            str(config.worker_entrypoint), command, profile.sid,
            str(config.workspace_root), env,
            inherited_handles=inherited_handles,
        )
        if ipc_endpoints is not None:
            # The child has its inherited copies now; retaining Host copies of
            # child endpoints would suppress EOF and leak HANDLEs.
            ipc_endpoints.close_child_handles()
        if not process or not thread or process_id <= 0:
            raise SandboxSetupError("The native process creation API returned invalid process information.")
        api.assign_process(job, process)
        assigned = True
        api.verify_job(job, config.limits)
        return WindowsSuspendedWorker(
            job_handle=job, process_handle=process, thread_handle=thread,
            process_id=process_id, profile=profile, _api=api,
            pipe_endpoints=ipc_endpoints,
            run_id=str(ipc_endpoints.run_id) if ipc_endpoints is not None else str(uuid.uuid4()),
            workspace_root=str(config.workspace_root.resolve()),
            limits=config.limits,
        )
    except Exception as exc:
        owner = getattr(exc, "recovery_owner", None)
        if isinstance(owner, WindowsPartialProcessOwner):
            owner.adopt(
                job_handle=job,
                job_assigned=assigned,
                ipc_endpoints=ipc_endpoints,
            )
        else:
            owner = WindowsPartialProcessOwner(
                api=api,
                process_handle=process,
                thread_handle=thread,
                job_handle=job,
                job_assigned=assigned,
                ipc_endpoints=ipc_endpoints,
            )
        try:
            owner.close(timeout_ms=5000)
        except Exception as cleanup_exc:
            _raise_setup_error_with_recovery(
                "Windows worker setup failed and cleanup remains incomplete: "
                + str(cleanup_exc),
                exc,
                owner,
            )
        if isinstance(exc, (SandboxSetupError, SandboxUnavailableError, TypeError, ValueError)):
            raise
        raise SandboxSetupError("Unable to create and assign the suspended Windows worker.") from exc


def _create_suspended_windows_fixed_code_probe(
    executable: Path,
    arguments: Sequence[str],
    working_directory: Path,
    profile: WindowsAppContainerProfile,
    limits: SandboxLimits,
    environment: Mapping[str, str],
    *,
    capability_sids: Sequence[str] = (),
    _api: _WindowsProcessApi | None = None,
) -> WindowsSuspendedWorker:
    """Create a suspended AppContainer process for a fixed, trusted native probe.

    This narrow test-support entry point does not add Python interpreter flags.
    It is not a production plugin launcher. The caller must supply repository-
    authored fixed code, keep the process suspended until the Job is verified,
    and explicitly own the decision to resume it.
    """
    if sys.platform != "win32" and _api is None:
        raise SandboxUnavailableError(
            "The Windows fixed-code probe launcher requires a Windows host."
        )
    executable = Path(executable)
    working_directory = Path(working_directory)
    if not executable.is_absolute() or not executable.is_file():
        raise SandboxSetupError("The fixed-code probe executable must be an existing absolute file.")
    if not working_directory.is_absolute() or not working_directory.is_dir():
        raise SandboxSetupError("The fixed-code probe working directory must be an existing absolute directory.")
    if not isinstance(profile, WindowsAppContainerProfile) or profile.is_closed:
        raise SandboxSetupError("An open, owned AppContainer profile is required.")
    if not isinstance(limits, SandboxLimits):
        raise TypeError("limits must be a SandboxLimits instance.")
    if not isinstance(environment, Mapping):
        raise TypeError("environment must be a mapping of trusted strings.")

    allowed_environment = {
        "localappdata", "systemroot", "windir", "path", "temp", "tmp",
    }
    if any(
        not isinstance(key, str) or key.casefold() not in allowed_environment
        for key in environment
    ):
        raise ValueError("Fixed-code probe environment contains a variable outside the allowlist.")
    required = {"localappdata", "systemroot", "windir", "path", "temp", "tmp"}
    if not required <= {key.casefold() for key in environment}:
        raise ValueError("Fixed-code probe environment is missing a required variable.")
    _environment_block(environment)
    if isinstance(capability_sids, (str, bytes)) or len(capability_sids) > 1:
        raise ValueError("The fixed-code probe accepts at most one capability SID.")
    for capability_sid in capability_sids:
        if not isinstance(capability_sid, str) or not capability_sid.startswith("S-1-15-3-"):
            raise ValueError("Invalid fixed-code probe capability SID.")
    command = _command_line(executable, arguments)

    api = _api if _api is not None else _CtypesWindowsProcessApi()
    job = process = thread = None
    assigned = False
    try:
        job = api.create_job()
        if not job:
            raise SandboxSetupError("CreateJobObject returned an invalid handle.")
        api.configure_job(job, limits)
        api.verify_job(job, limits)
        process, thread, process_id = api.create_suspended_process(
            str(executable), command, profile.sid, str(working_directory), environment,
            capability_sids=tuple(capability_sids),
        )
        if not process or not thread or process_id <= 0:
            raise SandboxSetupError(
                "The native fixed-code probe process API returned invalid process information."
            )
        api.assign_process(job, process)
        assigned = True
        api.verify_job(job, limits)
        return WindowsSuspendedWorker(
            job_handle=job,
            process_handle=process,
            thread_handle=thread,
            process_id=process_id,
            profile=profile,
            _api=api,
        )
    except Exception as exc:
        owner = getattr(exc, "recovery_owner", None)
        if isinstance(owner, WindowsPartialProcessOwner):
            owner.adopt(job_handle=job, job_assigned=assigned)
        else:
            owner = WindowsPartialProcessOwner(
                api=api,
                process_handle=process,
                thread_handle=thread,
                job_handle=job,
                job_assigned=assigned,
            )
        try:
            owner.close(timeout_ms=5000)
        except Exception as cleanup_exc:
            _raise_setup_error_with_recovery(
                "Fixed-code probe setup failed and cleanup remains incomplete: "
                + str(cleanup_exc),
                exc,
                owner,
            )
        if isinstance(exc, (SandboxSetupError, SandboxUnavailableError, TypeError, ValueError)):
            raise
        raise SandboxSetupError(
            "Unable to create and assign the suspended fixed-code AppContainer probe."
        ) from exc
