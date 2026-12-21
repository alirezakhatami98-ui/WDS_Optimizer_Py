"""Public surface of Algorithm Plugin API v2."""

from .context import AlgorithmContext, OptimizationCancelled
from .metadata import API_VERSION, validate_algorithm_metadata
from .models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)

__all__ = [
    "API_VERSION",
    "AlgorithmConfig",
    "AlgorithmContext",
    "AlgorithmResult",
    "ConvergenceHistory",
    "EvaluationResult",
    "OptimizationCancelled",
    "OptimizationProblem",
    "PipeInfo",
    "validate_algorithm_metadata",
]
