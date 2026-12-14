"""Bounded, versioned JSON framing for supervisor/worker IPC."""

from __future__ import annotations

import json
import math
import re
import struct
import hashlib
import threading
from functools import wraps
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


# Stage A2.2 closed application protocol.
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType


class ProtocolState(str, Enum):
    READY = "READY"
    INITIALIZED = "INITIALIZED"
    SOURCE_VERIFIED = "SOURCE_VERIFIED"
    EXECUTING = "EXECUTING"
    CANCELLING = "CANCELLING"
    TERMINAL = "TERMINAL"
    CLOSED = "CLOSED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class TransportProfile:
    """Versioned, conservative caps for the Stage A application protocol."""

    profile_version: int = 1
    max_frame_bytes: int = 1024 * 1024
    max_source_bytes: int = 512 * 1024
    max_candidate_count: int = 256
    max_nvar: int = 4096
    max_nd: int = 4096
    max_pipes: int = 100_000
    max_junctions: int = 100_000
    max_metadata_bytes: int = 64 * 1024
    max_diagnostics_bytes: int = 64 * 1024
    max_metrics_bytes: int = 16 * 1024
    max_string_bytes: int = 16 * 1024
    max_nesting: int = 12
    max_integer: int = (1 << 53) - 1
    max_history_items: int = 1_000_000

    def __post_init__(self) -> None:
        if self.profile_version != 1:
            raise ValueError("Unsupported transport profile version.")
        for name, value in self.__dict__.items():
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer.")
        if self.max_frame_bytes < 1024 or self.max_source_bytes > self.max_frame_bytes:
            raise ValueError("Transport profile frame/source limits are inconsistent.")
        if self.max_nvar > self.max_pipes or self.max_nd > 1_000_000:
            raise ValueError("Transport profile dimensions are inconsistent.")


DEFAULT_TRANSPORT_PROFILE = TransportProfile()


def _exact_object(value: Any, required: set[str], field: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != required:
        raise SandboxProtocolError(f"{field} must contain exactly {sorted(required)}.")
    return value


def _integer(value: Any, field: str, profile: TransportProfile, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum or value > profile.max_integer:
        raise SandboxProtocolError(f"{field} is outside the permitted integer range.")
    return value


def _string(value: Any, field: str, profile: TransportProfile, *, nonempty: bool = True) -> str:
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise SandboxProtocolError(f"{field} must be a {'non-empty ' if nonempty else ''}string.")
    try:
        size = len(value.encode("utf-8", errors="strict"))
    except UnicodeEncodeError as exc:
        raise SandboxProtocolError(f"{field} is not valid UTF-8 text.") from exc
    if size > profile.max_string_bytes:
        raise SandboxProtocolError(f"{field} exceeds the string-size limit.")
    return value


def _finite_number(value: Any, field: str, *, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    if type(value) not in (int, float):
        raise SandboxProtocolError(f"{field} must be a finite JSON number.")
    if type(value) is int and abs(value) > (1 << 53) - 1:
        raise SandboxProtocolError(f"{field} exceeds the safe JSON integer range.")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise SandboxProtocolError(f"{field} must be a finite JSON number.")


def _json_depth_and_size(value: Any, profile: TransportProfile, field: str) -> None:
    try:
        _validate_json_value(value)
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError) as exc:
        raise SandboxProtocolError(f"{field} is not bounded JSON data.") from exc
    if len(encoded) > profile.max_frame_bytes:
        raise SandboxProtocolError(f"{field} exceeds its encoded-size limit.")

    def visit(item: Any, depth: int) -> None:
        if depth > profile.max_nesting:
            raise SandboxProtocolError(f"{field} exceeds the nesting limit.")
        if isinstance(item, str):
            _string(item, field, profile, nonempty=False)
        elif isinstance(item, list):
            for child in item:
                visit(child, depth + 1)
        elif isinstance(item, dict):
            for key, child in item.items():
                _string(key, field, profile)
                visit(child, depth + 1)
        elif type(item) is int and abs(item) > profile.max_integer:
            raise SandboxProtocolError(f"{field} contains an integer outside the transport range.")
    visit(value, 0)


def _validate_evaluation(value: Any, profile: TransportProfile, field: str = "evaluation", context: dict[str, Any] | None = None) -> None:
    item = _exact_object(value, {"cost", "violation", "feasible", "converged", "pressures", "velocities"}, field)
    if item["cost"] is not None:
        _finite_number(item["cost"], f"{field}.cost")
    if item["cost"] is None and item["converged"] is not False:
        raise SandboxProtocolError(f"{field}.cost may be null only for non-convergence.")
    _finite_number(item["violation"], f"{field}.violation")
    if item["violation"] < 0:
        raise SandboxProtocolError(f"{field}.violation must be non-negative.")
    if type(item["feasible"]) is not bool or type(item["converged"]) is not bool:
        raise SandboxProtocolError(f"{field} flags must be booleans.")
    if item["feasible"] != (item["violation"] == 0):
        raise SandboxProtocolError(f"{field} feasible flag conflicts with violation.")
    if not item["converged"]:
        if item["feasible"] or item["cost"] is not None or item["violation"] != 1e8:
            raise SandboxProtocolError(f"{field} violates non-convergence invariants.")
        if item["pressures"] is not None or item["velocities"] is not None:
            raise SandboxProtocolError(f"{field} hydraulic arrays must be null on non-convergence.")
    for name in ("pressures", "velocities"):
        array = item[name]
        if array is not None:
            if not isinstance(array, list) or len(array) > profile.max_junctions:
                raise SandboxProtocolError(f"{field}.{name} has an invalid shape.")
            expected_dimension = (
                context.get("njunctions") if name == "pressures"
                else context.get("npipes")
            ) if context is not None else None
            if expected_dimension is not None and len(array) != expected_dimension:
                raise SandboxProtocolError(f"{field}.{name} has an invalid network dimension.")
            for index, number in enumerate(array):
                _finite_number(number, f"{field}.{name}[{index}]")


def _validate_algorithm_result(value: Any, profile: TransportProfile, context: dict[str, Any]) -> None:
    result = _exact_object(value, {"best_candidate", "best_evaluation", "convergence", "diagnostics"}, "result")
    candidate = result["best_candidate"]
    if candidate is not None:
        if not isinstance(candidate, list) or len(candidate) > profile.max_nvar:
            raise SandboxProtocolError("result.best_candidate has an invalid shape.")
        if context.get("nvar") is not None and len(candidate) != context["nvar"]:
            raise SandboxProtocolError("result.best_candidate has an invalid dimension.")
        for index, gene in enumerate(candidate):
            if _integer(gene, f"result.best_candidate[{index}]", profile) >= context.get("nd", profile.max_nd):
                raise SandboxProtocolError("Best candidate index is outside the diameter catalogue.")
    if result["best_evaluation"] is None:
        if candidate is not None:
            raise SandboxProtocolError("Best candidate/evaluation must be present together.")
    else:
        if candidate is None:
            raise SandboxProtocolError("Best candidate/evaluation must be present together.")
        _validate_evaluation(result["best_evaluation"], profile, "result.best_evaluation", context)
    convergence = _exact_object(result["convergence"], {"best_cost", "best_violation", "best_feasible"}, "result.convergence")
    arrays = [convergence[name] for name in ("best_cost", "best_violation", "best_feasible")]
    if any(not isinstance(array, list) or len(array) > profile.max_history_items for array in arrays):
        raise SandboxProtocolError("Convergence histories must be bounded arrays.")
    if len({len(array) for array in arrays}) != 1:
        raise SandboxProtocolError("Convergence history arrays must have equal lengths.")
    for index, (cost, violation, feasible) in enumerate(zip(*arrays)):
        if cost is not None:
            _finite_number(cost, f"convergence.best_cost[{index}]")
        _finite_number(violation, f"convergence.best_violation[{index}]")
        if violation < 0 or type(feasible) is not bool:
            raise SandboxProtocolError("Convergence history contains invalid values.")
        if feasible and violation != 0:
            raise SandboxProtocolError("Feasible convergence entries require zero violation.")
    diagnostics = _exact_object(result["diagnostics"], {"algorithm_specific"}, "result.diagnostics")
    if not isinstance(diagnostics["algorithm_specific"], dict):
        raise SandboxProtocolError("algorithm_specific diagnostics must be an object.")
    _json_depth_and_size(diagnostics, profile, "diagnostics")
    if len(json.dumps(diagnostics, ensure_ascii=False).encode("utf-8")) > profile.max_diagnostics_bytes:
        raise SandboxProtocolError("Diagnostics exceed the diagnostics-size limit.")


def _validate_payload(message_type: str, payload: Any, profile: TransportProfile, context: dict[str, Any]) -> None:
    schemas = {
        "initialize": {"api_version", "problem", "config"},
        "initialized": {"api_version"},
        "source_snapshot": {"filename", "source_text", "source_size_bytes", "source_sha256", "metadata"},
        "source_verified": {"source_sha256", "metadata_sha256"},
        "execute": {"entrypoint", "source_sha256"},
        "progress": {"generation", "max_generations", "metrics"},
        "evaluate_batch": {"candidates", "return_hydraulics"},
        "evaluation_result": {"status", "results", "nfe", "n_sim"},
        "cancel": set(),
        "complete": {"result"},
        "cancelled": {"partial_result"},
        "failure": {"code", "phase", "message"},
    }
    if message_type in {"hello", "ready"}:
        _validate_envelope(
            {"protocol_version": PROTOCOL_VERSION, "run_id": context["run_id"], "sequence": 1,
             "message_id": str(uuid.uuid4()), "correlation_id": None if message_type == "hello" else str(uuid.uuid4()),
             "type": message_type, "payload": payload},
            expected_run_id=context["run_id"],
            expected_direction=_MESSAGE_DIRECTIONS[message_type],
        )
        return
    data = _exact_object(payload, schemas[message_type], message_type)

    if message_type == "initialize":
        if type(data["api_version"]) is not int or data["api_version"] != 2:
            raise SandboxProtocolError("initialize.api_version must equal 2.")
        problem = _exact_object(data["problem"], {"pipes", "diameters", "junction_names", "units"}, "problem")
        pipes = problem["pipes"]
        diameters = problem["diameters"]
        junctions = problem["junction_names"]
        if not isinstance(pipes, list) or not 1 <= len(pipes) <= profile.max_pipes:
            raise SandboxProtocolError("problem.pipes has an invalid size.")
        variable_count = 0
        pipe_names = set()
        for index, pipe in enumerate(pipes):
            pipe = _exact_object(pipe, {"name", "is_variable", "initial_diameter"}, f"problem.pipes[{index}]")
            pipe_name = _string(pipe["name"], "pipe.name", profile)
            if pipe_name in pipe_names:
                raise SandboxProtocolError("Pipe names must be unique.")
            pipe_names.add(pipe_name)
            if type(pipe["is_variable"]) is not bool:
                raise SandboxProtocolError("pipe.is_variable must be boolean.")
            variable_count += int(pipe["is_variable"])
            if pipe["initial_diameter"] is not None:
                _finite_number(pipe["initial_diameter"], "pipe.initial_diameter")
                if pipe["initial_diameter"] <= 0:
                    raise SandboxProtocolError("pipe.initial_diameter must be positive.")
        if variable_count > profile.max_nvar:
            raise SandboxProtocolError("Variable pipe count exceeds the profile.")
        if not isinstance(diameters, list) or not 1 <= len(diameters) <= profile.max_nd:
            raise SandboxProtocolError("problem.diameters has an invalid size.")
        for index, diameter in enumerate(diameters):
            _finite_number(diameter, f"problem.diameters[{index}]")
            if diameter <= 0 or (index and diameter <= diameters[index - 1]):
                raise SandboxProtocolError("Diameters must be positive and strictly increasing.")
        if not isinstance(junctions, list) or len(junctions) > profile.max_junctions:
            raise SandboxProtocolError("problem.junction_names has an invalid size.")
        junction_set = set()
        for name in junctions:
            normalized_name = _string(name, "junction name", profile)
            if normalized_name in junction_set:
                raise SandboxProtocolError("Junction names must be unique.")
            junction_set.add(normalized_name)
        _string(problem["units"], "problem.units", profile)
        config = _exact_object(data["config"], {"seed", "population_size", "max_generations", "params"}, "config")
        _integer(config["seed"], "config.seed", profile)
        _integer(config["population_size"], "config.population_size", profile, minimum=1)
        _integer(config["max_generations"], "config.max_generations", profile, minimum=1)
        if not isinstance(config["params"], dict):
            raise SandboxProtocolError("config.params must be an object.")
        reserved = {"seed", "population_size", "max_generations"}
        for key, value in config["params"].items():
            _string(key, "config parameter key", profile)
            if key in reserved:
                raise SandboxProtocolError("Configuration parameter uses a reserved key.")
            if isinstance(value, str):
                _string(value, "config parameter value", profile, nonempty=False)
            elif type(value) is bool:
                pass
            elif type(value) is int:
                _integer(value, "config parameter value", profile, minimum=-profile.max_integer)
            elif type(value) is float:
                _finite_number(value, "config parameter value")
            else:
                raise SandboxProtocolError("Configuration parameters must be scalar JSON values.")
        _json_depth_and_size(config["params"], profile, "config.params")
        context.update(nvar=variable_count, nd=len(diameters), npipes=len(pipes), njunctions=len(junctions), max_generations=config["max_generations"])
    elif message_type == "initialized":
        if data["api_version"] != 2 or type(data["api_version"]) is not int:
            raise SandboxProtocolError("initialized.api_version must equal 2.")
    elif message_type == "source_snapshot":
        _string(data["filename"], "source filename", profile)
        source = data["source_text"]
        if not isinstance(source, str):
            raise SandboxProtocolError("source_text must be a string.")
        try:
            source_bytes = source.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise SandboxProtocolError("source_text must be valid UTF-8.") from exc
        _integer(data["source_size_bytes"], "source_size_bytes", profile, minimum=1)
        if len(source_bytes) != data["source_size_bytes"] or len(source_bytes) > profile.max_source_bytes:
            raise SandboxProtocolError("Source byte length is inconsistent or exceeds the profile.")
        digest = data["source_sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise SandboxProtocolError("source_sha256 must be lowercase SHA-256 hex.")
        metadata = data["metadata"]
        if not isinstance(metadata, dict):
            raise SandboxProtocolError("metadata must be an object.")
        try:
            from ..metadata import validate_algorithm_metadata
            normalized_metadata = validate_algorithm_metadata(metadata)
        except (ImportError, TypeError, ValueError, OverflowError) as exc:
            raise SandboxProtocolError("metadata does not satisfy the API v2 metadata contract.") from exc
        if normalized_metadata != metadata:
            raise SandboxProtocolError("metadata must be normalized before transfer.")
        _json_depth_and_size(metadata, profile, "metadata")
        if len(json.dumps(metadata, ensure_ascii=False).encode("utf-8")) > profile.max_metadata_bytes:
            raise SandboxProtocolError("Metadata exceeds the metadata-size limit.")
        actual_digest = hashlib.sha256(source_bytes).hexdigest()
        if actual_digest != digest:
            raise SandboxProtocolError("source_sha256 does not match the source snapshot.")
        context["source_sha256"] = digest
        context["metadata_sha256"] = hashlib.sha256(
            json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    elif message_type in {"source_verified", "execute"}:
        for field in (("source_sha256", "metadata_sha256") if message_type == "source_verified" else ("source_sha256",)):
            if not isinstance(data[field], str) or not re.fullmatch(r"[0-9a-f]{64}", data[field]):
                raise SandboxProtocolError(f"{field} must be lowercase SHA-256 hex.")
        if message_type == "source_verified":
            if data["source_sha256"] != context.get("source_sha256") or data["metadata_sha256"] != context.get("metadata_sha256"):
                raise SandboxProtocolError("Worker source verification does not match the transferred snapshot.")
        if message_type == "execute":
            if data["entrypoint"] != "run" or data["source_sha256"] != context.get("source_sha256"):
                raise SandboxProtocolError("execute must authorize the verified fixed run entrypoint.")
    elif message_type == "progress":
        _integer(data["generation"], "progress.generation", profile, minimum=1)
        _integer(data["max_generations"], "progress.max_generations", profile, minimum=1)
        if data["generation"] > data["max_generations"] or data["max_generations"] != context.get("max_generations"):
            raise SandboxProtocolError("Progress generation bounds are inconsistent.")
        if not isinstance(data["metrics"], dict):
            raise SandboxProtocolError("progress.metrics must be an object.")
        _json_depth_and_size(data["metrics"], profile, "metrics")
        if len(json.dumps(data["metrics"], ensure_ascii=False).encode("utf-8")) > profile.max_metrics_bytes:
            raise SandboxProtocolError("Metrics exceed the metrics-size limit.")
    elif message_type == "evaluate_batch":
        candidates = data["candidates"]
        if not isinstance(candidates, list) or not 1 <= len(candidates) <= profile.max_candidate_count:
            raise SandboxProtocolError("Candidate batch size is outside the profile.")
        if type(data["return_hydraulics"]) is not bool:
            raise SandboxProtocolError("return_hydraulics must be boolean.")
        if data["return_hydraulics"] and len(candidates) != 1:
            raise SandboxProtocolError("Hydraulic results are limited to one candidate.")
        for row in candidates:
            if not isinstance(row, list) or len(row) != context.get("nvar"):
                raise SandboxProtocolError("Candidate vector has an invalid dimension.")
            for gene in row:
                if _integer(gene, "candidate index", profile) >= context.get("nd"):
                    raise SandboxProtocolError("Candidate index is outside the diameter catalogue.")
    elif message_type == "evaluation_result":
        if not isinstance(data["status"], str) or data["status"] not in {"ok", "cancelled"} or not isinstance(data["results"], list):
            raise SandboxProtocolError("evaluation_result status/results are invalid.")
        nfe = _integer(data["nfe"], "evaluation_result.nfe", profile)
        n_sim = _integer(data["n_sim"], "evaluation_result.n_sim", profile)
        if n_sim > nfe:
            raise SandboxProtocolError("Host simulation count cannot exceed evaluation count.")
        previous_nfe = context.get("host_nfe", 0)
        previous_n_sim = context.get("host_n_sim", 0)
        if nfe < previous_nfe or n_sim < previous_n_sim:
            raise SandboxProtocolError("Host Evaluator counters must be monotonic.")
        context["host_nfe"] = nfe
        context["host_n_sim"] = n_sim
        if data["status"] == "cancelled" and data["results"]:
            raise SandboxProtocolError("Cancelled evaluation_result must have no results.")
        if data["status"] == "ok":
            expected = context.get("pending_batch_count")
            if expected is not None and len(data["results"]) != expected:
                raise SandboxProtocolError("Evaluation result count does not match the candidate batch.")
            for result in data["results"]:
                _validate_evaluation(result, profile, context=context)
                if not context.get("pending_return_hydraulics", False) and (
                    result["pressures"] is not None or result["velocities"] is not None
                ):
                    raise SandboxProtocolError("Hydraulic arrays were returned when not requested.")
    elif message_type == "complete":
        _validate_algorithm_result(data["result"], profile, context)
    elif message_type == "cancelled":
        if data["partial_result"] is not None:
            _validate_algorithm_result(data["partial_result"], profile, context)
    elif message_type == "failure":
        if not isinstance(data["code"], str) or data["code"] not in {"BOOTSTRAP_FAILED", "INITIALIZATION_FAILED", "SOURCE_REJECTED", "IMPORT_FAILED", "ENTRYPOINT_FAILED", "ALGORITHM_FAILED", "PROTOCOL_FAILED", "WORKER_INTERNAL"}:
            raise SandboxProtocolError("failure.code is not registered.")
        if not isinstance(data["phase"], str) or data["phase"] not in {"bootstrap", "initialize", "source", "execute", "evaluation", "cancel", "shutdown"}:
            raise SandboxProtocolError("failure.phase is not registered.")
        failure_message = _string(data["message"], "failure.message", profile)
        if "\n" in failure_message or "\r" in failure_message or "Traceback" in failure_message or "/" in failure_message or "\\" in failure_message:
            raise SandboxProtocolError("failure.message must not contain tracebacks or filesystem paths.")


_MESSAGE_REGISTRY = MappingProxyType({
    "initialize": ("host_to_worker", None, "READY"),
    "initialized": ("worker_to_host", "initialize", "READY"),
    "source_snapshot": ("host_to_worker", None, "INITIALIZED"),
    "source_verified": ("worker_to_host", "source_snapshot", "INITIALIZED"),
    "execute": ("host_to_worker", None, "SOURCE_VERIFIED"),
    "progress": ("worker_to_host", None, "EXECUTING_OR_CANCELLING"),
    "evaluate_batch": ("worker_to_host", None, "EXECUTING_OR_CANCELLING"),
    "evaluation_result": ("host_to_worker", "evaluate_batch", "EXECUTING_OR_CANCELLING"),
    "cancel": ("host_to_worker", None, "EXECUTING"),
    "complete": ("worker_to_host", None, "EXECUTING"),
    "cancelled": ("worker_to_host", None, "CANCELLING"),
    "failure": ("worker_to_host", None, "POST_HANDSHAKE"),
})


def _check_encoded_envelope_size(envelope: dict[str, Any], profile: TransportProfile) -> None:
    try:
        size = len(json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise SandboxProtocolError("IPC envelope is not valid bounded JSON.") from exc
    if size > profile.max_frame_bytes:
        raise SandboxProtocolError("IPC envelope exceeds the configured frame limit.")


def _synchronized_session_method(method):
    """Serialize session state transitions across callback/transport threads."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class ProtocolSession:
    """Run-scoped application protocol validator; it never imports plugin code.

    Create after the initial hello/ready handshake. Both endpoints start at
    sequence 2 in each direction because sequence 1 belongs to that handshake.
    """

    def __init__(
        self,
        run_id: str | uuid.UUID,
        *,
        handshake_message_ids: tuple[str, str],
        profile: TransportProfile = DEFAULT_TRANSPORT_PROFILE,
        handshake_complete: bool = True,
    ) -> None:
        self.run_id = normalize_run_id(run_id)
        if not isinstance(profile, TransportProfile):
            raise TypeError("profile must be a TransportProfile.")
        self.profile = profile
        self._lock = threading.RLock()
        self.state = ProtocolState.READY if handshake_complete else ProtocolState.FAILED
        self._send_sequence = {"host_to_worker": 2, "worker_to_host": 2}
        self._receive_sequence = {"host_to_worker": 2, "worker_to_host": 2}
        if not isinstance(handshake_message_ids, tuple) or len(handshake_message_ids) != 2:
            raise ValueError("handshake_message_ids must contain the accepted hello and ready IDs.")
        normalized_handshake_ids = {normalize_run_id(item) for item in handshake_message_ids}
        if len(normalized_handshake_ids) != 2:
            raise ValueError("Handshake message IDs must be distinct.")
        self._message_ids: set[str] = set(normalized_handshake_ids)
        self._outstanding: dict[str, tuple[str, str]] = {}
        self._context: dict[str, Any] = {"run_id": self.run_id}
        self._pending_batch_count: int | None = None

    @property
    def outstanding_count(self) -> int:
        with self._lock:
            return len(self._outstanding)

    def _fail(self, message: str) -> None:
        self.state = ProtocolState.FAILED
        raise SandboxProtocolError(message)

    def _check_state(self, direction: str, message_type: str) -> None:
        state = self.state.value
        if not isinstance(message_type, str):
            self._fail("IPC message type must be a registered string.")
        spec = _MESSAGE_REGISTRY.get(message_type)
        if spec is None or spec[0] != direction:
            self._fail("Unregistered message type or invalid message direction.")
        allowed = spec[2]
        if allowed == "POST_HANDSHAKE":
            valid = state not in {"CLOSED", "FAILED", "TERMINAL"}
        elif allowed == "EXECUTING_OR_CANCELLING":
            valid = state in {"EXECUTING", "CANCELLING"}
        else:
            valid = state == allowed
        if not valid:
            self._fail(f"Message {message_type!r} is not permitted in state {state}.")

    def _transition(self, message_type: str) -> None:
        if message_type == "initialized":
            self.state = ProtocolState.INITIALIZED
        elif message_type == "source_verified":
            self.state = ProtocolState.SOURCE_VERIFIED
        elif message_type == "execute":
            self.state = ProtocolState.EXECUTING
        elif message_type == "cancel":
            self.state = ProtocolState.CANCELLING
        elif message_type in {"complete", "cancelled", "failure"}:
            self.state = ProtocolState.TERMINAL

    @_synchronized_session_method
    def create_message(
        self,
        direction: str,
        message_type: str,
        payload: dict[str, Any],
        *,
        correlation_id: str | None = None,
        message_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate and create the next outbound message for this endpoint."""
        if direction not in self._send_sequence:
            self._fail("Invalid outbound direction.")
        self._check_state(direction, message_type)
        message_id = normalize_run_id(str(uuid.uuid4()) if message_id is None else message_id)
        if message_id in self._message_ids:
            self._fail("Duplicate or replayed message ID.")
        request_type = _MESSAGE_REGISTRY[message_type][1]
        if request_type is None:
            if correlation_id is not None:
                self._fail(f"{message_type} must not carry a correlation ID.")
        else:
            if not isinstance(correlation_id, str):
                self._fail(f"{message_type} requires a correlation ID.")
            pending = self._outstanding.get(correlation_id)
            if pending is None or pending[0] != message_type:
                self._fail("Response correlation is unknown, stale, or cross-type.")
            del self._outstanding[correlation_id]
        try:
            _validate_payload(message_type, payload, self.profile, self._context)
        except SandboxProtocolError:
            self.state = ProtocolState.FAILED
            raise
        if message_type in {"initialize", "source_snapshot"}:
            expected_response = {"initialize": "initialized", "source_snapshot": "source_verified"}[message_type]
            if any(expected == expected_response for expected, _ in self._outstanding.values()):
                self._fail(f"Only one outstanding {message_type} request is permitted.")
        if message_type == "evaluate_batch":
            if any(expected == "evaluation_result" for expected, _ in self._outstanding.values()):
                self._fail("Only one evaluation batch may be outstanding.")
            self._pending_batch_count = len(payload["candidates"])
            self._context["pending_batch_count"] = self._pending_batch_count
            self._context["pending_return_hydraulics"] = payload["return_hydraulics"]
        if message_type in {"complete", "cancelled"} and self._outstanding:
            self._fail("A successful terminal message cannot overtake outstanding protocol requests.")
        if message_type == "failure":
            self._outstanding.clear()
            self._pending_batch_count = None
            self._context.pop("pending_batch_count", None)
            self._context.pop("pending_return_hydraulics", None)
        if self._send_sequence[direction] > self.profile.max_integer:
            self._fail("IPC sequence counter exhausted its safe integer range.")
        envelope = {
            "protocol_version": PROTOCOL_VERSION,
            "run_id": self.run_id,
            "sequence": self._send_sequence[direction],
            "message_id": message_id,
            "correlation_id": correlation_id,
            "type": message_type,
            "payload": dict(payload),
        }
        try:
            _validate_envelope(envelope, expected_run_id=self.run_id, expected_direction=direction)
            _check_encoded_envelope_size(envelope, self.profile)
        except SandboxProtocolError:
            self.state = ProtocolState.FAILED
            raise
        self._message_ids.add(message_id)
        self._send_sequence[direction] += 1
        if message_type in {"initialize", "source_snapshot", "evaluate_batch"}:
            expected_response = {"initialize": "initialized", "source_snapshot": "source_verified", "evaluate_batch": "evaluation_result"}[message_type]
            self._outstanding[message_id] = (expected_response, message_type)
        if message_type == "evaluation_result":
            expected_status = "cancelled" if self.state is ProtocolState.CANCELLING else "ok"
            if payload["status"] != expected_status:
                self._fail("Evaluation result status conflicts with cancellation state.")
            self._pending_batch_count = None
            self._context.pop("pending_batch_count", None)
            self._context.pop("pending_return_hydraulics", None)
        self._transition(message_type)
        return envelope

    @_synchronized_session_method
    def accept_message(self, direction: str, message: Any) -> dict[str, Any]:
        """Validate one inbound message and atomically advance session bookkeeping."""
        if direction not in self._receive_sequence:
            self._fail("Invalid inbound direction.")
        self._check_state(direction, message.get("type") if isinstance(message, dict) else "")
        try:
            validated = _validate_envelope(
                message, expected_run_id=self.run_id, expected_direction=direction
            )
        except SandboxProtocolError:
            self.state = ProtocolState.FAILED
            raise
        try:
            _check_encoded_envelope_size(validated, self.profile)
        except SandboxProtocolError:
            self.state = ProtocolState.FAILED
            raise
        if validated["sequence"] > self.profile.max_integer:
            self._fail("IPC sequence exceeds the safe integer range.")
        if validated["sequence"] != self._receive_sequence[direction]:
            self._fail("IPC sequence gap, duplicate, or replay detected.")
        message_id = validated["message_id"]
        if message_id in self._message_ids:
            self._fail("Duplicate or replayed message ID.")
        message_type = validated["type"]
        request_type = _MESSAGE_REGISTRY[message_type][1]
        correlation_id = validated["correlation_id"]
        if request_type is None:
            if correlation_id is not None:
                self._fail(f"{message_type} must not carry a correlation ID.")
        else:
            pending = self._outstanding.get(correlation_id)
            if pending is None or pending[0] != message_type:
                self._fail("Response correlation is unknown, stale, or cross-type.")
            del self._outstanding[correlation_id]
        try:
            _validate_payload(message_type, validated["payload"], self.profile, self._context)
        except SandboxProtocolError:
            self.state = ProtocolState.FAILED
            raise
        if message_type in {"initialize", "source_snapshot"}:
            expected_response = "initialized" if message_type == "initialize" else "source_verified"
            if any(expected == expected_response for expected, _ in self._outstanding.values()):
                self._fail(f"Only one outstanding {message_type} request is permitted.")
        if message_type == "evaluate_batch":
            if self._pending_batch_count is not None:
                self._fail("Only one evaluation batch may be outstanding.")
            self._pending_batch_count = len(validated["payload"]["candidates"])
            self._context["pending_batch_count"] = self._pending_batch_count
            self._context["pending_return_hydraulics"] = validated["payload"]["return_hydraulics"]
            self._outstanding[message_id] = ("evaluation_result", "evaluate_batch")
        elif message_type == "evaluation_result":
            expected_status = "cancelled" if self.state is ProtocolState.CANCELLING else "ok"
            if validated["payload"]["status"] != expected_status:
                self._fail("Evaluation result status conflicts with cancellation state.")
            self._pending_batch_count = None
            self._context.pop("pending_batch_count", None)
            self._context.pop("pending_return_hydraulics", None)
        elif message_type in {"initialize", "source_snapshot"}:
            expected_response = "initialized" if message_type == "initialize" else "source_verified"
            self._outstanding[message_id] = (expected_response, message_type)
        if message_type in {"complete", "cancelled"} and self._outstanding:
            self._fail("A successful terminal message cannot overtake outstanding protocol requests.")
        if message_type == "failure":
            self._outstanding.clear()
            self._pending_batch_count = None
            self._context.pop("pending_batch_count", None)
            self._context.pop("pending_return_hydraulics", None)
        self._message_ids.add(message_id)
        self._receive_sequence[direction] += 1
        self._transition(message_type)
        return validated

    @_synchronized_session_method
    def write_message(
        self,
        stream: BinaryIO,
        direction: str,
        message_type: str,
        payload: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """Create, validate, and write one application message to a binary pipe."""
        try:
            envelope = self.create_message(
                direction, message_type, payload, correlation_id=correlation_id
            )
            frame = encode_message_frame(
                run_id=self.run_id,
                sequence=envelope["sequence"],
                message_id=envelope["message_id"],
                correlation_id=envelope["correlation_id"],
                message_type=message_type,
                payload=payload,
                max_frame_bytes=self.profile.max_frame_bytes,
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
            return envelope
        except Exception:
            self.state = ProtocolState.FAILED
            raise

    def read_message(
        self,
        stream: BinaryIO,
        direction: str,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Read and validate one application message from a binary pipe."""
        try:
            if timeout_seconds is None:
                message = read_frame(
                    stream, max_frame_bytes=self.profile.max_frame_bytes, _validate=False
                )
            else:
                from .ipc import _read_frame_with_timeout
                message = _read_frame_with_timeout(
                    stream,
                    run_id=self.run_id,
                    expected_direction=direction,
                    expected_sequence=self._receive_sequence[direction],
                    max_frame_bytes=self.profile.max_frame_bytes,
                    timeout_seconds=timeout_seconds,
                )
            return self.accept_message(direction, message)
        except Exception as exc:
            from .errors import SandboxIpcReadTimeout
            if not isinstance(exc, SandboxIpcReadTimeout):
                with self._lock:
                    self.state = ProtocolState.FAILED
            raise

    @_synchronized_session_method
    def mark_transport_failed(self) -> None:
        """Record EOF, broken pipe, timeout, or forced process termination."""
        if self.state not in {ProtocolState.CLOSED, ProtocolState.TERMINAL}:
            self.state = ProtocolState.FAILED

    @_synchronized_session_method
    def close(self) -> None:
        if self.state not in {ProtocolState.TERMINAL, ProtocolState.FAILED}:
            self._fail("Cannot close a non-terminal protocol session.")
        if self.state is ProtocolState.FAILED:
            # Transport failure/forced termination is handled by the Supervisor;
            # unresolved protocol requests are abandoned, never fabricated.
            self._outstanding.clear()
            self._pending_batch_count = None
            self._context.pop("pending_batch_count", None)
            self._context.pop("pending_return_hydraulics", None)
        elif self._outstanding:
            self._fail("Cannot close with outstanding protocol requests.")
        self.state = ProtocolState.CLOSED


# Extend the envelope's closed direction/payload tables only after the
# application registry has been defined. The initial handshake remains fixed.
_MESSAGE_DIRECTIONS.update({
    name: spec[0] for name, spec in _MESSAGE_REGISTRY.items()
})
_MESSAGE_PAYLOAD_FIELDS.update({
    "initialize": {"api_version", "problem", "config"},
    "initialized": {"api_version"},
    "source_snapshot": {"filename", "source_text", "source_size_bytes", "source_sha256", "metadata"},
    "source_verified": {"source_sha256", "metadata_sha256"},
    "execute": {"entrypoint", "source_sha256"},
    "progress": {"generation", "max_generations", "metrics"},
    "evaluate_batch": {"candidates", "return_hydraulics"},
    "evaluation_result": {"status", "results", "nfe", "n_sim"},
    "cancel": set(),
    "complete": {"result"},
    "cancelled": {"partial_result"},
    "failure": {"code", "phase", "message"},
})
_MESSAGE_DIRECTIONS = MappingProxyType(dict(_MESSAGE_DIRECTIONS))
_MESSAGE_PAYLOAD_FIELDS = MappingProxyType({
    name: frozenset(fields) for name, fields in _MESSAGE_PAYLOAD_FIELDS.items()
})


class EvaluationCancellationArbiter:
    """Atomic per-batch arbitration between response reservation and cancel.

    If response reservation wins, the caller must finish writing that response
    before sending a later cancel. If cancellation wins first, response
    reservation returns False and the caller sends cancel followed by the
    correlated cancelled evaluation_result.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._response_reserved = False
        self._response_written = False
        self._cancel_requested = False

    def reserve_response(self) -> bool:
        with self._lock:
            if self._cancel_requested:
                return False
            if self._response_reserved or self._response_written:
                raise SandboxProtocolError("Evaluation response was already reserved or written.")
            self._response_reserved = True
            return True

    def request_cancel(self) -> bool:
        with self._lock:
            if self._cancel_requested:
                return False
            self._cancel_requested = True
            return not self._response_reserved and not self._response_written

    def mark_response_written(self) -> bool:
        with self._lock:
            if not self._response_reserved or self._response_written:
                raise SandboxProtocolError("No reserved evaluation response is awaiting completion.")
            self._response_reserved = False
            self._response_written = True
            return self._cancel_requested

    @property
    def cancellation_won(self) -> bool:
        with self._lock:
            return self._cancel_requested and not self._response_reserved and not self._response_written

    @property
    def response_written(self) -> bool:
        """Whether the reserved evaluation response has been fully written."""
        with self._lock:
            return self._response_written

    @property
    def response_reserved(self) -> bool:
        with self._lock:
            return self._response_reserved
