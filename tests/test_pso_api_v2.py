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
from wds_optimizer.algorithms.pso import ALGORITHM_META, run_pso
from wds_optimizer.experiments.runner import _build_api_v2_config


class FakeEvaluator:
    def __init__(self, problem):
        self.problem = problem
        self.nfe = 0
        self.n_sim = 0

    def evaluate_population(self, population):
        results = []
        for column in range(population.shape[1]):
            candidate = population[:, column]
            self.nfe += 1
            self.n_sim += 1
            results.append(EvaluationResult(
                cost=float(np.sum(candidate) + 1),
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
        ),
        diameters=np.array([100.0, 150.0, 200.0, 250.0]),
        junction_names=("J1",),
        units="m",
    )


def make_config():
    return AlgorithmConfig(
        seed=1234,
        population_size=12,
        max_generations=8,
        params={"pso_w": 0.7, "pso_c1": 1.5, "pso_c2": 1.5},
    )


def test_pso_metadata_is_valid_api_v2_metadata():
    normalized = validate_algorithm_metadata(ALGORITHM_META)
    assert normalized["api_version"] == 2
    assert {item["key"] for item in normalized["params"]} == {
        "pso_w", "pso_c1", "pso_c2",
    }


def test_pso_legacy_config_fields_are_mapped_into_api_v2_params():
    legacy = build_algorithm_config(12, 8)
    legacy.PSO.w = 0.55
    legacy.PSO.c1 = 1.2
    legacy.PSO.c2 = 2.1

    config = _build_api_v2_config(ALGORITHM_META, legacy, 77)

    assert config.seed == 77
    assert config.population_size == 12
    assert config.max_generations == 8
    assert dict(config.params) == {
        "pso_w": 0.55,
        "pso_c1": 1.2,
        "pso_c2": 2.1,
    }


def test_pso_runs_through_public_evaluator_and_returns_v2_result(problem):
    evaluator = FakeEvaluator(problem)
    progress = []
    context = AlgorithmContext(
        rng=np.random.default_rng(1234),
        progress_callback=progress.append,
    )

    result = run_pso(
        problem, make_config(), evaluator=evaluator, context=context,
    )

    assert result.best_candidate.shape == (problem.n_variable_pipes,)
    assert result.best_evaluation.feasible
    assert len(result.convergence.best_cost) == 8
    assert len(result.convergence.best_violation) == 8
    assert len(result.convergence.best_feasible) == 8
    assert np.all(np.diff(result.convergence.best_cost) <= 0)
    assert result.diagnostics["algorithm_specific"]["nfe_to_best"] > 0
    assert evaluator.nfe == 12 * 8
    assert evaluator.n_sim == evaluator.nfe
    assert progress
    assert progress[-1]["generation"] == 8


def test_pso_cancellation_preserves_completed_generation(problem):
    evaluator = FakeEvaluator(problem)
    state = {"cancel": False}

    def on_progress(_):
        state["cancel"] = True

    context = AlgorithmContext(
        rng=np.random.default_rng(1234),
        progress_callback=on_progress,
        cancellation_check=lambda: state["cancel"],
    )

    with pytest.raises(OptimizationCancelled) as caught:
        run_pso(
            problem, make_config(), evaluator=evaluator, context=context,
        )

    partial = caught.value.partial_result
    assert partial.best_candidate.shape == (problem.n_variable_pipes,)
    assert len(partial.convergence.best_cost) == 1
    assert evaluator.nfe == 12


def test_pso_rejects_wrong_public_problem_type():
    evaluator = FakeEvaluator(None)
    context = AlgorithmContext(rng=np.random.default_rng(1))
    with pytest.raises(TypeError, match="OptimizationProblem"):
        run_pso(
            {}, make_config(), evaluator=evaluator, context=context,
        )
