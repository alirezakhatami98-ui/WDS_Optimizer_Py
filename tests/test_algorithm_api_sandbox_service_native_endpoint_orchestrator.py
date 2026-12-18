"""Mock tests for the native endpoint runtime composition façade."""
from dataclasses import dataclass, field
import threading
import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_connection_coordinator import VerifiedNativePipePeer
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_lifecycle import (
    endpoint_is_quarantined, mark_endpoint_retiring, quarantine_endpoint,
)
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_orchestrator import (
    NativeEndpointOrchestrator,
)
from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_orchestrator_model import (
    NativeEndpointOrchestratorError, NativeEndpointOrchestratorState as State,
)


@dataclass
class Endpoint:
    process_id: int = 303
    pipe_handle: int = 101
    process_handle: int = 201
    _capability_identity: object = field(default_factory=object, repr=False)
    _closed: bool = False
    close_calls: int = 0
    close_failures: int = 0
    quarantine_on_close: bool = False

    def close(self):
        self.close_calls += 1
        if self.quarantine_on_close:
            quarantine_endpoint(self, "child exit uncertain")
            raise RuntimeError("child exit uncertain")
        if self.close_failures:
            self.close_failures -= 1
            raise RuntimeError("partial handle close")
        self._closed = True


class Launch:
    def __init__(self, endpoint=None, error=None):
        self.endpoint, self.error, self.calls = endpoint or Endpoint(), error, 0
        if error is not None and not hasattr(error, "native_endpoint_cleanup_state"):
            error.native_endpoint_cleanup_state = "safe"
    def prepare(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.endpoint


class Connection:
    def __init__(self, peer=None, error=None, *, retire=True, quarantine=False):
        self.peer = peer
        self.error, self.retire, self.quarantine = error, retire, quarantine
        self.calls = []
    def connect_and_verify(self, endpoint, *, timeout_ms):
        self.calls.append((endpoint, timeout_ms))
        if self.error:
            if self.quarantine:
                quarantine_endpoint(endpoint, "connection uncertain")
            elif self.retire:
                mark_endpoint_retiring(endpoint)
            raise self.error
        return self.peer or VerifiedNativePipePeer(endpoint.process_id, endpoint._capability_identity, endpoint.pipe_handle, endpoint.process_handle)


class Stream:
    def __init__(self, *, write_result=4, read_result=b"data", error=None,
                 retire=True, quarantine=False):
        self.write_result, self.read_result, self.error = write_result, read_result, error
        self.retire, self.quarantine, self.calls = retire, quarantine, []
    def _fail(self, endpoint):
        if self.error:
            if self.quarantine:
                quarantine_endpoint(endpoint, "stream uncertain")
            elif self.retire:
                mark_endpoint_retiring(endpoint)
            raise self.error
    def write_all(self, endpoint, data, *, verified_peer, timeout_ms):
        self.calls.append(("write", endpoint, data, verified_peer, timeout_ms))
        self._fail(endpoint)
        return self.write_result
    def read_exact(self, endpoint, size, *, verified_peer, timeout_ms):
        self.calls.append(("read", endpoint, size, verified_peer, timeout_ms))
        self._fail(endpoint)
        return self.read_result


def make(*, endpoint=None, launch_error=None, connection=None, stream=None):
    launch, connection, stream = Launch(endpoint, launch_error), connection or Connection(), stream or Stream()
    obj = NativeEndpointOrchestrator(
        launch_coordinator=launch, connection_coordinator=connection, stream_coordinator=stream
    )
    return obj, launch, connection, stream


def test_valid_lifecycle_and_stream_success_remain_peer_verified():
    obj, launch, connection, stream = make()
    endpoint = obj.prepare()
    assert obj.state is State.PREPARED
    peer = obj.connect_and_verify(timeout_ms=1234)
    assert obj.state is State.PEER_VERIFIED
    assert obj.write_all(b"ping", timeout_ms=2345) == 4
    assert obj.read_exact(4, timeout_ms=3456) == b"data"
    assert obj.state is State.PEER_VERIFIED
    assert connection.calls == [(endpoint, 1234)]
    assert stream.calls == [("write", endpoint, b"ping", peer, 2345), ("read", endpoint, 4, peer, 3456)]
    assert launch.calls == 1


def test_invalid_order_duplicate_prepare_and_duplicate_connect_rejected():
    obj, launch, connection, _ = make()
    with pytest.raises(NativeEndpointOrchestratorError, match="expected PREPARED"):
        obj.connect_and_verify()
    obj.prepare()
    with pytest.raises(NativeEndpointOrchestratorError, match="expected NEW"):
        obj.prepare()
    obj.connect_and_verify()
    with pytest.raises(NativeEndpointOrchestratorError, match="expected PREPARED"):
        obj.connect_and_verify()
    assert launch.calls == 1 and len(connection.calls) == 1


@pytest.mark.parametrize("operation", ["write", "read"])
def test_io_before_verification_rejected_without_stream_calls(operation):
    obj, _, _, stream = make()
    obj.prepare()
    with pytest.raises(NativeEndpointOrchestratorError, match="expected PEER_VERIFIED"):
        obj.write_all(b"x") if operation == "write" else obj.read_exact(1)
    assert stream.calls == []


@pytest.mark.parametrize("timeout", [0, -1, 120001, True, 1.5])
def test_connect_timeout_validation(timeout):
    obj, _, connection, _ = make()
    obj.prepare()
    with pytest.raises(ValueError, match="timeout_ms"):
        obj.connect_and_verify(timeout_ms=timeout)
    assert connection.calls == []


@pytest.mark.parametrize("peer", [object(), VerifiedNativePipePeer(999, object(), 101, 201), VerifiedNativePipePeer(303, object(), 101, 201), VerifiedNativePipePeer(303, object(), 999, 201)])
def test_invalid_connection_capability_quarantines_endpoint(peer):
    obj, _, _, _ = make(connection=Connection(peer=peer))
    endpoint = obj.prepare()
    with pytest.raises(NativeEndpointOrchestratorError, match="exact-child"):
        obj.connect_and_verify()
    assert obj.state is State.QUARANTINED and endpoint_is_quarantined(endpoint)
    assert endpoint.close_calls == 0


def test_safe_connection_failure_retires_and_closes_once_preserving_primary():
    failure = RuntimeError("connect failed safely")
    obj, _, _, _ = make(connection=Connection(error=failure))
    endpoint = obj.prepare()
    with pytest.raises(RuntimeError, match="connect failed safely"):
        obj.connect_and_verify()
    assert obj.last_error is failure
    assert obj.state is State.CLOSED and endpoint.close_calls == 1 and endpoint._closed


def test_connection_quarantine_is_preserved_without_ordinary_close():
    obj, _, _, _ = make(connection=Connection(error=RuntimeError("connect uncertain"), quarantine=True))
    endpoint = obj.prepare()
    with pytest.raises(RuntimeError, match="connect uncertain"):
        obj.connect_and_verify()
    assert obj.state is State.QUARANTINED and endpoint_is_quarantined(endpoint)
    assert endpoint.close_calls == 0


def test_unclassified_connection_failure_is_quarantined_conservatively():
    obj, _, _, _ = make(connection=Connection(error=RuntimeError("unknown"), retire=False))
    endpoint = obj.prepare()
    with pytest.raises(RuntimeError, match="unknown"):
        obj.connect_and_verify()
    assert obj.state is State.QUARANTINED and endpoint_is_quarantined(endpoint)
    assert endpoint.close_calls == 0


def test_safe_stream_failure_retires_and_preserves_primary_error():
    failure = RuntimeError("write failed safely")
    obj, _, _, _ = make(stream=Stream(error=failure))
    endpoint = obj.prepare()
    obj.connect_and_verify()
    with pytest.raises(RuntimeError, match="write failed safely"):
        obj.write_all(b"payload")
    assert obj.last_error is failure and obj.state is State.CLOSED
    assert endpoint.close_calls == 1


def test_uncertain_stream_failure_quarantines_without_prepared_close():
    obj, _, _, _ = make(stream=Stream(error=RuntimeError("read uncertain"), quarantine=True))
    endpoint = obj.prepare()
    obj.connect_and_verify()
    with pytest.raises(RuntimeError, match="read uncertain"):
        obj.read_exact(4)
    assert obj.state is State.QUARANTINED and endpoint_is_quarantined(endpoint)
    assert endpoint.close_calls == 0


def test_close_from_prepared_or_peer_verified_and_terminal_reuse():
    for connected in (False, True):
        obj, _, _, stream = make()
        endpoint = obj.prepare()
        if connected:
            obj.connect_and_verify()
        obj.close()
        assert obj.state is State.CLOSED and endpoint.close_calls == 1
        with pytest.raises(NativeEndpointOrchestratorError):
            obj.close()
        with pytest.raises(NativeEndpointOrchestratorError):
            obj.write_all(b"x")
        assert stream.calls == []


def test_partial_prepared_close_failure_remains_retiring_and_retryable():
    obj, _, _, _ = make(endpoint=Endpoint(close_failures=1))
    endpoint = obj.prepare()
    with pytest.raises(RuntimeError, match="partial handle close"):
        obj.close()
    assert obj.state is State.RETIRING and endpoint.close_calls == 1
    obj.close()
    assert obj.state is State.CLOSED and endpoint.close_calls == 2


def test_child_exit_uncertainty_quarantines_and_forbids_close_retry():
    obj, _, _, _ = make(endpoint=Endpoint(quarantine_on_close=True))
    endpoint = obj.prepare()
    with pytest.raises(RuntimeError, match="child exit uncertain"):
        obj.close()
    assert obj.state is State.QUARANTINED and endpoint_is_quarantined(endpoint)
    with pytest.raises(NativeEndpointOrchestratorError, match="Invalid Orchestrator state"):
        obj.close()
    assert endpoint.close_calls == 1


def test_unrelated_endpoint_quarantine_does_not_change_safe_launch_failure():
    unrelated = Endpoint()
    quarantine_endpoint(unrelated, "unrelated endpoint cleanup uncertain")
    failure = RuntimeError("this launch failed safely")
    obj, _, _, _ = make(launch_error=failure)
    with pytest.raises(RuntimeError, match="failed safely"):
        obj.prepare()
    assert obj.state is State.CLOSED
    assert endpoint_is_quarantined(unrelated)


def test_stream_is_not_called_after_endpoint_is_marked_retiring():
    obj, _, _, stream = make()
    endpoint = obj.prepare()
    obj.connect_and_verify()
    mark_endpoint_retiring(endpoint)
    with pytest.raises(NativeEndpointOrchestratorError, match="retiring"):
        obj.write_all(b"must-not-be-sent")
    assert obj.state is State.RETIRING
    assert stream.calls == []


def test_reentrant_public_call_is_rejected_without_corrupting_outer_prepare():
    endpoint = Endpoint()
    class ReentrantLaunch:
        def __init__(self):
            self.orchestrator = None
            self.inner_error = None
            self.calls = 0
        def prepare(self):
            self.calls += 1
            try:
                self.orchestrator.prepare()
            except BaseException as exc:
                self.inner_error = exc
            return endpoint

    launch = ReentrantLaunch()
    obj = NativeEndpointOrchestrator(
        launch_coordinator=launch,
        connection_coordinator=Connection(),
        stream_coordinator=Stream(),
    )
    launch.orchestrator = obj
    assert obj.prepare() is endpoint
    assert launch.calls == 1
    assert isinstance(launch.inner_error, NativeEndpointOrchestratorError)
    assert "re-entrant" in str(launch.inner_error)
    assert obj.state is State.PREPARED


def test_primary_stream_error_survives_partial_cleanup_failure():
    primary = RuntimeError("primary stream failure")
    obj, _, _, _ = make(endpoint=Endpoint(close_failures=1), stream=Stream(error=primary))
    endpoint = obj.prepare()
    obj.connect_and_verify()
    with pytest.raises(RuntimeError, match="primary stream failure") as caught:
        obj.write_all(b"x")
    assert caught.value is primary and caught.value.__cause__ is not None
    assert obj.last_error is primary and obj.state is State.RETIRING
    obj.close()
    assert obj.state is State.CLOSED and endpoint.close_calls == 2


def test_launch_failure_without_resources_is_terminal_closed():
    failure = RuntimeError("launch failed safely")
    obj, launch, _, _ = make(launch_error=failure)
    with pytest.raises(RuntimeError, match="launch failed safely"):
        obj.prepare()
    assert obj.state is State.CLOSED and obj.last_error is failure and launch.calls == 1
    with pytest.raises(NativeEndpointOrchestratorError):
        obj.prepare()


def test_launch_failure_with_quarantined_cleanup_is_not_misclassified_by_global_registry_delta():
    failure = RuntimeError("failed launch cleanup uncertain")
    failure.native_endpoint_cleanup_state = "quarantined"
    obj, _, _, _ = make(launch_error=failure)
    with pytest.raises(RuntimeError, match="cleanup uncertain"):
        obj.prepare()
    assert obj.state is State.QUARANTINED


def test_owner_thread_enforced_before_any_coordinator_call():
    obj, launch, _, _ = make()
    errors = []
    def invoke():
        try:
            obj.prepare()
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=invoke)
    thread.start(); thread.join(timeout=5)
    assert not thread.is_alive() and len(errors) == 1
    assert isinstance(errors[0], NativeEndpointOrchestratorError)
    assert "owner OS thread" in str(errors[0])
    assert launch.calls == 0 and obj.state is State.NEW


def test_owner_thread_enforced_for_connect_stream_and_close():
    obj, launch, _, _ = make()
    obj.prepare(); obj.connect_and_verify()
    operations = [obj.prepare, obj.connect_and_verify, lambda: obj.write_all(b"x"),
                  lambda: obj.read_exact(1), obj.close]
    errors = []
    def invoke_all():
        for operation in operations:
            try: operation()
            except BaseException as exc: errors.append(exc)
    thread = threading.Thread(target=invoke_all)
    thread.start(); thread.join(timeout=5)
    assert not thread.is_alive() and len(errors) == len(operations)
    assert all(isinstance(exc, NativeEndpointOrchestratorError) for exc in errors)
    assert all("owner OS thread" in str(exc) for exc in errors)
    assert launch.calls == 1


@pytest.mark.parametrize("method,args", [
    ("write_all", (b"",)), ("write_all", (b"x" * 65537,)),
    ("read_exact", (0,)), ("read_exact", (65537,)),
])
def test_invalid_stream_arguments_do_not_retire_or_call_stream(method, args):
    obj, _, _, stream = make()
    obj.prepare(); obj.connect_and_verify()
    with pytest.raises(ValueError):
        getattr(obj, method)(*args)
    assert obj.state is State.PEER_VERIFIED and stream.calls == []
