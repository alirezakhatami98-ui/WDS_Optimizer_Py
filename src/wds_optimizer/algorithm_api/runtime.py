
"""Private, per-run resources and data for Algorithm API v2 evaluation."""

from __future__ import annotations

import copy
from collections.abc import Mapping

import numpy as np


def _readonly_copy(values, *, dtype, name: str) -> np.ndarray:
    """Create an independent, read-only copy of an internal array."""
    try:
        array = np.array(values, dtype=dtype, copy=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid runtime data for {name}.") from exc

    if array.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional.")

    array.setflags(write=False)
    return array


def _readonly_index_copy(values, *, name: str) -> np.ndarray:
    """Create an independent read-only copy of integer indices."""
    try:
        array = np.asarray(values)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid runtime data for {name}.") from exc

    if array.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional.")

    if array.dtype.kind not in ("i", "u"):
        raise TypeError(f"{name} must contain integers.")

    if array.dtype.kind == "u" and np.any(
        array > np.iinfo(np.int64).max
    ):
        raise ValueError(f"{name} contains an out-of-range integer.")

    result = np.array(array, dtype=np.int64, copy=True)
    result.setflags(write=False)
    return result


class _EvaluationRuntime:
    """Private resources and immutable evaluation data for one Run.

    This class is internal to the optimization engine. It must never be
    passed to an algorithm or exposed through the public plugin API.

    The runtime takes ownership of the WNTR network reference. Numeric
    arrays and constraint data are copied from the legacy problem so
    later mutations of that dictionary cannot affect this runtime.
    """

    __slots__ = (
        "_wn",
        "pipe_names",
        "junction_names",
        "diameters",
        "unit_costs",
        "pipe_lengths",
        "initial_diameters",
        "variable_pipe_indices",
        "fixed_pipe_indices",
        "constraints",
        "units",
        "_closed",
        "_claimed",
        "_backend",
    )

    def __init__(self, legacy_problem: Mapping):
        if not isinstance(legacy_problem, Mapping):
            raise TypeError("legacy_problem must be a mapping.")

        required = (
            "wn",
            "pipe_names",
            "junction_names",
            "D",
            "Cost",
            "L",
            "InitialD",
            "VariablePipes",
            "FixedPipes",
            "Constraints",
            "Units",
        )
        missing = [key for key in required if key not in legacy_problem]
        if missing:
            raise ValueError(
                f"Legacy problem is missing required fields: {missing}."
            )

        wn = legacy_problem["wn"]
        # A missing network is valid only when every requested design is
        # served by the precomputed scalar-result cache.  The backend
        # property rejects cache misses when no network is available.
        pipe_names = tuple(legacy_problem["pipe_names"])
        junction_names = tuple(legacy_problem["junction_names"])

        if not all(isinstance(name, str) and name for name in pipe_names):
            raise ValueError("pipe_names must contain non-empty strings.")
        if len(set(pipe_names)) != len(pipe_names):
            raise ValueError("pipe_names must be unique.")

        if not all(
            isinstance(name, str) and name for name in junction_names
        ):
            raise ValueError(
                "junction_names must contain non-empty strings."
            )
        if len(set(junction_names)) != len(junction_names):
            raise ValueError("junction_names must be unique.")

        diameters = _readonly_copy(
            legacy_problem["D"], dtype=np.float64, name="D"
        )
        unit_costs = _readonly_copy(
            legacy_problem["Cost"], dtype=np.float64, name="Cost"
        )
        pipe_lengths = _readonly_copy(
            legacy_problem["L"], dtype=np.float64, name="L"
        )
        initial_diameters = _readonly_copy(
            legacy_problem["InitialD"],
            dtype=np.float64,
            name="InitialD",
        )
        variable_indices = _readonly_index_copy(
            legacy_problem["VariablePipes"],
            name="VariablePipes",
        )
        fixed_indices = _readonly_index_copy(
            legacy_problem["FixedPipes"],
            name="FixedPipes",
        )

        n_pipes = len(pipe_names)

        if diameters.size == 0:
            raise ValueError("At least one candidate diameter is required.")
        if not np.all(np.isfinite(diameters)) or np.any(diameters <= 0):
            raise ValueError("Candidate diameters must be finite and positive.")
        if np.any(np.diff(diameters) <= 0):
            raise ValueError("Candidate diameters must be strictly increasing.")

        if unit_costs.size != diameters.size:
            raise ValueError("Cost and D must have the same length.")

        if pipe_lengths.size != n_pipes:
            raise ValueError("L must contain one value per pipe.")
        if initial_diameters.size != n_pipes:
            raise ValueError("InitialD must contain one value per pipe.")

        if (
            not np.all(np.isfinite(pipe_lengths))
            or np.any(pipe_lengths < 0)
        ):
            raise ValueError("Pipe lengths must be finite and non-negative.")
        if (
            not np.all(np.isfinite(initial_diameters))
            or np.any(initial_diameters <= 0)
        ):
            raise ValueError(
                "Initial pipe diameters must be finite and positive."
            )
        if not np.all(np.isfinite(unit_costs)):
            raise ValueError("Unit costs must be finite.")

        for name, indices in (
            ("VariablePipes", variable_indices),
            ("FixedPipes", fixed_indices),
        ):
            if np.any(indices < 0) or np.any(indices >= n_pipes):
                raise ValueError(f"{name} contains an out-of-range index.")
            if len(np.unique(indices)) != len(indices):
                raise ValueError(f"{name} contains duplicate indices.")

        all_indices = np.concatenate((variable_indices, fixed_indices))
        if (
            all_indices.size != n_pipes
            or not np.array_equal(np.sort(all_indices), np.arange(n_pipes))
        ):
            raise ValueError(
                "VariablePipes and FixedPipes must partition all pipes."
            )

        constraints = legacy_problem["Constraints"]
        if not isinstance(constraints, Mapping):
            raise TypeError("Constraints must be a mapping.")

        units = legacy_problem["Units"]
        if not isinstance(units, Mapping):
            raise TypeError("Units must be a mapping.")

        self._wn = wn
        self.pipe_names = pipe_names
        self.junction_names = junction_names
        self.diameters = diameters
        self.unit_costs = unit_costs
        self.pipe_lengths = pipe_lengths
        self.initial_diameters = initial_diameters
        self.variable_pipe_indices = variable_indices
        self.fixed_pipe_indices = fixed_indices
        self.constraints = copy.deepcopy(dict(constraints))
        self.units = copy.deepcopy(dict(units))
        self._closed = False
        self._claimed = False
        self._backend = None

    @property
    def wn(self):
        """Return the owned WNTR network while this runtime is open."""
        self._ensure_open()
        return self._wn

    @property
    def backend(self):
        """Return the lazily-created hydraulic backend for this Run."""
        self._ensure_open()

        if self._backend is None:
            if self._wn is None:
                raise RuntimeError(
                    "Hydraulic evaluation requires a WNTR network; "
                    "the precomputed evaluation cache had no entry "
                    "for this candidate."
                )
            from ..hydraulics.backend import HydraulicBackend

            self._backend = HydraulicBackend(self)

        return self._backend

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("Evaluation runtime is closed.")

    def close(self) -> None:
        """Close backend resources and release the owned network."""
        if self._closed:
            return

        backend = self._backend
        self._backend = None

        try:
            if backend is not None:
                backend.close()
        finally:
            self._wn = None
            self._closed = True

    def _claim(self) -> None:
        """Transfer runtime ownership to a single Evaluator."""
        self._ensure_open()

        if self._claimed:
            raise RuntimeError(
                "Evaluation runtime is already owned by an Evaluator."
            )

        self._claimed = True

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
