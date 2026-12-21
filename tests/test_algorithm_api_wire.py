from __future__ import annotations

import numpy as np
import pytest

from wds_optimizer.algorithm_api.models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from wds_optimizer.algorithm_api.wire import (
    ModelWireError,
    config_from_wire,
    config_to_wire,
    dumps_model,
    evaluation_from_wire,
    evaluation_to_wire,
    loads_model,
    problem_from_wire,
    problem_to_wire,
    result_from_wire,
    result_to_wire,
)


@pytest.fixture
def public_problem():
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 0.2),
            PipeInfo("P2", False, 0.3),
        ),
        diameters=np.array([0.1, 0.2, 0.3]),
        junction_names=("J1", "J2"),
        units="LPS",
    )


def test_problem_round_trip(public_problem):
    restored = problem_from_wire(problem_to_wire(public_problem))
    assert restored.pipe_names == public_problem.pipe_names
    assert restored.variable_pipe_names == ("P1",)
    np.testing.assert_array_equal(restored.diameters, public_problem.diameters)


def test_config_round_trip():
    config = AlgorithmConfig(
        seed=17, population_size=8, max_generations=12,
        params={"factor": 0.5, "enabled": True, "label": "test"},
    )
    restored = config_from_wire(config_to_wire(config))
    assert restored.seed == 17
    assert dict(restored.params) == dict(config.params)


def test_evaluation_round_trip_infinite_cost():
    result = EvaluationResult(
        cost=float("inf"), violation=1e8, feasible=False,
        converged=False,
    )
    restored = evaluation_from_wire(evaluation_to_wire(result))
    assert restored.cost == float("inf")
    assert restored.converged is False


def test_algorithm_result_round_trip():
    result = AlgorithmResult(
        best_candidate=np.array([1, 2], dtype=np.int64),
        best_evaluation=EvaluationResult(
            cost=12.5, violation=0.0, feasible=True, converged=True,
        ),
        convergence=ConvergenceHistory(
            best_cost=np.array([float("inf"), 12.5]),
            best_violation=np.array([1e8, 0.0]),
            best_feasible=np.array([False, True]),
        ),
        diagnostics={"algorithm_specific": {"iterations": 2, "tag": "ok"}},
    )
    restored = result_from_wire(result_to_wire(result))
    np.testing.assert_array_equal(restored.best_candidate, [1, 2])
    np.testing.assert_allclose(restored.convergence.best_cost[1:], [12.5])
    assert restored.diagnostics["algorithm_specific"]["iterations"] == 2


def test_wire_rejects_unknown_model_fields(public_problem):
    data = problem_to_wire(public_problem)
    data["private_runtime"] = "must not cross IPC"
    with pytest.raises(ModelWireError, match="exactly"):
        problem_from_wire(data)


def test_wire_rejects_non_json_diagnostics():
    with pytest.raises(ModelWireError, match="unsupported diagnostics"):
        result_to_wire(AlgorithmResult(
            best_candidate=None,
            best_evaluation=None,
            convergence=ConvergenceHistory(
                best_cost=np.array([]),
                best_violation=np.array([]),
                best_feasible=np.array([], dtype=bool),
            ),
            diagnostics={"algorithm_specific": {"object": object()}},
        ))


def test_model_json_is_bounded_and_strict():
    with pytest.raises(ModelWireError, match="exceeds"):
        dumps_model({"payload": "x" * 100}, max_bytes=16)
    with pytest.raises(ModelWireError, match="invalid model JSON"):
        loads_model(b"{broken")



def test_model_json_rejects_nonstandard_nan_and_infinity():
    with pytest.raises(ModelWireError, match="non-standard JSON constant"):
        loads_model(b'{"value": NaN}')
    with pytest.raises(ModelWireError, match="non-standard JSON constant"):
        loads_model(b'{"value": Infinity}')
