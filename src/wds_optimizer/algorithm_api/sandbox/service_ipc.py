"""Pure-Python codec and state model for the Windows Sandbox Service IPC.

This module deliberately has no Windows API, transport authentication, service
installation, filesystem, quota, process, or privilege-management behavior.
"""
from __future__ import annotations

import json
import re
import struct
import hashlib
import threading
import copy
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, BinaryIO, Mapping


PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 65_536
MAX_JSON_DEPTH = 16
MAX_STRING_CHARS = 8_192
MAX_ARRAY_ITEMS = 256
MAX_OBJECT_FIELDS = 32
MAX_INTEGER = (1 << 53) - 1
_HEADER = struct.Struct("!I")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d{1,6})?(?:Z|\+00:00)$"
)


class ServiceProtocolError(ValueError):
    """Raised when a Service IPC frame or envelope violates the closed contract."""


class ServiceOperation(str, Enum):
    CREATE_RUN = "CreateRun"
    START_RUN = "StartRun"
    GET_RUN_STATUS = "GetRunStatus"
    CANCEL_RUN = "CancelRun"
    RELEASE_RUN = "ReleaseRun"
    GET_SERVICE_STATUS = "GetServiceStatus"


class RunState(str, Enum):
    REQUESTED = "REQUESTED"
    PROVISIONING = "PROVISIONING"
    PREPARED = "PREPARED"
    RUNNING = "RUNNING"
    TERMINATING = "TERMINATING"
    CLEANUP_PENDING = "CLEANUP_PENDING"
    RELEASED = "RELEASED"
    FAILED = "FAILED"


class ServiceState(str, Enum):
    READY = "READY"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"


class CapacityState(str, Enum):
    AVAILABLE = "AVAILABLE"
    AT_LIMIT = "AT_LIMIT"
    UNKNOWN = "UNKNOWN"


ERROR_CODES = frozenset({
    "PROTOCOL_VERSION_UNSUPPORTED", "PROTOCOL_INVALID_FRAME",
    "PROTOCOL_SCHEMA_INVALID", "PROTOCOL_SEQUENCE_INVALID",
    "AUTHENTICATION_FAILED", "AUTHORIZATION_DENIED", "RUN_NOT_FOUND",
    "RUN_STATE_INVALID", "IDEMPOTENCY_CONFLICT", "RESOURCE_LIMIT_REACHED",
    "SECURITY_GATE_UNVERIFIED", "PROVISIONING_FAILED",
    "TERMINATION_UNCONFIRMED", "CLEANUP_INCOMPLETE",
    "SERVICE_UNAVAILABLE", "INTERNAL_ERROR",
})
_OPERATIONS = frozenset(item.value for item in ServiceOperation)
_EMPTY = frozenset()
_REQUEST_FIELDS = frozenset({
    "protocol_version", "connection_id", "sequence", "request_id",
    "operation", "run_id", "payload",
})
_RESPONSE_FIELDS = frozenset({
    "protocol_version", "connection_id", "sequence", "request_id",
    "status", "payload", "error",
})
_RUN_STATES = frozenset(item.value for item in RunState)
_FAILURE_CODES = ERROR_CODES


def _fail(message: str) -> None:
    raise ServiceProtocolError(message)


def _uuid4(value: Any, field: str) -> str:
    if not isinstance(value, str):
        _fail(f"{field} must be a canonical UUIDv4 string.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ServiceProtocolError(f"{field} must be a canonical UUIDv4 string.") from exc
    if parsed.version != 4 or str(parsed) != value:
        _fail(f"{field} must be a canonical UUIDv4 string.")
    return value


def _bounded_string(value: Any, field: str, *, maximum: int = MAX_STRING_CHARS) -> str:
    if not isinstance(value, str) or len(value) > maximum:
        _fail(f"{field} must be a string of at most {maximum} characters.")
    return value


def _validate_json_value(value: Any, *, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        _fail("JSON nesting exceeds the protocol limit.")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if abs(value) > MAX_INTEGER:
            _fail("JSON integer exceeds the safe protocol range.")
        return
    if isinstance(value, float):
        _fail("Floating-point values are not permitted in the Service control protocol.")
    if isinstance(value, str):
        _bounded_string(value, "JSON string")
        return
    if isinstance(value, list):
        if len(value) > MAX_ARRAY_ITEMS:
            _fail("JSON array exceeds the protocol item limit.")
        for item in value:
            _validate_json_value(item, depth=depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > MAX_OBJECT_FIELDS:
            _fail("JSON object exceeds the protocol field limit.")
        for key, item in value.items():
            _bounded_string(key, "JSON object key", maximum=128)
            _validate_json_value(item, depth=depth + 1)
        return
    _fail("Value is not representable in the Service JSON protocol.")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail("Duplicate JSON object key.")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    _fail(f"Non-finite JSON constant {value!r} is not permitted.")


def _object(value: Any, field: str, fields: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        _fail(f"{field} must contain exactly the registered fields.")
    return value


def _empty_payload(payload: Any) -> dict[str, Any]:
    return _object(payload, "payload", _EMPTY)


def _validate_request_payload(operation: str, payload: Any) -> dict[str, Any]:
    if operation == "CreateRun":
        obj = _object(payload, "CreateRun payload", frozenset({
            "requested_profile", "plugin_snapshot_sha256", "idempotency_key",
        }))
        if obj["requested_profile"] != "standard-v1":
            _fail("requested_profile is not registered.")
        digest = obj["plugin_snapshot_sha256"]
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            _fail("plugin_snapshot_sha256 must be 64 lowercase hexadecimal characters.")
        _uuid4(obj["idempotency_key"], "idempotency_key")
        return obj
    if operation in {"StartRun", "GetRunStatus", "ReleaseRun", "GetServiceStatus"}:
        return _empty_payload(payload)
    if operation == "CancelRun":
        obj = _object(payload, "CancelRun payload", frozenset({"reason"}))
        if not isinstance(obj["reason"], str) or obj["reason"] not in {"user_request", "deadline", "host_shutdown"}:
            _fail("CancelRun reason is not registered.")
        return obj
    _fail("Unknown Service operation.")


def validate_request(message: Any) -> dict[str, Any]:
    """Validate a complete request envelope; return the original mapping."""
    obj = _object(message, "request", _REQUEST_FIELDS)
    if type(obj["protocol_version"]) is not int or obj["protocol_version"] != PROTOCOL_VERSION:
        _fail("Unsupported Service protocol version.")
    _uuid4(obj["connection_id"], "connection_id")
    if type(obj["sequence"]) is not int or not 1 <= obj["sequence"] <= MAX_INTEGER:
        _fail("sequence must be a positive safe integer.")
    _uuid4(obj["request_id"], "request_id")
    operation = obj["operation"]
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        _fail("operation is not registered.")
    if operation in {"CreateRun", "GetServiceStatus"}:
        if obj["run_id"] is not None:
            _fail(f"{operation} requires a null run_id.")
    else:
        _uuid4(obj["run_id"], "run_id")
    if operation == "GetServiceStatus" and obj["run_id"] is not None:
        _fail("GetServiceStatus requires a null run_id.")
    _validate_request_payload(operation, obj["payload"])
    _validate_json_value(obj)
    return obj


def _timestamp(value: Any) -> str:
    if not isinstance(value, str) or not _TIMESTAMP_RE.fullmatch(value):
        _fail("expires_at_utc must be an ISO-8601 UTC timestamp.")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServiceProtocolError("expires_at_utc is not a valid timestamp.") from exc
    return value


def _validate_response_payload(request_operation: str, payload: Any) -> dict[str, Any]:
    if request_operation == "CreateRun":
        obj = _object(payload, "CreateRun response payload", frozenset({
            "run_id", "state", "expires_at_utc", "accepted_profile",
        }))
        _uuid4(obj["run_id"], "run_id")
        if obj["state"] != RunState.PREPARED.value or obj["accepted_profile"] != "standard-v1":
            _fail("CreateRun success response does not describe a prepared registered profile.")
        _timestamp(obj["expires_at_utc"])
        return obj
    if request_operation == "StartRun":
        obj = _object(payload, "StartRun response payload", frozenset({"run_id", "state"}))
        _uuid4(obj["run_id"], "run_id")
        if obj["state"] != RunState.RUNNING.value:
            _fail("StartRun success response must report RUNNING.")
        return obj
    if request_operation == "GetRunStatus":
        obj = _object(payload, "GetRunStatus response payload", frozenset({
            "run_id", "state", "failure_code", "created_at_utc", "updated_at_utc",
        }))
        _uuid4(obj["run_id"], "run_id")
        if not isinstance(obj["state"], str) or obj["state"] not in _RUN_STATES:
            _fail("GetRunStatus state is not registered.")
        if obj["failure_code"] is not None and (not isinstance(obj["failure_code"], str) or obj["failure_code"] not in _FAILURE_CODES):
            _fail("GetRunStatus failure_code is not registered.")
        _timestamp(obj["created_at_utc"])
        _timestamp(obj["updated_at_utc"])
        return obj
    if request_operation == "CancelRun":
        obj = _object(payload, "CancelRun response payload", frozenset({"run_id", "state"}))
        _uuid4(obj["run_id"], "run_id")
        if not isinstance(obj["state"], str) or obj["state"] not in {RunState.TERMINATING.value, RunState.CLEANUP_PENDING.value}:
            _fail("CancelRun success response must report a terminating state.")
        return obj
    if request_operation == "ReleaseRun":
        obj = _object(payload, "ReleaseRun response payload", frozenset({"run_id", "state"}))
        _uuid4(obj["run_id"], "run_id")
        if obj["state"] != RunState.RELEASED.value:
            _fail("ReleaseRun success response must report RELEASED.")
        return obj
    if request_operation == "GetServiceStatus":
        obj = _object(payload, "GetServiceStatus response payload", frozenset({
            "service_state", "capacity_state", "protocol_version",
        }))
        if not isinstance(obj["service_state"], str) or obj["service_state"] not in {item.value for item in ServiceState}:
            _fail("service_state is not registered.")
        if not isinstance(obj["capacity_state"], str) or obj["capacity_state"] not in {item.value for item in CapacityState}:
            _fail("capacity_state is not registered.")
        if type(obj["protocol_version"]) is not int or obj["protocol_version"] != PROTOCOL_VERSION:
            _fail("Service status protocol_version is invalid.")
        return obj
    _fail("Unknown response operation.")


def validate_response(message: Any, *, request: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a response against its originating request envelope."""
    req = validate_request(dict(request))
    obj = _object(message, "response", _RESPONSE_FIELDS)
    if type(obj["protocol_version"]) is not int or obj["protocol_version"] != PROTOCOL_VERSION:
        _fail("Unsupported Service response protocol version.")
    _uuid4(obj["connection_id"], "connection_id")
    if obj["connection_id"] != req["connection_id"]:
        _fail("Response connection_id does not match request.")
    if type(obj["sequence"]) is not int or obj["sequence"] != req["sequence"]:
        _fail("Response sequence does not match request.")
    _uuid4(obj["request_id"], "request_id")
    if obj["request_id"] != req["request_id"]:
        _fail("Response request_id does not match request.")
    if obj["status"] == "ok":
        if obj["error"] is not None:
            _fail("Successful response must have a null error.")
        validated_payload = _validate_response_payload(req["operation"], obj["payload"])
        if req["operation"] not in {"CreateRun", "GetServiceStatus"}:
            if validated_payload["run_id"] != req["run_id"]:
                _fail("Response run_id does not match the requested run.")
    elif obj["status"] == "error":
        if obj["payload"] != {}:
            _fail("Error response payload must be an empty object.")
        error = _object(obj["error"], "error", frozenset({"code", "retryable", "message"}))
        if not isinstance(error["code"], str) or error["code"] not in ERROR_CODES or type(error["retryable"]) is not bool:
            _fail("Error response code or retryable flag is invalid.")
        _bounded_string(error["message"], "error.message", maximum=512)
    else:
        _fail("Response status must be 'ok' or 'error'.")
    _validate_json_value(obj)
    return obj


def encode_frame(message: Mapping[str, Any], *, max_frame_bytes: int = MAX_FRAME_BYTES) -> bytes:
    """Encode one already schema-valid request/response envelope."""
    if type(max_frame_bytes) is not int or not 1 <= max_frame_bytes <= MAX_FRAME_BYTES:
        _fail("max_frame_bytes must be between 1 and the protocol maximum.")
    if not isinstance(message, Mapping):
        _fail("frame message must be a mapping.")
    data = dict(message)
    _validate_json_value(data)
    try:
        body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise ServiceProtocolError("Message cannot be encoded as strict UTF-8 JSON.") from exc
    if not body or len(body) > max_frame_bytes:
        _fail("Encoded frame exceeds the configured byte limit.")
    return _HEADER.pack(len(body)) + body


def _read_exact(stream: BinaryIO, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = stream.read(count - len(data))
        if not chunk:
            _fail("Unexpected EOF inside Service IPC frame.")
        data.extend(chunk)
    return bytes(data)


def decode_frame_bytes(frame: bytes, *, max_frame_bytes: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    """Decode exactly one complete frame from bytes; reject trailing bytes."""
    if type(max_frame_bytes) is not int or not 1 <= max_frame_bytes <= MAX_FRAME_BYTES:
        _fail("max_frame_bytes must be between 1 and the protocol maximum.")
    if not isinstance(frame, bytes) or len(frame) < _HEADER.size:
        _fail("Frame is shorter than its length prefix.")
    (size,) = _HEADER.unpack(frame[:_HEADER.size])
    if size == 0 or size > max_frame_bytes:
        _fail("Frame length is zero or exceeds the configured byte limit.")
    if len(frame) != _HEADER.size + size:
        _fail("Frame length prefix does not match the supplied bytes.")
    try:
        decoded = frame[_HEADER.size:].decode("utf-8", errors="strict")
        obj = json.loads(
            decoded, object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except ServiceProtocolError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ServiceProtocolError("Frame is not strict UTF-8 JSON.") from exc
    if not isinstance(obj, dict):
        _fail("Frame JSON root must be an object.")
    _validate_json_value(obj)
    return obj


def read_frame(stream: BinaryIO, *, max_frame_bytes: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    """Read exactly one bounded frame from a binary stream."""
    if type(max_frame_bytes) is not int or not 1 <= max_frame_bytes <= MAX_FRAME_BYTES:
        _fail("max_frame_bytes must be between 1 and the protocol maximum.")
    (size,) = _HEADER.unpack(_read_exact(stream, _HEADER.size))
    if size == 0 or size > max_frame_bytes:
        _fail("Frame length is zero or exceeds the configured byte limit.")
    body = _read_exact(stream, size)
    try:
        obj = json.loads(
            body.decode("utf-8", errors="strict"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except ServiceProtocolError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ServiceProtocolError("Frame is not strict UTF-8 JSON.") from exc
    if not isinstance(obj, dict):
        _fail("Frame JSON root must be an object.")
    _validate_json_value(obj)
    return obj


def write_frame(stream: BinaryIO, message: Mapping[str, Any], *, max_frame_bytes: int = MAX_FRAME_BYTES) -> None:
    frame = encode_frame(message, max_frame_bytes=max_frame_bytes)
    view = memoryview(frame)
    offset = 0
    while offset < len(view):
        written = stream.write(view[offset:])
        if type(written) is not int or written <= 0:
            _fail("Stream failed to accept Service IPC frame bytes.")
        offset += written
    flush = getattr(stream, "flush", None)
    if callable(flush):
        flush()


@dataclass
class ServiceProtocolSession:
    """Per-connection sequencing and replay guard; assumes authentication elsewhere."""

    connection_id: str
    next_request_sequence: int = 1

    def __post_init__(self) -> None:
        _uuid4(self.connection_id, "connection_id")
        if type(self.next_request_sequence) is not int or self.next_request_sequence < 1:
            _fail("next_request_sequence must be a positive integer.")
        self._request_ids: set[str] = set()
        self.closed = False

    def accept_request(self, message: Any) -> dict[str, Any]:
        if self.closed:
            _fail("Service protocol session is closed.")
        try:
            request = validate_request(message)
        except ServiceProtocolError:
            self.closed = True
            raise
        if request["connection_id"] != self.connection_id:
            self.closed = True
            _fail("Request connection_id does not match this session.")
        if request["sequence"] != self.next_request_sequence:
            self.closed = True
            _fail("Request sequence gap, duplicate, or replay detected.")
        if request["request_id"] in self._request_ids:
            self.closed = True
            _fail("Duplicate or replayed request_id.")
        if self.next_request_sequence >= MAX_INTEGER:
            self.closed = True
            _fail("Request sequence exhausted its safe integer range.")
        self._request_ids.add(request["request_id"])
        self.next_request_sequence += 1
        return request


_ALLOWED_TRANSITIONS = {
    RunState.REQUESTED: {RunState.PROVISIONING, RunState.FAILED},
    RunState.PROVISIONING: {RunState.PREPARED, RunState.FAILED},
    RunState.PREPARED: {RunState.RUNNING, RunState.TERMINATING, RunState.FAILED},
    RunState.RUNNING: {RunState.TERMINATING, RunState.FAILED},
    RunState.TERMINATING: {RunState.CLEANUP_PENDING, RunState.FAILED},
    RunState.CLEANUP_PENDING: {RunState.RELEASED, RunState.FAILED},
    RunState.RELEASED: set(),
    RunState.FAILED: set(),
}


@dataclass
class RunLifecycle:
    """In-memory transition guard; not durable state or an OS resource owner."""

    run_id: str
    state: RunState = RunState.REQUESTED
    failure_code: str | None = None

    def __post_init__(self) -> None:
        _uuid4(self.run_id, "run_id")
        if not isinstance(self.state, RunState):
            try:
                self.state = RunState(self.state)
            except (ValueError, TypeError) as exc:
                raise ServiceProtocolError("Initial run state is not registered.") from exc
        if self.failure_code is not None and (not isinstance(self.failure_code, str) or self.failure_code not in ERROR_CODES):
            _fail("failure_code is not registered.")
        if self.state is RunState.FAILED and self.failure_code is None:
            _fail("FAILED state requires a registered failure_code.")
        if self.state is not RunState.FAILED and self.failure_code is not None:
            _fail("failure_code is only valid in FAILED state.")

    def transition(self, target: RunState | str, *, failure_code: str | None = None) -> RunState:
        try:
            next_state = target if isinstance(target, RunState) else RunState(target)
        except (ValueError, TypeError) as exc:
            raise ServiceProtocolError("Target run state is not registered.") from exc
        if next_state not in _ALLOWED_TRANSITIONS[self.state]:
            _fail(f"Run transition {self.state.value} -> {next_state.value} is forbidden.")
        if next_state is RunState.FAILED:
            if not isinstance(failure_code, str) or failure_code not in ERROR_CODES:
                _fail("FAILED transition requires a registered failure_code.")
            self.failure_code = failure_code
        elif failure_code is not None:
            _fail("failure_code is only accepted for FAILED transition.")
        self.state = next_state
        return self.state


class CreateRunIdempotencyRegistry:
    """Thread-safe in-memory idempotency model for protocol tests.

    This registry is intentionally not durable. A production Service must
    persist equivalent records atomically with run ownership and reconcile
    them against native OS state after restart.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, tuple[str, dict[str, Any]]] = {}

    @staticmethod
    def _canonical_digest(request: Mapping[str, Any]) -> str:
        semantic_request = {
            "operation": request["operation"],
            "payload": dict(request["payload"]),
        }
        encoded = json.dumps(
            semantic_request, sort_keys=True, ensure_ascii=False,
            allow_nan=False, separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def lookup_or_record(
        self, request: Mapping[str, Any], outcome: Mapping[str, Any]
    ) -> tuple[bool, dict[str, Any]]:
        """Return (created, cached outcome); reject key reuse with new content."""
        validated = validate_request(dict(request))
        if validated["operation"] != ServiceOperation.CREATE_RUN.value:
            _fail("Idempotency registry accepts CreateRun requests only.")
        if not isinstance(outcome, Mapping):
            _fail("Idempotency outcome must be a mapping.")
        normalized_outcome = dict(outcome)
        _validate_json_value(normalized_outcome)
        try:
            normalized_outcome = json.loads(json.dumps(
                normalized_outcome, ensure_ascii=False, allow_nan=False,
                separators=(",", ":"),
            ))
        except (TypeError, ValueError) as exc:
            raise ServiceProtocolError("Idempotency outcome is not JSON serializable.") from exc
        key = validated["payload"]["idempotency_key"]
        digest = self._canonical_digest(validated)
        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                previous_digest, previous_outcome = existing
                if previous_digest != digest:
                    _fail("IDEMPOTENCY_CONFLICT: key was reused with a different request.")
                return False, copy.deepcopy(previous_outcome)
            self._records[key] = (digest, normalized_outcome)
            return True, copy.deepcopy(normalized_outcome)

    @property
    def record_count(self) -> int:
        with self._lock:
            return len(self._records)
