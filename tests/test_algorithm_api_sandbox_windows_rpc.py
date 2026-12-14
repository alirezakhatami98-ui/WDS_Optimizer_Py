"""Real Windows subprocess coverage for the API v2 Host Evaluator RPC path."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import numpy as np
import pytest

from wds_optimizer.algorithm_api.models import (
    AlgorithmConfig,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithm_api.sandbox.evaluator_rpc import HostEvaluatorRpcAdapter
from wds_optimizer.algorithm_api.sandbox.evaluator_rpc_dto import (
    config_to_payload,
    problem_to_payload,
)
from wds_optimizer.algorithm_api.sandbox.ipc import host_handshake
from wds_optimizer.algorithm_api.sandbox.protocol import ProtocolSession
from wds_optimizer.algorithm_api.sandbox.windows_pipes import (
    create_windows_host_pipe_endpoints,
)
from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
    build_worker_runtime,
)


pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Real inherited anonymous-pipe RPC subprocess test requires Windows",
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
METADATA = {
    "api_version": 2,
    "short_id": "RPC_TEST",
    "display_name": "RPC Integration Test",
    "category": "test",
    "paper_faithful": False,
    "description": "Repository-owned trusted RPC integration fixture.",
    "references": [],
    "params": [],
    "constraint_policy": "deb_prefers",
}
SOURCE_TEXT = "def run(problem, evaluator, config, context):\n    return None\n"


class FakeHostEvaluator:
    """Repository-owned deterministic evaluator; never imports supplied source."""

    def __init__(self, problem: OptimizationProblem):
        self.problem = problem
        self.nfe = 0
        self.n_sim = 0
        self.closed = False
        self.population_inputs: list[np.ndarray] = []
        self.single_inputs: list[tuple[np.ndarray, bool]] = []

    def evaluate_population(self, population):
        matrix = np.asarray(population, dtype=np.int64)
        self.population_inputs.append(matrix.copy())
        results = []
        for candidate in matrix.T:
            self.nfe += 1
            self.n_sim += 1
            results.append(
                EvaluationResult(
                    cost=float(int(candidate[0]) + 1),
                    violation=0.0,
                    feasible=True,
                    converged=True,
                )
            )
        return tuple(results)

    def evaluate(self, candidate, *, return_hydraulics=False):
        vector = np.asarray(candidate, dtype=np.int64)
        self.single_inputs.append((vector.copy(), return_hydraulics))
        self.nfe += 1
        self.n_sim += 1
        return EvaluationResult(
            cost=float(int(vector[0]) + 1),
            violation=0.0,
            feasible=True,
            converged=True,
            pressures=np.asarray([30.0]) if return_hydraulics else None,
            velocities=np.asarray([1.1, 1.2]) if return_hydraulics else None,
        )

    def close(self):
        self.closed = True


def _problem() -> OptimizationProblem:
    return OptimizationProblem(
        pipes=(
            PipeInfo("P-1", True, 100.0),
            PipeInfo("P-2", False, 150.0),
        ),
        diameters=np.asarray([100.0, 200.0]),
        junction_names=("J-1",),
        units="m",
    )


def _find_pinned_numpy_wheel() -> Path:
    version = sys.version_info[:2]
    wheel_name = (
        f"numpy-2.2.6-cp{version[0]}{version[1]}-"
        f"cp{version[0]}{version[1]}-win_amd64.whl"
    )
    configured = os.environ.get("WDS_NUMPY_WHEEL")
    candidates = []
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.append(REPOSITORY_ROOT / ".worker-runtime-input" / wheel_name)
    for candidate in candidates:
        if candidate.is_file() and candidate.name == wheel_name:
            return candidate.resolve()
    pytest.skip(
        "Pinned NumPy wheel is required for the isolated Worker runtime; "
        f"provide {wheel_name} in .worker-runtime-input or WDS_NUMPY_WHEEL."
    )


def test_real_windows_worker_subprocess_serves_host_evaluator_rpc(tmp_path):
    """Run WorkerRemoteEvaluator in the fixed bootstrap and Host adapter in Host."""
    if sys.version_info[:2] not in {(3, 11), (3, 12), (3, 13)}:
        pytest.skip("The curated Worker runtime supports CPython 3.11 through 3.13.")
    wheel = _find_pinned_numpy_wheel()
    runtime = build_worker_runtime(
        tmp_path / "worker-runtime",
        numpy_wheel=wheel,
        python_version=sys.version_info[:2],
    )
    bootstrap = runtime / "worker_bootstrap.py"
    assert bootstrap.is_file()

    # Separate interpreter/runtime activation from inherited-handle startup.
    # This gives a precise failure before the pipe test if -I/-S or native
    # NumPy loading is the cause.
    runtime_check = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(bootstrap),
            "--runtime-self-check",
        ],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )
    assert runtime_check.returncode == 0, (
        "Worker runtime self-check failed before IPC launch "
        f"(returncode={runtime_check.returncode}); "
        f"stdout={runtime_check.stdout!r}; stderr={runtime_check.stderr!r}"
    )

    endpoints = create_windows_host_pipe_endpoints()
    process = None
    adapter = None
    evaluator = None
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {
            "handle_list": list(endpoints.inherited_handles),
        }
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                str(bootstrap),
                "--rpc-self-check",
                str(endpoints.inherited_handles[0]),
                str(endpoints.inherited_handles[1]),
                endpoints.run_id,
            ],
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            close_fds=True,
        )
        endpoints.close_child_handles()

        try:
            handshake_ids = host_handshake(
                endpoints.worker_to_host,
                endpoints.host_to_worker,
                run_id=endpoints.run_id,
                timeout_seconds=10.0,
            )
        except Exception as exc:
            # Capture the child diagnostic before the finally block kills it.
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=5)
            raise AssertionError(
                "Worker failed before completing the IPC handshake "
                f"(returncode={process.returncode}); "
                f"stdout={stdout!r}; stderr={stderr!r}"
            ) from exc
        session = ProtocolSession(
            endpoints.run_id,
            handshake_message_ids=handshake_ids,
        )
        problem = _problem()
        config = AlgorithmConfig(
            seed=7, population_size=2, max_generations=1, params={}
        )
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "initialize",
            {
                "api_version": 2,
                "problem": problem_to_payload(problem),
                "config": config_to_payload(config),
            },
        )
        initialized = session.read_message(
            endpoints.worker_to_host,
            "worker_to_host",
            timeout_seconds=10.0,
        )
        assert initialized["type"] == "initialized"
        assert initialized["payload"] == {"api_version": 2}

        source_bytes = SOURCE_TEXT.encode("utf-8")
        source_hash = hashlib.sha256(source_bytes).hexdigest()
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "source_snapshot",
            {
                "filename": "trusted-rpc-fixture.py",
                "source_text": SOURCE_TEXT,
                "source_size_bytes": len(source_bytes),
                "source_sha256": source_hash,
                "metadata": METADATA,
            },
        )
        verified = session.read_message(
            endpoints.worker_to_host,
            "worker_to_host",
            timeout_seconds=10.0,
        )
        metadata_hash = hashlib.sha256(
            json.dumps(
                METADATA,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        assert verified["type"] == "source_verified"
        assert verified["payload"] == {
            "source_sha256": source_hash,
            "metadata_sha256": metadata_hash,
        }
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "execute",
            {"entrypoint": "run", "source_sha256": source_hash},
        )

        evaluator = FakeHostEvaluator(problem)
        adapter = HostEvaluatorRpcAdapter(
            evaluator,
            session,
            reader=endpoints.worker_to_host,
            writer=endpoints.host_to_worker,
        )
        first_response = adapter.serve_once(timeout_seconds=10.0)
        second_response = adapter.serve_once(timeout_seconds=10.0)
        assert first_response["type"] == "evaluation_result"
        assert second_response["type"] == "evaluation_result"

        terminal = session.read_message(
            endpoints.worker_to_host,
            "worker_to_host",
            timeout_seconds=10.0,
        )
        assert terminal["type"] == "complete"
        assert terminal["payload"]["result"]["best_candidate"] == [1]
        diagnostics = terminal["payload"]["result"]["diagnostics"]["algorithm_specific"]
        assert diagnostics["rpc_self_check"] is True
        assert diagnostics["population_costs"] == [1.0, 2.0]
        assert diagnostics["host_nfe"] == 3
        assert diagnostics["host_n_sim"] == 3
        assert terminal["payload"]["result"]["best_evaluation"] == {
            "cost": 2.0,
            "violation": 0.0,
            "feasible": True,
            "converged": True,
            "pressures": [30.0],
            "velocities": [1.1, 1.2],
        }
        assert evaluator.nfe == evaluator.n_sim == 3
        assert len(evaluator.population_inputs) == 1
        np.testing.assert_array_equal(
            evaluator.population_inputs[0],
            np.asarray([[0, 1]], dtype=np.int64),
        )
        assert len(evaluator.single_inputs) == 1
        np.testing.assert_array_equal(evaluator.single_inputs[0][0], [1])
        assert evaluator.single_inputs[0][1] is True
        assert session.state.value == "TERMINAL"

        # The Worker control-reader owns the inbound endpoint until the Host
        # closes its write side. A terminal Worker must not wait for the full
        # process teardown to learn that no further control messages can arrive.
        endpoints.host_to_worker.close()

        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, (
            f"Worker RPC bootstrap failed ({process.returncode}); "
            f"stdout={stdout!r}; stderr={stderr!r}"
        )
        assert stdout == b""
        assert stderr == b""
        adapter.close()
        assert evaluator.closed
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        if adapter is not None:
            adapter.close()
        elif evaluator is not None:
            evaluator.close()
        endpoints.close()


def test_real_windows_worker_subprocess_observes_host_cancel_during_rpc(tmp_path):
    """Cancel an outstanding Worker RPC through real inherited Windows pipes."""
    import time

    from wds_optimizer.algorithm_api.context import OptimizationCancelled
    from wds_optimizer.algorithm_api.sandbox.evaluator_rpc import HostEvaluationControl

    if sys.version_info[:2] not in {(3, 11), (3, 12), (3, 13)}:
        pytest.skip("The curated Worker runtime supports CPython 3.11 through 3.13.")
    wheel = _find_pinned_numpy_wheel()
    runtime = build_worker_runtime(
        tmp_path / "worker-runtime-cancel",
        numpy_wheel=wheel,
        python_version=sys.version_info[:2],
    )
    bootstrap = runtime / "worker_bootstrap.py"
    assert bootstrap.is_file()

    # Keep runtime activation failures separate from inherited-handle startup,
    # matching the normal RPC subprocess test's preflight.
    runtime_check = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(bootstrap),
            "--runtime-self-check",
        ],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )
    assert runtime_check.returncode == 0, (
        "Worker cancellation runtime self-check failed before IPC launch "
        f"(returncode={runtime_check.returncode}); "
        f"stdout={runtime_check.stdout!r}; stderr={runtime_check.stderr!r}"
    )

    endpoints = create_windows_host_pipe_endpoints()
    process = None
    adapter = None
    evaluator = None
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.lpAttributeList = {
            "handle_list": list(endpoints.inherited_handles),
        }
        process = subprocess.Popen(
            [
                sys.executable, "-I", "-S", str(bootstrap),
                "--rpc-cancel-self-check",
                str(endpoints.inherited_handles[0]),
                str(endpoints.inherited_handles[1]),
                endpoints.run_id,
            ],
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            close_fds=True,
        )
        endpoints.close_child_handles()
        try:
            handshake_ids = host_handshake(
                endpoints.worker_to_host,
                endpoints.host_to_worker,
                run_id=endpoints.run_id,
                timeout_seconds=10.0,
            )
        except Exception as exc:
            # Preserve the child diagnostic for startup/handshake failures.
            # A timeout alone cannot distinguish bootstrap failure from a
            # Worker that is still alive but never emitted its hello frame.
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=5)
            raise AssertionError(
                "Worker cancellation self-check failed before IPC handshake "
                f"(returncode={process.returncode}); "
                f"stdout={stdout!r}; stderr={stderr!r}"
            ) from exc
        session = ProtocolSession(
            endpoints.run_id,
            handshake_message_ids=handshake_ids,
        )
        problem = _problem()
        config = AlgorithmConfig(
            seed=7, population_size=2, max_generations=1, params={}
        )
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "initialize",
            {
                "api_version": 2,
                "problem": problem_to_payload(problem),
                "config": config_to_payload(config),
            },
        )
        initialized = session.read_message(
            endpoints.worker_to_host, "worker_to_host", timeout_seconds=10.0
        )
        assert initialized["type"] == "initialized"

        source_bytes = SOURCE_TEXT.encode("utf-8")
        source_hash = hashlib.sha256(source_bytes).hexdigest()
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "source_snapshot",
            {
                "filename": "trusted-rpc-cancel-fixture.py",
                "source_text": SOURCE_TEXT,
                "source_size_bytes": len(source_bytes),
                "source_sha256": source_hash,
                "metadata": METADATA,
            },
        )
        verified = session.read_message(
            endpoints.worker_to_host, "worker_to_host", timeout_seconds=10.0
        )
        assert verified["type"] == "source_verified"
        session.write_message(
            endpoints.host_to_worker,
            "host_to_worker",
            "execute",
            {"entrypoint": "run", "source_sha256": source_hash},
        )

        control = HostEvaluationControl()

        class BlockingHostEvaluator(FakeHostEvaluator):
            def __init__(self, value):
                super().__init__(value)
                self.started = threading.Event()

            def evaluate_population(self, population):
                self.started.set()
                deadline = time.monotonic() + 8.0
                while not control.is_cancelled() and time.monotonic() < deadline:
                    time.sleep(0.002)
                if not control.is_cancelled():
                    raise TimeoutError("Test did not receive Host cancellation.")
                raise OptimizationCancelled()

        evaluator = BlockingHostEvaluator(problem)
        adapter = HostEvaluatorRpcAdapter(
            evaluator,
            session,
            reader=endpoints.worker_to_host,
            writer=endpoints.host_to_worker,
            cancellation_control=control,
        )
        serve_errors = []

        def serve_request():
            try:
                adapter.serve_once(timeout_seconds=10.0)
            except Exception as exc:
                serve_errors.append(exc)

        serve_thread = threading.Thread(target=serve_request, daemon=True)
        serve_thread.start()
        assert evaluator.started.wait(10.0), "Worker did not start its evaluation RPC."
        assert adapter.request_cancel() is True
        serve_thread.join(timeout=10.0)
        assert not serve_thread.is_alive(), "Host RPC adapter did not finish cancellation."
        assert not serve_errors, f"Host RPC adapter failed: {serve_errors!r}"

        terminal = session.read_message(
            endpoints.worker_to_host,
            "worker_to_host",
            timeout_seconds=10.0,
        )
        assert terminal["type"] == "cancelled"
        assert terminal["payload"] == {"partial_result": None}
        assert session.state.value == "TERMINAL"
        assert evaluator.nfe == evaluator.n_sim == 0

        # EOF ends the Worker control-reader after its terminal message.
        endpoints.host_to_worker.close()
        try:
            stdout, stderr = process.communicate(timeout=10.0)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=5.0)
            pytest.fail(
                "Cancelled Worker did not exit after Host pipe shutdown; "
                f"stdout={stdout!r}; stderr={stderr!r}"
            )
        assert process.returncode == 0, (
            f"Worker cancellation bootstrap failed ({process.returncode}); "
            f"stdout={stdout!r}; stderr={stderr!r}"
        )
        assert stdout == b""
        assert stderr == b""
        adapter.close()
        assert evaluator.closed
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        if adapter is not None:
            adapter.close()
        elif evaluator is not None:
            evaluator.close()
        endpoints.close()
