"""Pure protocol-v2 setup handshake schemas.

Wire validation only: no pipe, authentication, or active-v1 behavior.
"""
from __future__ import annotations

import re
import secrets
import uuid
from typing import Any, Iterable

from .service_ipc import ServiceProtocolError, decode_frame_bytes, encode_frame

PROTOCOL_VERSION_V2 = 2
MAX_OFFERED_VERSIONS = 8
_NONCE_RE = re.compile(r"^[0-9a-f]{64}$")
_HELLO_FIELDS = frozenset({"protocol_version", "message_type", "supported_versions", "client_nonce"})
_HELLO_ACK_FIELDS = frozenset({"protocol_version", "message_type", "selected_version", "connection_id", "client_nonce", "server_nonce", "authentication_state"})
_AUTH_COMPLETE_FIELDS = frozenset({"protocol_version", "message_type", "connection_id", "client_nonce", "server_nonce", "authentication_state"})


class ServiceHandshakeV2Error(ServiceProtocolError):
    """Protocol-v2 setup handshake validation failure."""


def _exact_object(value: Any, fields: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ServiceHandshakeV2Error(f"{label} must contain exactly the registered fields.")
    return value


def _nonce(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _NONCE_RE.fullmatch(value):
        raise ServiceHandshakeV2Error(f"{label} must be 32 bytes encoded as lowercase hexadecimal.")
    return value


def _connection_id(value: Any) -> str:
    if not isinstance(value, str):
        raise ServiceHandshakeV2Error("connection_id must be a canonical UUIDv4.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ServiceHandshakeV2Error("connection_id must be a canonical UUIDv4.") from exc
    if parsed.version != 4 or str(parsed) != value:
        raise ServiceHandshakeV2Error("connection_id must be a canonical UUIDv4.")
    return value


def create_client_hello(supported_versions: Iterable[int] = (PROTOCOL_VERSION_V2,)) -> dict[str, Any]:
    versions = list(supported_versions)
    if not 1 <= len(versions) <= MAX_OFFERED_VERSIONS:
        raise ServiceHandshakeV2Error("supported_versions has an invalid length.")
    if any(type(v) is not int or not 1 <= v <= 255 for v in versions):
        raise ServiceHandshakeV2Error("supported_versions contains an invalid version.")
    if len(set(versions)) != len(versions):
        raise ServiceHandshakeV2Error("supported_versions contains duplicates.")
    if PROTOCOL_VERSION_V2 not in versions:
        raise ServiceHandshakeV2Error("The v2 endpoint requires an explicit protocol-v2 offer.")
    return {
        "protocol_version": 2,
        "message_type": "HELLO",
        "supported_versions": versions,
        "client_nonce": secrets.token_hex(32),
    }


def validate_client_hello(message: Any) -> dict[str, Any]:
    obj = _exact_object(message, _HELLO_FIELDS, "HELLO")
    if type(obj["protocol_version"]) is not int or obj["protocol_version"] != 2:
        raise ServiceHandshakeV2Error("HELLO protocol_version must be exactly 2.")
    if obj["message_type"] != "HELLO":
        raise ServiceHandshakeV2Error("Expected HELLO.")
    versions = obj["supported_versions"]
    if not isinstance(versions, list) or not 1 <= len(versions) <= MAX_OFFERED_VERSIONS:
        raise ServiceHandshakeV2Error("supported_versions has an invalid length.")
    if any(type(v) is not int or not 1 <= v <= 255 for v in versions):
        raise ServiceHandshakeV2Error("supported_versions contains an invalid version.")
    if len(set(versions)) != len(versions):
        raise ServiceHandshakeV2Error("supported_versions contains duplicates.")
    if 2 not in versions:
        raise ServiceHandshakeV2Error("The v2 endpoint refuses a downgrade or unsupported offer.")
    _nonce(obj["client_nonce"], "client_nonce")
    return obj


def create_server_hello_ack(hello: Any, *, connection_id: str | None = None, server_nonce: str | None = None) -> dict[str, Any]:
    request = validate_client_hello(hello)
    connection = str(uuid.uuid4()) if connection_id is None else connection_id
    nonce = secrets.token_hex(32) if server_nonce is None else server_nonce
    return {
        "protocol_version": 2,
        "message_type": "HELLO_ACK",
        "selected_version": 2,
        "connection_id": _connection_id(connection),
        "client_nonce": request["client_nonce"],
        "server_nonce": _nonce(nonce, "server_nonce"),
        "authentication_state": "PENDING",
    }


def validate_server_hello_ack(message: Any, *, expected_client_nonce: str) -> dict[str, Any]:
    obj = _exact_object(message, _HELLO_ACK_FIELDS, "HELLO_ACK")
    if type(obj["protocol_version"]) is not int or obj["protocol_version"] != 2:
        raise ServiceHandshakeV2Error("HELLO_ACK protocol_version must be exactly 2.")
    if obj["message_type"] != "HELLO_ACK":
        raise ServiceHandshakeV2Error("Expected HELLO_ACK.")
    if type(obj["selected_version"]) is not int or obj["selected_version"] != 2:
        raise ServiceHandshakeV2Error("The server selected an unsupported protocol version.")
    _connection_id(obj["connection_id"])
    expected = _nonce(expected_client_nonce, "expected_client_nonce")
    if _nonce(obj["client_nonce"], "client_nonce") != expected:
        raise ServiceHandshakeV2Error("HELLO_ACK does not match this client handshake.")
    _nonce(obj["server_nonce"], "server_nonce")
    if obj["authentication_state"] != "PENDING":
        raise ServiceHandshakeV2Error("HELLO_ACK must not claim authentication.")
    return obj


def validate_auth_complete(message: Any, *, hello_ack: Any) -> dict[str, Any]:
    ack = _exact_object(hello_ack, _HELLO_ACK_FIELDS, "HELLO_ACK")
    validate_server_hello_ack(ack, expected_client_nonce=ack["client_nonce"])
    obj = _exact_object(message, _AUTH_COMPLETE_FIELDS, "AUTH_COMPLETE")
    if type(obj["protocol_version"]) is not int or obj["protocol_version"] != 2:
        raise ServiceHandshakeV2Error("AUTH_COMPLETE protocol_version must be exactly 2.")
    if obj["message_type"] != "AUTH_COMPLETE":
        raise ServiceHandshakeV2Error("Expected AUTH_COMPLETE.")
    if obj["authentication_state"] != "AUTHENTICATED":
        raise ServiceHandshakeV2Error("AUTH_COMPLETE must assert authenticated state.")
    for field in ("connection_id", "client_nonce", "server_nonce"):
        if obj[field] != ack[field]:
            raise ServiceHandshakeV2Error(f"AUTH_COMPLETE {field} does not match the provisional handshake.")
    _connection_id(obj["connection_id"])
    _nonce(obj["client_nonce"], "client_nonce")
    _nonce(obj["server_nonce"], "server_nonce")
    return obj


def encode_handshake_frame(message: dict[str, Any], *, expected_client_nonce: str | None = None, hello_ack: dict[str, Any] | None = None) -> bytes:
    if not isinstance(message, dict):
        raise ServiceHandshakeV2Error("Handshake message must be an object.")
    kind = message.get("message_type")
    if kind == "HELLO":
        validate_client_hello(message)
    elif kind == "HELLO_ACK":
        if expected_client_nonce is None:
            raise ServiceHandshakeV2Error("HELLO_ACK requires the matching client nonce.")
        validate_server_hello_ack(message, expected_client_nonce=expected_client_nonce)
    elif kind == "AUTH_COMPLETE":
        if hello_ack is None:
            raise ServiceHandshakeV2Error("AUTH_COMPLETE requires its matching HELLO_ACK.")
        validate_auth_complete(message, hello_ack=hello_ack)
    else:
        raise ServiceHandshakeV2Error("Unknown protocol-v2 handshake message.")
    return encode_frame(message)


def decode_handshake_frame(frame: bytes, *, expected_client_nonce: str | None = None, hello_ack: dict[str, Any] | None = None) -> dict[str, Any]:
    message = decode_frame_bytes(frame)
    if not isinstance(message, dict):
        raise ServiceHandshakeV2Error("Handshake frame body must be an object.")
    kind = message.get("message_type")
    if kind == "HELLO":
        validate_client_hello(message)
    elif kind == "HELLO_ACK":
        if expected_client_nonce is None:
            raise ServiceHandshakeV2Error("HELLO_ACK requires the matching client nonce.")
        validate_server_hello_ack(message, expected_client_nonce=expected_client_nonce)
    elif kind == "AUTH_COMPLETE":
        if hello_ack is None:
            raise ServiceHandshakeV2Error("AUTH_COMPLETE requires its matching HELLO_ACK.")
        validate_auth_complete(message, hello_ack=hello_ack)
    else:
        raise ServiceHandshakeV2Error("Unknown protocol-v2 handshake message.")
    return message
