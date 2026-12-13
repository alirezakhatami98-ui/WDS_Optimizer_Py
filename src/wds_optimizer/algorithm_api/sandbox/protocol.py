"""Bounded, versioned JSON framing for supervisor/worker IPC."""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Mapping
from typing import Any, BinaryIO

from .errors import SandboxProtocolError


PROTOCOL_VERSION = 1
_HEADER = struct.Struct("!I")
_REQUIRED_FIELDS = {"protocol_version", "message_type", "payload"}


def _positive_limit(max_frame_bytes: int) -> int:
    if isinstance(max_frame_bytes, bool) or not isinstance(max_frame_bytes, int):
        raise TypeError("max_frame_bytes must be a positive integer.")
    if max_frame_bytes <= 0:
        raise ValueError("max_frame_bytes must be positive.")
    return max_frame_bytes


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SandboxProtocolError(f"Duplicate JSON object key: {key!r}.")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> None:
    raise SandboxProtocolError(f"Non-finite JSON number is not allowed: {value}.")


def _validate_json_value(value: Any) -> None:
    """Reject values that are not safely representable as finite JSON data."""
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SandboxProtocolError("Non-finite JSON number is not allowed.")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_value(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise SandboxProtocolError("JSON object keys must be strings.")
            _validate_json_value(item)
        return
    raise SandboxProtocolError("IPC message contains a non-JSON value.")


def _validate_message(message: Any) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise SandboxProtocolError("IPC message must be a JSON object.")
    if set(message) != _REQUIRED_FIELDS:
        raise SandboxProtocolError(
            "IPC message must contain exactly protocol_version, "
            "message_type, and payload."
        )
    if (
        isinstance(message["protocol_version"], bool)
        or message["protocol_version"] != PROTOCOL_VERSION
    ):
        raise SandboxProtocolError("Unsupported IPC protocol version.")
    if not isinstance(message["message_type"], str) or not message["message_type"]:
        raise SandboxProtocolError("message_type must be a non-empty string.")
    if not isinstance(message["payload"], dict):
        raise SandboxProtocolError("IPC payload must be a JSON object.")
    _validate_json_value(message)
    return message


def encode_frame(
    message_type: str,
    payload: Mapping[str, Any],
    *,
    max_frame_bytes: int,
) -> bytes:
    """Serialize a message and prepend its unsigned 32-bit network-order size."""
    limit = _positive_limit(max_frame_bytes)
    if not isinstance(message_type, str) or not message_type:
        raise SandboxProtocolError("message_type must be a non-empty string.")
    if not isinstance(payload, Mapping):
        raise SandboxProtocolError("payload must be a mapping.")

    message = {
        "protocol_version": PROTOCOL_VERSION,
        "message_type": message_type,
        "payload": dict(payload),
    }
    try:
        body = json.dumps(
            message,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise SandboxProtocolError("IPC message is not valid bounded JSON.") from exc

    if not body or len(body) > limit:
        raise SandboxProtocolError(
            f"IPC frame size {len(body)} exceeds limit {limit}."
        )
    return _HEADER.pack(len(body)) + body


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = stream.read(size - len(chunks))
        if not chunk:
            raise SandboxProtocolError("Unexpected EOF in IPC frame.")
        chunks.extend(chunk)
    return bytes(chunks)


def read_frame(stream: BinaryIO, *, max_frame_bytes: int, _validate: bool = True) -> dict[str, Any]:
    """Read exactly one bounded frame from a binary stream."""
    limit = _positive_limit(max_frame_bytes)
    header = _read_exact(stream, _HEADER.size)
    (size,) = _HEADER.unpack(header)
    if size == 0 or size > limit:
        raise SandboxProtocolError(
            f"IPC frame size {size} is outside the allowed range 1..{limit}."
        )

    body = _read_exact(stream, size)
    try:
        decoded = body.decode("utf-8")
        message = json.loads(
            decoded,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except SandboxProtocolError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise SandboxProtocolError("IPC frame is not valid UTF-8 JSON.") from exc

    return _validate_message(message) if _validate else message


def write_frame(
    stream: BinaryIO,
    message_type: str,
    payload: Mapping[str, Any],
    *,
    max_frame_bytes: int,
) -> None:
    """Write one complete frame, handling streams that accept partial writes."""
    frame = encode_frame(
        message_type, payload, max_frame_bytes=max_frame_bytes
    )
    view = memoryview(frame)
    written = 0
    while written < len(view):
        count = stream.write(view[written:])
        if count is None or count <= 0:
            raise SandboxProtocolError("IPC stream failed to accept frame data.")
        written += count
    flush = getattr(stream, "flush", None)
    if callable(flush):
        flush()


# Stage A2 run-scoped protocol envelope.
import uuid

PREAMBLE_MAGIC = b"WDSW"
PREAMBLE_VERSION = 1
PREAMBLE_SIZE = 22
_PREAMBLE_HEADER = struct.Struct("!4sH")
_ENVELOPE_FIELDS = {
    "protocol_version", "run_id", "sequence", "message_id",
    "correlation_id", "type", "payload",
}
_MESSAGE_DIRECTIONS = {"hello": "worker_to_host", "ready": "host_to_worker"}
_MESSAGE_PAYLOAD_FIELDS = {
    "hello": {"role", "bootstrap_version"},
    "ready": {"role"},
}


def normalize_run_id(run_id: str | uuid.UUID) -> str:
    """Return a canonical lowercase UUID string for one Worker run."""
    try:
        value = run_id if isinstance(run_id, uuid.UUID) else uuid.UUID(run_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise SandboxProtocolError("run_id must be a valid UUID.") from exc
    if value.version != 4:
        raise SandboxProtocolError("run_id and message identifiers must be UUIDv4 values.")
    canonical = str(value)
    if isinstance(run_id, str) and run_id != canonical:
        raise SandboxProtocolError("run_id must use canonical lowercase UUID notation.")
    return canonical


def encode_run_preamble(run_id: str | uuid.UUID) -> bytes:
    """Encode the fixed 22-byte WDSW/version/UUID run preamble."""
    normalized = normalize_run_id(run_id)
    return _PREAMBLE_HEADER.pack(PREAMBLE_MAGIC, PREAMBLE_VERSION) + uuid.UUID(normalized).bytes


def read_run_preamble(stream: BinaryIO) -> str:
    """Read and validate exactly one 22-byte run preamble."""
    raw = _read_exact(stream, PREAMBLE_SIZE)
    magic, version = _PREAMBLE_HEADER.unpack(raw[:_PREAMBLE_HEADER.size])
    if magic != PREAMBLE_MAGIC:
        raise SandboxProtocolError("Invalid Worker IPC preamble magic.")
    if version != PREAMBLE_VERSION:
        raise SandboxProtocolError("Unsupported Worker IPC bootstrap version.")
    run_id = str(uuid.UUID(bytes=raw[_PREAMBLE_HEADER.size:]))
    return normalize_run_id(run_id)


def _validate_envelope(message: Any, *, expected_run_id: str, expected_direction: str) -> dict[str, Any]:
    if not isinstance(message, dict) or set(message) != _ENVELOPE_FIELDS:
        raise SandboxProtocolError("IPC envelope has missing or unknown fields.")
    if type(message["protocol_version"]) is not int or message["protocol_version"] != PROTOCOL_VERSION:
        raise SandboxProtocolError("Unsupported IPC protocol version.")
    if message["run_id"] != expected_run_id:
        raise SandboxProtocolError("IPC message belongs to a different run.")
    if type(message["sequence"]) is not int or message["sequence"] <= 0:
        raise SandboxProtocolError("IPC sequence must be a positive integer.")
    for field in ("message_id",):
        value = message[field]
        if not isinstance(value, str):
            raise SandboxProtocolError(f"{field} must be a canonical UUID.")
        normalize_run_id(value)
    correlation_id = message["correlation_id"]
    if correlation_id is not None:
        if not isinstance(correlation_id, str):
            raise SandboxProtocolError("correlation_id must be null or a canonical UUID.")
        normalize_run_id(correlation_id)
    message_type = message["type"]
    if not isinstance(message_type, str) or _MESSAGE_DIRECTIONS.get(message_type) != expected_direction:
        raise SandboxProtocolError("IPC message type is invalid for this direction.")
    payload = message["payload"]
    if not isinstance(payload, dict) or set(payload) != _MESSAGE_PAYLOAD_FIELDS[message_type]:
        raise SandboxProtocolError("IPC message payload has missing or unknown fields.")
    if message_type == "hello":
        if payload != {"role": "worker", "bootstrap_version": PREAMBLE_VERSION}:
            raise SandboxProtocolError("Worker hello payload is invalid.")
        if correlation_id is not None:
            raise SandboxProtocolError("Worker hello must not have a correlation_id.")
    elif message_type == "ready":
        if payload != {"role": "host"}:
            raise SandboxProtocolError("Host ready payload is invalid.")
        if correlation_id is None:
            raise SandboxProtocolError("Host ready must correlate to Worker hello.")
    return message


def encode_message_frame(
    *,
    run_id: str | uuid.UUID,
    sequence: int,
    message_id: str | uuid.UUID,
    correlation_id: str | uuid.UUID | None,
    message_type: str,
    payload: Mapping[str, Any],
    max_frame_bytes: int,
) -> bytes:
    """Encode a strict run-scoped envelope using the existing bounded frame."""
    normalized_run_id = normalize_run_id(run_id)
    normalized_message_id = normalize_run_id(message_id)
    normalized_correlation = (
        None if correlation_id is None else normalize_run_id(correlation_id)
    )
    if type(sequence) is not int or sequence <= 0:
        raise SandboxProtocolError("IPC sequence must be a positive integer.")
    if not isinstance(message_type, str) or message_type not in _MESSAGE_DIRECTIONS:
        raise SandboxProtocolError("Unknown IPC message type.")
    if not isinstance(payload, Mapping) or set(payload) != _MESSAGE_PAYLOAD_FIELDS[message_type]:
        raise SandboxProtocolError("IPC message payload has missing or unknown fields.")
    envelope = {
        "protocol_version": PROTOCOL_VERSION,
        "run_id": normalized_run_id,
        "sequence": sequence,
        "message_id": normalized_message_id,
        "correlation_id": normalized_correlation,
        "type": message_type,
        "payload": dict(payload),
    }
    _validate_envelope(
        envelope,
        expected_run_id=normalized_run_id,
        expected_direction=_MESSAGE_DIRECTIONS[message_type],
    )
    _validate_json_value(envelope)
    try:
        body = json.dumps(
            envelope, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise SandboxProtocolError("IPC envelope is not valid bounded JSON.") from exc
    limit = _positive_limit(max_frame_bytes)
    if not body or len(body) > limit:
        raise SandboxProtocolError(f"IPC frame size {len(body)} exceeds limit {limit}.")
    return _HEADER.pack(len(body)) + body


def read_message_frame(
    stream: BinaryIO,
    *,
    run_id: str | uuid.UUID,
    expected_direction: str,
    expected_sequence: int,
    max_frame_bytes: int,
) -> dict[str, Any]:
    """Read one bounded envelope and enforce run, direction, schema, and sequence."""
    normalized = normalize_run_id(run_id)
    if expected_direction not in {"host_to_worker", "worker_to_host"}:
        raise ValueError("expected_direction is invalid.")
    message = read_frame(stream, max_frame_bytes=max_frame_bytes, _validate=False)
    validated = _validate_envelope(
        message, expected_run_id=normalized, expected_direction=expected_direction
    )
    if validated["sequence"] != expected_sequence:
        raise SandboxProtocolError(
            f"IPC sequence mismatch: expected {expected_sequence}, received {validated['sequence']}."
        )
    return validated


def write_message_frame(
    stream: BinaryIO,
    *,
    run_id: str | uuid.UUID,
    sequence: int,
    message_id: str | uuid.UUID,
    correlation_id: str | uuid.UUID | None,
    message_type: str,
    payload: Mapping[str, Any],
    max_frame_bytes: int,
) -> None:
    frame = encode_message_frame(
        run_id=run_id, sequence=sequence, message_id=message_id,
        correlation_id=correlation_id, message_type=message_type,
        payload=payload, max_frame_bytes=max_frame_bytes,
    )
    view = memoryview(frame)
    written = 0
    while written < len(view):
        count = stream.write(view[written:])
        if count is None or count <= 0:
            raise SandboxProtocolError("IPC stream failed to accept frame data.")
        written += count
    flush = getattr(stream, "flush", None)
    if callable(flush):
        flush()
