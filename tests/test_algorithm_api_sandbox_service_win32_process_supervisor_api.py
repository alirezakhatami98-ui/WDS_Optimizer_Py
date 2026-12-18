"""Tests for the injected Win32 process-supervisor adapter.

Native tests are opt-in and use only a fixed repository-owned Python child.
They do not install a Service, impersonate a client, or execute user code.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import (
    CREATE_SUSPENDED,
    EXTENDED_STARTUPINFO_PRESENT,
    HANDLE_FLAG_INHERIT,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
    PROC_THREAD_ATTRIBUTE_JOB_LIST,
    WAIT_OBJECT_0,
    WAIT_TIMEOUT,
    Win32ProcessSupervisorApi,
)


class _FakeFunction:
    def __init__(self):
        self.argtypes = None
        self.restype = None
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return 1


class _FakeKernel32:
    _names = (
        "InitializeProcThreadAttributeList", "UpdateProcThreadAttribute",
        "DeleteProcThreadAttributeList", "CreateProcessW", "CreateJobObjectW",
        "SetInformationJobObject", "IsProcessInJob", "ResumeThread",
        "WaitForSingleObject", "TerminateProcess", "GetExitCodeProcess",
        "CreatePipe", "SetHandleInformation", "GetHandleInformation",
        "CreateEventW", "SetEvent", "ReadFile", "WriteFile", "PeekNamedPipe", "CloseHandle",
    )

    def __init__(self):
        for name in self._names:
            setattr(self, name, _FakeFunction())


def test_adapter_construction_configures_prototypes_without_native_calls():
    kernel32 = _FakeKernel32()
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 0)

    assert api.owner_thread_id > 0
    assert all(getattr(kernel32, name).calls == [] for name in kernel32._names)
    assert kernel32.CreateProcessW.restype is ctypes.c_int
    assert kernel32.UpdateProcThreadAttribute.restype is ctypes.c_int


def test_win32_constants_match_extended_startup_and_job_attribute_contract():
    assert CREATE_SUSPENDED == 0x00000004
    assert EXTENDED_STARTUPINFO_PRESENT == 0x00080000
    assert HANDLE_FLAG_INHERIT == 0x00000001
    assert JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x00002000
    assert PROC_THREAD_ATTRIBUTE_HANDLE_LIST == 0x00020002
    assert PROC_THREAD_ATTRIBUTE_JOB_LIST == 0x0002000D


def test_process_creation_rejects_duplicate_or_job_handle_in_inheritance_list():
    kernel32 = _FakeKernel32()
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 0)

    with pytest.raises(ValueError, match="duplicates"):
        api.create_suspended_process_in_job(
            sys.executable, "python.exe -I -c pass",
            inherited_handles=(101, 101), job_handle=202,
        )
    with pytest.raises(ValueError, match="must not be inherited"):
        api.create_suspended_process_in_job(
            sys.executable, "python.exe -I -c pass",
            inherited_handles=(101, 202), job_handle=202,
        )


_CHILD_SCRIPT = r"""
import ctypes, os, sys
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                              ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
kernel32.ReadFile.restype = ctypes.c_int
kernel32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                               ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
kernel32.WriteFile.restype = ctypes.c_int
kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.SetEvent.restype = ctypes.c_int

read_handle, write_handle, sentinel_handle = map(int, sys.argv[1:4])
mode = sys.argv[4]

def write_bytes(data):
    buffer = ctypes.create_string_buffer(data, len(data))
    done = ctypes.c_uint32()
    if not kernel32.WriteFile(write_handle, buffer, len(data), ctypes.byref(done), None):
        os._exit(31)
    if done.value != len(data):
        os._exit(32)

def read_bytes(size):
    output = bytearray()
    while len(output) < size:
        buffer = ctypes.create_string_buffer(size - len(output))
        done = ctypes.c_uint32()
        if not kernel32.ReadFile(read_handle, buffer, size - len(output),
                                 ctypes.byref(done), None):
            os._exit(33)
        if not done.value:
            os._exit(34)
        output.extend(buffer.raw[:done.value])
    return bytes(output)

write_bytes(b"READY")
if mode == "graceful":
    if read_bytes(4) != b"STOP":
        os._exit(35)
    leaked = bool(kernel32.SetEvent(ctypes.c_void_p(sentinel_handle)))
    write_bytes(b"LEAK" if leaked else b"OK")
    os._exit(0)
elif mode == "block":
    read_bytes(4)
    os._exit(36)
os._exit(37)
"""


def _native_api():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    return Win32ProcessSupervisorApi(kernel32, last_error=ctypes.get_last_error)


def _start_native_child(api, mode):
    job = api.create_job_kill_on_close()
    parent_to_child_read, parent_to_child_write = api.create_pipe()
    child_to_parent_read, child_to_parent_write = api.create_pipe()
    sentinel = api.create_event(inheritable=True)
    created = None
    try:
        api.set_handle_inheritable(parent_to_child_write, False)
        api.set_handle_inheritable(child_to_parent_read, False)
        args = [
            sys.executable, "-I", "-c", _CHILD_SCRIPT,
            str(parent_to_child_read), str(child_to_parent_write),
            str(sentinel), mode,
        ]
        command_line = subprocess.list2cmdline(args)
        created = api.create_suspended_process_in_job(
            sys.executable,
            command_line,
            inherited_handles=(parent_to_child_read, child_to_parent_write),
            job_handle=job,
        )
        # Parent must close its copies of child-side handles before resuming.
        api.close_handle(parent_to_child_read)
        parent_to_child_read = None
        api.close_handle(child_to_parent_write)
        child_to_parent_write = None
        assert api.is_process_in_job(created.process_handle, job)
        assert api.resume_thread(created.thread_handle) == 1
        assert api.read_exact(child_to_parent_read, 5) == b"READY"
        return {
            "job": job,
            "to_child": parent_to_child_write,
            "from_child": child_to_parent_read,
            "sentinel": sentinel,
            "created": created,
            "extra_handles": (parent_to_child_read, child_to_parent_write),
        }
    except BaseException:
        if created is not None:
            try:
                api.terminate_process(created.process_handle, 0xE0424242)
                api.wait_for_single_object(created.process_handle, 10000)
            except Exception:
                pass
            for handle in (created.thread_handle, created.process_handle):
                try:
                    api.close_handle(handle)
                except Exception:
                    pass
        for handle in (
            parent_to_child_read, parent_to_child_write,
            child_to_parent_read, child_to_parent_write, sentinel, job,
        ):
            if handle is not None:
                try:
                    api.close_handle(handle)
                except Exception:
                    pass
        raise


def _cleanup_native_child(api, state):
    created = state["created"]
    try:
        if api.wait_for_single_object(created.process_handle, 0) == WAIT_TIMEOUT:
            api.terminate_process(created.process_handle, 0xE0424242)
            assert api.wait_for_single_object(created.process_handle, 10000) == WAIT_OBJECT_0
    finally:
        for handle in (
            state["to_child"], state["from_child"], state["sentinel"],
            created.thread_handle, created.process_handle, state["job"],
        ):
            if handle is not None:
                try:
                    api.close_handle(handle)
                except Exception:
                    pass


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows APIs")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NATIVE_SUPERVISOR_PROBE") != "1",
    reason="explicit opt-in native process/Job Object probe",
)
def test_native_suspended_child_job_membership_handle_allowlist_and_graceful_exit():
    api = _native_api()
    state = _start_native_child(api, "graceful")
    try:
        api.write_all(state["to_child"], b"STOP")
        assert api.wait_for_single_object(state["created"].process_handle, 10000) == WAIT_OBJECT_0
        assert api.get_exit_code_process(state["created"].process_handle) == 0
        # The inheritable sentinel was deliberately excluded from HANDLE_LIST.
        assert api.read_exact(state["from_child"], 2) == b"OK"
    finally:
        _cleanup_native_child(api, state)


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows APIs")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NATIVE_SUPERVISOR_PROBE") != "1",
    reason="explicit opt-in native process/Job Object probe",
)
def test_native_retained_process_handle_observes_forced_termination():
    api = _native_api()
    state = _start_native_child(api, "block")
    try:
        api.terminate_process(state["created"].process_handle, 0xE0424242)
        assert api.wait_for_single_object(state["created"].process_handle, 10000) == WAIT_OBJECT_0
        assert api.get_exit_code_process(state["created"].process_handle) == 0xE0424242
    finally:
        _cleanup_native_child(api, state)


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows APIs")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NATIVE_SUPERVISOR_PROBE") != "1",
    reason="explicit opt-in native process/Job Object probe",
)
def test_native_closing_last_job_handle_terminates_child():
    api = _native_api()
    state = _start_native_child(api, "block")
    try:
        # The child is blocked on its private control pipe and has no inherited
        # or duplicated Job handle. Closing this coordinator-owned handle is
        # therefore the last-handle-close event under test.
        job_handle = state["job"]
        state["job"] = None
        api.close_handle(job_handle)
        assert (
            api.wait_for_single_object(state["created"].process_handle, 10000)
            == WAIT_OBJECT_0
        )
    finally:
        _cleanup_native_child(api, state)
