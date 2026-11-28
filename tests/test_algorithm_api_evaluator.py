import numpy as np
import pytest

from wds_optimizer.algorithm_api.evaluator import (
    _validate_candidate,
    _validate_population,
    _validate_constraint_policy,
    _prefers,
)
from wds_optimizer.algorithm_api.models import (
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
    INVALID_VIOLATION,
)
from wds_optimizer.algorithm_api.evaluator import Evaluator
from wds_optimizer.algorithm_api.runtime import _EvaluationRuntime


@pytest.fixture
def problem():
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True),
            PipeInfo("P2", True),
            PipeInfo("P3", False),
        ),
        diameters=np.array([100.0, 200.0]),
        junction_names=("J1",),
        units="m",
    )


def make_result(cost, violation, feasible):
    return EvaluationResult(
        cost=cost,
        violation=violation,
        feasible=feasible,
        converged=True,
    )


# Candidate validation

def test_validate_candidate_returns_independent_copy(problem):
    candidate = np.array([0, 1])

    result = _validate_candidate(candidate, problem)

    np.testing.assert_array_equal(result, [0, 1])
    assert result is not candidate

    candidate[0] = 1
    np.testing.assert_array_equal(result, [0, 1])


@pytest.mark.parametrize(
    "candidate",
    [
        np.array([[0, 1]]),
        np.array([0.0, 1.0]),
        np.array([True, False]),
        np.array([0, 2]),
        np.array([-1, 0]),
        np.array([0]),
    ],
)
def test_validate_candidate_rejects_invalid_input(problem, candidate):
    with pytest.raises((TypeError, ValueError)):
        _validate_candidate(candidate, problem)


def test_validate_candidate_accepts_integer_list(problem):
    result = _validate_candidate([0, 1], problem)

    np.testing.assert_array_equal(result, [0, 1])
    assert result.dtype == np.int64


# Population validation

def test_validate_population_returns_independent_copy(problem):
    population = np.array([
        [0, 1, 0],
        [1, 0, 1],
    ])

    result = _validate_population(population, problem)

    np.testing.assert_array_equal(result, population)
    assert result is not population


def test_validate_population_uses_columns_as_candidates(problem):
    population = np.array([
        [0, 1],
        [1, 0],
    ])

    result = _validate_population(population, problem)

    assert result.shape == (2, 2)
    np.testing.assert_array_equal(result[:, 0], [0, 1])
    np.testing.assert_array_equal(result[:, 1], [1, 0])


@pytest.mark.parametrize(
    "population",
    [
        np.array([0, 1]),
        np.empty((2, 0), dtype=int),
        np.array([[0, 1, 0]]),
        np.array([[0.0], [1.0]]),
        np.array([[0], [2]]),
        np.array([[-1], [0]]),
        np.array([[True], [False]]),
    ],
)
def test_validate_population_rejects_invalid_input(
    problem,
    population,
):
    with pytest.raises((TypeError, ValueError)):
        _validate_population(population, problem)


# Policy validation

@pytest.mark.parametrize(
    "policy",
    [
        "deb_prefers",
        "fixed_penalty_prefers",
        "simple_cost_only_prefers",
    ],
)
def test_supported_constraint_policies(policy):
    assert _validate_constraint_policy(policy) == policy


def test_unknown_constraint_policy_is_rejected():
    with pytest.raises(ValueError):
        _validate_constraint_policy("unknown_policy")


def test_non_string_constraint_policy_is_rejected():
    with pytest.raises(TypeError):
        _validate_constraint_policy(None)


# Deb policy

def test_deb_prefers_feasible_over_infeasible():
    feasible = make_result(1000.0, 0.0, True)
    infeasible = make_result(10.0, 0.5, False)

    assert _prefers(feasible, infeasible, "deb_prefers")
    assert not _prefers(infeasible, feasible, "deb_prefers")


def test_deb_prefers_lower_cost_between_feasible_results():
    a = make_result(100.0, 0.0, True)
    b = make_result(200.0, 0.0, True)

    assert _prefers(a, b, "deb_prefers")
    assert not _prefers(b, a, "deb_prefers")


def test_deb_prefers_lower_violation_between_infeasible_results():
    a = make_result(200.0, 0.1, False)
    b = make_result(100.0, 0.3, False)

    assert _prefers(a, b, "deb_prefers")
    assert not _prefers(b, a, "deb_prefers")


# Fixed penalty policy

def test_fixed_penalty_uses_existing_penalty_formula():
    feasible = make_result(100.0, 0.0, True)
    infeasible = make_result(10.0, 0.5, False)

    assert _prefers(feasible, infeasible, "fixed_penalty_prefers")


def test_fixed_penalty_prefers_lower_cost_between_infeasible_results():
    a = make_result(100.0, 0.1, False)
    b = make_result(200.0, 0.2, False)

    assert _prefers(a, b, "fixed_penalty_prefers")


# Simple cost-only policy

def test_simple_cost_only_ignores_feasibility():
    infeasible = make_result(10.0, 0.5, False)
    feasible = make_result(100.0, 0.0, True)

    assert _prefers(
        infeasible,
        feasible,
        "simple_cost_only_prefers",
    )


# Ties and failure sentinel

@pytest.mark.parametrize(
    "policy",
    [
        "deb_prefers",
        "fixed_penalty_prefers",
        "simple_cost_only_prefers",
    ],
)
def test_all_policies_return_false_for_ties(policy):
    a = make_result(100.0, 0.2, False)
    b = make_result(100.0, 0.2, False)

    assert _prefers(a, b, policy) is False


def test_failed_evaluation_result_is_supported():
    failed = EvaluationResult(
        cost=float("inf"),
        violation=INVALID_VIOLATION,
        feasible=False,
        converged=False,
    )

    feasible = make_result(100.0, 0.0, True)

    assert _prefers(feasible, failed, "deb_prefers")
    assert not _prefers(failed, feasible, "deb_prefers")


@pytest.fixture
def legacy_problem():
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
        "Constraints": {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        },
        "Units": {"pressure": "m", "velocity": "m/s"},
    }


def make_public_problem(legacy_problem):
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", False, 150.0),
            PipeInfo("P3", True, 200.0),
        ),
        diameters=legacy_problem["D"],
        junction_names=("J1", "J2"),
        units="m",
    )


def test_evaluator_initializes_with_independent_run_state(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    evaluator = Evaluator(problem, runtime)

    assert evaluator.problem is problem
    assert evaluator.constraint_policy == "deb_prefers"
    assert evaluator.nfe == 0
    assert evaluator.n_sim == 0
    assert not evaluator.is_closed
    assert not runtime.is_closed


def test_evaluators_have_independent_caches_and_counters(legacy_problem):
    problem = make_public_problem(legacy_problem)

    runtime_a = _EvaluationRuntime(legacy_problem)
    runtime_b = _EvaluationRuntime(legacy_problem)

    evaluator_a = Evaluator(problem, runtime_a)
    evaluator_b = Evaluator(problem, runtime_b)

    assert evaluator_a._cache is not evaluator_b._cache
    assert evaluator_a._cache == {}
    assert evaluator_b._cache == {}

    assert evaluator_a.nfe == evaluator_b.nfe == 0
    assert evaluator_a.n_sim == evaluator_b.n_sim == 0


def test_evaluator_close_closes_owned_runtime(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)
    evaluator = Evaluator(problem, runtime)

    evaluator.close()
    evaluator.close()

    assert evaluator.is_closed
    assert runtime.is_closed

    with pytest.raises(RuntimeError, match="closed"):
        _ = evaluator.problem


def test_evaluator_context_manager_closes_runtime(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)
    evaluator = Evaluator(problem, runtime)

    with evaluator as active:
        assert active is evaluator
        assert not runtime.is_closed

    assert evaluator.is_closed
    assert runtime.is_closed


def test_evaluator_rejects_mismatched_pipe_order(legacy_problem):
    problem = OptimizationProblem(
        pipes=(
            PipeInfo("P2", False, 150.0),
            PipeInfo("P1", True, 100.0),
            PipeInfo("P3", True, 200.0),
        ),
        diameters=legacy_problem["D"],
        junction_names=("J1", "J2"),
        units="m",
    )
    runtime = _EvaluationRuntime(legacy_problem)

    with pytest.raises(ValueError, match="pipe names or ordering"):
        Evaluator(problem, runtime)

    # Failed construction must not transfer ownership.
    assert not runtime.is_closed


def test_evaluator_rejects_mismatched_junctions(legacy_problem):
    problem = OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", False, 150.0),
            PipeInfo("P3", True, 200.0),
        ),
        diameters=legacy_problem["D"],
        junction_names=("J1", "J3"),
        units="m",
    )
    runtime = _EvaluationRuntime(legacy_problem)

    with pytest.raises(ValueError, match="junction names"):
        Evaluator(problem, runtime)

    assert not runtime.is_closed


def test_evaluator_rejects_mismatched_diameters(legacy_problem):
    problem = OptimizationProblem(
        pipes=(
            PipeInfo("P1", True, 100.0),
            PipeInfo("P2", False, 150.0),
            PipeInfo("P3", True, 200.0),
        ),
        diameters=np.array([100.0, 250.0, 300.0]),
        junction_names=("J1", "J2"),
        units="m",
    )
    runtime = _EvaluationRuntime(legacy_problem)

    with pytest.raises(ValueError, match="candidate diameters"):
        Evaluator(problem, runtime)

    assert not runtime.is_closed


def test_evaluator_rejects_mismatched_pipe_variable_definitions(
    legacy_problem,
):
    problem = OptimizationProblem(
        pipes=(
            PipeInfo("P1", False, 100.0),
            PipeInfo("P2", True, 150.0),
            PipeInfo("P3", True, 200.0),
        ),
        diameters=legacy_problem["D"],
        junction_names=("J1", "J2"),
        units="m",
    )
    runtime = _EvaluationRuntime(legacy_problem)

    with pytest.raises(ValueError, match="variable-pipe"):
        Evaluator(problem, runtime)

    assert not runtime.is_closed


def test_evaluator_rejects_invalid_constraint_policy(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    with pytest.raises(ValueError, match="Unknown constraint policy"):
        Evaluator(
            problem,
            runtime,
            constraint_policy="unknown_policy",
        )

    assert not runtime.is_closed


def test_runtime_cannot_be_owned_by_two_evaluators(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    evaluator_a = Evaluator(problem, runtime)

    with pytest.raises(RuntimeError, match="already owned"):
        Evaluator(problem, runtime)

    assert not evaluator_a.is_closed
    assert not runtime.is_closed

    evaluator_a.close()

    assert runtime.is_closed