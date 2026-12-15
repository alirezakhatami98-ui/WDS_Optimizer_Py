"""Strict single-run SADE execution for the Phase 3 study.

Each invocation owns a fresh scenario problem, Fast EPANET solver and
candidate-evaluation cache. It deliberately bypasses run_experiment/get_solver
so a study run cannot inherit mutable state or silently fall back to WNTR.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import time
from numbers import Integral
from typing import Any, Callable, Mapping

import numpy as np

from ...algorithms.config import (
    AlgorithmConfig,
    ParallelConfig,
    RestartConfig,
    SADEConfig,
    build_algorithm_config,
)
from ...algorithms.registry import ALGORITHM_REGISTRY
from ...algorithms.sade import SADECancelled
from ...hydraulics.fast_solver import _validated_solver
from ...hydraulics.results import HydraulicResult
from ...optimization.constraints import INVALID_VIOLATION, check_constraints
from ...optimization.cost import calculate_cost_from_indices
from .construction import (
    ConstraintMargin,
    build_scenario_problem,
    calculate_constraint_margins,
)
from .schema import RunStatus


@dataclass(frozen=True)
class SingleRunResult:
    """In-memory result and hydraulic evidence for one network/scenario/seed."""

    status: RunStatus
    seed: int
    score: float | None = None
    position: np.ndarray | None = None
    feasible: bool | None = None
    optimizer_feasible: bool | None = None
    aggregate_violation: float | None = None
    execution_time_seconds: float = 0.0
    convergence: np.ndarray | None = None
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    hydraulic: HydraulicResult | None = None
    margins: Mapping[str, ConstraintMargin] | None = None
    backend: str = "fast_epanet"
    error_type: str | None = None
    error_message: str | None = None


def _validate_position(position: Any, problem: Mapping[str, Any]) -> np.ndarray:
    values = np.asarray(position, dtype=float)
    initial = np.asarray(problem["InitialD"], dtype=float)
    variable = np.asarray(problem["VariablePipes"], dtype=int)
    fixed = np.asarray(problem["FixedPipes"], dtype=int)
    candidates = np.asarray(problem["D"], dtype=float)

    if values.ndim != 1 or values.shape != initial.shape:
        raise ValueError("SADE must return a full one-dimensional pipe-diameter vector.")
    if not np.all(np.isfinite(values)):
        raise ValueError("SADE returned non-finite pipe diameters.")
    if not np.array_equal(values[fixed], initial[fixed]):
        raise ValueError("SADE changed one or more fixed-pipe diameters.")
    if variable.size:
        distances = np.abs(values[variable, None] - candidates[None, :])
        indices = np.argmin(distances, axis=1)
        if not np.allclose(values[variable], candidates[indices], rtol=0.0, atol=1e-12):
            raise ValueError("SADE returned a variable-pipe diameter outside the candidate set.")
    return values.copy()


def _recompute_cost(position: np.ndarray, problem: Mapping[str, Any]) -> float:
    variable = np.asarray(problem["VariablePipes"], dtype=int)
    candidates = np.asarray(problem["D"], dtype=float)
    if variable.size:
        distances = np.abs(position[variable, None] - candidates[None, :])
        indices = np.argmin(distances, axis=1)
    else:
        indices = np.empty(0, dtype=int)
    return calculate_cost_from_indices(
        indices, variable, problem["Cost"], problem["L"]
    )


def _result(
    *,
    status: RunStatus,
    seed: int,
    started: float,
    score: float | None = None,
    position: np.ndarray | None = None,
    feasible: bool | None = None,
    optimizer_feasible: bool | None = None,
    aggregate_violation: float | None = None,
    convergence: Any = None,
    diagnostics: Mapping[str, Any] | None = None,
    hydraulic: HydraulicResult | None = None,
    margins: Mapping[str, ConstraintMargin] | None = None,
    error: Exception | None = None,
) -> SingleRunResult:
    return SingleRunResult(
        status=status,
        seed=int(seed),
        score=None if score is None else float(score),
        position=None if position is None else np.asarray(position, dtype=float).copy(),
        feasible=feasible,
        optimizer_feasible=optimizer_feasible,
        aggregate_violation=aggregate_violation,
        execution_time_seconds=max(0.0, time.perf_counter() - started),
        convergence=None if convergence is None else np.asarray(convergence, dtype=float).copy(),
        diagnostics=dict(diagnostics or {}),
        hydraulic=hydraulic,
        margins=margins,
        error_type=None if error is None else type(error).__name__,
        error_message=None if error is None else str(error),
    )


def run_sade_once(
    baseline_problem: Mapping[str, Any],
    scenario_network: Any,
    seed: int,
    *,
    population_size: int,
    max_generations: int,
    sade_config: SADEConfig | None = None,
    progress_callback: Callable | None = None,
    cancel_callback: Callable | None = None,
) -> SingleRunResult:
    """Run one isolated SADE replicate and independently re-evaluate its best design.

    A completed but hydraulically infeasible run has status SUCCESS and
    feasible=False. An optimizer interruption with a usable best-so-far
    position has status PARTIAL. A failed startup or execution is retained
    as FAILED; cancellation without a best-so-far position is CANCELLED.
    """
    if isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0:
        raise ValueError("seed must be a non-negative integer.")
    if (
        isinstance(population_size, bool)
        or not isinstance(population_size, Integral)
        or population_size < 4
    ):
        raise ValueError("population_size must be an integer of at least four.")
    if (
        isinstance(max_generations, bool)
        or not isinstance(max_generations, Integral)
        or max_generations < 1
    ):
        raise ValueError("max_generations must be a positive integer.")

    started = time.perf_counter()
    solver = None
    meta: dict[str, Any] = {}
    if progress_callback is not None:
        # SADE reads this private flag to emit every generation only for
        # instrumented study runs; ordinary UI runs retain throttled updates.
        meta["progress_every_generation"] = True
    result_score = None
    position = None
    optimizer_feasible = None
    convergence = None
    hydraulic = None
    margins = None
    violation = None
    result_feasible = None
    try:
        if cancel_callback is not None and cancel_callback():
            return _result(
                status=RunStatus.CANCELLED, seed=seed, started=started
            )

        problem = build_scenario_problem(baseline_problem, scenario_network)
        # Do not use get_solver(): it intentionally catches startup failures
        # and silently switches to WNTR, which is forbidden for this study.
        solver = _validated_solver(problem)
        if solver is None or not callable(getattr(solver, "solve_result", None)):
            raise RuntimeError("Fast EPANET startup did not provide solve_result().")
        problem["_solver"] = solver

        config: AlgorithmConfig = build_algorithm_config(
            int(population_size), int(max_generations)
        )
        config.Seed = int(seed)
        config.Cache = {}
        config.SADE = replace(sade_config) if sade_config is not None else SADEConfig()
        config.Restart = RestartConfig(Enabled=False)
        config.Parallel = ParallelConfig(Enabled=False)
        config.constraint_policy = "deb_prefers"

        algorithm = ALGORITHM_REGISTRY["SADE"]["run"]
        status = RunStatus.SUCCESS
        try:
            score, raw_position, convergence, optimizer_feasible = algorithm(
                problem,
                config,
                progress_callback=progress_callback,
                cancel_callback=cancel_callback,
                meta=meta,
            )
        except SADECancelled as exc:
            if exc.partial is None:
                return _result(
                    status=RunStatus.CANCELLED,
                    seed=seed,
                    started=started,
                    diagnostics=meta,
                    error=exc,
                )
            score, raw_position, convergence, optimizer_feasible = exc.partial
            status = RunStatus.PARTIAL

        optimizer_feasible = bool(optimizer_feasible)
        position = _validate_position(raw_position, problem)
        recomputed_score = _recompute_cost(position, problem)
        result_score = recomputed_score
        if not np.isclose(float(score), recomputed_score, rtol=1e-10, atol=1e-8):
            raise ValueError(
                "Returned SADE objective does not match the independently "
                "recomputed pipe-sizing cost."
            )

        hydraulic = solver.solve_result(position)
        if not isinstance(hydraulic, HydraulicResult):
            raise TypeError("Fast EPANET solve_result() must return HydraulicResult.")

        if hydraulic.converged:
            if hydraulic.pressures is None or hydraulic.velocities is None:
                raise ValueError("Converged hydraulic result is missing pressure or velocity arrays.")
            if hydraulic.flows is None:
                raise ValueError("Fast EPANET result is missing signed pipe-flow arrays.")
            if len(hydraulic.pressures) != len(problem["junction_names"]):
                raise ValueError("Hydraulic pressure array is not aligned with junction IDs.")
            if len(hydraulic.velocities) != len(problem["pipe_names"]):
                raise ValueError("Hydraulic velocity array is not aligned with pipe IDs.")
            if len(hydraulic.flows) != len(problem["pipe_names"]):
                raise ValueError("Hydraulic flow array is not aligned with pipe IDs.")
            if not all(
                np.all(np.isfinite(values))
                for values in (
                    hydraulic.pressures, hydraulic.velocities, hydraulic.flows
                )
            ):
                raise ValueError("Converged Fast EPANET result contains non-finite hydraulic values.")
            violation, reevaluated_feasible = check_constraints(
                hydraulic.pressures,
                hydraulic.velocities,
                problem["Constraints"],
                True,
            )
            margins = calculate_constraint_margins(
                hydraulic.pressures,
                hydraulic.velocities,
                problem["Constraints"],
                problem["junction_names"],
                problem["pipe_names"],
            )
            result_feasible = bool(reevaluated_feasible)
            if bool(optimizer_feasible) != bool(reevaluated_feasible):
                raise ValueError(
                    "SADE feasibility differs from independent Fast EPANET "
                    "re-evaluation under the same scenario."
                )
        else:
            violation = INVALID_VIOLATION
            reevaluated_feasible = False
            result_feasible = False
            margins = None

        return _result(
            status=status,
            seed=seed,
            started=started,
            score=recomputed_score,
            position=position,
            feasible=bool(reevaluated_feasible),
            optimizer_feasible=bool(optimizer_feasible),
            aggregate_violation=float(violation),
            convergence=convergence,
            diagnostics=meta,
            hydraulic=hydraulic,
            margins=margins,
        )
    except Exception as exc:
        return _result(
            status=RunStatus.FAILED,
            seed=seed,
            started=started,
            score=result_score,
            position=position,
            feasible=result_feasible,
            optimizer_feasible=optimizer_feasible,
            aggregate_violation=violation,
            convergence=convergence,
            diagnostics=meta,
            hydraulic=hydraulic,
            margins=margins,
            error=exc,
        )
    finally:
        if solver is not None:
            try:
                solver.close()
            except Exception:
                # Preserve the primary run outcome; cleanup failures are
                # surfaced by solver-level tests and logging in later layers.
                pass



def evaluate_fixed_design_once(
    baseline_problem: Mapping[str, Any],
    scenario_network: Any,
    position: Any,
    seed: int,
    *,
    cancel_callback: Callable | None = None,
) -> SingleRunResult:
    """Evaluate one already-selected design on one isolated physical scenario.

    No optimizer is invoked. The same strict Fast EPANET initialization,
    final-response validation, margin calculation and cleanup rules as the
    optimized-run path are applied.
    """
    if isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0:
        raise ValueError("seed must be a non-negative integer.")

    started = time.perf_counter()
    solver = None
    validated_position = None
    hydraulic = None
    margins = None
    violation = None
    feasible = None
    score = None
    try:
        if cancel_callback is not None and cancel_callback():
            return _result(
                status=RunStatus.CANCELLED, seed=seed, started=started
            )

        problem = build_scenario_problem(baseline_problem, scenario_network)
        validated_position = _validate_position(position, problem)
        score = _recompute_cost(validated_position, problem)
        solver = _validated_solver(problem)
        if solver is None or not callable(getattr(solver, "solve_result", None)):
            raise RuntimeError("Fast EPANET startup did not provide solve_result().")
        problem["_solver"] = solver

        hydraulic = solver.solve_result(validated_position)
        if not isinstance(hydraulic, HydraulicResult):
            raise TypeError("Fast EPANET solve_result() must return HydraulicResult.")

        if hydraulic.converged:
            if hydraulic.pressures is None or hydraulic.velocities is None or hydraulic.flows is None:
                raise ValueError("Converged Fast EPANET result is missing hydraulic arrays.")
            if len(hydraulic.pressures) != len(problem["junction_names"]):
                raise ValueError("Hydraulic pressure array is not aligned with junction IDs.")
            if len(hydraulic.velocities) != len(problem["pipe_names"]):
                raise ValueError("Hydraulic velocity array is not aligned with pipe IDs.")
            if len(hydraulic.flows) != len(problem["pipe_names"]):
                raise ValueError("Hydraulic flow array is not aligned with pipe IDs.")
            if not all(
                np.all(np.isfinite(values))
                for values in (hydraulic.pressures, hydraulic.velocities, hydraulic.flows)
            ):
                raise ValueError("Converged Fast EPANET result contains non-finite hydraulic values.")
            violation, feasible = check_constraints(
                hydraulic.pressures, hydraulic.velocities,
                problem["Constraints"], True,
            )
            margins = calculate_constraint_margins(
                hydraulic.pressures, hydraulic.velocities,
                problem["Constraints"], problem["junction_names"],
                problem["pipe_names"],
            )
        else:
            violation, feasible = INVALID_VIOLATION, False

        return _result(
            status=RunStatus.SUCCESS,
            seed=seed,
            started=started,
            score=score,
            position=validated_position,
            feasible=bool(feasible),
            aggregate_violation=float(violation),
            hydraulic=hydraulic,
            margins=margins,
            diagnostics={"evaluation_type": "fixed_design"},
        )
    except Exception as exc:
        return _result(
            status=RunStatus.FAILED,
            seed=seed,
            started=started,
            score=score,
            position=validated_position,
            feasible=feasible,
            aggregate_violation=violation,
            hydraulic=hydraulic,
            margins=margins,
            diagnostics={"evaluation_type": "fixed_design"},
            error=exc,
        )
    finally:
        if solver is not None:
            try:
                solver.close()
            except Exception:
                pass
