import numpy as np
import pytest

from wds_optimizer.algorithm_api import (
    AlgorithmConfig,
    AlgorithmContext,
    EvaluationResult,
    OptimizationCancelled,
    OptimizationProblem,
    PipeInfo,
    validate_algorithm_metadata,
)
from wds_optimizer.algorithms.config import build_algorithm_config
from wds_optimizer.algorithms.de import (
    ALGORITHM_META,
    DE_STRATEGIES,
    run_de,
)
from wds_optimizer.experiments.runner import _build_api_v2_config


class FakeEvaluator:
    def __init__(self, problem):
        self.problem = problem
        self.nfe = 0
        self.n_sim = 0
        self.seen = []

    def evaluate_population(self, population):
        results = []
        for column in range(population.shape[1]):
            candidate = np.asarray(population[:, column], dtype=np.int64)
            self.seen.append(candidate.copy())
            self.nfe += 1
            self.n_sim += 1
            # Deterministic objective with a nontrivial landscape.
            cost = float(np.sum((candidate + 1) ** 2))
            results.append(EvaluationResult(
                cost=cost,
                violation=0.0,
                feasible=True,
                converged=True,
            ))
        return tuple(results)

    @staticmethod
    def prefers(left, right):
        if left.feasible != right.feasible:
            return left.feasible
        if left.feasible:
            return left.cost < right.cost
        return left.violation < right.violation


@pytest.fixture
def problem():
    return OptimizationProblem(
        pipes=(
            PipeInfo("P1", True),
            PipeInfo("P2", True),
            PipeInfo("P3", True),
            PipeInfo("P4", True),
        ),
        diameters=np.array([100.0, 150.0, 200.0, 250.0, 300.0]),
        junction_names=("J1",),
        units="m",
    )


def make_config(strategy="rand/1/bin", *, seed=1234, population=12, generations=8):
    return AlgorithmConfig(
        seed=seed,
        population_size=population,
        max_generations=generations,
        params={
            "de_f": 0.5,
            "de_cr": 0.3,
            "de_strategy": strategy,
        },
    )


def test_de_metadata_is_valid_api_v2_metadata():
    normalized = validate_algorithm_metadata(ALGORITHM_META)
    assert normalized["api_version"] == 2
    assert {item["key"] for item in normalized["params"]} == {
        "de_f", "de_cr", "de_strategy",
    }
    assert normalized["notes"]


def test_de_legacy_config_fields_are_mapped_into_api_v2_params():
    legacy = build_algorithm_config(20, 15)
    legacy.DE.F = 0.65
    legacy.DE.CR = 0.85
    legacy.DE.Strategy = "current-to-best/1/bin"

    config = _build_api_v2_config(ALGORITHM_META, legacy, 77)

    assert config.seed == 77
    assert config.population_size == 20
    assert config.max_generations == 15
    assert dict(config.params) == {
        "de_f": 0.65,
        "de_cr": 0.85,
        "de_strategy": "current-to-best/1/bin",
    }


@pytest.mark.parametrize("strategy", DE_STRATEGIES)
def test_de_runs_each_mutation_strategy_through_public_evaluator(
    problem, strategy
):
    evaluator = FakeEvaluator(problem)
    progress = []
    config = make_config(strategy)
    context = AlgorithmContext(
        rng=np.random.default_rng(config.seed),
        progress_callback=progress.append,
    )

    result = run_de(
        problem, config, evaluator=evaluator, context=context,
    )

    assert result.best_candidate.shape == (problem.n_variable_pipes,)
    assert result.best_candidate.dtype.kind in ("i", "u")
    assert result.best_evaluation.feasible
    assert len(result.convergence.best_cost) == config.max_generations
    assert len(result.convergence.best_violation) == config.max_generations
    assert len(result.convergence.best_feasible) == config.max_generations
    assert np.all(np.diff(result.convergence.best_cost) <= 0)
    assert result.diagnostics["algorithm_specific"]["nfe_to_best"] > 0
    assert evaluator.nfe == config.population_size * (
        config.max_generations + 1
    )
    assert evaluator.n_sim == evaluator.nfe
    assert progress
    assert progress[-1]["generation"] == config.max_generations


@pytest.mark.parametrize("strategy", DE_STRATEGIES)
def test_de_is_deterministic_for_a_fixed_seed(problem, strategy):
    config = make_config(strategy, seed=90210)
    first_evaluator = FakeEvaluator(problem)
    second_evaluator = FakeEvaluator(problem)

    first = run_de(
        problem,
        config,
        evaluator=first_evaluator,
        context=AlgorithmContext(rng=np.random.default_rng(config.seed)),
    )
    second = run_de(
        problem,
        config,
        evaluator=second_evaluator,
        context=AlgorithmContext(rng=np.random.default_rng(config.seed)),
    )

    np.testing.assert_array_equal(
        first.best_candidate, second.best_candidate
    )
    np.testing.assert_array_equal(
        first.convergence.best_cost, second.convergence.best_cost
    )
    assert len(first_evaluator.seen) == len(second_evaluator.seen)
    for left, right in zip(first_evaluator.seen, second_evaluator.seen):
        np.testing.assert_array_equal(left, right)
    assert first.diagnostics == second.diagnostics


def test_de_cancellation_preserves_completed_generation(problem):
    evaluator = FakeEvaluator(problem)
    state = {"cancel": False}

    def on_progress(_):
        state["cancel"] = True

    config = make_config()
    context = AlgorithmContext(
        rng=np.random.default_rng(config.seed),
        progress_callback=on_progress,
        cancellation_check=lambda: state["cancel"],
    )

    with pytest.raises(OptimizationCancelled) as caught:
        run_de(problem, config, evaluator=evaluator, context=context)

    partial = caught.value.partial_result
    assert partial.best_candidate.shape == (problem.n_variable_pipes,)
    assert len(partial.convergence.best_cost) == 1
    assert evaluator.nfe == config.population_size * 2
    assert partial.diagnostics["algorithm_specific"]["nfe_to_best"] > 0


def test_de_rejects_population_smaller_than_four(problem):
    evaluator = FakeEvaluator(problem)
    config = make_config(population=3)
    context = AlgorithmContext(rng=np.random.default_rng(config.seed))

    with pytest.raises(ValueError, match="at least 4"):
        run_de(problem, config, evaluator=evaluator, context=context)


def test_de_rejects_unknown_strategy(problem):
    evaluator = FakeEvaluator(problem)
    config = make_config("unknown")
    context = AlgorithmContext(rng=np.random.default_rng(config.seed))

    with pytest.raises(ValueError, match="Unknown DE strategy"):
        run_de(problem, config, evaluator=evaluator, context=context)


def test_de_rejects_wrong_public_problem_type():
    evaluator = FakeEvaluator(None)
    config = make_config()
    context = AlgorithmContext(rng=np.random.default_rng(config.seed))

    with pytest.raises(TypeError, match="OptimizationProblem"):
        run_de({}, config, evaluator=evaluator, context=context)
