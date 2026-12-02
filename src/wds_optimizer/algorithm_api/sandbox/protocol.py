"""Bounded, versioned JSON framing for supervisor/worker IPC."""

from __future__ import annotations

import json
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
        if not __import__("math").isfinite(value):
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


def read_frame(stream: BinaryIO, *, max_frame_bytes: int) -> dict[str, Any]:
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

    return _validate_message(message)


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
