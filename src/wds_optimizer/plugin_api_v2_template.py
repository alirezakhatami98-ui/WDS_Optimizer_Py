"""Starter template for a user-authored API v2 optimization plugin.

Copy this file to your own project, edit it in an external Python IDE,
then register its original path in WDS Optimizer's Algorithm Manager.
"""
from __future__ import annotations

import numpy as np

from wds_optimizer.algorithm_api import (
    AlgorithmResult,
    ConvergenceHistory,
)


ALGORITHM_META = {
    "short_id": "MyAlgorithm",
    "display_name": "My Algorithm",
    "category": "Custom",
    "paper_faithful": False,
    "description": "Describe what this optimization algorithm does.",
    "references": ["-"],
    "constraint_policy": "deb_prefers",
    "api_version": 2,
    "params": [],
}


def run(problem, config, *, evaluator, context) -> AlgorithmResult:
    """Implement the algorithm using only the public API v2 objects."""
    rng = context.rng
    population_size = config.population_size
    max_generations = config.max_generations
    n_variables = problem.n_variable_pipes
    n_diameters = problem.n_diameters

    population = rng.integers(
        0, n_diameters, size=(population_size, n_variables)
    )
    evaluations = evaluator.evaluate_population(population.T)

    best_index = min(
        range(population_size),
        key=lambda i: (
            not evaluations[i].feasible,
            evaluations[i].violation,
            evaluations[i].cost,
        ),
    )
    best_candidate = population[best_index].copy()
    best_evaluation = evaluations[best_index]
    history = [best_evaluation.cost]

    for generation in range(max_generations):
        context.check_cancelled()
        candidate = rng.integers(0, n_diameters, size=n_variables)
        evaluation = evaluator.evaluate(candidate)
        if evaluator.prefers(evaluation, best_evaluation):
            best_candidate = candidate.copy()
            best_evaluation = evaluation
        history.append(best_evaluation.cost)
        context.report_progress(
            generation=generation + 1,
            max_generations=max_generations,
            metrics={"best_cost": float(best_evaluation.cost)},
        )

    return AlgorithmResult(
        best_candidate=best_candidate,
        best_evaluation=best_evaluation,
        convergence=ConvergenceHistory(cost=np.asarray(history, dtype=float)),
        diagnostics={"algorithm_specific": {"template": True}},
    )
