"""Tests for the injected Win32 process-supervisor adapter.

Native tests are opt-in and use only a fixed repository-owned Python child.
They do not install a Service, impersonate a client, or execute user code.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
from pathlib import Path
import sys
import time

import pytest


def _read_ascii_ready_marker(path: Path, coordinator: subprocess.Popen, *, timeout_seconds: float = 5.0) -> int:
    """Read an atomically published marker despite transient Windows file-sharing denials."""
    deadline = time.monotonic() + timeout_seconds
    last_error: OSError | None = None
    while True:
        try:
            return int(path.read_text(encoding="ascii").strip())
        except (PermissionError, FileNotFoundError) as exc:
            last_error = exc
            if coordinator.poll() is not None:
                stderr = coordinator.stderr.read() if coordinator.stderr else ""
                raise AssertionError(
                    "coordinator exited while its readiness marker was being read: "
                    f"rc={coordinator.returncode}, stderr={stderr!r}"
                ) from exc
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"readiness marker remained inaccessible after {timeout_seconds:.1f}s: "
                    f"path={str(path)!r}, error={last_error!r}"
                ) from exc
            time.sleep(0.01)


from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import (
    CREATE_SUSPENDED,
    EXTENDED_STARTUPINFO_PRESENT,
    HANDLE_FLAG_INHERIT,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
    PROC_THREAD_ATTRIBUTE_JOB_LIST,
    PROCESS_INFORMATION,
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



class _JobSetupFailureKernel32(_FakeKernel32):
    def __init__(self, *, set_job_ok=True, handle_query_ok=True, inheritable=False, close_ok=True):
        super().__init__()
        self.close_count = 0

        def create_job(*args):
            self.CreateJobObjectW.calls.append(args)
            return 0x515

        def set_job(*args):
            self.SetInformationJobObject.calls.append(args)
            return int(set_job_ok)

        def get_info(handle, flags_pointer):
            self.GetHandleInformation.calls.append((handle, flags_pointer))
            if not handle_query_ok:
                return 0
            ctypes.cast(flags_pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value = (
                HANDLE_FLAG_INHERIT if inheritable else 0
            )
            return 1

        def close(handle):
            self.CloseHandle.calls.append((handle,))
            self.close_count += 1
            return int(close_ok)

        self.CreateJobObjectW = _CallableFunction(create_job)
        self.SetInformationJobObject = _CallableFunction(set_job)
        self.GetHandleInformation = _CallableFunction(get_info)
        self.CloseHandle = _CallableFunction(close)


def test_job_setup_failure_closes_handle_and_preserves_primary_win32_error():
    kernel32 = _JobSetupFailureKernel32(set_job_ok=False, close_ok=True)
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 5)

    with pytest.raises(Exception, match="SetInformationJobObject.*5"):
        api.create_job_kill_on_close()

    assert kernel32.close_count == 1


def test_job_setup_failure_chains_close_handle_failure():
    kernel32 = _JobSetupFailureKernel32(set_job_ok=False, close_ok=False)
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 5)

    with pytest.raises(Exception, match="SetInformationJobObject.*5") as caught:
        api.create_job_kill_on_close()

    assert kernel32.close_count == 1
    assert caught.value.__cause__ is not None
    assert "CloseHandle" in str(caught.value.__cause__)


def test_inheritable_job_handle_is_rejected_and_cleanup_is_checked():
    kernel32 = _JobSetupFailureKernel32(inheritable=True, close_ok=False)
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 6)

    with pytest.raises(RuntimeError, match="must be non-inheritable") as caught:
        api.create_job_kill_on_close()

    assert kernel32.close_count == 1
    assert caught.value.__cause__ is not None
    assert "CloseHandle" in str(caught.value.__cause__)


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


class _CallableFunction:
    def __init__(self, callback):
        self.argtypes = None
        self.restype = None
        self.calls = []
        self._callback = callback

    def __call__(self, *args):
        return self._callback(*args)



class _AttributeListFailureKernel32(_FakeKernel32):
    """Fake the attribute-list setup and fail a selected attribute update."""

    def __init__(self, failed_update):
        super().__init__()
        self.failed_update = failed_update
        self.update_count = 0
        self.delete_count = 0

        def initialize(*args):
            self.InitializeProcThreadAttributeList.calls.append(args)
            if args[0] is None:
                ctypes.cast(args[3], ctypes.POINTER(ctypes.c_size_t)).contents.value = 128
                return 0
            return 1

        def update(*args):
            self.UpdateProcThreadAttribute.calls.append(args)
            self.update_count += 1
            return int(self.update_count != self.failed_update)

        def delete(*args):
            self.DeleteProcThreadAttributeList.calls.append(args)
            self.delete_count += 1

        def get_handle_information(handle, flags_pointer):
            self.GetHandleInformation.calls.append((handle, flags_pointer))
            flags = 0 if int(handle) == 202 else HANDLE_FLAG_INHERIT
            ctypes.cast(flags_pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value = flags
            return 1

        self.InitializeProcThreadAttributeList = _CallableFunction(initialize)
        self.UpdateProcThreadAttribute = _CallableFunction(update)
        self.DeleteProcThreadAttributeList = _CallableFunction(delete)
        self.GetHandleInformation = _CallableFunction(get_handle_information)



class _CreateProcessFailureKernel32(_AttributeListFailureKernel32):
    """Complete attribute setup, then fail CreateProcessW deterministically."""

    def __init__(self):
        super().__init__(failed_update=0)

        def create_process(*args):
            self.CreateProcessW.calls.append(args)
            return 0

        self.CreateProcessW = _CallableFunction(create_process)


class _JobOnlyProcessCreationKernel32(_AttributeListFailureKernel32):
    """Capture a JOB_LIST-only suspended process creation with inheritance disabled."""

    def __init__(self):
        super().__init__(failed_update=0)

        def create_process(*args):
            self.CreateProcessW.calls.append(args)
            info = ctypes.cast(
                args[9], ctypes.POINTER(PROCESS_INFORMATION)
            ).contents
            info.hProcess = 0x303
            info.hThread = 0x404
            info.dwProcessId = 303
            info.dwThreadId = 404
            return 1

        self.CreateProcessW = _CallableFunction(create_process)


def test_job_only_process_creation_disables_handle_inheritance():
    kernel32 = _JobOnlyProcessCreationKernel32()
    # The sizing call must report ERROR_INSUFFICIENT_BUFFER (122).
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 122)

    created = api.create_suspended_process_in_job_without_inherited_handles(
        sys.executable, "python.exe -I -c pass", job_handle=202,
    )

    assert created.process_handle == 0x303
    assert created.thread_handle == 0x404
    assert created.process_id == 303
    assert created.thread_id == 404
    assert kernel32.update_count == 1
    assert len(kernel32.UpdateProcThreadAttribute.calls) == 1
    update_args = kernel32.UpdateProcThreadAttribute.calls[0]
    assert update_args[2] == PROC_THREAD_ATTRIBUTE_JOB_LIST
    create_args = kernel32.CreateProcessW.calls[0]
    assert create_args[4] is False
    assert create_args[5] & EXTENDED_STARTUPINFO_PRESENT
    assert create_args[5] & CREATE_SUSPENDED
    assert kernel32.delete_count == 1
    assert kernel32.CloseHandle.calls == []


@pytest.mark.parametrize(
    "application_name,command_line",
    [
        ("bad\x00.exe", "python.exe -I -c pass"),
        (sys.executable, "python.exe -I -c bad\x00"),
    ],
)
def test_job_only_process_creation_rejects_embedded_nul(application_name, command_line):
    kernel32 = _FakeKernel32()
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: 0)

    with pytest.raises(ValueError, match="NUL-free"):
        api.create_suspended_process_in_job_without_inherited_handles(
            application_name, command_line, job_handle=202,
        )

    assert all(getattr(kernel32, name).calls == [] for name in kernel32._names)


def test_job_only_attribute_failure_never_creates_process_and_deletes_list():
    kernel32 = _AttributeListFailureKernel32(failed_update=1)
    errors = iter((122, 87))
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: next(errors))

    with pytest.raises(Exception, match="Win32 error 87"):
        api.create_suspended_process_in_job_without_inherited_handles(
            sys.executable, "python.exe -I -c pass", job_handle=202,
        )

    assert kernel32.update_count == 1
    assert kernel32.delete_count == 1
    assert kernel32.CreateProcessW.calls == []


def test_create_process_failure_deletes_attribute_list_and_returns_no_handles():
    kernel32 = _CreateProcessFailureKernel32()
    errors = iter((122, 5))
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: next(errors))

    with pytest.raises(Exception, match="Win32 error 5"):
        api.create_suspended_process_in_job(
            sys.executable,
            "python.exe -I -c pass",
            inherited_handles=(101, 102),
            job_handle=202,
        )

    assert kernel32.update_count == 2
    assert len(kernel32.CreateProcessW.calls) == 1
    assert kernel32.delete_count == 1
    assert kernel32.CloseHandle.calls == []



@pytest.mark.parametrize("failed_update", [1, 2])
def test_attribute_list_failure_deletes_initialized_list_and_never_creates_process(failed_update):
    kernel32 = _AttributeListFailureKernel32(failed_update)
    errors = iter((122, 87))
    api = Win32ProcessSupervisorApi(kernel32, last_error=lambda: next(errors))

    with pytest.raises(Exception, match="Win32 error 87"):
        api.create_suspended_process_in_job(
            sys.executable,
            "python.exe -I -c pass",
            inherited_handles=(101, 102),
            job_handle=202,
        )

    assert kernel32.update_count == failed_update
    assert kernel32.delete_count == 1
    assert kernel32.CreateProcessW.calls == []



_CHILD_SCRIPT = r"""
import ctypes, os, sys, time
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
elif mode == "hold":
    while True:
        time.sleep(1)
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



_NATIVE_BROAD_INHERITANCE_PROBE = r"""
import ctypes, sys
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetHandleInformation.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
kernel32.GetHandleInformation.restype = ctypes.c_int
results = []
for raw in sys.argv[1:]:
    flags = ctypes.c_uint32()
    results.append("1" if kernel32.GetHandleInformation(ctypes.c_void_p(int(raw)), ctypes.byref(flags)) else "0")
print(",".join(results))
"""


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows APIs")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NATIVE_SUPERVISOR_PROBE") != "1",
    reason="explicit opt-in native process/Job Object probe",
)
def test_native_broad_inheritance_creator_can_receive_supervisor_pipe_handles():
    """Negative control: a broad-inheritance process creator receives inheritable pipe ends."""
    api = _native_api()
    parent_to_child_read, parent_to_child_write = api.create_pipe()
    child_to_parent_read, child_to_parent_write = api.create_pipe()
    try:
        # Match the supervisor layout: parent-owned ends are non-inheritable;
        # only the two intended child-side ends remain inheritable.
        api.set_handle_inheritable(parent_to_child_write, False)
        api.set_handle_inheritable(child_to_parent_read, False)
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                _NATIVE_BROAD_INHERITANCE_PROBE,
                str(parent_to_child_read),
                str(child_to_parent_write),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            close_fds=False,
            timeout=10.0,
            check=False,
        )
        assert result.returncode == 0, (
            f"broad-inheritance probe failed: rc={result.returncode}, stderr={result.stderr!r}"
        )
        assert result.stdout.strip() == "1,1", (
            "The unrelated broad-inheritance child did not observe both intended "
            f"child-side pipe handles: stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
    finally:
        for handle in (
            parent_to_child_read,
            parent_to_child_write,
            child_to_parent_read,
            child_to_parent_write,
        ):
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


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows APIs")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NATIVE_SUPERVISOR_PROBE") != "1",
    reason="explicit opt-in native process/Job Object probe",
)
def test_native_coordinator_crash_terminates_job_child(tmp_path):
    """A forcibly terminated coordinator must not leave its Job child alive."""
    src_path = str(Path(__file__).resolve().parents[1] / "src")
    child_script = tmp_path / "fixed_job_child.py"
    child_script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    ready_file = tmp_path / "coordinator-ready.txt"
    coordinator_script = r"""
import ctypes, pathlib, subprocess, sys, time
sys.path.insert(0, sys.argv[1])
from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import Win32ProcessSupervisorApi
child_script = pathlib.Path(sys.argv[2])
ready_file = pathlib.Path(sys.argv[3])
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
api = Win32ProcessSupervisorApi(kernel32, last_error=ctypes.get_last_error)
job = api.create_job_kill_on_close()
to_child_read, to_child_write = api.create_pipe()
from_child_read, from_child_write = api.create_pipe()
api.set_handle_inheritable(to_child_write, False)
api.set_handle_inheritable(from_child_read, False)
args = [sys.executable, "-I", str(child_script),
        str(to_child_read), str(from_child_write), "0", "hold"]
created = api.create_suspended_process_in_job(
    sys.executable, subprocess.list2cmdline(args),
    inherited_handles=(to_child_read, from_child_write), job_handle=job)
api.close_handle(to_child_read)
api.close_handle(from_child_write)
if not api.is_process_in_job(created.process_handle, job):
    raise RuntimeError("child was not assigned to its Job Object")
api.resume_thread(created.thread_handle)
if api.read_exact(from_child_read, 5, timeout_seconds=10.0) != b"READY":
    raise RuntimeError("child did not become ready")
ready_tmp = ready_file.with_name(ready_file.name + ".tmp")
ready_tmp.write_text(str(created.process_id), encoding="ascii")
ready_tmp.replace(ready_file)
while True:
    time.sleep(1)
"""
    coordinator = None
    coordinator_handle = None
    child_handle = None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_int
    SYNCHRONIZE = 0x00100000
    PROCESS_TERMINATE = 0x0001
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    WAIT_OBJECT_0 = 0x00000000
    WAIT_TIMEOUT = 0x00000102
    CRASH_EXIT_CODE = 0xE0434343
    try:
        coordinator = subprocess.Popen(
            [sys.executable, "-I", "-c", coordinator_script,
             src_path, str(child_script), str(ready_file)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", close_fds=True)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not ready_file.exists():
            if coordinator.poll() is not None:
                stderr = coordinator.stderr.read() if coordinator.stderr else ""
                raise AssertionError(
                    f"coordinator exited before readiness: rc={coordinator.returncode}, stderr={stderr!r}")
            time.sleep(0.01)
        assert ready_file.exists(), "coordinator did not publish child readiness"
        child_pid = _read_ascii_ready_marker(ready_file, coordinator)
        child_handle = kernel32.OpenProcess(
            SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, 0, child_pid)
        assert child_handle, f"OpenProcess(child) failed: {ctypes.get_last_error()}"
        assert kernel32.WaitForSingleObject(child_handle, 0) == WAIT_TIMEOUT, (
            "child exited before the coordinator crash was induced")
        coordinator_handle = kernel32.OpenProcess(
            PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
            0, coordinator.pid)
        assert coordinator_handle, (
            f"OpenProcess(coordinator) failed: {ctypes.get_last_error()}")
        assert kernel32.TerminateProcess(coordinator_handle, CRASH_EXIT_CODE), (
            f"TerminateProcess(coordinator) failed: {ctypes.get_last_error()}")
        assert kernel32.WaitForSingleObject(coordinator_handle, 10000) == WAIT_OBJECT_0
        coordinator.wait(timeout=5.0)
        assert coordinator.returncode == CRASH_EXIT_CODE
        assert kernel32.WaitForSingleObject(child_handle, 10000) == WAIT_OBJECT_0, (
            "Job child remained alive after coordinator process termination")
        child_exit = ctypes.c_uint32()
        assert kernel32.GetExitCodeProcess(child_handle, ctypes.byref(child_exit))
        assert child_exit.value != 259, "child still reports STILL_ACTIVE"
    finally:
        if coordinator is not None and coordinator.poll() is None:
            coordinator.kill()
            try:
                coordinator.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass
        for handle in (child_handle, coordinator_handle):
            if handle:
                kernel32.CloseHandle(handle)

@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows APIs")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NATIVE_SUPERVISOR_PROBE") != "1",
    reason="explicit opt-in native process/Job Object probe",
)
def test_native_coordinator_crash_terminates_still_suspended_job_child(tmp_path):
    """A Coordinator crash during partial startup must contain a suspended child."""
    src_path = str(Path(__file__).resolve().parents[1] / "src")
    child_script = tmp_path / "fixed_suspended_job_child.py"
    child_script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    ready_file = tmp_path / "suspended-child-created.txt"
    coordinator_script = r"""
import ctypes, pathlib, subprocess, sys, time
sys.path.insert(0, sys.argv[1])
from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import Win32ProcessSupervisorApi
child_script = pathlib.Path(sys.argv[2])
ready_file = pathlib.Path(sys.argv[3])
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
api = Win32ProcessSupervisorApi(kernel32, last_error=ctypes.get_last_error)
job = api.create_job_kill_on_close()
to_child_read, to_child_write = api.create_pipe()
from_child_read, from_child_write = api.create_pipe()
api.set_handle_inheritable(to_child_write, False)
api.set_handle_inheritable(from_child_read, False)
args = [sys.executable, "-I", str(child_script),
        str(to_child_read), str(from_child_write), "0", "hold"]
created = api.create_suspended_process_in_job(
    sys.executable, subprocess.list2cmdline(args),
    inherited_handles=(to_child_read, from_child_write), job_handle=job)
api.close_handle(to_child_read)
api.close_handle(from_child_write)
if not api.is_process_in_job(created.process_handle, job):
    raise RuntimeError("suspended child was not assigned to its Job Object")
# Publish only after creation-time Job assignment has been verified. The
# primary thread is deliberately never resumed in this crash scenario.
ready_tmp = ready_file.with_name(ready_file.name + ".tmp")
ready_tmp.write_text(str(created.process_id), encoding="ascii")
ready_tmp.replace(ready_file)
while True:
    time.sleep(1)
"""
    coordinator = None
    coordinator_handle = None
    child_handle = None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_int
    SYNCHRONIZE = 0x00100000
    PROCESS_TERMINATE = 0x0001
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    WAIT_OBJECT_0 = 0x00000000
    WAIT_TIMEOUT = 0x00000102
    CRASH_EXIT_CODE = 0xE0434343
    try:
        coordinator = subprocess.Popen(
            [sys.executable, "-I", "-c", coordinator_script,
             src_path, str(child_script), str(ready_file)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", close_fds=True)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not ready_file.exists():
            if coordinator.poll() is not None:
                stderr = coordinator.stderr.read() if coordinator.stderr else ""
                raise AssertionError(
                    f"coordinator exited before suspended-child publication: "
                    f"rc={coordinator.returncode}, stderr={stderr!r}")
            time.sleep(0.01)
        assert ready_file.exists(), "coordinator did not publish suspended child creation"
        child_pid = _read_ascii_ready_marker(ready_file, coordinator)
        child_handle = kernel32.OpenProcess(
            SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION,
            0, child_pid)
        assert child_handle, f"OpenProcess(suspended child) failed: {ctypes.get_last_error()}"
        assert kernel32.WaitForSingleObject(child_handle, 0) == WAIT_TIMEOUT, (
            "suspended child unexpectedly exited before Coordinator crash")
        coordinator_handle = kernel32.OpenProcess(
            PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
            0, coordinator.pid)
        assert coordinator_handle, (
            f"OpenProcess(coordinator) failed: {ctypes.get_last_error()}")
        assert kernel32.TerminateProcess(coordinator_handle, CRASH_EXIT_CODE), (
            f"TerminateProcess(coordinator) failed: {ctypes.get_last_error()}")
        assert kernel32.WaitForSingleObject(coordinator_handle, 10000) == WAIT_OBJECT_0
        coordinator.wait(timeout=5.0)
        assert coordinator.returncode == CRASH_EXIT_CODE
        assert kernel32.WaitForSingleObject(child_handle, 10000) == WAIT_OBJECT_0, (
            "suspended Job child remained alive after Coordinator termination")
        child_exit = ctypes.c_uint32()
        assert kernel32.GetExitCodeProcess(child_handle, ctypes.byref(child_exit))
        assert child_exit.value != 259, "suspended child still reports STILL_ACTIVE"
    finally:
        if coordinator is not None and coordinator.poll() is None:
            coordinator.kill()
            try:
                coordinator.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass
        if child_handle:
            if kernel32.WaitForSingleObject(child_handle, 0) == WAIT_TIMEOUT:
                kernel32.TerminateProcess(child_handle, 0xE0424242)
                kernel32.WaitForSingleObject(child_handle, 10000)
        for handle in (child_handle, coordinator_handle):
            if handle:
                kernel32.CloseHandle(handle)
