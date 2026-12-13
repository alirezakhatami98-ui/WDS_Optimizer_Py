"""Tests for the run-scoped Worker IPC protocol and inherited-pipe boundary."""
from __future__ import annotations

import io
import struct
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxProtocolError
from wds_optimizer.algorithm_api.sandbox.ipc import (
    WorkerPipeEndpoints,
    parse_inherited_handle,
    host_handshake,
    worker_handshake,
)
from wds_optimizer.algorithm_api.sandbox.protocol import (
    PREAMBLE_SIZE,
    encode_run_preamble,
    encode_message_frame,
    read_run_preamble,
    read_message_frame,
)

RUN_ID = "b9c9b9d1-1b4e-4e50-9a9c-9a9d8e18b7e4"
WORKER_HELLO_ID = "8d00d95a-6c77-4eaf-8e44-5f5c46a5a28a"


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
    import struct as struct_module

    if int(value) > (1 << (8 * struct_module.calcsize("P") - 1)) - 1:
        pytest.skip("Value exceeds this interpreter's signed native pointer range.")
    assert parse_inherited_handle(value) == int(value)


def test_run_preamble_rejects_non_v4_uuid():
    with pytest.raises(SandboxProtocolError, match="UUIDv4"):
        encode_run_preamble("550e8400-e29b-11d4-a716-446655440000")


def test_run_preamble_is_exactly_22_bytes_and_round_trips_uuid():
    encoded = encode_run_preamble(RUN_ID)
    assert len(encoded) == PREAMBLE_SIZE == 22
    assert encoded[:4] == b"WDSW"
    assert struct.unpack("!H", encoded[4:6])[0] == 1
    assert read_run_preamble(io.BytesIO(encoded)) == RUN_ID


@pytest.mark.parametrize(
    "preamble",
    [
        b"NOPE" + b"\x00\x01" + uuid.UUID(RUN_ID).bytes,
        b"WDSW" + b"\x00\x02" + uuid.UUID(RUN_ID).bytes,
    ],
)
def test_run_preamble_rejects_wrong_magic_or_version(preamble):
    with pytest.raises(SandboxProtocolError):
        read_run_preamble(io.BytesIO(preamble))


def _worker_hello(run_id=RUN_ID, *, sequence=1, message_id=WORKER_HELLO_ID):
    return encode_message_frame(
        run_id=run_id,
        sequence=sequence,
        message_id=message_id,
        correlation_id=None,
        message_type="hello",
        payload={"role": "worker", "bootstrap_version": 1},
        max_frame_bytes=4096,
    )


def test_message_envelope_round_trip_checks_run_direction_and_sequence():
    frame = _worker_hello()
    message = read_message_frame(
        io.BytesIO(frame),
        run_id=RUN_ID,
        expected_direction="worker_to_host",
        expected_sequence=1,
        max_frame_bytes=4096,
    )
    assert message == {
        "protocol_version": 1,
        "run_id": RUN_ID,
        "sequence": 1,
        "message_id": WORKER_HELLO_ID,
        "correlation_id": None,
        "type": "hello",
        "payload": {"role": "worker", "bootstrap_version": 1},
    }


@pytest.mark.parametrize(
    ("run_id", "direction", "sequence"),
    [
        ("f2e12f8e-9b76-4e67-9e64-86d51b31d5f0", "worker_to_host", 1),
        (RUN_ID, "host_to_worker", 1),
        (RUN_ID, "worker_to_host", 2),
    ],
)
def test_message_envelope_rejects_wrong_run_direction_or_sequence(run_id, direction, sequence):
    with pytest.raises(SandboxProtocolError):
        read_message_frame(
            io.BytesIO(_worker_hello()),
            run_id=run_id,
            expected_direction=direction,
            expected_sequence=sequence,
            max_frame_bytes=4096,
        )


def test_message_envelope_rejects_unknown_payload_fields():
    with pytest.raises(SandboxProtocolError):
        encode_message_frame(
            run_id=RUN_ID, sequence=1, message_id=WORKER_HELLO_ID,
            correlation_id=None, message_type="hello",
            payload={"role": "worker", "bootstrap_version": 1, "extra": True},
            max_frame_bytes=4096,
        )


def test_host_handshake_sends_preamble_and_correlated_ready():
    reader = io.BytesIO(_worker_hello())
    writer = io.BytesIO()

    handshake_ids = host_handshake(
        reader, writer, run_id=RUN_ID, max_frame_bytes=4096, timeout_seconds=0.5
    )

    sent = writer.getvalue()
    assert sent[:PREAMBLE_SIZE] == encode_run_preamble(RUN_ID)
    ready = read_message_frame(
        io.BytesIO(sent[PREAMBLE_SIZE:]),
        run_id=RUN_ID,
        expected_direction="host_to_worker",
        expected_sequence=1,
        max_frame_bytes=4096,
    )
    assert ready["type"] == "ready"
    assert ready["correlation_id"] == WORKER_HELLO_ID
    assert handshake_ids == (WORKER_HELLO_ID, ready["message_id"])
    assert ready["payload"] == {"role": "host"}


def test_host_handshake_rejects_wrong_direction_message_type():
    wrong = encode_message_frame(
        run_id=RUN_ID, sequence=1, message_id=WORKER_HELLO_ID,
        correlation_id=WORKER_HELLO_ID, message_type="ready",
        payload={"role": "host"}, max_frame_bytes=4096,
    )
    with pytest.raises(SandboxProtocolError, match="direction"):
        host_handshake(io.BytesIO(wrong), io.BytesIO(), run_id=RUN_ID, max_frame_bytes=4096)


@pytest.mark.parametrize("timeout", [0, -1, True, float("inf"), float("nan"), "1"])
def test_host_handshake_rejects_invalid_timeout(timeout):
    with pytest.raises(ValueError, match="finite positive"):
        host_handshake(io.BytesIO(b""), io.BytesIO(), run_id=RUN_ID, timeout_seconds=timeout)


def test_worker_handshake_rejects_run_id_mismatch_before_sending_hello():
    other_run = "f2e12f8e-9b76-4e67-9e64-86d51b31d5f0"
    writer = io.BytesIO()
    endpoints = WorkerPipeEndpoints(
        reader=io.BytesIO(encode_run_preamble(other_run)),
        writer=writer,
    )
    with pytest.raises(SandboxProtocolError, match="run ID mismatch"):
        worker_handshake(endpoints, run_id=RUN_ID)
    assert writer.getvalue() == b""
