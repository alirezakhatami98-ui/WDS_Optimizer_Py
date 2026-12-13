"""WDS Optimizer - Water distribution system design optimization.

The package root deliberately keeps the legacy application API lazy. Importing
API v2 data models or Worker-side modules must not import the Host application,
WNTR, or GUI dependencies as a side effect.

Public legacy surface
---------------------
    >>> from wds_optimizer import OptimizationRequest, run_optimization
    >>> result = run_optimization(request)
    >>> result.to_json()

The GUI (streamlit_app) and CLI (wds-optimize) continue to use the same
legacy entry points.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "OptimizationRequest",
    "OptimizationResult",
    "build_problem",
    "load_network_isolated",
    "run_optimization",
]

_LEGACY_API_EXPORTS = frozenset(__all__[1:])


def __getattr__(name: str) -> Any:
    """Load legacy Host API exports only when explicitly requested.

    This preserves 'from wds_optimizer import run_optimization' while
    keeping ordinary package and API v2 Worker imports free of Host imports.
    """
    if name not in _LEGACY_API_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    api = import_module("wds_optimizer.api")
    value = getattr(api, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | _LEGACY_API_EXPORTS)
