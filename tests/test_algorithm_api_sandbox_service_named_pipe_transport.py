from __future__ import annotations

import io
import uuid
import concurrent.futures
import threading

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    encode_frame,
    read_frame,
)
from wds_optimizer.algorithm_api.sandbox.service_named_pipe_transport import (
    NamedPipeTransportError,
    ServerNamedPipeConnection,
    ServerNamedPipeDispatcher,
)


CONNECTION = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
RUN = "6a4e5b7c-9d10-4f21-8a32-4b5c6d7e8f90"


def request(connection_id, request_id=None, sequence=1, operation="GetRunStatus"):
    return {
        "protocol_version": 1,
        "connection_id": connection_id,
        "sequence": sequence,
        "request_id": request_id or str(uuid.uuid4()),
        "operation": operation,
        "run_id": RUN if operation == "GetRunStatus" else None,
        "payload": {},
    }


def test_server_owns_connection_identity_and_rejects_client_mismatch():
    closes = []
    connection = ServerNamedPipeConnection(
        object(), close=lambda handle: closes.append(handle)
    )
    assert connection.handshake["connection_id"] == connection.connection_id
    connection.accept_request(request(connection.connection_id))
    # A new mismatched request retires and closes this connection.
    with pytest.raises(NamedPipeTransportError, match="mismatch"):
        connection.accept_request(request("3b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d03"))
    assert len(closes) == 1


def test_connection_replay_and_disconnect_cleanup():
    closes = []
    connection = ServerNamedPipeConnection(
        object(), close=lambda handle: closes.append(handle)
    )
    req = request(connection.connection_id)
    connection.accept_request(req)
    replay = request(connection.connection_id, request_id=req["request_id"], sequence=2)
    with pytest.raises(NamedPipeTransportError, match="Replay"):
        connection.accept_request(replay)
    assert connection.closed
    assert len(closes) == 1


def test_sequence_mismatch_closes_native_handle_once():
    closes = []
    connection = ServerNamedPipeConnection(
        object(), close=lambda handle: closes.append(handle)
    )
    with pytest.raises(NamedPipeTransportError, match="sequence"):
        connection.accept_request(request(connection.connection_id, sequence=2))
    assert len(closes) == 1


def test_protocol_violation_surfaces_uncertain_close_failure():
    def fail_close(_handle):
        raise RuntimeError("private native close detail")

    connection = ServerNamedPipeConnection(object(), close=fail_close)
    with pytest.raises(NamedPipeTransportError, match="uncertain"):
        connection.accept_request(request("3b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d03"))

    assert connection.closed
    assert connection.close_attempted
    assert connection.cleanup_uncertain
    assert not connection.reusable


def test_close_callback_does_not_run_while_accept_request_holds_state_lock():
    lock_inspected = threading.Event()
    connection_holder = {}

    def close(_handle):
        def inspect_state_lock():
            with connection_holder["connection"]._lock:
                lock_inspected.set()
        inspector = threading.Thread(target=inspect_state_lock)
        inspector.start()
        if not lock_inspected.wait(timeout=2):
            raise AssertionError(
                "Close callback could not complete because the "
                "connection state lock was still held."
            )

    connection = ServerNamedPipeConnection(object(), close=close)
    connection_holder["connection"] = connection
    with pytest.raises(NamedPipeTransportError, match="mismatch"):
        connection.accept_request(request("3b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d03"))
    assert lock_inspected.is_set()


def test_concurrent_close_attempts_invoke_callback_once():
    closes = []
    lock = threading.Lock()
    def close(handle):
        with lock:
            closes.append(handle)

    connection = ServerNamedPipeConnection(object(), close=close)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _i: connection.close(), range(16)))
    assert len(closes) == 1


def test_concurrent_close_waits_for_successful_callback_completion():
    callback_started = threading.Event()
    release_callback = threading.Event()
    closes = []

    def close(handle):
        closes.append(handle)
        callback_started.set()
        assert release_callback.wait(timeout=5)

    connection = ServerNamedPipeConnection(object(), close=close)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(connection.close)
        assert callback_started.wait(timeout=5)
        second = pool.submit(connection.close)
        assert connection.wait_for_close_waiters(1, timeout=5)
        assert not second.done()
        release_callback.set()
        first.result(timeout=5)
        second.result(timeout=5)

    assert len(closes) == 1
    assert connection.handle_closed
    assert not connection.cleanup_uncertain


def test_concurrent_close_waits_for_failed_callback_completion():
    callback_started = threading.Event()
    release_callback = threading.Event()
    closes = []

    def close(handle):
        closes.append(handle)
        callback_started.set()
        assert release_callback.wait(timeout=5)
        raise RuntimeError("secret close failure")

    connection = ServerNamedPipeConnection(object(), close=close)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(connection.close)
        assert callback_started.wait(timeout=5)
        second = pool.submit(connection.close)
        assert connection.wait_for_close_waiters(1, timeout=5)
        assert not second.done()
        uncertain = pool.submit(connection.close_and_raise_if_uncertain)
        release_callback.set()
        first.result(timeout=5)
        second.result(timeout=5)
        with pytest.raises(NamedPipeTransportError, match="uncertain"):
            uncertain.result(timeout=5)

    assert len(closes) == 1
    assert connection.cleanup_uncertain
    assert not connection.reusable


def test_failed_close_marks_uncertain_and_prevents_reuse():
    connection = ServerNamedPipeConnection(
        object(), close=lambda _handle: (_ for _ in ()).throw(RuntimeError("secret"))
    )
    connection.close()
    assert connection.cleanup_uncertain
    assert not connection.reusable


def test_process_control_exception_completes_uncertain_cleanup():
    callback_started = threading.Event()
    release_callback = threading.Event()

    def close(_handle):
        callback_started.set()
        assert release_callback.wait(timeout=5)
        raise KeyboardInterrupt()

    connection = ServerNamedPipeConnection(object(), close=close)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(connection.close)
        assert callback_started.wait(timeout=5)
        waiter = pool.submit(connection.close)
        assert connection.wait_for_close_waiters(1, timeout=5)
        release_callback.set()
        with pytest.raises(KeyboardInterrupt):
            owner.result(timeout=5)
        waiter.result(timeout=5)

    assert connection.cleanup_uncertain
    assert not connection.reusable
    with pytest.raises(NamedPipeTransportError, match="uncertain"):
        connection.close_and_raise_if_uncertain()


def test_dispatch_malformed_frame_closes_connection():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_: {},
    )
    stream = io.BytesIO(b"\0\0\0\0")
    with pytest.raises(Exception):
        dispatcher.dispatch_one(connection, stream)
    assert connection.closed


def test_dispatch_response_does_not_leak_provider_details():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)

    def fail(*_args):
        raise RuntimeError("token SID handle implementation detail")

    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=fail,
    )
    req = request(connection.connection_id)
    stream = io.BytesIO(encode_frame(req))
    result = dispatcher.dispatch_one(connection, stream)
    assert result.connection_closed
    assert "token SID" not in str(result.response)
    assert result.response["error"]["code"] == "INTERNAL_ERROR"


def test_dispatch_provider_exception_writes_correlated_stable_error_then_closes():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    req = request(connection.connection_id)
    stream = io.BytesIO(encode_frame(req))
    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_: (_ for _ in ()).throw(
            RuntimeError("private token inspection detail")
        )
    )

    result = dispatcher.dispatch_one(connection, stream)

    assert result.connection_closed
    assert result.response is not None
    assert result.response["connection_id"] == connection.connection_id
    assert result.response["sequence"] == req["sequence"]
    assert result.response["request_id"] == req["request_id"]
    assert result.response["error"]["code"] == "INTERNAL_ERROR"
    assert "private token inspection detail" not in str(result.response)
    assert not connection.reusable
    stream.seek(len(encode_frame(req)))
    wire_response = read_frame(stream)
    assert wire_response == result.response


def test_dispatch_eof_closes_without_fabricating_response():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    dispatcher = ServerNamedPipeDispatcher(authenticate_and_dispatch=lambda *_: {})
    with pytest.raises(Exception):
        dispatcher.dispatch_one(connection, io.BytesIO(b""))
    assert connection.closed
    assert not connection.reusable


def test_connection_isolation():
    first = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    second = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    assert first.connection_id != second.connection_id


def test_cleanup_failure_is_logged_and_connection_closes():
    def fail_close(_handle):
        raise RuntimeError("native close implementation detail")

    connection = ServerNamedPipeConnection(object(), close=fail_close)
    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_: {},
    )
    connection.close()
    with pytest.raises(NamedPipeTransportError, match="uncertain"):
        dispatcher.close_connection(connection)
    assert connection.closed


def test_concurrent_connection_replay_isolated():
    import concurrent.futures

    def exercise(index):
        connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
        req = request(connection.connection_id)
        connection.accept_request(req)
        return connection.connection_id

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(exercise, range(8)))
    assert len(set(ids)) == 8


def test_native_handle_closed_exactly_once():
    closes = []
    connection = ServerNamedPipeConnection(
        object(),
        close=lambda handle: closes.append(handle),
    )
    connection.close()
    connection.close()
    assert len(closes) == 1


def test_partial_frame_closes_connection():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_: {},
    )
    with pytest.raises(Exception):
        dispatcher.dispatch_one(connection, io.BytesIO(b"\0\0\0"))
    assert connection.closed


def test_response_correlation_mismatch_is_rejected():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    req = request(connection.connection_id)
    def wrong_response(*_args):
        return {
            "protocol_version": 1,
            "connection_id": "3b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d03",
            "sequence": req["sequence"],
            "request_id": req["request_id"],
            "status": "error",
            "payload": {},
            "error": {
                "code": "SERVICE_UNAVAILABLE",
                "retryable": False,
                "message": "Unavailable.",
            },
        }
    dispatcher = ServerNamedPipeDispatcher(authenticate_and_dispatch=wrong_response)
    with pytest.raises(Exception):
        dispatcher.dispatch_one(connection, io.BytesIO(encode_frame(req)))
    assert connection.closed


def test_response_write_failure_retires_connection():
    connection = ServerNamedPipeConnection(object(), close=lambda _handle: None)
    req = request(connection.connection_id)
    response = {
        "protocol_version": 1,
        "connection_id": connection.connection_id,
        "sequence": req["sequence"],
        "request_id": req["request_id"],
        "status": "error",
        "payload": {},
        "error": {
            "code": "AUTHORIZATION_DENIED",
            "retryable": False,
            "message": "Denied.",
        },
    }
    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_args: response,
    )
    class WriteFailure(io.BytesIO):
        def write(self, _data):
            raise OSError("write failure")

    result = dispatcher.dispatch_one(connection, WriteFailure(encode_frame(req)))
    assert result.connection_closed
    assert result.response is None
    assert not connection.reusable
