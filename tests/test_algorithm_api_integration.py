import numpy as np
import pytest

import wds_optimizer.api as api

from wds_optimizer.algorithm_api.models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    INVALID_VIOLATION,
)
from wds_optimizer.algorithm_api.runner import run_algorithm
from wds_optimizer.hydraulics.results import HydraulicResult
from wds_optimizer.algorithm_api.context import OptimizationCancelled

NETWORK_INP = """\
[TITLE]
API v2 integration test network

[JUNCTIONS]
J1  0  5
J2  0  5
J3  0  5

[RESERVOIRS]
R1  50

[PIPES]
P1  R1  J1  1000  200  100  0  Open
P2  J1  J2   800  200  100  0  Open
P3  J2  J3  1200  200  100  0  Open

[OPTIONS]
 Units      LPS
 Headloss   H-W

[END]
"""

D_TXT = "150\n200\n250\n"
COST_TXT = "100\n150\n200\n"


def make_constraints():
    return {
        "Pmin": {"enabled": True, "value": 30.0},
        "Pmax": {"enabled": False, "value": 100.0},
        "Vmin": {"enabled": False, "value": 0.0},
        "Vmax": {"enabled": True, "value": 2.5},
    }


@pytest.fixture
def input_files(tmp_path):
    inp = tmp_path / "network.inp"
    diameters = tmp_path / "D.txt"
    costs = tmp_path / "Cost.txt"

    inp.write_text(NETWORK_INP)
    diameters.write_text(D_TXT)
    costs.write_text(COST_TXT)

    return {
        "inp": inp,
        "diameters": diameters,
        "costs": costs,
    }


class FakeHydraulicBackend:
    def __init__(self, result=None):
        self.calls = []
        self.close_calls = 0
        self.result = result or HydraulicResult(
            pressures=np.array([50.0, 45.0, 40.0]),
            velocities=np.array([1.0, 1.2, 1.4]),
            converged=True,
            warnings=(),
        )

    def solve(self, full_diameters):
        self.calls.append(
            np.array(full_diameters, copy=True)
        )
        return self.result

    def close(self):
        self.close_calls += 1


def test_end_to_end_successful_optimization(input_files):
    legacy_problem, units, _ = api.build_problem(
        inp_path=input_files["inp"],
        d_path=input_files["diameters"],
        cost_path=input_files["costs"],
        diam_unit="mm",
        constraints=make_constraints(),
    )

    backend = FakeHydraulicBackend()
    evaluators = []

    def evaluator_factory(*, cancellation_check):
        evaluator = api._build_evaluator(
            legacy_problem,
            cancellation_check=cancellation_check,
        )

        # Inject the deterministic backend before the first evaluation.
        evaluator._runtime._backend = backend
        evaluators.append(evaluator)

        return evaluator

    config = AlgorithmConfig(
        seed=42,
        population_size=4,
        max_generations=1,
    )

    def algorithm(problem, config, *, evaluator, context):
        assert problem.pipe_names == ("P1", "P2", "P3")
        assert problem.n_variable_pipes == 3

        candidate = np.array([0, 1, 2], dtype=np.int64)
        evaluation = evaluator.evaluate(candidate)

        assert evaluation.converged
        assert evaluation.feasible

        return AlgorithmResult(
            best_candidate=candidate,
            best_evaluation=evaluation,
            convergence=ConvergenceHistory(
                best_cost=[evaluation.cost],
                best_violation=[evaluation.violation],
                best_feasible=[evaluation.feasible],
            ),
            diagnostics={
                "algorithm_specific": {
                    "iterations": 1,
                }
            },
        )

    result = run_algorithm(
        algorithm,
        config,
        evaluator_factory=evaluator_factory,
    )

    assert result.best_candidate.tolist() == [0, 1, 2]
    assert result.best_evaluation is not None
    assert result.best_evaluation.converged
    assert result.best_evaluation.feasible

    assert len(backend.calls) == 1
    assert len(evaluators) == 1

    assert result.diagnostics["nfe"] == 1
    assert result.diagnostics["n_sim"] == 1
    assert result.diagnostics["runtime_seconds"] >= 0
    assert result.diagnostics["algorithm_specific"] == {
        "iterations": 1,
    }

    assert evaluators[0].is_closed
    assert evaluators[0]._runtime.is_closed
    assert backend.close_calls == 1


def test_end_to_end_hydraulic_failure(input_files):
    legacy_problem, units, _ = api.build_problem(
        inp_path=input_files["inp"],
        d_path=input_files["diameters"],
        cost_path=input_files["costs"],
        diam_unit="mm",
        constraints=make_constraints(),
    )

    backend = FakeHydraulicBackend(
        result=HydraulicResult(
            pressures=None,
            velocities=None,
            converged=False,
            warnings=("Hydraulic convergence failed",),
        )
    )

    evaluators = []

    def evaluator_factory(*, cancellation_check):
        evaluator = api._build_evaluator(
            legacy_problem,
            cancellation_check=cancellation_check,
        )

        evaluator._runtime._backend = backend
        evaluators.append(evaluator)

        return evaluator

    config = AlgorithmConfig(
        seed=42,
        population_size=4,
        max_generations=1,
    )

    def algorithm(problem, config, *, evaluator, context):
        candidate = np.array([0, 1, 2], dtype=np.int64)
        evaluation = evaluator.evaluate(candidate)

        assert not evaluation.converged
        assert not evaluation.feasible

        return AlgorithmResult(
            best_candidate=candidate,
            best_evaluation=evaluation,
            convergence=ConvergenceHistory(
                best_cost=[evaluation.cost],
                best_violation=[evaluation.violation],
                best_feasible=[evaluation.feasible],
            ),
        )

    result = run_algorithm(
        algorithm,
        config,
        evaluator_factory=evaluator_factory,
    )

    assert result.best_candidate.tolist() == [0, 1, 2]

    evaluation = result.best_evaluation

    assert evaluation is not None
    assert evaluation.cost == float("inf")
    assert evaluation.violation == INVALID_VIOLATION
    assert evaluation.feasible is False
    assert evaluation.converged is False
    assert evaluation.pressures is None
    assert evaluation.velocities is None

    assert result.diagnostics["nfe"] == 1
    assert result.diagnostics["n_sim"] == 1
    assert result.diagnostics["runtime_seconds"] >= 0

    assert len(backend.calls) == 1
    assert len(evaluators) == 1

    assert evaluators[0].is_closed
    assert evaluators[0]._runtime.is_closed
    assert backend.close_calls == 1


def test_independent_runs_do_not_share_evaluation_cache(input_files):
    legacy_problem, units, _ = api.build_problem(
        inp_path=input_files["inp"],
        d_path=input_files["diameters"],
        cost_path=input_files["costs"],
        diam_unit="mm",
        constraints=make_constraints(),
    )

    backends = []
    evaluators = []

    def evaluator_factory(*, cancellation_check):
        evaluator = api._build_evaluator(
            legacy_problem,
            cancellation_check=cancellation_check,
        )

        # Every run receives its own backend and evaluator.
        backend = FakeHydraulicBackend()
        evaluator._runtime._backend = backend

        backends.append(backend)
        evaluators.append(evaluator)

        return evaluator

    config = AlgorithmConfig(
        seed=42,
        population_size=4,
        max_generations=1,
    )

    candidate = np.array([0, 1, 2], dtype=np.int64)

    def algorithm(problem, config, *, evaluator, context):
        # First evaluation causes a hydraulic simulation.
        first = evaluator.evaluate(candidate)

        # Repeated evaluation should hit this run's own cache.
        second = evaluator.evaluate(candidate)

        assert first.converged
        assert second.converged
        assert first.cost == second.cost

        return AlgorithmResult(
            best_candidate=candidate,
            best_evaluation=second,
            convergence=ConvergenceHistory(
                best_cost=[second.cost],
                best_violation=[second.violation],
                best_feasible=[second.feasible],
            ),
        )

    first_result = run_algorithm(
        algorithm,
        config,
        evaluator_factory=evaluator_factory,
    )

    second_result = run_algorithm(
        algorithm,
        config,
        evaluator_factory=evaluator_factory,
    )

    # Both runs should produce valid results.
    for result in (first_result, second_result):
        assert result.best_candidate.tolist() == [0, 1, 2]
        assert result.best_evaluation is not None
        assert result.best_evaluation.converged
        assert result.best_evaluation.feasible

        # Two requests, but only one hydraulic simulation per run.
        assert result.diagnostics["nfe"] == 2
        assert result.diagnostics["n_sim"] == 1
        assert result.diagnostics["runtime_seconds"] >= 0

    # Each run must have its own evaluator and backend.
    assert len(evaluators) == 2
    assert len(backends) == 2

    assert evaluators[0] is not evaluators[1]
    assert backends[0] is not backends[1]

    # The same candidate must trigger one simulation in EACH run.
    assert len(backends[0].calls) == 1
    assert len(backends[1].calls) == 1

    np.testing.assert_array_equal(
        backends[0].calls[0],
        backends[1].calls[0],
    )

    # Both runs must clean up their own resources.
    for evaluator, backend in zip(evaluators, backends):
        assert evaluator.is_closed
        assert evaluator._runtime.is_closed
        assert backend.close_calls == 1


def test_end_to_end_cancellation_closes_resources(input_files):
    legacy_problem, units, _ = api.build_problem(
        inp_path=input_files["inp"],
        d_path=input_files["diameters"],
        cost_path=input_files["costs"],
        diam_unit="mm",
        constraints=make_constraints(),
    )

    backend = FakeHydraulicBackend()
    evaluators = []

    def evaluator_factory(*, cancellation_check):
        evaluator = api._build_evaluator(
            legacy_problem,
            cancellation_check=cancellation_check,
        )

        evaluator._runtime._backend = backend
        evaluators.append(evaluator)

        return evaluator

    cancellation_checks = 0

    def cancellation_check():
        nonlocal cancellation_checks
        cancellation_checks += 1

        # 1. Runner checks before algorithm execution.
        # 2. Evaluator checks before population evaluation.
        # 3. Evaluator checks after the first candidate.
        return cancellation_checks >= 3

    config = AlgorithmConfig(
        seed=42,
        population_size=4,
        max_generations=1,
    )

    def algorithm(problem, config, *, evaluator, context):
        population = np.array(
            [
                [0, 1],
                [0, 0],
                [1, 2],
            ],
            dtype=np.int64,
        )

        # Cancellation should occur after evaluating
        # the first candidate, before the second one.
        evaluator.evaluate_population(population)

        pytest.fail(
            "Algorithm should not continue after cancellation."
        )

    with pytest.raises(OptimizationCancelled):
        run_algorithm(
            algorithm,
            config,
            evaluator_factory=evaluator_factory,
            cancellation_check=cancellation_check,
        )

    assert cancellation_checks == 3

    assert len(evaluators) == 1
    evaluator = evaluators[0]

    # Only the first candidate should have been evaluated.
    assert evaluator.nfe == 1
    assert evaluator.n_sim == 1
    assert len(backend.calls) == 1

    # The runner must close all resources even after cancellation.
    assert evaluator.is_closed
    assert evaluator._runtime.is_closed
    assert backend.close_calls == 1
