import numpy as np
import pytest

from wds_optimizer.algorithm_api.context import OptimizationCancelled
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
from wds_optimizer.hydraulics.results import HydraulicResult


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


# Single-candidate evaluation and run-scoped cache


class FakeHydraulicBackend:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def solve(self, full_diameters):
        self.calls.append(np.array(full_diameters, copy=True))

        if self.error is not None:
            raise self.error

        return self.result

    def close(self):
        pass


@pytest.fixture
def evaluator_with_backend(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    hydraulic_result = HydraulicResult(
        pressures=np.array([40.0, 50.0]),
        velocities=np.array([1.0, 1.0, 1.0]),
        converged=True,
    )
    backend = FakeHydraulicBackend(result=hydraulic_result)
    runtime._backend = backend

    evaluator = Evaluator(problem, runtime)

    yield evaluator, backend

    evaluator.close()


def test_evaluate_valid_candidate(evaluator_with_backend):
    evaluator, backend = evaluator_with_backend

    result = evaluator.evaluate(np.array([1, 0]))

    assert result.converged
    assert result.feasible
    assert result.cost == pytest.approx(5000.0)
    assert result.violation == 0.0
    assert result.pressures is None
    assert result.velocities is None

    np.testing.assert_array_equal(
        backend.calls[0],
        [200.0, 150.0, 100.0],
    )

    assert evaluator.nfe == 1
    assert evaluator.n_sim == 1


@pytest.mark.parametrize(
    "candidate",
    [
        np.array([0.0, 1.0]),
        np.array([0, 3]),
        np.array([-1, 0]),
        np.array([0]),
        np.array([[0, 1]]),
    ],
)
def test_evaluate_invalid_candidate_does_not_change_counters(
    evaluator_with_backend,
    candidate,
):
    evaluator, backend = evaluator_with_backend

    with pytest.raises((TypeError, ValueError)):
        evaluator.evaluate(candidate)

    assert evaluator.nfe == 0
    assert evaluator.n_sim == 0
    assert backend.calls == []


def test_evaluate_cache_hit_reuses_raw_hydraulic_result(
    evaluator_with_backend,
):
    evaluator, backend = evaluator_with_backend

    first = evaluator.evaluate([1, 0])
    second = evaluator.evaluate([1, 0])

    assert first.cost == second.cost == pytest.approx(5000.0)
    assert first.feasible and second.feasible

    assert len(backend.calls) == 1
    assert evaluator.nfe == 2
    assert evaluator.n_sim == 1


def test_evaluate_recomputes_constraints_on_cache_hit(
    evaluator_with_backend,
):
    evaluator, backend = evaluator_with_backend

    first = evaluator.evaluate([1, 0])
    assert first.feasible

    # Change the constraint after the first evaluation.
    evaluator._runtime.constraints["Pmin"]["value"] = 45.0

    second = evaluator.evaluate([1, 0])

    assert not second.feasible
    assert second.violation > 0.0

    # The raw hydraulic result is reused, but constraints are recomputed.
    assert len(backend.calls) == 1
    assert evaluator.nfe == 2
    assert evaluator.n_sim == 1


def test_evaluate_returns_readonly_hydraulics_when_requested(
    evaluator_with_backend,
):
    evaluator, backend = evaluator_with_backend

    # First request does not ask for hydraulic arrays.
    first = evaluator.evaluate([1, 0])

    assert first.pressures is None
    assert first.velocities is None

    # Same candidate, but now hydraulic arrays are requested.
    second = evaluator.evaluate(
        [1, 0],
        return_hydraulics=True,
    )

    assert second.pressures is not None
    assert second.velocities is not None

    assert not second.pressures.flags.writeable
    assert not second.velocities.flags.writeable

    np.testing.assert_array_equal(second.pressures, [40.0, 50.0])
    np.testing.assert_array_equal(
        second.velocities,
        [1.0, 1.0, 1.0],
    )

    with pytest.raises(ValueError):
        second.pressures[0] = 0.0

    # return_hydraulics is not part of the cache key.
    assert len(backend.calls) == 1
    assert evaluator.nfe == 2
    assert evaluator.n_sim == 1


def test_evaluate_omits_hydraulics_by_default(
    evaluator_with_backend,
):
    evaluator, _ = evaluator_with_backend

    result = evaluator.evaluate([1, 0])

    assert result.pressures is None
    assert result.velocities is None


def test_evaluate_rejects_non_boolean_return_hydraulics(
    evaluator_with_backend,
):
    evaluator, backend = evaluator_with_backend

    with pytest.raises(TypeError, match="return_hydraulics"):
        evaluator.evaluate([1, 0], return_hydraulics=1)

    assert evaluator.nfe == 0
    assert evaluator.n_sim == 0
    assert backend.calls == []


def test_evaluate_returns_failure_sentinel_and_caches_failure(
    legacy_problem,
):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    backend = FakeHydraulicBackend(
        result=HydraulicResult(
            pressures=None,
            velocities=None,
            converged=False,
        )
    )
    runtime._backend = backend

    evaluator = Evaluator(problem, runtime)

    try:
        first = evaluator.evaluate([1, 0])
        second = evaluator.evaluate([1, 0])

        for result in (first, second):
            assert result.cost == float("inf")
            assert result.violation == INVALID_VIOLATION
            assert not result.feasible
            assert not result.converged
            assert result.pressures is None
            assert result.velocities is None

        assert len(backend.calls) == 1
        assert evaluator.nfe == 2
        assert evaluator.n_sim == 1
    finally:
        evaluator.close()


def test_evaluate_propagates_unexpected_backend_exception_without_caching(
    legacy_problem,
):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    backend = FakeHydraulicBackend(
        error=RuntimeError("unexpected backend error")
    )
    runtime._backend = backend

    evaluator = Evaluator(problem, runtime)

    try:
        with pytest.raises(
            RuntimeError,
            match="unexpected backend error",
        ):
            evaluator.evaluate([1, 0])

        assert evaluator.nfe == 1
        assert evaluator.n_sim == 1
        assert (1, 0) not in evaluator._cache

        # A second request must execute the solver again.
        with pytest.raises(
            RuntimeError,
            match="unexpected backend error",
        ):
            evaluator.evaluate([1, 0])

        assert len(backend.calls) == 2
        assert evaluator.nfe == 2
        assert evaluator.n_sim == 2
    finally:
        evaluator.close()


def test_evaluator_cache_is_isolated_between_runs(legacy_problem):
    problem = make_public_problem(legacy_problem)

    hydraulic_result = HydraulicResult(
        pressures=np.array([40.0, 50.0]),
        velocities=np.array([1.0, 1.0, 1.0]),
        converged=True,
    )

    runtime_a = _EvaluationRuntime(legacy_problem)
    runtime_b = _EvaluationRuntime(legacy_problem)

    backend_a = FakeHydraulicBackend(result=hydraulic_result)
    backend_b = FakeHydraulicBackend(result=hydraulic_result)

    runtime_a._backend = backend_a
    runtime_b._backend = backend_b

    evaluator_a = Evaluator(problem, runtime_a)
    evaluator_b = Evaluator(problem, runtime_b)

    try:
        result_a = evaluator_a.evaluate([1, 0])
        result_b = evaluator_b.evaluate([1, 0])

        assert result_a.cost == pytest.approx(result_b.cost)
        assert result_a.feasible == result_b.feasible

        # Each independent Run must execute its own hydraulic simulation.
        assert len(backend_a.calls) == 1
        assert len(backend_b.calls) == 1

        assert evaluator_a.nfe == evaluator_b.nfe == 1
        assert evaluator_a.n_sim == evaluator_b.n_sim == 1

        assert evaluator_a._cache is not evaluator_b._cache
        assert (1, 0) in evaluator_a._cache
        assert (1, 0) in evaluator_b._cache
    finally:
        evaluator_a.close()
        evaluator_b.close()


# Population evaluation and cancellation


def _make_population_evaluator(
    legacy_problem,
    cancellation_check=None,
):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)

    hydraulic_result = HydraulicResult(
        pressures=np.array([40.0, 50.0]),
        velocities=np.array([1.0, 1.0, 1.0]),
        converged=True,
    )
    backend = FakeHydraulicBackend(result=hydraulic_result)
    runtime._backend = backend

    evaluator = Evaluator(
        problem,
        runtime,
        cancellation_check=cancellation_check,
    )

    return evaluator, backend


def test_evaluate_population_preserves_input_order(legacy_problem):
    evaluator, backend = _make_population_evaluator(legacy_problem)

    try:
        population = np.array([
            [0, 1],
            [0, 0],
        ])

        results = evaluator.evaluate_population(population)

        assert isinstance(results, tuple)
        assert len(results) == 2

        assert results[0].cost == pytest.approx(4000.0)
        assert results[1].cost == pytest.approx(5000.0)

        assert evaluator.nfe == 2
        assert evaluator.n_sim == 2
        assert len(backend.calls) == 2
    finally:
        evaluator.close()


def test_evaluate_population_validates_entire_population_atomically(
    legacy_problem,
):
    evaluator, backend = _make_population_evaluator(legacy_problem)

    try:
        # The second candidate contains an out-of-range gene.
        population = np.array([
            [0, 1],
            [0, 3],
        ])

        with pytest.raises(ValueError):
            evaluator.evaluate_population(population)

        # No candidate may be evaluated before full validation succeeds.
        assert evaluator.nfe == 0
        assert evaluator.n_sim == 0
        assert backend.calls == []
        assert evaluator._cache == {}
    finally:
        evaluator.close()


def test_evaluate_population_cache_hits_preserve_counter_semantics(
    legacy_problem,
):
    evaluator, backend = _make_population_evaluator(legacy_problem)

    try:
        # First and second columns are identical.
        population = np.array([
            [1, 1, 0],
            [0, 0, 1],
        ])

        results = evaluator.evaluate_population(population)

        assert len(results) == 3
        assert results[0].cost == pytest.approx(results[1].cost)

        # Three valid evaluation requests, but only two unique simulations.
        assert evaluator.nfe == 3
        assert evaluator.n_sim == 2
        assert len(backend.calls) == 2
    finally:
        evaluator.close()


def test_evaluate_population_checks_cancellation_before_start(
    legacy_problem,
):
    def cancel():
        raise OptimizationCancelled()

    evaluator, backend = _make_population_evaluator(
        legacy_problem,
        cancellation_check=cancel,
    )

    try:
        population = np.array([
            [0, 1],
            [0, 0],
        ])

        with pytest.raises(OptimizationCancelled):
            evaluator.evaluate_population(population)

        assert evaluator.nfe == 0
        assert evaluator.n_sim == 0
        assert backend.calls == []
        assert evaluator._cache == {}
    finally:
        evaluator.close()


def test_evaluate_population_checks_cancellation_between_candidates(
    legacy_problem,
):
    check_count = 0

    def cancel_after_first_candidate():
        nonlocal check_count
        check_count += 1

        # First check occurs before evaluation.
        # Second check occurs after the first candidate.
        if check_count == 2:
            raise OptimizationCancelled()

    evaluator, backend = _make_population_evaluator(
        legacy_problem,
        cancellation_check=cancel_after_first_candidate,
    )

    try:
        population = np.array([
            [0, 1, 0],
            [0, 0, 1],
        ])

        with pytest.raises(OptimizationCancelled):
            evaluator.evaluate_population(population)

        # Only the first candidate was actually evaluated.
        assert evaluator.nfe == 1
        assert evaluator.n_sim == 1
        assert len(backend.calls) == 1
        assert (0, 0) in evaluator._cache
        assert (1, 1) not in evaluator._cache
    finally:
        evaluator.close()



def test_evaluator_prefers_uses_its_run_constraint_policy(legacy_problem):
    problem = make_public_problem(legacy_problem)
    runtime = _EvaluationRuntime(legacy_problem)
    evaluator = Evaluator(
        problem, runtime, constraint_policy="deb_prefers",
    )
    feasible = make_result(100.0, 0.0, True)
    infeasible = make_result(1.0, 0.5, False)
    assert evaluator.prefers(feasible, infeasible) is True
    assert evaluator.prefers(infeasible, feasible) is False
    evaluator.close()
