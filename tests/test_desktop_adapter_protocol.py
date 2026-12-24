import json

import pytest

from wds_optimizer.desktop_adapter import (
    MAX_FRAME_BYTES,
    PROTOCOL_VERSION,
    ProtocolError,
    decode_frame,
    encode_frame,
)


def envelope(**overrides):
    message = {
        "protocol_version": PROTOCOL_VERSION,
        "request_id": "request-123",
        "type": "load_network",
        "payload": {"inp_path": "network.inp"},
    }
    message.update(overrides)
    return message


def test_encode_and_decode_round_trip():
    original = envelope()
    decoded = decode_frame(encode_frame(original).rstrip(b"\n"))
    assert decoded == original


def test_decode_rejects_non_object_json():
    with pytest.raises(ProtocolError, match="JSON object"):
        decode_frame(b"[]")


def test_decode_rejects_wrong_protocol_version():
    with pytest.raises(ProtocolError, match="protocol version"):
        decode_frame(json.dumps(envelope(protocol_version=99)).encode())


def test_decode_rejects_missing_or_invalid_request_id():
    with pytest.raises(ProtocolError, match="request_id"):
        decode_frame(json.dumps(envelope(request_id="")).encode())


def test_decode_rejects_unknown_request_type():
    with pytest.raises(ProtocolError, match="request type"):
        decode_frame(json.dumps(envelope(type="execute_shell")).encode())


def test_decode_rejects_non_object_payload():
    with pytest.raises(ProtocolError, match="payload"):
        decode_frame(json.dumps(envelope(payload=[])).encode())


def test_decode_rejects_oversized_frame():
    with pytest.raises(ProtocolError, match="size limit"):
        decode_frame(b"x" * (MAX_FRAME_BYTES + 1))


def test_encode_normalizes_non_finite_numbers_to_null():
    decoded = decode_frame(encode_frame(envelope(payload={"value": float("nan")})).rstrip(b"\n"))
    assert decoded["payload"]["value"] is None


def test_decode_rejects_non_string_request_type():
    with pytest.raises(ProtocolError, match="request type"):
        decode_frame(json.dumps(envelope(type=[])).encode())


def test_decode_rejects_boolean_protocol_version():
    with pytest.raises(ProtocolError, match="protocol version"):
        decode_frame(json.dumps(envelope(protocol_version=True)).encode())
