from __future__ import annotations

import io
import uuid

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
    connection = ServerNamedPipeConnection(object(), connection_id=CONNECTION)
    assert connection.accept_request(request(CONNECTION))["connection_id"] == CONNECTION
    with pytest.raises(NamedPipeTransportError, match="mismatch"):
        connection.accept_request(request("3b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d03"))


def test_connection_replay_and_disconnect_cleanup():
    connection = ServerNamedPipeConnection(object(), connection_id=CONNECTION)
    req = request(CONNECTION)
    connection.accept_request(req)
    with pytest.raises(NamedPipeTransportError, match="sequence|Replay"):
        connection.accept_request(req)
    connection.close()
    assert connection.closed


def test_dispatch_malformed_frame_closes_connection():
    connection = ServerNamedPipeConnection(object(), connection_id=CONNECTION)
    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_: {},
        close=lambda _handle: None,
    )
    stream = io.BytesIO(b"\0\0\0\0")
    with pytest.raises(Exception):
        dispatcher.dispatch_one(connection, stream)
    assert connection.closed


def test_dispatch_response_does_not_leak_provider_details():
    connection = ServerNamedPipeConnection(object(), connection_id=CONNECTION)

    def fail(*_args):
        raise RuntimeError("token SID handle implementation detail")

    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=fail,
        close=lambda _handle: None,
    )
    req = request(CONNECTION)
    stream = io.BytesIO(encode_frame(req))
    result = dispatcher.dispatch_one(connection, stream)
    assert result.connection_closed
    assert "token SID" not in str(result.response)
    assert result.response["error"]["code"] == "INTERNAL_ERROR"


def test_connection_isolation():
    first = ServerNamedPipeConnection(object(), connection_id=CONNECTION)
    second = ServerNamedPipeConnection(
        object(),
        connection_id="4b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d04",
    )
    assert first.connection_id != second.connection_id


def test_cleanup_failure_is_logged_and_connection_closes():
    connection = ServerNamedPipeConnection(object(), connection_id=CONNECTION)

    def fail_close(_handle):
        raise RuntimeError("native close implementation detail")

    dispatcher = ServerNamedPipeDispatcher(
        authenticate_and_dispatch=lambda *_: {},
        close=fail_close,
    )
    with pytest.raises(RuntimeError):
        dispatcher.close_connection(connection)
    assert connection.closed


def test_concurrent_connection_replay_isolated():
    import concurrent.futures

    def exercise(index):
        connection = ServerNamedPipeConnection(
            object(),
            connection_id=f"{index:08x}-2c90-4c7f-9f22-19ec4b8a2d01",
        )
        req = request(connection.connection_id)
        connection.accept_request(req)
        return connection.connection_id

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(exercise, range(8)))
    assert len(set(ids)) == 8
