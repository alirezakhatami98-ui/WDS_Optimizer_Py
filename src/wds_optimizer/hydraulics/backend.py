
"""Internal hydraulic backend abstraction for Algorithm API v2."""

from __future__ import annotations

import os

from .results import HydraulicResult
from .simulation import _run_hydraulic_simulation_result


class _WntrBackend:
    """WNTR-based hydraulic backend."""

    def __init__(self, runtime):
        self._wn = runtime.wn
        self._pipe_names = runtime.pipe_names
        self._junction_names = runtime.junction_names
        self._closed = False

    def solve(self, full_diameters) -> HydraulicResult:
        if self._closed:
            raise RuntimeError("Hydraulic backend is closed.")

        return _run_hydraulic_simulation_result(
            self._wn,
            full_diameters,
            self._pipe_names,
            self._junction_names,
        )

    def close(self) -> None:
        self._closed = True
        self._wn = None


class _FastBackend:
    """Fast EPANET backend owning one validated solver."""

    def __init__(self, solver):
        self._solver = solver
        self._closed = False

    def solve(self, full_diameters) -> HydraulicResult:
        if self._closed:
            raise RuntimeError("Hydraulic backend is closed.")

        return self._solver.solve_result(full_diameters)

    def close(self) -> None:
        if self._closed:
            return

        self._closed = True
        solver = self._solver
        self._solver = None

        if solver is not None:
            solver.close()


class HydraulicBackend:
    """Select and own the hydraulic backend for one evaluation runtime.

    Fast EPANET is selected only after successful startup validation.
    Only an explicitly classified FastSolverUnavailable condition
    triggers fallback to WNTR. Unexpected errors propagate.
    """

    def __init__(self, runtime):
        self._backend = None
        self._closed = False

        if os.environ.get("WDS_FAST_SOLVER", "1") == "0":
            self._backend = _WntrBackend(runtime)
            return

        from .fast_solver import FastSolverUnavailable, _validated_solver

        problem = {
            "wn": runtime.wn,
            "pipe_names": runtime.pipe_names,
            "junction_names": runtime.junction_names,
            "InitialD": runtime.initial_diameters,
            "VariablePipes": runtime.variable_pipe_indices,
            "D": runtime.diameters,
        }

        try:
            solver = _validated_solver(problem)
        except FastSolverUnavailable:
            self._backend = _WntrBackend(runtime)
        else:
            self._backend = _FastBackend(solver)

    def solve(self, full_diameters) -> HydraulicResult:
        if self._closed:
            raise RuntimeError("Hydraulic backend is closed.")

        return self._backend.solve(full_diameters)

    def close(self) -> None:
        if self._closed:
            return

        self._closed = True
        backend = self._backend
        self._backend = None

        if backend is not None:
            backend.close()
