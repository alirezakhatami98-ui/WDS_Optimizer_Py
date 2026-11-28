"""Internal evaluation primitives for Algorithm Plugin API v2."""

from __future__ import annotations

import numpy as np

from .models import EvaluationResult, OptimizationProblem


_FIXED_PENALTY = 1e9

_SUPPORTED_POLICIES = frozenset({
    "deb_prefers",
    "fixed_penalty_prefers",
    "simple_cost_only_prefers",
})


def _validate_problem(problem: OptimizationProblem) -> None:
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem.")


def _validate_integer_array(
    values,
    *,
    ndim: int,
    name: str,
) -> np.ndarray:
    """Validate dimensionality and integer dtype without coercion."""

    array = np.asarray(values)

    if array.ndim != ndim:
        raise ValueError(
            f"{name} must be a {ndim}-dimensional array."
        )

    if array.dtype.kind not in ("i", "u"):
        raise TypeError(
            f"{name} must contain integers; "
            "boolean and floating-point values are not accepted."
        )

    return array


def _validate_candidate(
    candidate,
    problem: OptimizationProblem,
) -> np.ndarray:
    """Validate and return an independent candidate copy."""

    _validate_problem(problem)

    array = _validate_integer_array(
        candidate,
        ndim=1,
        name="candidate",
    )

    if array.size != problem.n_variable_pipes:
        raise ValueError(
            f"candidate must contain exactly "
            f"{problem.n_variable_pipes} genes; "
            f"got {array.size}."
        )

    if np.any(array < 0) or np.any(
        array >= problem.n_diameters
    ):
        raise ValueError(
            f"Candidate indices must be in "
            f"[0, {problem.n_diameters})."
        )

    return np.array(array, dtype=np.int64, copy=True)


def _validate_population(
    population,
    problem: OptimizationProblem,
) -> np.ndarray:
    """Validate the complete population before any evaluation begins.

    Expected shape: [NVar, NPopulation].
    """

    _validate_problem(problem)

    array = _validate_integer_array(
        population,
        ndim=2,
        name="population",
    )

    expected_nvar = problem.n_variable_pipes

    if array.shape[0] != expected_nvar:
        raise ValueError(
            f"Population must have {expected_nvar} rows; "
            f"got {array.shape[0]}."
        )

    if array.shape[1] < 1:
        raise ValueError(
            "Population must contain at least one candidate."
        )

    if np.any(array < 0) or np.any(
        array >= problem.n_diameters
    ):
        raise ValueError(
            f"All population indices must be in "
            f"[0, {problem.n_diameters})."
        )

    return np.array(array, dtype=np.int64, copy=True)


def _validate_constraint_policy(policy: str) -> str:
    if not isinstance(policy, str):
        raise TypeError("constraint_policy must be a string.")

    if policy not in _SUPPORTED_POLICIES:
        raise ValueError(
            f"Unknown constraint policy {policy!r}. "
            f"Supported policies: {sorted(_SUPPORTED_POLICIES)}"
        )

    return policy


def _prefers(
    result_a: EvaluationResult,
    result_b: EvaluationResult,
    policy: str,
) -> bool:
    """Return True when result_a is strictly preferred to result_b."""

    if not isinstance(result_a, EvaluationResult):
        raise TypeError("result_a must be an EvaluationResult.")

    if not isinstance(result_b, EvaluationResult):
        raise TypeError("result_b must be an EvaluationResult.")

    policy = _validate_constraint_policy(policy)

    if policy == "deb_prefers":
        if result_a.feasible != result_b.feasible:
            return bool(result_a.feasible)

        if result_a.feasible:
            return result_a.cost < result_b.cost

        return result_a.violation < result_b.violation

    if policy == "fixed_penalty_prefers":
        effective_a = (
            result_a.cost
            if result_a.feasible
            else result_a.cost + _FIXED_PENALTY
        )
        effective_b = (
            result_b.cost
            if result_b.feasible
            else result_b.cost + _FIXED_PENALTY
        )

        return effective_a < effective_b

    # simple_cost_only_prefers
    return result_a.cost < result_b.cost