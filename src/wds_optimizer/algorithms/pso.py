"""Discrete particle swarm optimization implemented through Algorithm API v2."""

from __future__ import annotations

import numpy as np

from ..algorithm_api.context import AlgorithmContext, OptimizationCancelled
from ..algorithm_api.models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    OptimizationProblem,
)


class PSOCancelled(Exception):
    """Backward-compatible legacy PSO cancellation exception."""

    def __init__(self, message="PSO execution was cancelled by the user.",
                 partial=None):
        super().__init__(message)
        self.partial = partial


def run_pso(
    problem: OptimizationProblem,
    config: AlgorithmConfig,
    *,
    evaluator,
    context: AlgorithmContext,
) -> AlgorithmResult:
    """Run global-best discrete PSO using the Host-owned Evaluator.

    Particle positions and velocities remain continuous; positions are
    rounded to the nearest available diameter index only for evaluation.
    Restart-on-stagnation is intentionally not part of this algorithm.
    """
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem.")
    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig.")
    if not isinstance(context, AlgorithmContext):
        raise TypeError("context must be an AlgorithmContext.")

    params = config.params
    inertia = float(params["pso_w"])
    cognitive = float(params["pso_c1"])
    social = float(params["pso_c2"])

    population_size = config.population_size
    max_generations = config.max_generations
    n_variables = problem.n_variable_pipes
    n_diameters = problem.n_diameters
    rng = context.rng

    positions = rng.integers(
        0, n_diameters, size=(n_variables, population_size)
    ).astype(float)
    velocities = np.zeros((n_variables, population_size), dtype=float)

    personal_positions = positions.copy()
    personal_evaluations = [None] * population_size
    global_position = None
    global_evaluation = None
    nfe_to_best = 0

    best_cost = np.full(max_generations, np.inf, dtype=float)
    best_violation = np.full(max_generations, 1e8, dtype=float)
    best_feasible = np.zeros(max_generations, dtype=bool)
    progress_interval = max(1, max_generations // 50)

    def _partial_result(completed: int):
        if global_position is None or global_evaluation is None:
            return None
        return AlgorithmResult(
            best_candidate=global_position.copy(),
            best_evaluation=global_evaluation,
            convergence=ConvergenceHistory(
                best_cost=best_cost[:completed],
                best_violation=best_violation[:completed],
                best_feasible=best_feasible[:completed],
            ),
            diagnostics={
                "algorithm_specific": {
                    "nfe_to_best": int(nfe_to_best),
                }
            },
        )

    for generation_index in range(max_generations):
        try:
            context.check_cancelled()
            discrete_positions = np.clip(
                np.floor(positions + 0.5).astype(np.int64),
                0,
                n_diameters - 1,
            )
            evaluations = evaluator.evaluate_population(discrete_positions)
        except OptimizationCancelled as exc:
            partial = _partial_result(generation_index)
            if partial is not None:
                exc.partial_result = partial
            raise

        for particle_index, evaluation in enumerate(evaluations):
            personal = personal_evaluations[particle_index]
            if personal is None or evaluator.prefers(evaluation, personal):
                personal_evaluations[particle_index] = evaluation
                personal_positions[:, particle_index] = (
                    discrete_positions[:, particle_index]
                )

            if (
                global_evaluation is None
                or evaluator.prefers(evaluation, global_evaluation)
            ):
                global_evaluation = evaluation
                global_position = discrete_positions[
                    :, particle_index
                ].copy()
                nfe_to_best = int(evaluator.nfe)

        best_cost[generation_index] = float(global_evaluation.cost)
        best_violation[generation_index] = float(
            global_evaluation.violation
        )
        best_feasible[generation_index] = bool(
            global_evaluation.feasible
        )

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
                        "best_cost": float(global_evaluation.cost),
                        "best_violation": float(global_evaluation.violation),
                        "feasible": bool(global_evaluation.feasible),
                        "nfe": int(evaluator.nfe),
                        "convergence": best_cost[:generation].tolist(),
                    },
                )
            except Exception:
                # Progress reporting must not alter optimization semantics.
                pass

        # Preserve the legacy PSO update order, including the final
        # velocity/position update (which is not evaluated).
        for particle_index in range(population_size):
            r1 = rng.random(n_variables)
            r2 = rng.random(n_variables)
            velocities[:, particle_index] = (
                inertia * velocities[:, particle_index]
                + cognitive * r1 * (
                    personal_positions[:, particle_index]
                    - positions[:, particle_index]
                )
                + social * (
                    r2 * (
                        global_position - positions[:, particle_index]
                    )
                )
            )
            positions[:, particle_index] += velocities[:, particle_index]

    return AlgorithmResult(
        best_candidate=global_position,
        best_evaluation=global_evaluation,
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
    "short_id": "PSO",
    "display_name": "PSO",
    "category": "Particle Swarm Optimization",
    "paper_faithful": False,
    "description": (
        "Discrete global-best particle swarm optimization with constant "
        "inertia weight, cognitive/social coefficients, and no velocity "
        "clamping."
    ),
    "references": [
        "Kennedy, J., and Eberhart, R. (1995). Particle swarm "
        "optimization. Proceedings of ICNN'95, Perth.",
        "Suribabu & Neelakantan (2006) informed parameter guidance; "
        "see docs/algorithms.md.",
    ],
    "notes": (
        "NOT a faithful reproduction of Suribabu & Neelakantan (2006), "
        "which uses decreasing inertia weight and velocity clamping. "
        "Restart-on-stagnation is not used."
    ),
    "constraint_policy": "deb_prefers",
    "params": [
        {
            "key": "pso_w",
            "name": "w",
            "display_name": "Inertia weight (w)",
            "type": "float",
            "default": 0.7,
            "min": 0.0,
            "max": 2.0,
            "maps_to": "PSO.w",
            "description": "Momentum coefficient.",
        },
        {
            "key": "pso_c1",
            "name": "c1",
            "display_name": "Cognitive coefficient (c1)",
            "type": "float",
            "default": 1.5,
            "min": 0.0,
            "max": 3.0,
            "maps_to": "PSO.c1",
            "description": "Pull toward each particle's personal best.",
        },
        {
            "key": "pso_c2",
            "name": "c2",
            "display_name": "Social coefficient (c2)",
            "type": "float",
            "default": 1.5,
            "min": 0.0,
            "max": 3.0,
            "maps_to": "PSO.c2",
            "description": "Pull toward the swarm's global best.",
        },
    ],
}
