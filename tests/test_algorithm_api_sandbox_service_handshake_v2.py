from __future__ import annotations

import copy
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_handshake_v2 import (
    ServiceHandshakeV2Error, create_client_hello, create_server_hello_ack,
    decode_handshake_frame, encode_handshake_frame, validate_auth_complete,
    validate_client_hello, validate_server_hello_ack,
)


def auth_complete(ack):
    return {
        "protocol_version": 2, "message_type": "AUTH_COMPLETE",
        "connection_id": ack["connection_id"], "client_nonce": ack["client_nonce"],
        "server_nonce": ack["server_nonce"], "authentication_state": "AUTHENTICATED",
    }


def test_client_hello_is_fresh_and_explicitly_offers_v2():
    first, second = create_client_hello(), create_client_hello()
    assert first["protocol_version"] == 2 and first["message_type"] == "HELLO"
    assert first["supported_versions"] == [2]
    assert len(first["client_nonce"]) == 64 and first["client_nonce"] != second["client_nonce"]
    assert validate_client_hello(first) == first


def test_v2_endpoint_accepts_mixed_offer_but_never_selects_v1():
    hello = create_client_hello((1, 2))
    ack = create_server_hello_ack(hello, connection_id="2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01", server_nonce="a" * 64)
    assert ack["selected_version"] == 2 and ack["authentication_state"] == "PENDING"
    assert validate_server_hello_ack(ack, expected_client_nonce=hello["client_nonce"]) == ack


@pytest.mark.parametrize("versions", [(), (1,), (2, 2), (True, 2), (0, 2), (256, 2), tuple(range(1, 10))])
def test_client_hello_builder_rejects_invalid_or_downgrade_offers(versions):
    with pytest.raises(ServiceHandshakeV2Error):
        create_client_hello(versions)


def test_hello_rejects_extra_fields_and_boolean_version():
    hello = create_client_hello()
    with pytest.raises(ServiceHandshakeV2Error):
        validate_client_hello(dict(hello, connection_id=str(uuid.uuid4())))
    with pytest.raises(ServiceHandshakeV2Error):
        validate_client_hello(dict(hello, protocol_version=True))


def test_server_ack_is_bound_to_client_nonce_and_has_server_identity():
    hello = create_client_hello()
    ack = create_server_hello_ack(hello)
    assert str(uuid.UUID(ack["connection_id"])) == ack["connection_id"]
    assert ack["client_nonce"] == hello["client_nonce"] and len(ack["server_nonce"]) == 64
    with pytest.raises(ServiceHandshakeV2Error, match="does not match"):
        validate_server_hello_ack(ack, expected_client_nonce="b" * 64)


def test_server_ack_rejects_downgrade_and_false_authentication_claim():
    hello, = (create_client_hello(),)
    ack = create_server_hello_ack(hello)
    with pytest.raises(ServiceHandshakeV2Error):
        validate_server_hello_ack(dict(ack, selected_version=1), expected_client_nonce=hello["client_nonce"])
    with pytest.raises(ServiceHandshakeV2Error):
        validate_server_hello_ack(dict(ack, authentication_state="AUTHENTICATED"), expected_client_nonce=hello["client_nonce"])


def test_auth_complete_must_match_exact_pending_handshake():
    hello = create_client_hello()
    ack = create_server_hello_ack(hello)
    complete = auth_complete(ack)
    assert validate_auth_complete(complete, hello_ack=ack) == complete
    for field in ("connection_id", "client_nonce", "server_nonce"):
        tampered = copy.deepcopy(complete)
        tampered[field] = str(uuid.uuid4()) if field == "connection_id" else "c" * 64
        with pytest.raises(ServiceHandshakeV2Error):
            validate_auth_complete(tampered, hello_ack=ack)


def test_auth_complete_rejects_wrong_state_and_unknown_fields():
    ack = create_server_hello_ack(create_client_hello())
    complete = auth_complete(ack)
    with pytest.raises(ServiceHandshakeV2Error):
        validate_auth_complete(dict(complete, authentication_state="PENDING"), hello_ack=ack)
    with pytest.raises(ServiceHandshakeV2Error):
        validate_auth_complete(dict(complete, user_sid="S-1-5-21-..."), hello_ack=ack)


def test_hello_and_ack_frame_round_trip_with_context_binding():
    hello = create_client_hello()
    assert decode_handshake_frame(encode_handshake_frame(hello)) == hello
    ack = create_server_hello_ack(hello)
    frame = encode_handshake_frame(ack, expected_client_nonce=hello["client_nonce"])
    assert decode_handshake_frame(frame, expected_client_nonce=hello["client_nonce"]) == ack


def test_ack_frame_rejects_missing_or_wrong_client_nonce_context():
    hello = create_client_hello()
    ack = create_server_hello_ack(hello)
    frame = encode_handshake_frame(ack, expected_client_nonce=hello["client_nonce"])
    with pytest.raises(ServiceHandshakeV2Error, match="requires"):
        decode_handshake_frame(frame)
    with pytest.raises(ServiceHandshakeV2Error, match="does not match"):
        decode_handshake_frame(frame, expected_client_nonce="d" * 64)


def test_auth_complete_frame_requires_and_checks_matching_ack():
    ack = create_server_hello_ack(create_client_hello())
    complete = auth_complete(ack)
    frame = encode_handshake_frame(complete, hello_ack=ack)
    assert decode_handshake_frame(frame, hello_ack=ack) == complete
    with pytest.raises(ServiceHandshakeV2Error, match="requires"):
        encode_handshake_frame(complete)
    with pytest.raises(ServiceHandshakeV2Error, match="requires"):
        decode_handshake_frame(frame)


def test_auth_complete_rejects_malformed_ack_context():
    ack = create_server_hello_ack(create_client_hello())
    malformed_ack = dict(ack, message_type="NOT_ACK")
    with pytest.raises(ServiceHandshakeV2Error):
        validate_auth_complete(auth_complete(ack), hello_ack=malformed_ack)
