"""Tests for the closed A2.2 run-scoped application protocol."""
from __future__ import annotations

import hashlib
import json
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxIpcReadTimeout, SandboxProtocolError
from wds_optimizer.algorithm_api.sandbox.protocol import (
    ProtocolSession,
    ProtocolState,
    TransportProfile,
    EvaluationCancellationArbiter,
)


RUN_ID = "b9c9b9d1-1b4e-4e50-9a9c-9a9d8e18b7e4"
HELLO_ID = "8d00d95a-6c77-4eaf-8e44-5f5c46a5a28a"
READY_ID = "2e2f03a7-6a91-4b13-8b2f-4efbdbdd5a0e"
SOURCE = "def run(problem, evaluator, config, context):\n    return None\n"
SOURCE_HASH = hashlib.sha256(SOURCE.encode("utf-8")).hexdigest()
METADATA = {
    "api_version": 2,
    "short_id": "TEST",
    "display_name": "Test",
    "category": "test",
    "paper_faithful": False,
    "description": "Test algorithm",
    "references": [],
    "params": [],
    "constraint_policy": "deb_prefers",
}
METADATA_HASH = hashlib.sha256(
    json.dumps(METADATA, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()


def _problem():
    return {
        "pipes": [
            {"name": "P-1", "is_variable": True, "initial_diameter": 0.1},
            {"name": "P-2", "is_variable": False, "initial_diameter": 0.2},
        ],
        "diameters": [0.1, 0.2, 0.3],
        "junction_names": ["J-1"],
        "units": "m",
    }


def _config():
    return {"seed": 7, "population_size": 10, "max_generations": 20, "params": {"factor": 1.5}}


def _initialize():
    return {"api_version": 2, "problem": _problem(), "config": _config()}


def _source_snapshot():
    return {
        "filename": "algorithm.py",
        "source_text": SOURCE,
        "source_size_bytes": len(SOURCE.encode("utf-8")),
        "source_sha256": SOURCE_HASH,
        "metadata": METADATA,
    }


def _complete():
    return {
        "result": {
            "best_candidate": [1],
            "best_evaluation": {
                "cost": 123.5,
                "violation": 0.0,
                "feasible": True,
                "converged": True,
                "pressures": [30.0],
                "velocities": [1.2, 1.3],
            },
            "convergence": {
                "best_cost": [150.0, 123.5],
                "best_violation": [0.0, 0.0],
                "best_feasible": [True, True],
            },
            "diagnostics": {"algorithm_specific": {"iterations": 2}},
        }
    }


def _initialized_pair():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    worker = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    request = host.create_message("host_to_worker", "initialize", _initialize())
    worker.accept_message("host_to_worker", request)
    response = worker.create_message(
        "worker_to_host", "initialized", {"api_version": 2},
        correlation_id=request["message_id"],
    )
    host.accept_message("worker_to_host", response)
    assert host.state is ProtocolState.INITIALIZED
    assert worker.state is ProtocolState.INITIALIZED
    return host, worker


def _executing_pair():
    host, worker = _initialized_pair()
    snapshot = host.create_message("host_to_worker", "source_snapshot", _source_snapshot())
    worker.accept_message("host_to_worker", snapshot)
    verified = worker.create_message(
        "worker_to_host", "source_verified",
        {"source_sha256": SOURCE_HASH, "metadata_sha256": METADATA_HASH},
        correlation_id=snapshot["message_id"],
    )
    host.accept_message("worker_to_host", verified)
    execute = host.create_message(
        "host_to_worker", "execute",
        {"entrypoint": "run", "source_sha256": SOURCE_HASH},
    )
    worker.accept_message("host_to_worker", execute)
    assert host.state is ProtocolState.EXECUTING
    assert worker.state is ProtocolState.EXECUTING
    return host, worker


def test_protocol_session_completes_initialize_source_execute_and_terminal_flow():
    host, worker = _executing_pair()
    batch = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0], [2]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", batch)
    result = host.create_message(
        "host_to_worker", "evaluation_result",
        {
            "status": "ok",
            "nfe": 2,
            "n_sim": 2,
            "results": [
                {"cost": 10.0, "violation": 0.0, "feasible": True, "converged": True,
                 "pressures": None, "velocities": None},
                {"cost": 12.0, "violation": 0.0, "feasible": True, "converged": True,
                 "pressures": None, "velocities": None},
            ],
        },
        correlation_id=batch["message_id"],
    )
    worker.accept_message("host_to_worker", result)
    terminal = worker.create_message("worker_to_host", "complete", _complete())
    host.accept_message("worker_to_host", terminal)
    assert host.state is ProtocolState.TERMINAL
    assert worker.state is ProtocolState.TERMINAL
    host.close()
    worker.close()
    assert host.state is ProtocolState.CLOSED
    assert worker.state is ProtocolState.CLOSED


def test_protocol_session_rejects_replayed_message_ids():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    worker = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    request = host.create_message("host_to_worker", "initialize", _initialize())
    worker.accept_message("host_to_worker", request)
    replay = dict(request, sequence=3)
    with pytest.raises(SandboxProtocolError, match="Duplicate or replayed"):
        worker.accept_message("host_to_worker", replay)
    assert worker.state is ProtocolState.FAILED


def test_protocol_session_rejects_sequence_gaps():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    worker = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    request = host.create_message("host_to_worker", "initialize", _initialize())
    request["sequence"] = 3
    with pytest.raises(SandboxProtocolError, match="sequence"):
        worker.accept_message("host_to_worker", request)


def test_protocol_session_rejects_cross_type_or_stale_correlation():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    request = host.create_message("host_to_worker", "initialize", _initialize())
    with pytest.raises(SandboxProtocolError, match="correlation"):
        host.create_message(
            "worker_to_host", "initialized", {"api_version": 2},
            correlation_id=str(uuid.uuid4()),
        )


def test_protocol_session_allows_only_one_outstanding_evaluation_batch():
    _, worker = _executing_pair()
    worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0]], "return_hydraulics": False},
    )
    with pytest.raises(SandboxProtocolError, match="Only one evaluation batch"):
        worker.create_message(
            "worker_to_host", "evaluate_batch",
            {"candidates": [[1]], "return_hydraulics": False},
        )


def test_protocol_session_rejects_invalid_candidate_dimension_and_index():
    _, worker_dimension = _executing_pair()
    with pytest.raises(SandboxProtocolError, match="dimension"):
        worker_dimension.create_message(
            "worker_to_host", "evaluate_batch",
            {"candidates": [[0, 1]], "return_hydraulics": False},
        )
    _, worker_index = _executing_pair()
    with pytest.raises(SandboxProtocolError, match="diameter catalogue"):
        worker_index.create_message(
            "worker_to_host", "evaluate_batch",
            {"candidates": [[3]], "return_hydraulics": False},
        )


def test_protocol_session_rejects_source_digest_mismatch():
    host, worker = _initialized_pair()
    snapshot = _source_snapshot()
    snapshot["source_sha256"] = "0" * 64
    with pytest.raises(SandboxProtocolError, match="does not match"):
        host.create_message("host_to_worker", "source_snapshot", snapshot)


def test_protocol_session_rejects_unregistered_failure_code():
    _, worker = _executing_pair()
    with pytest.raises(SandboxProtocolError, match="not registered"):
        worker.create_message(
            "worker_to_host", "failure",
            {"code": "ARBITRARY", "phase": "execute", "message": "failed"},
        )


def test_transport_profile_rejects_inconsistent_or_non_integer_limits():
    with pytest.raises(ValueError):
        TransportProfile(max_frame_bytes=100, max_source_bytes=200)
    with pytest.raises(ValueError):
        TransportProfile(max_candidate_count=True)


def test_protocol_session_rejects_reuse_of_handshake_message_id():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    with pytest.raises(SandboxProtocolError, match="Duplicate or replayed"):
        host.create_message(
            "host_to_worker", "initialize", _initialize(), message_id=HELLO_ID
        )


def test_protocol_session_cancellation_resolves_pending_batch_before_terminal():
    host, worker = _executing_pair()
    batch = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", batch)
    cancel = host.create_message("host_to_worker", "cancel", {})
    worker.accept_message("host_to_worker", cancel)
    cancelled_evaluation = host.create_message(
        "host_to_worker", "evaluation_result",
        {"status": "cancelled", "results": [], "nfe": 1, "n_sim": 1},
        correlation_id=batch["message_id"],
    )
    worker.accept_message("host_to_worker", cancelled_evaluation)
    terminal = worker.create_message(
        "worker_to_host", "cancelled", {"partial_result": None}
    )
    host.accept_message("worker_to_host", terminal)
    assert host.state is ProtocolState.TERMINAL
    assert worker.state is ProtocolState.TERMINAL
    assert host.outstanding_count == worker.outstanding_count == 0


def test_evaluation_cancellation_arbiter_response_reservation_wins_race():
    arbiter = EvaluationCancellationArbiter()
    assert arbiter.reserve_response() is True
    assert arbiter.response_reserved is True
    assert arbiter.request_cancel() is False
    assert arbiter.mark_response_written() is True
    assert arbiter.cancellation_won is False


def test_evaluation_cancellation_arbiter_cancel_wins_before_response_reservation():
    arbiter = EvaluationCancellationArbiter()
    assert arbiter.request_cancel() is True
    assert arbiter.cancellation_won is True
    assert arbiter.reserve_response() is False
    assert arbiter.request_cancel() is False


def test_protocol_failure_can_terminate_with_outstanding_batch_without_fabricating_result():
    host, worker = _executing_pair()
    batch = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", batch)
    failure = worker.create_message(
        "worker_to_host", "failure",
        {"code": "ALGORITHM_FAILED", "phase": "evaluation", "message": "algorithm failed"},
    )
    host.accept_message("worker_to_host", failure)
    assert host.state is ProtocolState.TERMINAL
    assert worker.state is ProtocolState.TERMINAL
    assert host.outstanding_count == worker.outstanding_count == 0


def test_protocol_session_rejects_non_normalized_or_invalid_api_metadata():
    host, _ = _initialized_pair()
    snapshot = _source_snapshot()
    snapshot["metadata"] = dict(METADATA, unexpected_field="not allowed")
    with pytest.raises(SandboxProtocolError, match="metadata contract"):
        host.create_message("host_to_worker", "source_snapshot", snapshot)


def test_protocol_session_rejects_worker_metadata_hash_mismatch():
    worker = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    init = host.create_message("host_to_worker", "initialize", _initialize())
    worker.accept_message("host_to_worker", init)
    initialized = worker.create_message(
        "worker_to_host", "initialized", {"api_version": 2},
        correlation_id=init["message_id"],
    )
    host.accept_message("worker_to_host", initialized)
    source = host.create_message(
        "host_to_worker", "source_snapshot", _source_snapshot()
    )
    worker.accept_message("host_to_worker", source)
    with pytest.raises(SandboxProtocolError, match="does not match"):
        worker.create_message(
            "worker_to_host", "source_verified",
            {"source_sha256": SOURCE_HASH, "metadata_sha256": "0" * 64},
            correlation_id=source["message_id"],
        )


def test_protocol_session_rejects_execute_before_source_verification():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    with pytest.raises(SandboxProtocolError, match="not permitted"):
        host.create_message(
            "host_to_worker", "execute",
            {"entrypoint": "run", "source_sha256": SOURCE_HASH},
        )


def test_protocol_session_rejects_hydraulic_batch_with_multiple_candidates():
    _, worker = _executing_pair()
    with pytest.raises(SandboxProtocolError, match="one candidate"):
        worker.create_message(
            "worker_to_host", "evaluate_batch",
            {"candidates": [[0], [1]], "return_hydraulics": True},
        )


def test_protocol_session_rejects_evaluation_result_count_mismatch():
    host, worker = _executing_pair()
    batch = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0], [1]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", batch)
    with pytest.raises(SandboxProtocolError, match="count does not match"):
        host.create_message(
            "host_to_worker", "evaluation_result",
            {
                "status": "ok",
                "nfe": 2,
                "n_sim": 2,
                "results": [
                    {"cost": 1.0, "violation": 0.0, "feasible": True, "converged": True,
                     "pressures": None, "velocities": None}
                ],
            },
            correlation_id=batch["message_id"],
        )



def test_protocol_session_rejects_host_evaluator_counter_regression():
    host, worker = _executing_pair()
    first = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", first)
    response = host.create_message(
        "host_to_worker", "evaluation_result",
        {
            "status": "ok",
            "results": [
                {"cost": 1.0, "violation": 0.0, "feasible": True,
                 "converged": True, "pressures": None, "velocities": None}
            ],
            "nfe": 5,
            "n_sim": 3,
        },
        correlation_id=first["message_id"],
    )
    worker.accept_message("host_to_worker", response)

    second = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[1]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", second)
    with pytest.raises(SandboxProtocolError, match="monotonic"):
        host.create_message(
            "host_to_worker", "evaluation_result",
            {
                "status": "ok",
                "results": [
                    {"cost": 2.0, "violation": 0.0, "feasible": True,
                     "converged": True, "pressures": None, "velocities": None}
                ],
                "nfe": 4,
                "n_sim": 3,
            },
            correlation_id=second["message_id"],
        )


def test_transport_profile_enforces_source_byte_cap():
    profile = TransportProfile(max_frame_bytes=4096, max_source_bytes=512)
    host = ProtocolSession(
        RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID), profile=profile
    )
    init = host.create_message("host_to_worker", "initialize", _initialize())
    # A local test session needs the matching response before source transfer.
    host.accept_message(
        "worker_to_host",
        {
            "protocol_version": 1,
            "run_id": RUN_ID,
            "sequence": 2,
            "message_id": str(uuid.uuid4()),
            "correlation_id": init["message_id"],
            "type": "initialized",
            "payload": {"api_version": 2},
        },
    )
    oversized = "x" * 513
    payload = {
        "filename": "algorithm.py",
        "source_text": oversized,
        "source_size_bytes": len(oversized.encode("utf-8")),
        "source_sha256": hashlib.sha256(oversized.encode("utf-8")).hexdigest(),
        "metadata": METADATA,
    }
    with pytest.raises(SandboxProtocolError, match="Source byte length"):
        host.create_message("host_to_worker", "source_snapshot", payload)


def test_transport_profile_enforces_complete_encoded_frame_cap():
    profile = TransportProfile(
        max_frame_bytes=1024,
        max_source_bytes=512,
        max_metrics_bytes=1000,
        max_string_bytes=950,
    )
    worker = ProtocolSession(
        RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID), profile=profile
    )
    # Advance through the normal state transitions using validated messages.
    host = ProtocolSession(
        RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID), profile=profile
    )
    init = host.create_message("host_to_worker", "initialize", _initialize())
    worker.accept_message("host_to_worker", init)
    initialized = worker.create_message(
        "worker_to_host", "initialized", {"api_version": 2},
        correlation_id=init["message_id"],
    )
    host.accept_message("worker_to_host", initialized)
    source = host.create_message("host_to_worker", "source_snapshot", _source_snapshot())
    worker.accept_message("host_to_worker", source)
    verified = worker.create_message(
        "worker_to_host", "source_verified",
        {"source_sha256": SOURCE_HASH, "metadata_sha256": METADATA_HASH},
        correlation_id=source["message_id"],
    )
    host.accept_message("worker_to_host", verified)
    execute = host.create_message(
        "host_to_worker", "execute",
        {"entrypoint": "run", "source_sha256": SOURCE_HASH},
    )
    worker.accept_message("host_to_worker", execute)
    with pytest.raises(SandboxProtocolError, match="frame limit"):
        worker.create_message(
            "worker_to_host", "progress",
            {"generation": 1, "max_generations": 20, "metrics": {"large": "x" * 900}},
        )
    assert worker.state is ProtocolState.FAILED


def test_protocol_session_read_poll_timeout_does_not_fail_session(monkeypatch):
    from wds_optimizer.algorithm_api.sandbox import ipc

    session = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))

    def poll_timeout(*args, **kwargs):
        raise SandboxIpcReadTimeout("poll expired")

    monkeypatch.setattr(ipc, "_read_frame_with_timeout", poll_timeout)
    with pytest.raises(SandboxIpcReadTimeout, match="poll expired"):
        session.read_message(object(), "worker_to_host", timeout_seconds=0.01)

    assert session.state is ProtocolState.READY
    assert session.outstanding_count == 0


def test_protocol_session_transport_failure_abandons_pending_requests_without_terminal_message():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    host.create_message("host_to_worker", "initialize", _initialize())
    assert host.outstanding_count == 1
    host.mark_transport_failed()
    assert host.state is ProtocolState.FAILED
    host.close()
    assert host.state is ProtocolState.CLOSED
    assert host.outstanding_count == 0


def test_protocol_session_rejects_unrequested_hydraulic_arrays():
    host, worker = _executing_pair()
    batch = worker.create_message(
        "worker_to_host", "evaluate_batch",
        {"candidates": [[0]], "return_hydraulics": False},
    )
    host.accept_message("worker_to_host", batch)
    with pytest.raises(SandboxProtocolError, match="when not requested"):
        host.create_message(
            "host_to_worker", "evaluation_result",
            {
                "status": "ok",
                "nfe": 1,
                "n_sim": 1,
                "results": [
                    {"cost": 1.0, "violation": 0.0, "feasible": True, "converged": True,
                     "pressures": [30.0], "velocities": None}
                ],
            },
            correlation_id=batch["message_id"],
        )
