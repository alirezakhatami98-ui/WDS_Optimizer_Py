from __future__ import annotations

import io
import json
import struct
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    MAX_FRAME_BYTES,
    CapacityState,
    CreateRunIdempotencyRegistry,
    RunLifecycle,
    RunState,
    ServiceOperation,
    ServiceProtocolError,
    ServiceProtocolSession,
    ServiceState,
    decode_frame_bytes,
    encode_frame,
    read_frame,
    validate_request,
    validate_response,
    write_frame,
)


CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
REQUEST_ID = "e19a63f1-0e22-4a2e-90e1-9d6f1c0c6d02"
RUN_ID = "6a4e5b7c-9d10-4f21-8a32-4b5c6d7e8f90"
IDEMPOTENCY_KEY = "7b5c6d8e-0f21-4a32-9b43-5c6d7e8f9012"
NOW = "2026-12-14T19:00:00Z"


def request(operation="CreateRun", *, sequence=1, run_id=None, payload=None):
    if payload is None:
        payload = {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": "a" * 64,
            "idempotency_key": IDEMPOTENCY_KEY,
        } if operation == "CreateRun" else {}
    if run_id is None and operation not in {"CreateRun", "GetServiceStatus"}:
        run_id = RUN_ID
    return {
        "protocol_version": 1,
        "connection_id": CONNECTION_ID,
        "sequence": sequence,
        "request_id": str(uuid.uuid4()),
        "operation": operation,
        "run_id": run_id,
        "payload": payload,
    }


def response(req, payload, *, status="ok", error=None):
    return {
        "protocol_version": 1,
        "connection_id": req["connection_id"],
        "sequence": req["sequence"],
        "request_id": req["request_id"],
        "status": status,
        "payload": payload,
        "error": error,
    }


def test_validate_all_registered_request_operations():
    operations = [
        request("CreateRun"),
        request("StartRun"),
        request("GetRunStatus"),
        request("CancelRun", payload={"reason": "deadline"}),
        request("ReleaseRun"),
        request("GetServiceStatus"),
    ]
    assert [validate_request(item)["operation"] for item in operations] == [
        item["operation"] for item in operations
    ]


@pytest.mark.parametrize("field,value", [
    ("protocol_version", True),
    ("sequence", True),
    ("sequence", 0),
    ("request_id", "not-a-uuid"),
    ("operation", "RunPowerShell"),
    ("extra", "not-allowed"),
])
def test_request_rejects_invalid_envelope_fields(field, value):
    message = request()
    message[field] = value
    with pytest.raises(ServiceProtocolError):
        validate_request(message)


def test_request_rejects_unknown_payload_field_and_bad_digest():
    message = request()
    message["payload"]["path"] = "C:/arbitrary"
    with pytest.raises(ServiceProtocolError):
        validate_request(message)
    message = request()
    message["payload"]["plugin_snapshot_sha256"] = "A" * 64
    with pytest.raises(ServiceProtocolError):
        validate_request(message)


def test_request_rejects_caller_selected_run_id_for_create_and_status():
    for operation in ("CreateRun", "GetServiceStatus"):
        message = request(operation)
        message["run_id"] = RUN_ID
        with pytest.raises(ServiceProtocolError):
            validate_request(message)


def test_cancel_reason_and_empty_payload_are_closed():
    message = request("CancelRun", payload={"reason": "anything"})
    with pytest.raises(ServiceProtocolError):
        validate_request(message)
    message = request("StartRun", payload={"pid": 1234})
    with pytest.raises(ServiceProtocolError):
        validate_request(message)


def test_response_is_correlated_to_request_and_operation_schema():
    req = request()
    valid = response(req, {
        "run_id": RUN_ID,
        "state": "PREPARED",
        "expires_at_utc": NOW,
        "accepted_profile": "standard-v1",
    })
    assert validate_response(valid, request=req) == valid
    valid["request_id"] = str(uuid.uuid4())
    with pytest.raises(ServiceProtocolError, match="request_id"):
        validate_response(valid, request=req)


def test_response_rejects_success_state_that_claims_unverified_transition():
    req = request("StartRun")
    invalid = response(req, {"run_id": RUN_ID, "state": "PREPARED"})
    with pytest.raises(ServiceProtocolError):
        validate_response(invalid, request=req)


def test_error_response_requires_registered_code_bounded_message_and_empty_payload():
    req = request("StartRun")
    valid = response(req, {}, status="error", error={
        "code": "SECURITY_GATE_UNVERIFIED",
        "retryable": False,
        "message": "A mandatory native gate is not verified.",
    })
    assert validate_response(valid, request=req) == valid
    invalid = dict(valid, error={"code": "ARBITRARY", "retryable": False, "message": "x"})
    with pytest.raises(ServiceProtocolError):
        validate_response(invalid, request=req)


def test_frame_round_trip_and_reject_trailing_or_truncated_bytes():
    message = request()
    frame = encode_frame(message)
    assert decode_frame_bytes(frame) == message
    with pytest.raises(ServiceProtocolError):
        decode_frame_bytes(frame + b"extra")
    with pytest.raises(ServiceProtocolError):
        decode_frame_bytes(frame[:-1])


def test_frame_rejects_zero_and_oversized_length_before_body_read():
    with pytest.raises(ServiceProtocolError):
        decode_frame_bytes(struct.pack("!I", 0))
    with pytest.raises(ServiceProtocolError):
        decode_frame_bytes(struct.pack("!I", MAX_FRAME_BYTES + 1))


def test_frame_rejects_duplicate_keys_non_finite_and_invalid_utf8():
    def raw(body):
        return struct.pack("!I", len(body)) + body
    with pytest.raises(ServiceProtocolError, match="Duplicate"):
        decode_frame_bytes(raw(b'{"x":1,"x":2}'))
    with pytest.raises(ServiceProtocolError):
        decode_frame_bytes(raw(b'{"x":NaN}'))
    with pytest.raises(ServiceProtocolError):
        decode_frame_bytes(raw(b"\xff"))


def test_frame_rejects_nested_json_and_unsafe_numeric_values():
    with pytest.raises(ServiceProtocolError):
        encode_frame({"nested": [[[[[[[[[[[[[[[[[[0]]]]]]]]]]]]]]]]]]})
    with pytest.raises(ServiceProtocolError):
        encode_frame({"large": 1 << 60})
    with pytest.raises(ServiceProtocolError):
        encode_frame({"float": 1.5})


def test_read_write_frame_handles_partial_reads_and_writes():
    message = request()
    frame = encode_frame(message)

    class PartialReader(io.BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 3))

    class PartialWriter:
        def __init__(self):
            self.data = bytearray()
        def write(self, data):
            count = min(len(data), 5)
            self.data.extend(data[:count])
            return count
        def flush(self):
            pass

    assert read_frame(PartialReader(frame)) == message
    writer = PartialWriter()
    write_frame(writer, message)
    assert decode_frame_bytes(bytes(writer.data)) == message


def test_session_advances_sequence_and_rejects_replay():
    session = ServiceProtocolSession(CONNECTION_ID)
    first = request(sequence=1)
    assert session.accept_request(first) == first
    second = request("GetServiceStatus", sequence=2)
    assert session.accept_request(second) == second
    with pytest.raises(ServiceProtocolError, match="sequence"):
        session.accept_request(request("GetServiceStatus", sequence=4))
    assert session.closed is True


def test_session_closes_after_schema_failure_and_connection_mismatch():
    session = ServiceProtocolSession(CONNECTION_ID)
    invalid = request()
    invalid["operation"] = "unknown"
    with pytest.raises(ServiceProtocolError):
        session.accept_request(invalid)
    assert session.closed is True

    session = ServiceProtocolSession(CONNECTION_ID)
    other = request()
    other["connection_id"] = str(uuid.uuid4())
    with pytest.raises(ServiceProtocolError, match="connection_id"):
        session.accept_request(other)
    assert session.closed is True


def test_run_lifecycle_accepts_only_contract_transitions():
    lifecycle = RunLifecycle(RUN_ID)
    for target in (
        RunState.PROVISIONING, RunState.PREPARED, RunState.RUNNING,
        RunState.TERMINATING, RunState.CLEANUP_PENDING, RunState.RELEASED,
    ):
        assert lifecycle.transition(target) is target
    with pytest.raises(ServiceProtocolError):
        lifecycle.transition(RunState.RUNNING)


def test_run_lifecycle_failure_retains_failure_code_and_is_terminal():
    lifecycle = RunLifecycle(RUN_ID)
    lifecycle.transition(RunState.FAILED, failure_code="PROVISIONING_FAILED")
    assert lifecycle.failure_code == "PROVISIONING_FAILED"
    with pytest.raises(ServiceProtocolError):
        lifecycle.transition(RunState.RELEASED)


@pytest.mark.parametrize("initial,target", [
    (RunState.REQUESTED, RunState.RUNNING),
    (RunState.PROVISIONING, RunState.RELEASED),
    (RunState.PREPARED, RunState.RELEASED),
    (RunState.RUNNING, RunState.RELEASED),
    (RunState.TERMINATING, RunState.RELEASED),
])
def test_run_lifecycle_rejects_forbidden_shortcuts(initial, target):
    lifecycle = RunLifecycle(RUN_ID, state=initial)
    with pytest.raises(ServiceProtocolError):
        lifecycle.transition(target)


def test_status_response_accepts_only_registered_public_values():
    req = request("GetServiceStatus")
    payload = {
        "service_state": ServiceState.DEGRADED.value,
        "capacity_state": CapacityState.UNKNOWN.value,
        "protocol_version": 1,
    }
    assert validate_response(response(req, payload), request=req)["status"] == "ok"
    payload["service_state"] = "RUN_AS_SYSTEM"
    with pytest.raises(ServiceProtocolError):
        validate_response(response(req, payload), request=req)



def test_create_run_idempotency_returns_original_outcome_for_same_semantics():
    registry = CreateRunIdempotencyRegistry()
    first = request("CreateRun", sequence=1)
    outcome = {"run_id": RUN_ID, "state": "PREPARED"}
    created, stored = registry.lookup_or_record(first, outcome)
    assert created is True
    assert stored == outcome

    retry = request("CreateRun", sequence=2)
    retry["payload"] = dict(first["payload"])
    created, stored = registry.lookup_or_record(retry, {"run_id": "ignored"})
    assert created is False
    assert stored == outcome
    assert registry.record_count == 1


def test_create_run_idempotency_rejects_same_key_with_changed_payload():
    registry = CreateRunIdempotencyRegistry()
    first = request("CreateRun")
    registry.lookup_or_record(first, {"state": "PREPARED"})
    changed = request("CreateRun", sequence=2)
    changed["payload"]["plugin_snapshot_sha256"] = "b" * 64
    with pytest.raises(ServiceProtocolError, match="IDEMPOTENCY_CONFLICT"):
        registry.lookup_or_record(changed, {"state": "PREPARED"})


def test_create_run_idempotency_rejects_non_create_operation():
    registry = CreateRunIdempotencyRegistry()
    with pytest.raises(ServiceProtocolError):
        registry.lookup_or_record(request("StartRun"), {})



def test_response_run_id_must_match_the_requested_run():
    req = request("GetRunStatus")
    payload = {
        "run_id": str(uuid.uuid4()),
        "state": "RUNNING",
        "failure_code": None,
        "created_at_utc": NOW,
        "updated_at_utc": NOW,
    }
    with pytest.raises(ServiceProtocolError, match="run_id"):
        validate_response(response(req, payload), request=req)


def test_idempotency_registry_returns_an_isolated_copy_of_cached_outcome():
    registry = CreateRunIdempotencyRegistry()
    req = request("CreateRun")
    created, cached = registry.lookup_or_record(req, {"metadata": {"state": "PREPARED"}})
    assert created is True
    cached["metadata"]["state"] = "MUTATED"
    retried = request("CreateRun", sequence=2)
    retried["payload"] = dict(req["payload"])
    created, cached_again = registry.lookup_or_record(retried, {})
    assert created is False
    assert cached_again == {"metadata": {"state": "PREPARED"}}
