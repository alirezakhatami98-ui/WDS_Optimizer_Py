"""Tests for the Worker inherited-pipe IPC boundary."""
from __future__ import annotations

import io

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxProtocolError
from wds_optimizer.algorithm_api.sandbox.ipc import (
    WorkerPipeEndpoints,
    parse_inherited_handle,
    host_handshake,
    worker_handshake,
)
from wds_optimizer.algorithm_api.sandbox.protocol import encode_frame, read_frame


@pytest.mark.parametrize(
    "value",
    ["", "-1", "+1", " 1", "1 ", "1.0", "0", "00", "１２",
     "9223372036854775808", "18446744073709551615"],
)
def test_parse_inherited_handle_rejects_noncanonical_decimal(value):
    with pytest.raises(SandboxProtocolError):
        parse_inherited_handle(value)


@pytest.mark.parametrize("value", ["1", "42", "9223372036854775807"])
def test_parse_inherited_handle_accepts_decimal_native_values(value):
    import struct

    if int(value) > (1 << (8 * struct.calcsize("P") - 1)) - 1:
        pytest.skip("Value exceeds this interpreter's signed native pointer range.")
    assert parse_inherited_handle(value) == int(value)


def test_worker_handshake_requires_host_hello_and_emits_ready():
    incoming = encode_frame(
        "hello", {"protocol_version": 1, "role": "host"},
        max_frame_bytes=4096,
    )
    reader = io.BytesIO(incoming)
    writer = io.BytesIO()
    endpoints = WorkerPipeEndpoints(reader=reader, writer=writer)

    worker_handshake(endpoints)

    response = read_frame(io.BytesIO(writer.getvalue()), max_frame_bytes=4096)
    assert response == {
        "protocol_version": 1,
        "message_type": "ready",
        "payload": {"protocol_version": 1, "role": "worker"},
    }


@pytest.mark.parametrize(
    ("message_type", "payload"),
    [
        ("ready", {"protocol_version": 1, "role": "worker"}),
        ("hello", {"protocol_version": 1, "role": "other"}),
        ("hello", {"protocol_version": 2, "role": "host"}),
        ("hello", {"protocol_version": 1, "role": "host", "extra": True}),
    ],
)
def test_worker_handshake_rejects_wrong_direction_or_schema(message_type, payload):
    incoming = encode_frame(message_type, payload, max_frame_bytes=4096)
    endpoints = WorkerPipeEndpoints(reader=io.BytesIO(incoming), writer=io.BytesIO())

    with pytest.raises(SandboxProtocolError):
        worker_handshake(endpoints)


def test_worker_handshake_rejects_eof():
    endpoints = WorkerPipeEndpoints(reader=io.BytesIO(b""), writer=io.BytesIO())
    with pytest.raises(SandboxProtocolError, match="EOF"):
        worker_handshake(endpoints)



def test_host_handshake_sends_hello_and_accepts_worker_ready():
    incoming = encode_frame(
        "ready", {"protocol_version": 1, "role": "worker"},
        max_frame_bytes=4096,
    )
    reader = io.BytesIO(incoming)
    writer = io.BytesIO()

    host_handshake(reader, writer, max_frame_bytes=4096, timeout_seconds=0.5)

    sent = read_frame(io.BytesIO(writer.getvalue()), max_frame_bytes=4096)
    assert sent == {
        "protocol_version": 1,
        "message_type": "hello",
        "payload": {"protocol_version": 1, "role": "host"},
    }


def test_host_handshake_rejects_wrong_worker_response():
    incoming = encode_frame(
        "hello", {"protocol_version": 1, "role": "host"},
        max_frame_bytes=4096,
    )
    with pytest.raises(SandboxProtocolError, match="response was invalid"):
        host_handshake(io.BytesIO(incoming), io.BytesIO(), max_frame_bytes=4096)


@pytest.mark.parametrize("timeout", [0, -1, True, float("inf"), float("nan"), "1"])
def test_host_handshake_rejects_invalid_timeout(timeout):
    with pytest.raises(ValueError, match="finite positive"):
        host_handshake(io.BytesIO(b""), io.BytesIO(), timeout_seconds=timeout)
