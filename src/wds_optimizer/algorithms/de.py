"""Discrete Differential Evolution implemented through Algorithm API v2."""

from __future__ import annotations

import numpy as np

from ..algorithm_api.context import AlgorithmContext, OptimizationCancelled
from ..algorithm_api.models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    OptimizationProblem,
)


DE_STRATEGIES = (
    "rand/1/bin",
    "best/1/bin",
    "current-to-best/1/bin",
)


class DECancelled(Exception):
    """Backward-compatible legacy DE cancellation exception."""

    def __init__(
        self,
        message="DE execution was cancelled by the user.",
        partial=None,
    ):
        super().__init__(message)
        self.partial = partial


def _discretize(positions: np.ndarray, n_diameters: int) -> np.ndarray:
    """Map continuous DE positions to the nearest valid diameter indices."""
    return np.clip(
        np.floor(positions + 0.5).astype(np.int64),
        0,
        n_diameters - 1,
    )


def _best_index(evaluations, evaluator) -> int:
    """Return the first strictly best member under the active policy."""
    if not evaluations:
        raise ValueError("Cannot select the best member of an empty population.")

    best = 0
    for index in range(1, len(evaluations)):
        if evaluator.prefers(evaluations[index], evaluations[best]):
            best = index
    return best


def run_de(
    problem: OptimizationProblem,
    config: AlgorithmConfig,
    *,
    evaluator,
    context: AlgorithmContext,
) -> AlgorithmResult:
    """Run continuous-state, discretely evaluated Differential Evolution.

    The implementation preserves the legacy mutation, binomial crossover,
    redraw boundary handling, and tie-accepting survivor selection. Hydraulic
    evaluation and constraint comparisons are owned by the Host Evaluator.
    """
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem.")
    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig.")
    if not isinstance(context, AlgorithmContext):
        raise TypeError("context must be an AlgorithmContext.")

    params = config.params
    differential_weight = float(params["de_f"])
    crossover_rate = float(params["de_cr"])
    strategy = params["de_strategy"]

    if strategy not in DE_STRATEGIES:
        raise ValueError(f"Unknown DE strategy: {strategy!r}.")

    population_size = config.population_size
    max_generations = config.max_generations
    n_variables = problem.n_variable_pipes
    n_diameters = problem.n_diameters

    if population_size < 4:
        raise ValueError("DE needs a population of at least 4 members.")
    if n_variables < 1:
        raise ValueError("DE requires at least one variable pipe.")

    rng = context.rng
    indices = np.arange(population_size)

    # Keep continuous positions between generations. Only the evaluated
    # representation is rounded to discrete diameter indices.
    positions = rng.integers(
        0,
        n_diameters,
        size=(n_variables, population_size),
    ).astype(float)

    best_candidate = None
    best_evaluation = None
    nfe_to_best = 0

    best_cost = np.full(max_generations, np.inf, dtype=float)
    best_violation = np.full(max_generations, 1e8, dtype=float)
    best_feasible = np.zeros(max_generations, dtype=bool)
    progress_interval = max(1, max_generations // 50)

    def _partial_result(completed_generations: int):
        if best_candidate is None or best_evaluation is None:
            return None
        return AlgorithmResult(
            best_candidate=best_candidate.copy(),
            best_evaluation=best_evaluation,
            convergence=ConvergenceHistory(
                best_cost=best_cost[:completed_generations],
                best_violation=best_violation[:completed_generations],
                best_feasible=best_feasible[:completed_generations],
            ),
            diagnostics={
                "algorithm_specific": {
                    "nfe_to_best": int(nfe_to_best),
                }
            },
        )

    # Initial population is the first complete evaluation batch.
    try:
        initial_candidates = _discretize(positions, n_diameters)
        evaluations = evaluator.evaluate_population(initial_candidates)
    except OptimizationCancelled as exc:
        partial = _partial_result(0)
        if partial is not None:
            exc.partial_result = partial
        raise

    initial_best = _best_index(evaluations, evaluator)
    best_candidate = initial_candidates[:, initial_best].copy()
    best_evaluation = evaluations[initial_best]
    nfe_to_best = int(evaluator.nfe)

    for generation_index in range(max_generations):
        try:
            context.check_cancelled()
        except OptimizationCancelled as exc:
            partial = _partial_result(generation_index)
            if partial is not None:
                exc.partial_result = partial
            raise

        best_member_index = _best_index(evaluations, evaluator)
        best_position = positions[:, best_member_index]

        # Mutation: preserve the exact per-target random draw order and
        # sampling-without-replacement semantics of the legacy implementation.
        mutants = np.empty_like(positions)
        for target_index in range(population_size):
            others = indices[indices != target_index]
            if strategy == "rand/1/bin":
                r1, r2, r3 = rng.choice(
                    others, size=3, replace=False
                )
                mutants[:, target_index] = (
                    positions[:, r1]
                    + differential_weight
                    * (positions[:, r2] - positions[:, r3])
                )
            elif strategy == "best/1/bin":
                r1, r2 = rng.choice(
                    others, size=2, replace=False
                )
                mutants[:, target_index] = (
                    best_position
                    + differential_weight
                    * (positions[:, r1] - positions[:, r2])
                )
            else:  # current-to-best/1/bin
                r1, r2 = rng.choice(
                    others, size=2, replace=False
                )
                mutants[:, target_index] = (
                    positions[:, target_index]
                    + differential_weight
                    * (best_position - positions[:, target_index])
                    + differential_weight
                    * (positions[:, r1] - positions[:, r2])
                )

        # Binomial crossover: force at least one mutant gene per target.
        crossover_mask = rng.random(
            (n_variables, population_size)
        ) < crossover_rate
        crossover_mask[
            rng.integers(0, n_variables, size=population_size),
            indices,
        ] = True
        trials = np.where(crossover_mask, mutants, positions)

        # Legacy boundary handling redraws each out-of-range gene uniformly;
        # it does not clip the continuous position.
        out_of_bounds = (trials < 0.0) | (trials > n_diameters - 1)
        if out_of_bounds.any():
            trials[out_of_bounds] = rng.uniform(
                0.0,
                n_diameters - 1,
                size=int(out_of_bounds.sum()),
            )

        trial_candidates = _discretize(trials, n_diameters)
        try:
            trial_evaluations = evaluator.evaluate_population(trial_candidates)
        except OptimizationCancelled as exc:
            partial = _partial_result(generation_index)
            if partial is not None:
                exc.partial_result = partial
            raise

        # Survivor selection deliberately accepts ties: replace the target
        # unless the incumbent is strictly preferred to the trial.
        for target_index in range(population_size):
            if not evaluator.prefers(
                evaluations[target_index],
                trial_evaluations[target_index],
            ):
                positions[:, target_index] = trials[:, target_index]
                evaluations = (
                    evaluations[:target_index]
                    + (trial_evaluations[target_index],)
                    + evaluations[target_index + 1:]
                )

        generation_best_index = _best_index(evaluations, evaluator)
        generation_best_evaluation = evaluations[generation_best_index]
        if evaluator.prefers(generation_best_evaluation, best_evaluation):
            best_candidate = _discretize(
                positions[:, generation_best_index:generation_best_index + 1],
                n_diameters,
            )[:, 0]
            best_evaluation = generation_best_evaluation
            nfe_to_best = int(evaluator.nfe)

        best_cost[generation_index] = float(best_evaluation.cost)
        best_violation[generation_index] = float(best_evaluation.violation)
        best_feasible[generation_index] = bool(best_evaluation.feasible)

        generation = generation_index + 1
        if (
            generation == 1
            or generation % progress_interval == 0
            or generation == max_generations
        ):
            try:
                context.report_progress(
                    generation=generation,
                    max_generations=max_generations,
                    metrics={
                        "best_cost": float(best_evaluation.cost),
                        "best_violation": float(best_evaluation.violation),
                        "feasible": bool(best_evaluation.feasible),
                        "nfe": int(evaluator.nfe),
                        "convergence": best_cost[:generation].tolist(),
                    },
                )
            except Exception:
                # Progress is observational and must not change DE semantics.
                pass

    return AlgorithmResult(
        best_candidate=best_candidate,
        best_evaluation=best_evaluation,
        convergence=ConvergenceHistory(
            best_cost=best_cost,
            best_violation=best_violation,
            best_feasible=best_feasible,
        ),
        diagnostics={
            "algorithm_specific": {
                "nfe_to_best": int(nfe_to_best),
            }
        },
    )


ALGORITHM_META = {
    "api_version": 2,
    "short_id": "DE",
    "display_name": "DE",
    "category": "Differential Evolution",
    "paper_faithful": False,
    "description": (
        "Standard differential evolution with three mutation strategies, "
        "binomial crossover, redraw boundary handling, and the configured "
        "constraint comparison policy."
    ),
    "references": [
        "Storn, R., and Price, K. (1995). Differential Evolution - "
        "A Simple and Efficient Adaptive Scheme for Global Optimization "
        "over Continuous Space. Technical Report TR-95-012, ICSI, Berkeley, CA.",
        "Suribabu (2010) informed parameter guidance (F=0.5, CR=0.3).",
    ],
    "notes": (
        "NOT a faithful reproduction of Suribabu (2010). Uses the Host "
        "constraint policy rather than the paper's fixed penalty; redraw "
        "boundary handling rather than clipping; and supports three "
        "mutation strategies. Restart-on-stagnation is not used."
    ),
    "constraint_policy": "deb_prefers",
    "params": [
        {
            "key": "de_f",
            "name": "F",
            "display_name": "Differential weight (F)",
            "type": "float",
            "default": 0.5,
            "min": 0.0,
            "max": 2.0,
            "maps_to": "DE.F",
            "description": (
                "Scale applied to the differential vector in mutation."
            ),
        },
        {
            "key": "de_cr",
            "name": "CR",
            "display_name": "Crossover rate (CR)",
            "type": "float",
            "default": 0.3,
            "min": 0.0,
            "max": 1.0,
            "maps_to": "DE.CR",
            "description": (
                "Probability that each gene is taken from the mutant."
            ),
        },
        {
            "key": "de_strategy",
            "name": "Strategy",
            "display_name": "Mutation strategy",
            "type": "choice",
            "default": "rand/1/bin",
            "choices": [
                "rand/1/bin",
                "best/1/bin",
                "current-to-best/1/bin",
            ],
            "maps_to": "DE.Strategy",
            "description": "Differential Evolution mutation scheme.",
        },
    ],
}
