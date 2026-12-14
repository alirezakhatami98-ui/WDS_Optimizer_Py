from __future__ import annotations

import hashlib
import json
import threading

import numpy as np
import pytest

from wds_optimizer.algorithm_api.context import OptimizationCancelled
from wds_optimizer.algorithm_api.models import (
    EvaluationResult,
    AlgorithmConfig,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithm_api.sandbox.evaluator_rpc import HostEvaluatorRpcAdapter
from wds_optimizer.algorithm_api.sandbox.remote_evaluator import WorkerRemoteEvaluator
from wds_optimizer.algorithm_api.sandbox.evaluator_rpc_dto import (
    config_from_payload, config_to_payload, evaluation_from_payload,
    evaluation_to_payload, problem_from_payload, problem_to_payload,
)
from wds_optimizer.algorithm_api.sandbox.protocol import ProtocolSession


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


class MemoryPipe:
    """Blocking byte stream used to exercise both RPC endpoints in threads."""

    def __init__(self):
        self._condition = threading.Condition()
        self._buffer = bytearray()
        self._closed = False

    def write(self, data):
        raw = bytes(data)
        with self._condition:
            if self._closed:
                raise BrokenPipeError("pipe is closed")
            self._buffer.extend(raw)
            self._condition.notify_all()
        return len(raw)

    def flush(self):
        return None

    def read(self, size=-1):
        with self._condition:
            while not self._buffer and not self._closed:
                self._condition.wait()
            if not self._buffer and self._closed:
                return b""
            count = len(self._buffer) if size is None or size < 0 else min(size, len(self._buffer))
            result = bytes(self._buffer[:count])
            del self._buffer[:count]
            return result

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()


class FakeHostEvaluator:
    def __init__(self, problem):
        self.problem = problem
        self.nfe = 0
        self.n_sim = 0
        self.population_inputs = []
        self.single_inputs = []
        self.closed = False

    def evaluate_population(self, population):
        matrix = np.asarray(population)
        self.population_inputs.append(matrix.copy())
        self.nfe += matrix.shape[1]
        self.n_sim += len({tuple(matrix[:, i]) for i in range(matrix.shape[1])})
        return tuple(
            EvaluationResult(
                cost=float(matrix[0, i] * 100 + matrix[1, i]),
                violation=0.0,
                feasible=True,
                converged=True,
            )
            for i in range(matrix.shape[1])
        )

    def evaluate(self, candidate, *, return_hydraulics=False):
        vector = np.asarray(candidate)
        self.single_inputs.append((vector.copy(), return_hydraulics))
        self.nfe += 1
        self.n_sim += 1
        return EvaluationResult(
            cost=float(vector[0] * 100 + vector[1]),
            violation=0.0,
            feasible=True,
            converged=True,
            pressures=np.array([31.0, 32.0]) if return_hydraulics else None,
            velocities=np.array([1.1, 1.2, 1.3]) if return_hydraulics else None,
        )

    def close(self):
        self.closed = True


def make_problem():
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", False, 150.0),
            PipeInfo("P3", True, 200.0),
        ),
        diameters=np.array([100.0, 200.0, 300.0]),
        junction_names=("J1", "J2"),
        units="m",
    )


def make_executing_sessions():
    host = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    worker = ProtocolSession(RUN_ID, handshake_message_ids=(HELLO_ID, READY_ID))
    problem = {
        "pipes": [
            {"name": "P1", "is_variable": True, "initial_diameter": 100.0},
            {"name": "P2", "is_variable": False, "initial_diameter": 150.0},
            {"name": "P3", "is_variable": True, "initial_diameter": 200.0},
        ],
        "diameters": [100.0, 200.0, 300.0],
        "junction_names": ["J1", "J2"],
        "units": "m",
    }
    config = {"seed": 7, "population_size": 10, "max_generations": 20, "params": {}}
    init = host.create_message(
        "host_to_worker", "initialize",
        {"api_version": 2, "problem": problem, "config": config},
    )
    worker.accept_message("host_to_worker", init)
    initialized = worker.create_message(
        "worker_to_host", "initialized", {"api_version": 2},
        correlation_id=init["message_id"],
    )
    host.accept_message("worker_to_host", initialized)
    snapshot = host.create_message(
        "host_to_worker", "source_snapshot",
        {
            "filename": "algorithm.py",
            "source_text": SOURCE,
            "source_size_bytes": len(SOURCE.encode("utf-8")),
            "source_sha256": SOURCE_HASH,
            "metadata": METADATA,
        },
    )
    worker.accept_message("host_to_worker", snapshot)
    metadata_hash = hashlib.sha256(
        json.dumps(METADATA, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    verified = worker.create_message(
        "worker_to_host", "source_verified",
        {"source_sha256": SOURCE_HASH, "metadata_sha256": metadata_hash},
        correlation_id=snapshot["message_id"],
    )
    host.accept_message("worker_to_host", verified)
    execute = host.create_message(
        "host_to_worker", "execute",
        {"entrypoint": "run", "source_sha256": SOURCE_HASH},
    )
    worker.accept_message("host_to_worker", execute)
    return host, worker


def run_rpc(remote, adapter, *, host_to_worker, worker_to_host, operation):
    errors = []

    def serve():
        try:
            adapter.serve_once()
        except Exception as exc:  # surfaced in the test thread
            errors.append(exc)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    result = operation(remote)
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert not errors
    return result


def test_problem_and_config_dtos_round_trip():
    problem = make_problem()
    rebuilt = problem_from_payload(problem_to_payload(problem))
    assert rebuilt.pipe_names == problem.pipe_names
    assert rebuilt.junction_names == problem.junction_names
    np.testing.assert_array_equal(rebuilt.diameters, problem.diameters)
    config = AlgorithmConfig(seed=5, population_size=12, max_generations=30, params={"mode": "test", "ratio": 1.5})
    assert config_from_payload(config_to_payload(config)).params == config.params



def test_nonconverged_evaluation_uses_null_wire_cost_and_restores_infinity():
    failed = EvaluationResult(
        cost=float("inf"),
        violation=1e8,
        feasible=False,
        converged=False,
    )
    payload = evaluation_to_payload(failed)
    assert payload["cost"] is None
    rebuilt = evaluation_from_payload(payload)
    assert rebuilt.cost == float("inf")
    assert rebuilt.converged is False


def test_remote_evaluator_transposes_candidate_major_wire_vectors_and_preserves_order():
    host_session, worker_session = make_executing_sessions()
    host_to_worker = MemoryPipe()
    worker_to_host = MemoryPipe()
    problem = make_problem()
    evaluator = FakeHostEvaluator(problem)
    adapter = HostEvaluatorRpcAdapter(
        evaluator, host_session, reader=worker_to_host, writer=host_to_worker
    )
    remote = WorkerRemoteEvaluator(
        problem, worker_session, reader=host_to_worker, writer=worker_to_host
    )
    population = np.array([[0, 1, 1], [1, 0, 1]], dtype=np.int64)

    results = run_rpc(
        remote, adapter, host_to_worker=host_to_worker,
        worker_to_host=worker_to_host,
        operation=lambda item: item.evaluate_population(population),
    )

    np.testing.assert_array_equal(
        evaluator.population_inputs[0],
        population,
    )
    assert [item.cost for item in results] == [1.0, 100.0, 101.0]
    assert remote.nfe == 3
    assert remote.n_sim == 3
    assert remote.nfe == evaluator.nfe
    assert remote.n_sim == evaluator.n_sim
    adapter.close()
    remote.close()
    assert evaluator.closed


def test_remote_evaluator_requests_hydraulics_for_one_candidate_only():
    host_session, worker_session = make_executing_sessions()
    host_to_worker = MemoryPipe()
    worker_to_host = MemoryPipe()
    problem = make_problem()
    evaluator = FakeHostEvaluator(problem)
    adapter = HostEvaluatorRpcAdapter(
        evaluator, host_session, reader=worker_to_host, writer=host_to_worker
    )
    remote = WorkerRemoteEvaluator(
        problem, worker_session, reader=host_to_worker, writer=worker_to_host
    )

    result = run_rpc(
        remote, adapter, host_to_worker=host_to_worker,
        worker_to_host=worker_to_host,
        operation=lambda item: item.evaluate([2, 1], return_hydraulics=True),
    )

    assert evaluator.single_inputs[0][1] is True
    np.testing.assert_array_equal(result.pressures, [31.0, 32.0])
    np.testing.assert_array_equal(result.velocities, [1.1, 1.2, 1.3])
    assert remote.nfe == evaluator.nfe == 1
    assert remote.n_sim == evaluator.n_sim == 1
    adapter.close()
    remote.close()


def test_remote_evaluator_rejects_bad_population_before_ipc():
    _, worker_session = make_executing_sessions()
    problem = make_problem()
    remote = WorkerRemoteEvaluator(
        problem, worker_session, reader=MemoryPipe(), writer=MemoryPipe()
    )
    with pytest.raises(ValueError, match="two-dimensional integer"):
        remote.evaluate_population([[0.0], [1.0]])
    assert worker_session.outstanding_count == 0
    remote.close()


def test_host_adapter_closes_only_its_owned_evaluator_once():
    host_session, _ = make_executing_sessions()
    evaluator = FakeHostEvaluator(make_problem())
    adapter = HostEvaluatorRpcAdapter(
        evaluator, host_session, reader=MemoryPipe(), writer=MemoryPipe()
    )
    adapter.close()
    adapter.close()
    assert evaluator.closed
    with pytest.raises(RuntimeError, match="closed"):
        _ = adapter.evaluator


def test_host_rpc_cancellation_wins_before_response_and_returns_correlated_cancelled_result():
    import time

    from wds_optimizer.algorithm_api.context import OptimizationCancelled
    from wds_optimizer.algorithm_api.sandbox.evaluator_rpc import HostEvaluationControl

    host_session, worker_session = make_executing_sessions()
    host_to_worker = MemoryPipe()
    worker_to_host = MemoryPipe()
    problem = make_problem()
    control = HostEvaluationControl()

    class BlockingEvaluator(FakeHostEvaluator):
        def __init__(self, value):
            super().__init__(value)
            self.started = threading.Event()

        def evaluate_population(self, population):
            self.started.set()
            while not control.is_cancelled():
                time.sleep(0.001)
            raise OptimizationCancelled()

    evaluator = BlockingEvaluator(problem)
    adapter = HostEvaluatorRpcAdapter(
        evaluator,
        host_session,
        reader=worker_to_host,
        writer=host_to_worker,
        cancellation_control=control,
    )
    request = worker_session.write_message(
        worker_to_host,
        "worker_to_host",
        "evaluate_batch",
        {"candidates": [[0, 1]], "return_hydraulics": False},
    )
    errors = []

    def serve():
        try:
            adapter.serve_once(timeout_seconds=2)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert evaluator.started.wait(2)
    assert adapter.request_cancel() is True
    thread.join(2)
    assert not thread.is_alive()
    assert not errors

    cancel = worker_session.read_message(
        host_to_worker, "host_to_worker", timeout_seconds=2
    )
    response = worker_session.read_message(
        host_to_worker, "host_to_worker", timeout_seconds=2
    )
    assert cancel["type"] == "cancel"
    assert response["type"] == "evaluation_result"
    assert response["correlation_id"] == request["message_id"]
    assert response["payload"] == {
        "status": "cancelled",
        "results": [],
        "nfe": 0,
        "n_sim": 0,
    }
    assert worker_session.state.value == "CANCELLING"
    adapter.close()
    assert evaluator.closed


def test_host_rpc_response_reservation_wins_while_write_is_in_flight():
    host_session, worker_session = make_executing_sessions()
    worker_to_host = MemoryPipe()
    problem = make_problem()
    evaluator = FakeHostEvaluator(problem)

    class GatedPipe(MemoryPipe):
        def __init__(self):
            super().__init__()
            self.write_entered = threading.Event()
            self.allow_write = threading.Event()

        def write(self, data):
            self.write_entered.set()
            assert self.allow_write.wait(2)
            return super().write(data)

    host_to_worker = GatedPipe()
    adapter = HostEvaluatorRpcAdapter(
        evaluator,
        host_session,
        reader=worker_to_host,
        writer=host_to_worker,
    )
    request = worker_session.write_message(
        worker_to_host,
        "worker_to_host",
        "evaluate_batch",
        {"candidates": [[0, 1]], "return_hydraulics": False},
    )
    errors = []

    def serve():
        try:
            adapter.serve_once(timeout_seconds=2)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert host_to_worker.write_entered.wait(2)
    # The response has already reserved the arbitration slot. Cancellation
    # must be deferred until the complete evaluation_result frame is written.
    assert adapter.request_cancel() is False
    host_to_worker.allow_write.set()
    thread.join(2)
    assert not thread.is_alive()
    assert not errors

    received_response = worker_session.read_message(
        host_to_worker, "host_to_worker", timeout_seconds=2
    )
    cancel = worker_session.read_message(
        host_to_worker, "host_to_worker", timeout_seconds=2
    )
    assert received_response["type"] == "evaluation_result"
    assert received_response["correlation_id"] == request["message_id"]
    assert cancel["type"] == "cancel"
    assert worker_session.state.value == "CANCELLING"
    adapter.close()


def test_host_evaluation_control_is_idempotent():
    from wds_optimizer.algorithm_api.sandbox.evaluator_rpc import HostEvaluationControl

    control = HostEvaluationControl()
    assert control.is_cancelled() is False
    assert control.request_cancel() is True
    assert control.is_cancelled() is True
    assert control.request_cancel() is False



def test_worker_remote_evaluator_observes_cancel_while_algorithm_is_between_rpc_calls():
    import time

    host_session, worker_session = make_executing_sessions()
    host_to_worker = MemoryPipe()
    worker_to_host = MemoryPipe()
    remote = WorkerRemoteEvaluator(
        make_problem(), worker_session,
        reader=host_to_worker, writer=worker_to_host,
    )
    remote.start_control_reader()
    host_session.write_message(
        host_to_worker, "host_to_worker", "cancel", {},
    )

    deadline = time.monotonic() + 2
    while not remote.is_cancelled() and time.monotonic() < deadline:
        time.sleep(0.001)

    assert remote.is_cancelled()
    with pytest.raises(OptimizationCancelled):
        remote.check_cancelled()
    remote.close()
    host_to_worker.close()
    worker_to_host.close()


def test_worker_remote_evaluator_consumes_async_cancel_before_cancelled_rpc_response():
    import time

    from wds_optimizer.algorithm_api.sandbox.evaluator_rpc import HostEvaluationControl

    host_session, worker_session = make_executing_sessions()
    host_to_worker = MemoryPipe()
    worker_to_host = MemoryPipe()
    control = HostEvaluationControl()

    class BlockingEvaluator(FakeHostEvaluator):
        def __init__(self, problem):
            super().__init__(problem)
            self.started = threading.Event()

        def evaluate_population(self, population):
            self.started.set()
            while not control.is_cancelled():
                time.sleep(0.001)
            raise OptimizationCancelled()

    evaluator = BlockingEvaluator(make_problem())
    adapter = HostEvaluatorRpcAdapter(
        evaluator, host_session,
        reader=worker_to_host, writer=host_to_worker,
        cancellation_control=control,
    )
    remote = WorkerRemoteEvaluator(
        make_problem(), worker_session,
        reader=host_to_worker, writer=worker_to_host,
        timeout_seconds=2,
    )
    host_errors = []
    worker_outcomes = []

    def serve():
        try:
            adapter.serve_once(timeout_seconds=2)
        except Exception as exc:
            host_errors.append(exc)

    def evaluate():
        try:
            remote.evaluate_population(np.asarray([[0], [1]], dtype=np.int64))
        except OptimizationCancelled:
            worker_outcomes.append("cancelled")
        except Exception as exc:
            worker_outcomes.append(exc)

    host_thread = threading.Thread(target=serve, daemon=True)
    worker_thread = threading.Thread(target=evaluate, daemon=True)
    host_thread.start()
    worker_thread.start()
    assert evaluator.started.wait(2)
    assert adapter.request_cancel() is True
    host_thread.join(2)
    worker_thread.join(2)

    assert not host_thread.is_alive()
    assert not worker_thread.is_alive()
    assert not host_errors
    assert worker_outcomes == ["cancelled"]
    assert remote.is_cancelled()
    assert worker_session.state.value == "CANCELLING"
    adapter.close()
    remote.close()
    host_to_worker.close()
    worker_to_host.close()
