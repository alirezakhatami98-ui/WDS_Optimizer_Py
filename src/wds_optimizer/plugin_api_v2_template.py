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
    "short_id": "MY_ALGORITHM",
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
    """A minimal random-search example using only the public API v2."""
    rng = context.rng
    best_candidate = None
    best_evaluation = None

    best_cost = []
    best_violation = []
    best_feasible = []

    for generation in range(config.max_generations):
        context.check_cancelled()
        candidate = rng.integers(
            0, problem.n_diameters, size=problem.n_variable_pipes
        )
        evaluation = evaluator.evaluate(candidate)

        if (
            best_evaluation is None
            or evaluator.prefers(evaluation, best_evaluation)
        ):
            best_candidate = candidate.copy()
            best_evaluation = evaluation

        best_cost.append(float(best_evaluation.cost))
        best_violation.append(float(best_evaluation.violation))
        best_feasible.append(bool(best_evaluation.feasible))

        context.report_progress(
            generation=generation + 1,
            max_generations=config.max_generations,
            metrics={"best_cost": float(best_evaluation.cost)},
        )

    return AlgorithmResult(
        best_candidate=best_candidate,
        best_evaluation=best_evaluation,
        convergence=ConvergenceHistory(
            best_cost=np.asarray(best_cost, dtype=float),
            best_violation=np.asarray(best_violation, dtype=float),
            best_feasible=np.asarray(best_feasible, dtype=bool),
        ),
        diagnostics={"algorithm_specific": {"template": True}},
    )
