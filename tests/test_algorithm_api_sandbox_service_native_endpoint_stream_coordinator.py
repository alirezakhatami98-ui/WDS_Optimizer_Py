"""Mock tests for bounded overlapped endpoint byte-stream transfers."""
import ctypes
import threading
import pytest
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_stream_coordinator import NativeEndpointStreamCoordinator, NativeEndpointStreamError
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_connection_coordinator import VerifiedNativePipePeer
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_lifecycle import endpoint_is_quarantined
from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import OVERLAPPED, PipeIoCompletion, PipeIoCompletionStatus, PipeIoStartResult, PipeIoStartStatus
from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import WAIT_OBJECT_0, WAIT_TIMEOUT

class Endpoint:
    pipe_handle, process_handle, process_id, _closed = 101, 202, 303, False
    _capability_identity = object()

def verified_peer():
    return VerifiedNativePipePeer(process_id=303, endpoint_identity=Endpoint._capability_identity, pipe_handle=101, process_handle=202)

class Process:
    def __init__(self, status=WAIT_TIMEOUT):
        self.owner_thread_id, self.status, self.calls = threading.get_native_id(), status, []
    def wait_for_single_object(self, handle, timeout):
        self.calls.append((handle, timeout))
        return self.status

class Pipe:
    def __init__(self, *, writes=(), reads=(), waits=(), completions=(), payloads=(), fail_close=False, fail_disconnect=False):
        self.owner_thread_id = threading.get_native_id()
        self.writes, self.reads = list(writes), list(reads)
        self.waits, self.completions, self.payloads = list(waits), list(completions), list(payloads)
        self.calls, self.fail_close, self.fail_disconnect = [], fail_close, fail_disconnect
        self.event = 500
        self.pending_buffer = None
    def create_event(self, *, manual_reset, initial_state=False):
        assert manual_reset and not initial_state
        self.event += 1
        self.calls.append(("event", self.event))
        return self.event
    def write_file(self, handle, buffer, size, ov):
        self.calls.append(("write", size))
        return self.writes.pop(0)
    def read_file(self, handle, buffer, size, ov):
        self.calls.append(("read", size))
        item = self.reads.pop(0)
        self.pending_buffer = buffer
        if item.status is PipeIoStartStatus.COMPLETED and item.bytes_transferred:
            ctypes.memmove(buffer, self.payloads.pop(0), item.bytes_transferred)
        return item
    def wait_for_multiple_objects(self, handles, *, wait_all, timeout_ms):
        self.calls.append(("wait", handles, timeout_ms))
        return self.waits.pop(0)
    def get_overlapped_result(self, handle, ov):
        self.calls.append(("completion", handle))
        item = self.completions.pop(0)
        if item.status is PipeIoCompletionStatus.COMPLETED and item.bytes_transferred and self.pending_buffer is not None:
            ctypes.memmove(self.pending_buffer, self.payloads.pop(0), item.bytes_transferred)
        return item
    def cancel_io(self, handle, ov):
        self.calls.append(("cancel", handle))
        return False
    def disconnect_named_pipe(self, handle):
        self.calls.append(("disconnect", handle))
        if self.fail_disconnect:
            raise RuntimeError("disconnect failed")
    def close_handle(self, handle):
        self.calls.append(("close", handle))
        if self.fail_close:
            raise RuntimeError("close failed")

def make(pipe=None, process=None):
    p, n = process or Process(), pipe or Pipe()
    return NativeEndpointStreamCoordinator(process_api=p, pipe_api=n), p, n

def test_write_all_advances_after_partial_immediate_completions():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.COMPLETED, 3), PipeIoStartResult(PipeIoStartStatus.COMPLETED, 5)])
    c, p, _ = make(pipe)
    assert c.write_all(Endpoint(), b"abcdefgh", verified_peer=verified_peer()) == 8
    assert [x[1] for x in pipe.calls if x[0] == "write"] == [8, 5]
    assert len(p.calls) == 2

def test_read_exact_accumulates_partial_immediate_completions():
    pipe = Pipe(reads=[PipeIoStartResult(PipeIoStartStatus.COMPLETED, 2), PipeIoStartResult(PipeIoStartStatus.COMPLETED, 3)], payloads=[b"ab", b"cde"])
    c, _, _ = make(pipe)
    assert c.read_exact(Endpoint(), 5, verified_peer=verified_peer()) == b"abcde"

def test_pending_write_waits_and_queries_terminal_completion():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_OBJECT_0 + 1], completions=[PipeIoCompletion(PipeIoCompletionStatus.COMPLETED, 4)])
    c, _, _ = make(pipe)
    assert c.write_all(Endpoint(), b"data", verified_peer=verified_peer()) == 4
    assert ("completion", 101) in pipe.calls

def test_pending_read_copies_only_reported_completion_bytes():
    pipe = Pipe(reads=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_OBJECT_0 + 1], completions=[PipeIoCompletion(PipeIoCompletionStatus.COMPLETED, 3)], payloads=[b"xyz"])
    c, _, _ = make(pipe)
    assert c.read_exact(Endpoint(), 3, verified_peer=verified_peer()) == b"xyz"

def test_zero_byte_read_is_eof_and_disconnects():
    pipe = Pipe(reads=[PipeIoStartResult(PipeIoStartStatus.COMPLETED, 0)])
    c, _, _ = make(pipe)
    with pytest.raises(NativeEndpointStreamError, match="EOF"):
        c.read_exact(Endpoint(), 1, verified_peer=verified_peer())
    assert ("disconnect", 101) in pipe.calls

def test_timeout_cancels_drains_queries_and_disconnects():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_TIMEOUT, WAIT_OBJECT_0], completions=[PipeIoCompletion(PipeIoCompletionStatus.CANCELLED, None)])
    c, _, _ = make(pipe)
    with pytest.raises(NativeEndpointStreamError, match="deadline"):
        c.write_all(Endpoint(), b"x", verified_peer=verified_peer(), timeout_ms=1)
    assert ("cancel", 101) in pipe.calls and ("completion", 101) in pipe.calls
    assert ("disconnect", 101) in pipe.calls

def test_cancel_not_found_still_drains_successful_completion():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_TIMEOUT, WAIT_OBJECT_0], completions=[PipeIoCompletion(PipeIoCompletionStatus.COMPLETED, 1)])
    c, _, _ = make(pipe)
    with pytest.raises(NativeEndpointStreamError, match="deadline"):
        c.write_all(Endpoint(), b"x", verified_peer=verified_peer(), timeout_ms=1)
    assert ("cancel", 101) in pipe.calls and ("completion", 101) in pipe.calls

def test_child_exit_while_pending_cancels_and_drains():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_OBJECT_0, WAIT_OBJECT_0], completions=[PipeIoCompletion(PipeIoCompletionStatus.CANCELLED, None)])
    c, _, _ = make(pipe)
    with pytest.raises(NativeEndpointStreamError, match="Child exited"):
        c.write_all(Endpoint(), b"x", verified_peer=verified_peer())
    assert ("cancel", 101) in pipe.calls and ("completion", 101) in pipe.calls

@pytest.mark.parametrize("error_code", [109, 232, 233])
def test_pending_read_peer_disconnect_is_terminal_not_quarantined(error_code):
    pipe = Pipe(
        reads=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)],
        waits=[WAIT_OBJECT_0 + 1],
        completions=[PipeIoCompletion(PipeIoCompletionStatus.TERMINAL_ERROR, None, error_code)],
    )
    coordinator, _, _ = make(pipe)
    endpoint = Endpoint()
    with pytest.raises(NativeEndpointStreamError, match="EOF/peer disconnect"):
        coordinator.read_exact(endpoint, 32, verified_peer=verified_peer())
    assert not endpoint_is_quarantined(endpoint)
    assert ("disconnect", 101) in pipe.calls
    assert any(call[0] == "close" for call in pipe.calls)


def test_uncertain_cancel_drain_requires_quarantine():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_TIMEOUT, WAIT_TIMEOUT])
    c, _, _ = make(pipe)
    with pytest.raises(NativeEndpointStreamError, match="quarantined"):
        c.write_all(Endpoint(), b"x", verified_peer=verified_peer(), timeout_ms=1)

@pytest.mark.parametrize("failure", ["close", "disconnect"])
def test_cleanup_failure_requires_quarantine(failure):
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.COMPLETED, 0 if failure == "disconnect" else 1)], fail_close=failure == "close", fail_disconnect=failure == "disconnect")
    c, _, _ = make(pipe)
    with pytest.raises(NativeEndpointStreamError, match="quarantined"):
        c.write_all(Endpoint(), b"x", verified_peer=verified_peer())

def test_invalid_arguments_and_owner_thread_fail_before_native_calls():
    c, _, pipe = make()
    with pytest.raises(ValueError): c.write_all(Endpoint(), b"", verified_peer=verified_peer())
    with pytest.raises(ValueError): c.read_exact(Endpoint(), 0, verified_peer=verified_peer())
    endpoint = Endpoint()
    endpoint._closed = True
    with pytest.raises(NativeEndpointStreamError, match="closed"): c.read_exact(endpoint, 1, verified_peer=verified_peer())
    assert pipe.calls == []


def test_stream_requires_exact_verified_child_pid_before_native_calls():
    coordinator, _, pipe = make()
    wrong_peer = VerifiedNativePipePeer(process_id=999, endpoint_identity=Endpoint._capability_identity, pipe_handle=101, process_handle=202)
    with pytest.raises(NativeEndpointStreamError, match="verified peer"):
        coordinator.write_all(Endpoint(), b"x", verified_peer=wrong_peer)
    assert pipe.calls == []


def test_stream_rejects_capability_from_another_endpoint_with_same_pid():
    coordinator, _, pipe = make()
    other_endpoint = Endpoint()
    other_endpoint.pipe_handle = 909
    other_endpoint._capability_identity = object()
    capability = VerifiedNativePipePeer(process_id=303, endpoint_identity=Endpoint._capability_identity, pipe_handle=101, process_handle=202)
    with pytest.raises(NativeEndpointStreamError, match="exact endpoint handle pair"):
        coordinator.write_all(other_endpoint, b"x", verified_peer=capability)
    assert pipe.calls == []


def test_uncertain_drain_quarantines_endpoint_and_does_not_disconnect_or_close_event():
    pipe = Pipe(writes=[PipeIoStartResult(PipeIoStartStatus.PENDING, None)], waits=[WAIT_TIMEOUT, WAIT_TIMEOUT])
    c, _, _ = make(pipe)
    endpoint = Endpoint()
    with pytest.raises(NativeEndpointStreamError, match="quarantined"):
        c.write_all(endpoint, b"x", verified_peer=verified_peer(), timeout_ms=1)
    assert getattr(endpoint, "_quarantined", False)
    assert not any(call[0] == "disconnect" for call in pipe.calls)
    assert not any(call[0] == "close" for call in pipe.calls)
    assert any(isinstance(item, OVERLAPPED) for item in endpoint._quarantine_resources)


def test_retiring_endpoint_rejects_stream_io_before_native_calls():
    c, _, pipe = make()
    endpoint = Endpoint()
    endpoint._retiring = True
    with pytest.raises(NativeEndpointStreamError, match="retiring"):
        c.write_all(endpoint, b"x", verified_peer=verified_peer())
    assert pipe.calls == []



def test_event_close_failure_quarantines_disconnected_endpoint():
    class FailFirstClosePipe(Pipe):
        def __init__(self):
            super().__init__(writes=[PipeIoStartResult(PipeIoStartStatus.COMPLETED, 1)])
            self.close_attempts = 0
        def close_handle(self, handle):
            self.calls.append(("close", handle))
            self.close_attempts += 1
            if self.close_attempts == 1:
                raise RuntimeError("transient close failure")

    pipe = FailFirstClosePipe()
    coordinator, _, _ = make(pipe)
    endpoint = Endpoint()
    with pytest.raises(NativeEndpointStreamError, match="cleanup is uncertain; endpoint quarantined"):
        coordinator.write_all(endpoint, b"x", verified_peer=verified_peer())
    assert endpoint_is_quarantined(endpoint)
    assert pipe.close_attempts == 1
    assert ("disconnect", 101) in pipe.calls
    assert endpoint._quarantine_resources
    before = list(pipe.calls)
    with pytest.raises(NativeEndpointStreamError, match="quarantined"):
        coordinator.write_all(endpoint, b"x", verified_peer=verified_peer())
    assert pipe.calls == before
