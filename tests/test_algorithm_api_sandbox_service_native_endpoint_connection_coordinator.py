"""Mock tests for bounded native endpoint connection and PID binding."""
from dataclasses import dataclass, field
import threading
import pytest
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_connection_coordinator import NativeEndpointConnectionCoordinator, NativeEndpointConnectionError
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_lifecycle import endpoint_is_quarantined
from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import PipeIoCompletion, PipeIoCompletionStatus, PipeIoStartStatus
from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import WAIT_OBJECT_0, WAIT_TIMEOUT

@dataclass
class Endpoint:
    pipe_handle: int = 101
    process_handle: int = 201
    process_id: int = 303
    _closed: bool = False
    _capability_identity: object = field(default_factory=object, repr=False)

class Process:
    def __init__(self, wait=WAIT_TIMEOUT):
        self.owner_thread_id, self.wait, self.calls = threading.get_native_id(), wait, []
    def wait_for_single_object(self, handle, timeout):
        self.calls.append((handle, timeout)); return self.wait

class Pipe:
    def __init__(self, start=PipeIoStartStatus.PENDING, waits=None, completion=None, pid=303, fail_disconnect=False, fail_close=False, cancel=False):
        self.owner_thread_id = threading.get_native_id()
        self.start, self.waits = start, list(waits or [WAIT_OBJECT_0 + 1])
        self.completion = completion or PipeIoCompletion(PipeIoCompletionStatus.COMPLETED, 0)
        self.pid, self.fail_disconnect, self.fail_close, self.cancel = pid, fail_disconnect, fail_close, cancel
        self.calls = []
    def create_event(self, *, manual_reset, initial_state=False):
        self.calls.append(("event", manual_reset)); return 501
    def connect_named_pipe(self, handle, ov):
        self.calls.append(("connect", handle, ov.hEvent)); return self.start
    def wait_for_multiple_objects(self, handles, *, wait_all, timeout_ms):
        self.calls.append(("wait", handles, timeout_ms)); return self.waits.pop(0)
    def get_overlapped_result(self, handle, ov):
        self.calls.append(("completion", handle)); return self.completion
    def get_named_pipe_client_process_id(self, handle):
        self.calls.append(("pid", handle)); return self.pid
    def cancel_io(self, handle, ov):
        self.calls.append(("cancel", handle)); return not self.cancel
    def disconnect_named_pipe(self, handle):
        self.calls.append(("disconnect", handle))
        if self.fail_disconnect: raise RuntimeError("disconnect failed")
    def close_handle(self, handle):
        self.calls.append(("close", handle))
        if self.fail_close: raise RuntimeError("close failed")

def make(process=None, pipe=None):
    p, n = process or Process(), pipe or Pipe()
    return NativeEndpointConnectionCoordinator(process_api=p, pipe_api=n), p, n

def test_pending_connect_verifies_exact_pid_and_live_process_handle():
    c,p,n=make(); endpoint = Endpoint(); peer = c.connect_and_verify(endpoint, timeout_ms=1234)
    assert peer.process_id == 303
    assert peer.endpoint_identity is endpoint._capability_identity
    assert (peer.pipe_handle, peer.process_handle) == (endpoint.pipe_handle, endpoint.process_handle)
    assert ("wait",(201,501),1234) in n.calls and p.calls==[(201,0)]

def test_immediate_connect_still_checks_pid_and_process_liveness():
    c,p,n=make(pipe=Pipe(start=PipeIoStartStatus.COMPLETED)); endpoint = Endpoint()
    peer = c.connect_and_verify(endpoint)
    assert peer.process_id == 303 and peer.endpoint_identity is endpoint._capability_identity
    assert not any(x[0]=="wait" for x in n.calls)

def test_pid_mismatch_disconnects_and_closes_event():
    c,_,n=make(pipe=Pipe(pid=999))
    with pytest.raises(NativeEndpointConnectionError,match=r"expected=303, observed=999"): c.connect_and_verify(Endpoint())
    assert ("disconnect",101) in n.calls and ("close",501) in n.calls

def test_dead_child_disconnects_and_fails_closed():
    c,_,n=make(Process(WAIT_OBJECT_0),Pipe(start=PipeIoStartStatus.COMPLETED))
    with pytest.raises(NativeEndpointConnectionError,match="unsignaled"): c.connect_and_verify(Endpoint())
    assert ("disconnect",101) in n.calls

def test_timeout_cancels_drains_and_closes_event():
    c,_,n=make(pipe=Pipe(waits=[WAIT_TIMEOUT,WAIT_OBJECT_0],completion=PipeIoCompletion(PipeIoCompletionStatus.CANCELLED,None)))
    with pytest.raises(NativeEndpointConnectionError,match="deadline"): c.connect_and_verify(Endpoint())
    assert ("cancel",101) in n.calls and ("completion",101) in n.calls and ("close",501) in n.calls
    assert not any(x[0]=="disconnect" for x in n.calls)

def test_cancel_not_found_still_waits_and_queries_completion():
    c,_,n=make(pipe=Pipe(waits=[WAIT_TIMEOUT,WAIT_OBJECT_0],completion=PipeIoCompletion(PipeIoCompletionStatus.COMPLETED,0),cancel=True))
    with pytest.raises(NativeEndpointConnectionError,match="deadline"): c.connect_and_verify(Endpoint())
    assert ("cancel",101) in n.calls and ("completion",101) in n.calls and ("disconnect",101) in n.calls

def test_child_exit_while_pending_cancels_and_drains():
    c,_,n=make(pipe=Pipe(waits=[WAIT_OBJECT_0,WAIT_OBJECT_0],completion=PipeIoCompletion(PipeIoCompletionStatus.CANCELLED,None)))
    with pytest.raises(NativeEndpointConnectionError,match="Child exited"): c.connect_and_verify(Endpoint())
    assert ("cancel",101) in n.calls and ("close",501) in n.calls

def test_uncertain_cancel_drain_requires_quarantine():
    c,_,n=make(pipe=Pipe(waits=[WAIT_TIMEOUT,WAIT_TIMEOUT]))
    with pytest.raises(NativeEndpointConnectionError,match="quarantined"): c.connect_and_verify(Endpoint())
    assert not any(x[0]=="disconnect" for x in n.calls)

@pytest.mark.parametrize("failure",["disconnect","close"])
def test_cleanup_failures_require_quarantine(failure):
    n=Pipe(start=PipeIoStartStatus.COMPLETED,pid=999,fail_disconnect=failure=="disconnect",fail_close=failure=="close")
    c,_,_=make(pipe=n)
    with pytest.raises(NativeEndpointConnectionError,match="quarantined"): c.connect_and_verify(Endpoint())

def test_closed_endpoint_and_invalid_timeout_rejected_before_native_calls():
    c,_,n=make()
    with pytest.raises(NativeEndpointConnectionError,match="closed"): c.connect_and_verify(Endpoint(_closed=True))
    with pytest.raises(ValueError,match="timeout_ms"): c.connect_and_verify(Endpoint(),timeout_ms=120001)
    assert n.calls==[]

def test_owner_thread_mismatch_fails_before_native_calls():
    c,_,n=make(); n.owner_thread_id+=1
    with pytest.raises(NativeEndpointConnectionError,match="owner OS thread"): c.connect_and_verify(Endpoint())
    assert n.calls==[]


def test_uncertain_connect_drain_quarantines_and_preserves_event_and_pipe():
    pipe = Pipe(waits=[WAIT_TIMEOUT, WAIT_TIMEOUT])
    c, _, _ = make(pipe=pipe)
    endpoint = Endpoint()
    with pytest.raises(NativeEndpointConnectionError, match="quarantined"):
        c.connect_and_verify(endpoint, timeout_ms=1)
    assert endpoint_is_quarantined(endpoint)
    assert not any(call[0] in ("disconnect", "close") for call in pipe.calls)
    assert endpoint._quarantine_resources


def test_retiring_endpoint_rejects_connect_before_native_calls():
    c, _, pipe = make()
    endpoint = Endpoint()
    endpoint._retiring = True
    with pytest.raises(NativeEndpointConnectionError, match="retiring"):
        c.connect_and_verify(endpoint)
    assert pipe.calls == []



def test_event_close_failure_quarantines_disconnected_endpoint():
    class FailFirstClosePipe(Pipe):
        def __init__(self):
            super().__init__(start=PipeIoStartStatus.COMPLETED)
            self.close_attempts = 0
        def close_handle(self, handle):
            self.calls.append(("close", handle))
            self.close_attempts += 1
            if self.close_attempts == 1:
                raise RuntimeError("transient close failure")

    pipe = FailFirstClosePipe()
    coordinator, _, _ = make(pipe=pipe)
    endpoint = Endpoint()
    with pytest.raises(NativeEndpointConnectionError, match="cleanup is uncertain; endpoint quarantined"):
        coordinator.connect_and_verify(endpoint)
    assert endpoint_is_quarantined(endpoint)
    assert pipe.close_attempts == 1
    assert ("disconnect", 101) in pipe.calls
    assert endpoint._quarantine_resources
    before = list(pipe.calls)
    with pytest.raises(NativeEndpointConnectionError, match="quarantined"):
        coordinator.connect_and_verify(endpoint)
    assert pipe.calls == before
