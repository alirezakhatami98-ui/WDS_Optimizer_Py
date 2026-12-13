"""Standard execution runner for Algorithm Plugin API v2."""

from __future__ import annotations

import time
from collections.abc import Callable
from numbers import Integral
from typing import Any, Protocol

import numpy as np

from .context import AlgorithmContext
from .models import (
    AlgorithmConfig,
    AlgorithmResult,
    EvaluationResult,
    OptimizationProblem,
)


class EvaluatorProtocol(Protocol):
    """Minimal evaluator interface consumed by the API v2 runner.

    Both the Host Evaluator and the Worker-side Remote Evaluator implement
    this structural contract. Keeping it here avoids importing either
    implementation into the runner at runtime.
    """

    @property
    def problem(self) -> OptimizationProblem: ...

    @property
    def nfe(self) -> int: ...

    @property
    def n_sim(self) -> int: ...

    def close(self) -> None: ...


def _validate_callable(value: Any, name: str) -> None:
    if not callable(value):
        raise TypeError(f"{name} must be callable.")


def _validate_optional_callable(value: Any, name: str) -> None:
    if value is not None and not callable(value):
        raise TypeError(f"{name} must be callable or None.")


def _validate_evaluator(evaluator: Any) -> None:
    """Validate the minimum interface required by the runner."""

    if not isinstance(evaluator.problem, OptimizationProblem):
        raise TypeError(
            "Evaluator must expose an OptimizationProblem."
        )

    for name in ("nfe", "n_sim"):
        value = getattr(evaluator, name, None)

        if (
            isinstance(value, (bool, np.bool_))
            or not isinstance(value, Integral)
        ):
            raise TypeError(
                f"Evaluator.{name} must be a non-negative integer."
            )

        if value < 0:
            raise ValueError(
                f"Evaluator.{name} cannot be negative."
            )

    if not callable(getattr(evaluator, "close", None)):
        raise TypeError("Evaluator must provide a callable close().")


def _validate_result(
    result: Any,
    problem: OptimizationProblem,
) -> AlgorithmResult:
    """Validate an algorithm result against the active problem."""

    if not isinstance(result, AlgorithmResult):
        raise TypeError(
            "Algorithm entrypoint must return an AlgorithmResult."
        )

    if (result.best_candidate is None) != (
        result.best_evaluation is None
    ):
        raise ValueError(
            "best_candidate and best_evaluation must either "
            "both be present or both be None."
        )

    if result.best_candidate is not None:
        candidate = result.best_candidate

        if candidate.ndim != 1:
            raise ValueError(
                "best_candidate must be one-dimensional."
            )

        if candidate.size != problem.n_variable_pipes:
            raise ValueError(
                "best_candidate must contain exactly "
                f"{problem.n_variable_pipes} genes; "
                f"got {candidate.size}."
            )

        if np.any(candidate < 0) or np.any(
            candidate >= problem.n_diameters
        ):
            raise ValueError(
                "best_candidate contains a diameter index "
                f"outside [0, {problem.n_diameters})."
            )

        if not isinstance(result.best_evaluation, EvaluationResult):
            raise TypeError(
                "best_evaluation must be an EvaluationResult."
            )

    return result


def run_algorithm(
    algorithm: Callable[..., AlgorithmResult],
    config: AlgorithmConfig,
    *,
    evaluator_factory: Callable[..., EvaluatorProtocol],
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    cancellation_check: Callable[[], bool] | None = None,
) -> AlgorithmResult:
    """Execute one API v2 algorithm and manage its Evaluator lifecycle.

    The runner creates a run-specific context and evaluator, invokes
    the algorithm, validates its result, and finalizes diagnostics.

    The evaluator is always closed after successful construction,
    including when execution, validation, or cancellation fails.
    """

    _validate_callable(algorithm, "algorithm")
    _validate_callable(evaluator_factory, "evaluator_factory")
    _validate_optional_callable(
        progress_callback,
        "progress_callback",
    )
    _validate_optional_callable(
        cancellation_check,
        "cancellation_check",
    )

    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig.")

    context = AlgorithmContext(
        rng=np.random.default_rng(config.seed),
        progress_callback=progress_callback,
        cancellation_check=cancellation_check,
    )

    evaluator = evaluator_factory(
        cancellation_check=context.check_cancelled,
    )

    try:
        _validate_evaluator(evaluator)

        # Do not start algorithm execution if cancellation was
        # already requested during evaluator construction.
        context.check_cancelled()

        start_time = time.perf_counter()

        result = algorithm(
            evaluator.problem,
            config,
            evaluator=evaluator,
            context=context,
        )

        runtime_seconds = time.perf_counter() - start_time

        result = _validate_result(result, evaluator.problem)

        # The runner owns execution diagnostics. Preserve the
        # algorithm-specific diagnostics supplied by the algorithm.
        result.diagnostics = {
            "nfe": int(evaluator.nfe),
            "n_sim": int(evaluator.n_sim),
            "runtime_seconds": float(runtime_seconds),
            "algorithm_specific": dict(
                result.diagnostics["algorithm_specific"]
            ),
        }

        return result

    finally:
        close = getattr(evaluator, "close", None)

        if callable(close):
            close()
