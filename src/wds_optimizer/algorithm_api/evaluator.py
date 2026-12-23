"""Internal evaluation primitives for Algorithm Plugin API v2."""

from __future__ import annotations

import numpy as np

from .runtime import _EvaluationRuntime
from .comparison import prefers as _prefers
from .comparison import validate_constraint_policy as _validate_constraint_policy

from ..hydraulics.results import HydraulicResult
from ..optimization.cost import calculate_cost_from_indices
from ..optimization.constraints import check_constraints
from .models import EvaluationResult, OptimizationProblem, INVALID_VIOLATION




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


class Evaluator:
    """Per-run evaluation coordinator.

    The Evaluator owns one private runtime after successful construction.
    It also owns a cache and evaluation counters that are never shared
    with another Evaluator or Run.
    """

    __slots__ = (
        "_problem",
        "_runtime",
        "_constraint_policy",
        "_cancellation_check",
        "_cache",
        "_result_cache",
        "_nfe",
        "_n_sim",
        "_closed",
    )

    def __init__(
        self,
        problem: OptimizationProblem,
        runtime: _EvaluationRuntime,
        *,
        constraint_policy: str = "deb_prefers",
        cancellation_check=None,
        result_cache=None,
    ) -> None:
        _validate_problem(problem)

        if not isinstance(runtime, _EvaluationRuntime):
            raise TypeError(
                "runtime must be an _EvaluationRuntime."
            )

        runtime._ensure_open()
        constraint_policy = _validate_constraint_policy(
            constraint_policy
        )

        # Verify that the public problem and private runtime describe
        # the same network in the same pipe order.
        if problem.pipe_names != runtime.pipe_names:
            raise ValueError(
                "Problem and runtime pipe names or ordering do not match."
            )

        if problem.junction_names != runtime.junction_names:
            raise ValueError(
                "Problem and runtime junction names do not match."
            )

        if not np.array_equal(problem.diameters, runtime.diameters):
            raise ValueError(
                "Problem and runtime candidate diameters do not match."
            )

        expected_variable_indices = np.array(
            [
                index
                for index, pipe in enumerate(problem.pipes)
                if pipe.is_variable
            ],
            dtype=np.int64,
        )
        expected_fixed_indices = np.array(
            [
                index
                for index, pipe in enumerate(problem.pipes)
                if not pipe.is_variable
            ],
            dtype=np.int64,
        )

        if not np.array_equal(
            expected_variable_indices,
            runtime.variable_pipe_indices,
        ):
            raise ValueError(
                "Problem and runtime variable-pipe definitions do not match."
            )

        if not np.array_equal(
            expected_fixed_indices,
            runtime.fixed_pipe_indices,
        ):
            raise ValueError(
                "Problem and runtime fixed-pipe definitions do not match."
            )

        for index, pipe in enumerate(problem.pipes):
            if pipe.initial_diameter is not None:
                if not np.isclose(
                    pipe.initial_diameter,
                    runtime.initial_diameters[index],
                    rtol=0.0,
                    atol=0.0,
                ):
                    raise ValueError(
                        "Problem and runtime initial diameters do not match."
                    )

        # Ownership is transferred only after all validation succeeds.
        runtime._claim()
        self._problem = problem
        self._runtime = runtime
        self._constraint_policy = constraint_policy
        self._cancellation_check = cancellation_check
        if result_cache is not None and not isinstance(result_cache, dict):
            raise TypeError("result_cache must be a dict or None.")
        self._result_cache = result_cache
        self._cache = {}
        self._nfe = 0
        self._n_sim = 0
        self._closed = False

    @property
    def problem(self) -> OptimizationProblem:
        """Return the public, immutable optimization problem."""
        self._ensure_open()
        return self._problem

    @property
    def constraint_policy(self) -> str:
        self._ensure_open()
        return self._constraint_policy

    @property
    def nfe(self) -> int:
        """Number of candidate evaluations performed by this Evaluator."""
        return self._nfe

    @property
    def n_sim(self) -> int:
        """Number of hydraulic simulations performed by this Evaluator."""
        return self._n_sim

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("Evaluator is closed.")

    def _check_cancelled(self) -> None:
        if self._cancellation_check is not None:
            self._cancellation_check()

    def evaluate(self, candidate, *, return_hydraulics=False):
        """Evaluate one candidate and cache its raw hydraulic result."""
        self._ensure_open()

        if not isinstance(return_hydraulics, bool):
            raise TypeError("return_hydraulics must be a bool.")

        candidate = _validate_candidate(candidate, self._problem)
        cache_key = tuple(int(index) for index in candidate)

        # Every valid evaluation request counts, including cache hits.
        self._nfe += 1

        # The legacy optimizer cache stores scalar evaluation triples,
        # not hydraulic states.  It can therefore serve synthetic,
        # precomputed, or otherwise network-free runs without constructing
        # a WNTR backend.  Cache keys are the same integer-gene tuples used
        # by the legacy evaluator.
        if (
            self._result_cache is not None
            and not return_hydraulics
            and cache_key in self._result_cache
        ):
            cached = self._result_cache[cache_key]
            if not isinstance(cached, (tuple, list)) or len(cached) != 3:
                raise ValueError(
                    "Cached evaluation entries must be "
                    "(cost, violation, feasible) triples."
                )
            cost, violation, feasible = cached
            return EvaluationResult(
                cost=float(cost),
                violation=float(violation),
                feasible=bool(feasible),
                converged=True,
            )

        hydraulic_result = self._cache.get(cache_key)

        if hydraulic_result is None:
            full_diameters = self._runtime.initial_diameters.copy()
            full_diameters[self._runtime.variable_pipe_indices] = (
                self._runtime.diameters[candidate]
            )

            # Backend construction may perform startup validation.
            # It must not count as a candidate hydraulic simulation.
            backend = self._runtime.backend

            self._n_sim += 1
            hydraulic_result = backend.solve(full_diameters)

            if not isinstance(hydraulic_result, HydraulicResult):
                raise TypeError(
                    "Hydraulic backend must return a HydraulicResult."
                )

        if hydraulic_result.converged:
            cost = calculate_cost_from_indices(
                candidate,
                self._runtime.variable_pipe_indices,
                self._runtime.unit_costs,
                self._runtime.pipe_lengths,
            )
        else:
            cost = float("inf")

        violation, feasible = check_constraints(
            hydraulic_result.pressures,
            hydraulic_result.velocities,
            self._runtime.constraints,
            Converged=hydraulic_result.converged,
        )

        if not hydraulic_result.converged:
            result = EvaluationResult(
                cost=float("inf"),
                violation=INVALID_VIOLATION,
                feasible=False,
                converged=False,
            )
        else:
            result = EvaluationResult(
                cost=cost,
                violation=violation,
                feasible=feasible,
                converged=True,
                pressures=(
                    hydraulic_result.pressures
                    if return_hydraulics
                    else None
                ),
                velocities=(
                    hydraulic_result.velocities
                    if return_hydraulics
                    else None
                ),
            )

        # Cache only after the complete evaluation succeeds.
        # Unexpected exceptions must not leave a cache entry.
        if cache_key not in self._cache:
            self._cache[cache_key] = hydraulic_result
        if self._result_cache is not None and not return_hydraulics:
            self._result_cache[cache_key] = (
                float(result.cost),
                float(result.violation),
                bool(result.feasible),
            )

        return result

    def evaluate_population(self, population) -> tuple[EvaluationResult, ...]:
        """Evaluate a complete population in input-column order.

        Expected population shape: [NVar, NPopulation].

        The entire population is validated before any candidate is
        evaluated. Cancellation raises immediately and never returns
        a partially evaluated population.
        """
        self._ensure_open()

        population = _validate_population(
            population,
            self._problem,
        )

        # Check cancellation before starting the population.
        self._check_cancelled()

        results = []

        for index in range(population.shape[1]):
            results.append(
                self.evaluate(population[:, index])
            )

            # Check cancellation between candidates, not after
            # the final candidate.
            if index < population.shape[1] - 1:
                self._check_cancelled()

        return tuple(results)

    def prefers(
        self,
        result_a: EvaluationResult,
        result_b: EvaluationResult,
    ) -> bool:
        """Compare two public evaluations using this run's policy."""
        self._ensure_open()
        return _prefers(result_a, result_b, self._constraint_policy)

    def close(self) -> None:
        """Close this Evaluator and release its per-run resources."""
        if self._closed:
            return

        self._cache.clear()
        self._runtime.close()
        self._closed = True

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
