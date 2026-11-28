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