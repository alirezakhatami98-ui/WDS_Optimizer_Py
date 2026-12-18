import ctypes
import threading

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import (
    ERROR_IO_INCOMPLETE,
    ERROR_IO_PENDING,
    ERROR_NOT_FOUND,
    ERROR_OPERATION_ABORTED,
    ERROR_BROKEN_PIPE,
    ERROR_NO_DATA,
    ERROR_PIPE_NOT_CONNECTED,
    ERROR_PIPE_CONNECTED,
    FILE_FLAG_OVERLAPPED,
    OVERLAPPED,
    PipeIoCompletionStatus,
    PipeIoStartStatus,
    PipeIoStartResult,
    Win32NamedPipeApi,
    Win32NamedPipeApiError,
)


class FakeFunction:
    def __init__(self, name, owner):
        self.name = name
        self.owner = owner
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.owner.calls.append((self.name, args))
        result = self.owner.results.get(self.name, 1)
        if isinstance(result, BaseException):
            raise result
        return result


class FakeKernel32:
    names = (
        "GetHandleInformation", "GetNamedPipeClientProcessId",
        "CreateNamedPipeW", "ConnectNamedPipe", "ReadFile", "WriteFile",
        "GetOverlappedResult", "CancelIoEx", "DisconnectNamedPipe",
        "CloseHandle", "CreateEventW", "SetEvent", "WaitForMultipleObjects",
    )

    def __init__(self):
        self.calls = []
        self.results = {}
        for name in self.names:
            setattr(self, name, FakeFunction(name, self))


def make_api(kernel=None, errors=None):
    kernel = kernel or FakeKernel32()
    errors = errors or []
    return Win32NamedPipeApi(kernel, last_error=lambda: errors.pop(0) if errors else 0), kernel


def test_constructor_configures_explicit_ctypes_signatures_without_native_calls():
    api, kernel = make_api()
    assert api.owner_thread_id == threading.get_native_id()
    assert kernel.calls == []
    assert kernel.CreateNamedPipeW.argtypes is not None
    assert kernel.CreateNamedPipeW.restype is ctypes.c_void_p
    assert kernel.ConnectNamedPipe.restype is ctypes.c_int
    assert kernel.CancelIoEx.restype is ctypes.c_int
    assert kernel.GetOverlappedResult.restype is ctypes.c_int


def test_create_named_pipe_forwards_explicit_configuration_and_returns_handle():
    api, kernel = make_api()
    kernel.results["CreateNamedPipeW"] = 0x1234
    handle = api.create_named_pipe(
        r"\\.\pipe\wds-test", open_mode=FILE_FLAG_OVERLAPPED | 3, pipe_mode=6,
        max_instances=1, out_buffer_size=4096, in_buffer_size=4096,
        default_timeout_ms=1000, security_attributes=0x55,
    )
    assert handle == 0x1234
    assert kernel.calls[0][0] == "CreateNamedPipeW"
    assert kernel.calls[0][1][1:7] == (FILE_FLAG_OVERLAPPED | 3, 6, 1, 4096, 4096, 1000)


@pytest.mark.parametrize("name", ["", "bad\x00name"])
def test_create_pipe_rejects_invalid_name_before_native_call(name):
    api, kernel = make_api()
    with pytest.raises(ValueError):
        api.create_named_pipe(
            name, open_mode=FILE_FLAG_OVERLAPPED, pipe_mode=0, max_instances=1,
            out_buffer_size=0, in_buffer_size=0, default_timeout_ms=0,
            security_attributes=0x55,
        )
    assert kernel.calls == []


def test_create_pipe_failure_captures_last_error():
    api, kernel = make_api(errors=[5])
    kernel.results["CreateNamedPipeW"] = 0
    with pytest.raises(Win32NamedPipeApiError) as caught:
        api.create_named_pipe(
            r"\\.\pipe\wds-test", open_mode=FILE_FLAG_OVERLAPPED, pipe_mode=0,
            max_instances=1, out_buffer_size=0, in_buffer_size=0,
            default_timeout_ms=0, security_attributes=0x55,
        )
    assert caught.value.error_code == 5


def test_connect_classifies_pending_and_already_connected():
    api, kernel = make_api(errors=[ERROR_IO_PENDING, ERROR_PIPE_CONNECTED])
    ov = OVERLAPPED()
    kernel.results["ConnectNamedPipe"] = 0
    assert api.connect_named_pipe(10, ov) is PipeIoStartStatus.PENDING
    assert api.connect_named_pipe(10, ov) is PipeIoStartStatus.COMPLETED


@pytest.mark.parametrize("method", ["read_file", "write_file"])
def test_read_write_classify_overlapped_pending(method):
    api, kernel = make_api(errors=[ERROR_IO_PENDING])
    kernel.results["ReadFile" if method == "read_file" else "WriteFile"] = 0
    buffer = ctypes.create_string_buffer(16)
    result = getattr(api, method)(10, buffer, 16, OVERLAPPED())
    assert result == PipeIoStartResult(PipeIoStartStatus.PENDING, None)


def test_overlapped_completion_distinguishes_pending_cancelled_and_success():
    api, kernel = make_api(errors=[ERROR_IO_INCOMPLETE, ERROR_OPERATION_ABORTED])
    ov = OVERLAPPED()
    kernel.results["GetOverlappedResult"] = 0
    assert api.get_overlapped_result(10, ov).status is PipeIoCompletionStatus.PENDING
    assert api.get_overlapped_result(10, ov).status is PipeIoCompletionStatus.CANCELLED

    def success(_handle, _ov, transferred, _wait):
        ctypes.cast(transferred, ctypes.POINTER(ctypes.c_uint32)).contents.value = 7
        return 1
    kernel.GetOverlappedResult = success
    assert api.get_overlapped_result(10, ov).bytes_transferred == 7


@pytest.mark.parametrize("error_code", [ERROR_BROKEN_PIPE, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED])
def test_overlapped_pipe_disconnect_errors_are_terminal_completions(error_code):
    api, kernel = make_api(errors=[error_code])
    kernel.results["GetOverlappedResult"] = 0
    result = api.get_overlapped_result(10, OVERLAPPED())
    assert result.status is PipeIoCompletionStatus.TERMINAL_ERROR
    assert result.bytes_transferred is None
    assert result.error_code == error_code


def test_cancel_not_found_is_not_treated_as_completion():
    api, kernel = make_api(errors=[ERROR_NOT_FOUND])
    kernel.results["CancelIoEx"] = 0
    assert api.cancel_io(10, OVERLAPPED()) is False


def test_disconnect_and_close_failures_are_reported():
    api, kernel = make_api(errors=[6, 5])
    kernel.results["DisconnectNamedPipe"] = 0
    with pytest.raises(Win32NamedPipeApiError) as disconnect:
        api.disconnect_named_pipe(10)
    assert disconnect.value.error_code == 6
    kernel.results["CloseHandle"] = 0
    with pytest.raises(Win32NamedPipeApiError) as close:
        api.close_handle(10)
    assert close.value.error_code == 5


def test_event_and_wait_api_are_owner_thread_bound():
    api, kernel = make_api()
    kernel.results["CreateEventW"] = 0x99
    assert api.create_event(manual_reset=True) == 0x99
    api.set_event(0x99)
    kernel.results["WaitForMultipleObjects"] = 0
    assert api.wait_for_multiple_objects((0x99,), wait_all=False, timeout_ms=100) == 0
    assert [call[0] for call in kernel.calls] == [
        "CreateEventW", "SetEvent", "WaitForMultipleObjects"
    ]


def test_api_rejects_calls_from_non_owner_thread():
    api, kernel = make_api()
    observed = []

    def other_thread():
        try:
            api.close_handle(10)
        except Exception as exc:
            observed.append(exc)

    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join()
    assert len(observed) == 1
    assert isinstance(observed[0], RuntimeError)
    assert kernel.calls == []


def test_invalid_handle_and_size_are_rejected_before_native_call():
    api, kernel = make_api()
    with pytest.raises(ValueError):
        api.close_handle(0)
    with pytest.raises(ValueError):
        api.read_file(10, ctypes.create_string_buffer(4), 0, OVERLAPPED())
    assert kernel.calls == []


def test_immediate_read_write_completion_preserves_byte_count():
    api, kernel = make_api()
    buffer = ctypes.create_string_buffer(16)

    def complete_now(_handle, _buffer, _size, transferred, _overlapped):
        ctypes.cast(transferred, ctypes.POINTER(ctypes.c_uint32)).contents.value = 5
        return 1

    kernel.ReadFile = complete_now
    kernel.WriteFile = complete_now
    read_result = api.read_file(10, buffer, 16, OVERLAPPED())
    write_result = api.write_file(10, buffer, 16, OVERLAPPED())
    assert read_result == PipeIoStartResult(PipeIoStartStatus.COMPLETED, 5)
    assert write_result == PipeIoStartResult(PipeIoStartStatus.COMPLETED, 5)


def test_wait_failed_captures_error_immediately():
    api, kernel = make_api(errors=[6])
    kernel.results["WaitForMultipleObjects"] = 0xFFFFFFFF
    with pytest.raises(Win32NamedPipeApiError) as caught:
        api.wait_for_multiple_objects((10,), wait_all=False, timeout_ms=100)
    assert caught.value.error_code == 6


def test_create_pipe_requires_overlapped_mode_and_explicit_security_attributes():
    api, kernel = make_api()
    with pytest.raises(ValueError, match="FILE_FLAG_OVERLAPPED"):
        api.create_named_pipe(
            r"\\.\pipe\wds-test", open_mode=3, pipe_mode=0,
            max_instances=1, out_buffer_size=0, in_buffer_size=0,
            default_timeout_ms=0, security_attributes=0x55,
        )
    with pytest.raises(ValueError, match="SECURITY_ATTRIBUTES"):
        api.create_named_pipe(
            r"\\.\pipe\wds-test", open_mode=FILE_FLAG_OVERLAPPED,
            pipe_mode=0, max_instances=1, out_buffer_size=0,
            in_buffer_size=0, default_timeout_ms=0,
        )
    assert kernel.calls == []


def test_create_pipe_rejects_more_than_win32_max_instances():
    api, kernel = make_api()
    with pytest.raises(ValueError, match="255"):
        api.create_named_pipe(
            r"\\.\pipe\wds-test", open_mode=FILE_FLAG_OVERLAPPED,
            pipe_mode=0, max_instances=256, out_buffer_size=0,
            in_buffer_size=0, default_timeout_ms=0, security_attributes=0x55,
        )
    assert kernel.calls == []


def test_event_flags_must_be_exact_booleans():
    api, kernel = make_api()
    with pytest.raises(ValueError):
        api.create_event(manual_reset=1)
    assert kernel.calls == []


def test_handle_inheritance_readback_reports_flag_and_captures_failure():
    api, kernel = make_api(errors=[6])

    def inherited(_handle, flags):
        ctypes.cast(flags, ctypes.POINTER(ctypes.c_uint32)).contents.value = 1
        return 1

    kernel.GetHandleInformation = inherited
    assert api.is_handle_inheritable(0x1234) is True

    kernel.GetHandleInformation = lambda _handle, _flags: 0
    with pytest.raises(Win32NamedPipeApiError) as caught:
        api.is_handle_inheritable(0x1234)
    assert caught.value.error_code == 6


def test_named_pipe_client_pid_is_read_from_server_handle():
    api, kernel = make_api()

    def client_pid(_handle, process_id):
        ctypes.cast(process_id, ctypes.POINTER(ctypes.c_uint32)).contents.value = 4321
        return 1

    kernel.GetNamedPipeClientProcessId = client_pid
    assert api.get_named_pipe_client_process_id(0x1234) == 4321

    kernel.GetNamedPipeClientProcessId = lambda _handle, _pid: 0
    with pytest.raises(Win32NamedPipeApiError):
        api.get_named_pipe_client_process_id(0x1234)


def test_named_pipe_client_pid_rejects_success_with_zero_pid():
    api, kernel = make_api()
    kernel.GetNamedPipeClientProcessId = lambda _handle, process_id: 1
    with pytest.raises(RuntimeError, match="zero PID"):
        api.get_named_pipe_client_process_id(0x1234)



def test_local_server_uses_strict_creation_policy_and_checks_noninheritance():
    api, kernel = make_api()
    kernel.results["CreateNamedPipeW"] = 0x1234

    def noninheritable(_handle, flags):
        ctypes.cast(flags, ctypes.POINTER(ctypes.c_uint32)).contents.value = 0
        return 1

    kernel.GetHandleInformation = noninheritable
    handle = api.create_local_duplex_server(
        r"\\.\pipe\wds-probe-123", security_attributes=0x55
    )
    assert handle == 0x1234
    call = next(item for item in kernel.calls if item[0] == "CreateNamedPipeW")
    assert call[1][1] == 0x00000003 | 0x00080000 | FILE_FLAG_OVERLAPPED
    assert call[1][2] == 0x00000008
    assert call[1][3] == 1
    assert call[1][7] == 0x55


def test_local_server_closes_handle_if_inheritance_readback_is_true():
    api, kernel = make_api()
    kernel.results["CreateNamedPipeW"] = 0x1234
    kernel.results["CloseHandle"] = 1

    def inheritable(_handle, flags):
        ctypes.cast(flags, ctypes.POINTER(ctypes.c_uint32)).contents.value = 1
        return 1

    kernel.GetHandleInformation = inheritable
    with pytest.raises(RuntimeError, match="inheritable"):
        api.create_local_duplex_server(
            r"\\.\pipe\wds-probe-123", security_attributes=0x55
        )
    assert [name for name, _ in kernel.calls].count("CloseHandle") == 1


def test_local_server_rejects_nonlocal_or_multi_component_names_before_native_call():
    api, kernel = make_api()
    for name in (r"\\server\pipe\x", r"\\.\pipe\a\b", r"\\.\pipe\\"):
        with pytest.raises(ValueError):
            api.create_local_duplex_server(name, security_attributes=0x55)
    assert kernel.calls == []
