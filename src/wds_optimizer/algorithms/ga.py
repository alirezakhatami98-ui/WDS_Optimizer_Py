"""Genetic algorithm implemented against the public Algorithm API v2."""

from __future__ import annotations

import numpy as np

from ..algorithm_api.context import AlgorithmContext, OptimizationCancelled
class GACancelled(Exception):
    """Backward-compatible legacy GA cancellation exception.

    API v2 algorithms use AlgorithmContext and raise OptimizationCancelled.
    This exception remains available for legacy callers and integrations
    that still import the historical GA cancellation type.
    """

    def __init__(self, message="GA execution was cancelled by the user.",
                 partial=None):
        super().__init__(message)
        self.partial = partial


from ..algorithm_api.models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    EvaluationResult,
    OptimizationProblem,
)


def _selection_tournament(evaluations, n, tournament_size, rng, evaluator):
    """Select population indices using the active evaluator policy."""
    chosen = np.empty(n, dtype=np.int64)
    for index in range(n):
        contestants = rng.integers(0, len(evaluations), size=tournament_size)
        best = int(contestants[0])
        for candidate in contestants[1:]:
            candidate = int(candidate)
            if evaluator.prefers(evaluations[candidate], evaluations[best]):
                best = candidate
        chosen[index] = best
    return chosen


def selection_roulette(fitness, n_select, rng):
    """Standard roulette-wheel selection with replacement."""
    total = float(np.sum(fitness))
    if not np.isfinite(total) or total <= 0:
        return rng.integers(0, len(fitness), size=n_select)
    probabilities = fitness / total
    cumulative = np.cumsum(probabilities)
    draws = rng.random(n_select)
    return np.clip(
        np.searchsorted(cumulative, draws, side="left"),
        0,
        len(cumulative) - 1,
    )


def _calculate_fitness(evaluations):
    """Preserve the historical Deb-shaped roulette fitness."""
    costs = np.asarray([item.cost for item in evaluations], dtype=float)
    violations = np.asarray(
        [item.violation for item in evaluations], dtype=float
    )
    scale = np.where(
        violations == 0.0,
        1.0,
        1.0 / (1.0 + violations),
    )
    fitness = scale / np.maximum(costs, 1e-9)
    fitness[~np.isfinite(fitness)] = 0.0
    return fitness


def _best_index(evaluations, evaluator):
    best = 0
    for index in range(1, len(evaluations)):
        if evaluator.prefers(evaluations[index], evaluations[best]):
            best = index
    return best


def run_ga(
    problem: OptimizationProblem,
    config: AlgorithmConfig,
    *,
    evaluator,
    context: AlgorithmContext,
) -> AlgorithmResult:
    """Run the integer-coded genetic algorithm through API v2.

    All hydraulic evaluation and candidate comparison are delegated to
    the Host-owned Evaluator. Randomness, progress, and cancellation are
    supplied by AlgorithmContext.
    """
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem.")
    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig.")
    if not isinstance(context, AlgorithmContext):
        raise TypeError("context must be an AlgorithmContext.")

    params = config.params
    population_size = config.population_size
    max_generations = config.max_generations
    n_variables = problem.n_variable_pipes
    n_diameters = problem.n_diameters

    crossover_probability = float(params["ga_pc"])
    mutation_probability = float(params["ga_pm"])
    selection = params["ga_sel"]
    tournament_size = int(params["ga_tournament_size"])

    crossover_pair_opportunities = 0
    crossover_events = 0
    mutation_gene_trials = 0
    mutation_gene_selected = 0
    mutation_gene_applied = 0
    mutation_gene_changed = 0
    generations_completed = 0

    def diagnostics_snapshot():
        return {
            "algorithm_specific": {
                "nfe_to_best": int(nfe_to_best),
                "effective_parameters": {
                    "ga_pc": crossover_probability,
                    "ga_pm": mutation_probability,
                    "ga_sel": selection,
                    "ga_tournament_size": tournament_size,
                    "population_size": int(population_size),
                    "max_generations": int(max_generations),
                    "n_variables": int(n_variables),
                    "n_diameters": int(n_diameters),
                },
                "run_seed": int(config.seed),
                "generations_completed": int(generations_completed),
                "crossover_pair_opportunities": int(crossover_pair_opportunities),
                "crossover_events": int(crossover_events),
                "mutation_gene_trials": int(mutation_gene_trials),
                "mutation_gene_selected": int(mutation_gene_selected),
                "mutation_gene_applied": int(mutation_gene_applied),
                "mutation_gene_changed": int(mutation_gene_changed),
            }
        }

    if selection not in ("tournament", "roulette"):
        raise ValueError("ga_sel must be 'tournament' or 'roulette'.")
    if tournament_size < 2:
        raise ValueError("ga_tournament_size must be at least 2.")

    rng = context.rng
    population = rng.integers(
        0, n_diameters, size=(n_variables, population_size),
        dtype=np.int64,
    )
    evaluations = evaluator.evaluate_population(population)

    best_candidate = None
    best_evaluation = None
    nfe_to_best = 0

    best_cost = np.full(max_generations, np.inf, dtype=float)
    best_violation = np.full(max_generations, 1e8, dtype=float)
    best_feasible = np.zeros(max_generations, dtype=bool)

    progress_interval = max(1, max_generations // 50)

    for generation_index in range(max_generations):
        try:
            context.check_cancelled()
        except OptimizationCancelled as exc:
            if best_evaluation is not None:
                completed = generation_index
                exc.partial_result = AlgorithmResult(
                    best_candidate=best_candidate,
                    best_evaluation=best_evaluation,
                    convergence=ConvergenceHistory(
                        best_cost=best_cost[:completed],
                        best_violation=best_violation[:completed],
                        best_feasible=best_feasible[:completed],
                    ),
                    diagnostics=diagnostics_snapshot(),
                )
            raise

        if selection == "tournament":
            selected = _selection_tournament(
                evaluations,
                population_size,
                tournament_size,
                rng,
                evaluator,
            )
        else:
            selected = selection_roulette(
                _calculate_fitness(evaluations),
                population_size,
                rng,
            )

        mating_pool = population[:, selected].copy()
        offspring = mating_pool.copy()

        # Single-point crossover on pairs.
        if n_variables > 1:
            crossover_pair_opportunities += population_size // 2
        for index in range(0, population_size - 1, 2):
            if (
                n_variables > 1
                and rng.random() < crossover_probability
            ):
                crossover_events += 1
                crossover_point = int(rng.integers(1, n_variables))
                left = mating_pool[:, index].copy()
                right = mating_pool[:, index + 1].copy()
                offspring[:crossover_point, index] = left[:crossover_point]
                offspring[crossover_point:, index] = right[crossover_point:]
                offspring[:crossover_point, index + 1] = right[:crossover_point]
                offspring[crossover_point:, index + 1] = left[crossover_point:]

        # Uniform-reset mutation. Counters reuse the random draws already
        # required by the algorithm and do not alter its random sequence.
        mutation_mask = rng.random(offspring.shape) < mutation_probability
        mutation_count = int(np.count_nonzero(mutation_mask))
        mutation_gene_trials += int(offspring.size)
        mutation_gene_selected += mutation_count
        if mutation_count:
            mutation_positions = np.argwhere(mutation_mask)
            mutation_values = rng.integers(0, n_diameters, size=mutation_count)
            previous_values = offspring[mutation_mask].copy()
            offspring[mutation_mask] = mutation_values
            effective_mutations = (
                mutation_positions[:, 1] != 0
                if best_candidate is not None
                else np.ones(mutation_count, dtype=bool)
            )
            mutation_gene_applied += int(np.count_nonzero(effective_mutations))
            mutation_gene_changed += int(np.count_nonzero(
                (mutation_values != previous_values) & effective_mutations
            ))

        # Preserve the global incumbent after the first completed generation.
        if best_candidate is not None:
            offspring[:, 0] = best_candidate

        population = offspring
        evaluations = evaluator.evaluate_population(population)

        generation_best_index = _best_index(evaluations, evaluator)
        generation_best_evaluation = evaluations[generation_best_index]
        if (
            best_evaluation is None
            or evaluator.prefers(
                generation_best_evaluation, best_evaluation
            )
        ):
            best_candidate = population[:, generation_best_index].copy()
            best_evaluation = generation_best_evaluation
            nfe_to_best = int(evaluator.nfe)

        best_cost[generation_index] = float(best_evaluation.cost)
        best_violation[generation_index] = float(best_evaluation.violation)
        best_feasible[generation_index] = bool(best_evaluation.feasible)
        generations_completed += 1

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
                # Progress reporting is observational and must not alter
                # optimization semantics.
                pass

    return AlgorithmResult(
        best_candidate=best_candidate,
        best_evaluation=best_evaluation,
        convergence=ConvergenceHistory(
            best_cost=best_cost,
            best_violation=best_violation,
            best_feasible=best_feasible,
        ),
        diagnostics=diagnostics_snapshot(),
    )


ALGORITHM_META = {
    "api_version": 2,
    "short_id": "GA",
    "display_name": "GA",
    "category": "Genetic Algorithm",
    "paper_faithful": False,
    "description": (
        "Integer-coded genetic algorithm with tournament or roulette "
        "selection, one-point crossover, uniform-reset mutation, and "
        "one elite individual."
    ),
    "references": [
        "Holland, J. H. (1975). Adaptation in Natural and Artificial "
        "Systems. University of Michigan Press.",
        "Goldberg, D. E. (1989). Genetic Algorithms in Search, "
        "Optimization and Machine Learning. Addison-Wesley.",
        "Simpson, Dandy & Murphy (1994) is the closest published "
        "Simple-GA benchmark reference; see docs/algorithms.md.",
    ],
    "constraint_policy": "deb_prefers",
    "params": [
        {
            "key": "ga_pc",
            "name": "Pc",
            "display_name": "Crossover probability (Pc)",
            "type": "float",
            "default": 0.8,
            "min": 0.0,
            "max": 1.0,
            "maps_to": "GA.Pc",
            "description": "Probability that a mating pair undergoes crossover.",
        },
        {
            "key": "ga_pm",
            "name": "Pm",
            "display_name": "Mutation probability (Pm)",
            "type": "float",
            "default": 0.03,
            "min": 0.0,
            "max": 1.0,
            "maps_to": "GA.Pm",
            "description": "Per-gene probability of resetting to a random diameter index.",
        },
        {
            "key": "ga_sel",
            "name": "Selection",
            "display_name": "Selection scheme",
            "type": "choice",
            "default": "tournament",
            "choices": ["tournament", "roulette"],
            "maps_to": "GA.Selection",
            "description": "Parent selection operator.",
        },
        {
            "key": "ga_tournament_size",
            "name": "TournamentSize",
            "display_name": "Tournament size",
            "type": "int",
            "default": 3,
            "min": 2,
            "max": 20,
            "maps_to": "GA.TournamentSize",
            "description": "Number of candidates competing in each tournament.",
        },
    ],
}
