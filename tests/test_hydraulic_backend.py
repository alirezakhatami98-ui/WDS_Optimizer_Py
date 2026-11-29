
import numpy as np
import pytest

from wds_optimizer.algorithm_api.runtime import _EvaluationRuntime
from wds_optimizer.hydraulics.results import HydraulicResult
from wds_optimizer.hydraulics import backend


def make_legacy_problem():
    return {
        "wn": object(),
        "pipe_names": ["P1", "P2", "P3"],
        "junction_names": ["J1", "J2"],
        "D": np.array([100.0, 200.0, 300.0]),
        "Cost": np.array([10.0, 20.0, 30.0]),
        "L": np.array([100.0, 200.0, 300.0]),
        "InitialD": np.array([100.0, 150.0, 200.0]),
        "VariablePipes": np.array([0, 2]),
        "FixedPipes": np.array([1]),
        "Constraints": {},
        "Units": {},
    }


def make_runtime():
    return _EvaluationRuntime(make_legacy_problem())


def successful_result():
    return HydraulicResult(
        pressures=np.array([30.0, 35.0]),
        velocities=np.array([1.0, 1.5, 2.0]),
        converged=True,
    )


def test_runtime_backend_is_created_lazily(monkeypatch):
    monkeypatch.setenv("WDS_FAST_SOLVER", "0")

    runtime = make_runtime()

    assert runtime._backend is None

    selected = runtime.backend

    assert selected is runtime._backend
    assert isinstance(selected, backend.HydraulicBackend)

    runtime.close()


def test_disabled_fast_solver_selects_wntr_backend(
    monkeypatch,
):
    monkeypatch.setenv("WDS_FAST_SOLVER", "0")

    calls = []

    def fake_wntr_solve(wn, diameters, pipes, junctions):
        calls.append((wn, diameters, pipes, junctions))
        return successful_result()

    monkeypatch.setattr(
        backend,
        "_run_hydraulic_simulation_result",
        fake_wntr_solve,
    )

    runtime = make_runtime()
    selected = runtime.backend

    assert isinstance(selected._backend, backend._WntrBackend)

    result = selected.solve(runtime.initial_diameters)

    assert result.converged
    assert len(calls) == 1
    assert calls[0][0] is runtime.wn
    assert calls[0][2] == runtime.pipe_names
    assert calls[0][3] == runtime.junction_names

    runtime.close()


def test_successful_validation_selects_fast_backend(
    monkeypatch,
):
    monkeypatch.setenv("WDS_FAST_SOLVER", "1")

    from wds_optimizer.hydraulics import fast_solver

    class FakeSolver:
        def __init__(self):
            self.closed = False
            self.solve_calls = 0

        def solve_result(self, diameters):
            self.solve_calls += 1
            return successful_result()

        def close(self):
            self.closed = True

    solver = FakeSolver()
    captured = {}

    def fake_validate(problem):
        captured.update(problem)
        return solver

    monkeypatch.setattr(
        fast_solver,
        "_validated_solver",
        fake_validate,
    )

    runtime = make_runtime()
    selected = runtime.backend

    assert isinstance(selected._backend, backend._FastBackend)
    assert captured["wn"] is runtime.wn
    assert captured["pipe_names"] == runtime.pipe_names
    assert captured["junction_names"] == runtime.junction_names

    result = selected.solve(runtime.initial_diameters)

    assert result.converged
    assert solver.solve_calls == 1

    runtime.close()

    assert solver.closed


def test_fast_solver_unavailable_falls_back_to_wntr(
    monkeypatch,
):
    monkeypatch.setenv("WDS_FAST_SOLVER", "1")

    from wds_optimizer.hydraulics import fast_solver

    def fake_validate(problem):
        raise fast_solver.FastSolverUnavailable(
            "Startup validation failed."
        )

    wntr_calls = []

    def fake_wntr_solve(wn, diameters, pipes, junctions):
        wntr_calls.append(wn)
        return successful_result()

    monkeypatch.setattr(
        fast_solver,
        "_validated_solver",
        fake_validate,
    )
    monkeypatch.setattr(
        backend,
        "_run_hydraulic_simulation_result",
        fake_wntr_solve,
    )

    runtime = make_runtime()
    selected = runtime.backend

    assert isinstance(selected._backend, backend._WntrBackend)

    result = selected.solve(runtime.initial_diameters)

    assert result.converged
    assert wntr_calls == [runtime.wn]

    runtime.close()


def test_unexpected_fast_solver_error_propagates(
    monkeypatch,
):
    monkeypatch.setenv("WDS_FAST_SOLVER", "1")

    from wds_optimizer.hydraulics import fast_solver

    def fake_validate(problem):
        raise RuntimeError("Unexpected infrastructure failure.")

    monkeypatch.setattr(
        fast_solver,
        "_validated_solver",
        fake_validate,
    )

    runtime = make_runtime()

    with pytest.raises(
        RuntimeError,
        match="Unexpected infrastructure failure",
    ):
        _ = runtime.backend

    assert runtime._backend is None

    runtime.close()


def test_runtime_close_closes_backend_and_is_idempotent(
    monkeypatch,
):
    monkeypatch.setenv("WDS_FAST_SOLVER", "1")

    from wds_optimizer.hydraulics import fast_solver

    class FakeSolver:
        def __init__(self):
            self.close_calls = 0

        def solve_result(self, diameters):
            return successful_result()

        def close(self):
            self.close_calls += 1

    solver = FakeSolver()

    monkeypatch.setattr(
        fast_solver,
        "_validated_solver",
        lambda problem: solver,
    )

    runtime = make_runtime()
    selected = runtime.backend

    runtime.close()
    runtime.close()

    assert runtime.is_closed
    assert solver.close_calls == 1

    with pytest.raises(RuntimeError, match="closed"):
        selected.solve(runtime.initial_diameters)

    with pytest.raises(RuntimeError, match="closed"):
        _ = runtime.backend


def test_two_runtimes_own_independent_backends(
    monkeypatch,
):
    monkeypatch.setenv("WDS_FAST_SOLVER", "0")

    calls = []

    def fake_wntr_solve(wn, diameters, pipes, junctions):
        calls.append(wn)
        return successful_result()

    monkeypatch.setattr(
        backend,
        "_run_hydraulic_simulation_result",
        fake_wntr_solve,
    )

    runtime_a = make_runtime()
    runtime_b = make_runtime()

    backend_a = runtime_a.backend
    backend_b = runtime_b.backend

    assert backend_a is not backend_b
    assert backend_a._backend is not backend_b._backend

    runtime_a.close()

    assert runtime_a.is_closed
    assert not runtime_b.is_closed

    result = backend_b.solve(runtime_b.initial_diameters)

    assert result.converged
    assert calls == [runtime_b.wn]

    runtime_b.close()
