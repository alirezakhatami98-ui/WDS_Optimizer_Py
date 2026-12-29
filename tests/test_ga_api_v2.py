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
from wds_optimizer.algorithms.ga import ALGORITHM_META, run_ga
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
            cost = float(np.sum(candidate) + 1)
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
        ),
        diameters=np.array([100.0, 150.0, 200.0, 250.0]),
        junction_names=("J1",),
        units="m",
    )


def make_config(**overrides):
    params = {
        "ga_pc": 0.8,
        "ga_pm": 0.03,
        "ga_sel": "tournament",
        "ga_tournament_size": 3,
    }
    params.update(overrides)
    return AlgorithmConfig(
        seed=1234,
        population_size=12,
        max_generations=8,
        params=params,
    )


def test_ga_metadata_is_valid_api_v2_metadata():
    normalized = validate_algorithm_metadata(ALGORITHM_META)
    assert normalized["api_version"] == 2
    assert {item["key"] for item in normalized["params"]} == {
        "ga_pc",
        "ga_pm",
        "ga_sel",
        "ga_tournament_size",
    }


def test_ga_legacy_config_fields_are_mapped_into_api_v2_params():
    legacy = build_algorithm_config(12, 8)
    legacy.GA.Pc = 0.65
    legacy.GA.Pm = 0.12
    legacy.GA.Selection = "roulette"
    legacy.GA.TournamentSize = 5

    config = _build_api_v2_config(ALGORITHM_META, legacy, 77)

    assert config.seed == 77
    assert config.population_size == 12
    assert config.max_generations == 8
    assert dict(config.params) == {
        "ga_pc": 0.65,
        "ga_pm": 0.12,
        "ga_sel": "roulette",
        "ga_tournament_size": 5,
    }


@pytest.mark.parametrize("selection", ["tournament", "roulette"])
def test_ga_runs_through_public_evaluator_and_returns_v2_result(
    problem, selection,
):
    evaluator = FakeEvaluator(problem)
    progress = []
    context = AlgorithmContext(
        rng=np.random.default_rng(1234),
        progress_callback=progress.append,
    )

    result = run_ga(
        problem,
        make_config(ga_sel=selection),
        evaluator=evaluator,
        context=context,
    )

    assert result.best_candidate.shape == (problem.n_variable_pipes,)
    assert result.best_evaluation.feasible
    assert len(result.convergence.best_cost) == 8
    assert len(result.convergence.best_violation) == 8
    assert len(result.convergence.best_feasible) == 8
    assert np.all(np.diff(result.convergence.best_cost) <= 0)
    assert result.diagnostics["algorithm_specific"]["nfe_to_best"] > 0
    assert evaluator.nfe == 12 * 9
    assert evaluator.n_sim == evaluator.nfe
    assert progress
    assert progress[-1]["generation"] == 8


def test_ga_reports_effective_parameters_and_operator_execution_counts(problem):
    config = make_config(ga_pc=1.0, ga_pm=1.0)
    evaluator = FakeEvaluator(problem)
    result = run_ga(
        problem, config, evaluator=evaluator,
        context=AlgorithmContext(rng=np.random.default_rng(1234)),
    )
    diagnostics = result.diagnostics["algorithm_specific"]
    assert diagnostics["effective_parameters"] == {
        "ga_pc": 1.0, "ga_pm": 1.0, "ga_sel": "tournament",
        "ga_tournament_size": 3, "population_size": 12,
        "max_generations": 8, "n_variables": 3, "n_diameters": 4,
    }
    assert diagnostics["run_seed"] == 1234
    assert diagnostics["generations_completed"] == 8
    assert diagnostics["crossover_pair_opportunities"] == 8 * 6
    assert diagnostics["crossover_events"] == 8 * 6
    assert diagnostics["mutation_gene_trials"] == 8 * 12 * 3
    assert diagnostics["mutation_gene_selected"] == 8 * 12 * 3
    assert diagnostics["mutation_gene_applied"] == 8 * 12 * 3 - 7 * 3
    assert 0 <= diagnostics["mutation_gene_changed"] <= diagnostics["mutation_gene_applied"]


def test_ga_partial_cancellation_preserves_execution_diagnostics(problem):
    checks = [0]
    def cancel_after_one_generation():
        checks[0] += 1
        return checks[0] > 1

    with pytest.raises(OptimizationCancelled) as caught:
        run_ga(
            problem, make_config(ga_pc=0.4, ga_pm=0.2),
            evaluator=FakeEvaluator(problem),
            context=AlgorithmContext(
                rng=np.random.default_rng(1234),
                cancellation_check=cancel_after_one_generation,
            ),
        )
    diagnostics = caught.value.partial_result.diagnostics["algorithm_specific"]
    assert diagnostics["generations_completed"] == 1
    assert diagnostics["effective_parameters"]["ga_pc"] == 0.4
    assert diagnostics["effective_parameters"]["ga_pm"] == 0.2
    assert diagnostics["run_seed"] == 1234


def test_ga_uses_context_cancellation(problem):
    evaluator = FakeEvaluator(problem)
    context = AlgorithmContext(
        rng=np.random.default_rng(1234),
        cancellation_check=lambda: True,
    )

    with pytest.raises(OptimizationCancelled):
        run_ga(
            problem,
            make_config(),
            evaluator=evaluator,
            context=context,
        )

    # Initial population is evaluated before the first generation's
    # cancellation checkpoint; no offspring population is evaluated.
    assert evaluator.nfe == 12


def test_ga_rejects_unknown_selection_mode(problem):
    evaluator = FakeEvaluator(problem)
    context = AlgorithmContext(rng=np.random.default_rng(1))

    with pytest.raises(ValueError, match="ga_sel"):
        run_ga(
            problem,
            make_config(ga_sel="unknown"),
            evaluator=evaluator,
            context=context,
        )
