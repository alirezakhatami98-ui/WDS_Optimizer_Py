"""Pure construction helpers for the Phase 3 optimal-design study.

No optimizer or hydraulic solver is started in this module.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from numbers import Integral
from typing import Any, Mapping

import numpy as np

from ...optimization.problem import build_optimization_problem


_SEED_UPPER_BOUND = 2**32 - 1
_CONSTRAINT_KEYS = ("Pmin", "Pmax", "Vmin", "Vmax")
_MIN_NORMALIZATION_SCALE = 1e-9


def generate_run_seeds(master_seed: int = 42, count: int = 30) -> tuple[int, ...]:
    """Reproduce run_experiment's unique, sorted NumPy seed schedule exactly."""
    if isinstance(master_seed, bool) or not isinstance(master_seed, Integral) or master_seed < 0:
        raise ValueError("master_seed must be a non-negative integer.")
    if isinstance(count, bool) or not isinstance(count, Integral) or count < 1:
        raise ValueError("count must be a positive integer.")

    rng = np.random.default_rng(int(master_seed))
    seeds = rng.integers(0, _SEED_UPPER_BOUND, size=int(count), dtype=np.int64)
    seeds = np.unique(seeds)
    while len(seeds) < count:
        extra = rng.integers(0, _SEED_UPPER_BOUND, size=count - len(seeds))
        seeds = np.unique(np.concatenate([seeds, extra]))
    return tuple(int(seed) for seed in seeds[:count])


def _as_1d_float_array(value: Any, *, name: str) -> np.ndarray:
    array = np.asarray(value, dtype=float)
    if array.ndim != 1 or not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must be a finite one-dimensional array.")
    return array.copy()


def build_scenario_problem(
    baseline_problem: Mapping[str, Any],
    scenario_network: Any,
) -> dict:
    """Build an isolated legacy problem using scenario hydraulics and baseline design data.

    The supplied scenario network is deep-copied. Optimization arrays,
    element ordering, constraints and units are copied from the baseline.
    The scenario may change physical inputs, but not topology, pipe lengths,
    or the baseline pipe diameters used to define the optimization problem.
    """
    required = (
        "wn", "pipe_names", "junction_names", "Din", "Cost", "D",
        "L", "InitialD", "FixedPipes", "VariablePipes",
        "Constraints", "Units",
    )
    missing = [key for key in required if key not in baseline_problem]
    if missing:
        raise ValueError(f"baseline_problem missing required fields: {missing}")

    pipe_names = list(baseline_problem["pipe_names"])
    junction_names = list(baseline_problem["junction_names"])
    if list(scenario_network.pipe_name_list) != pipe_names:
        raise ValueError("Scenario network pipe IDs/order differ from baseline.")
    if list(scenario_network.junction_name_list) != junction_names:
        raise ValueError("Scenario network junction IDs/order differ from baseline.")

    scenario_wn = copy.deepcopy(scenario_network)
    scenario_lengths = np.asarray(
        [scenario_wn.get_link(name).length for name in pipe_names], dtype=float
    )
    scenario_initial_d = np.asarray(
        [scenario_wn.get_link(name).diameter for name in pipe_names], dtype=float
    )
    baseline_lengths = _as_1d_float_array(baseline_problem["L"], name="L")
    baseline_initial_d = _as_1d_float_array(
        baseline_problem["InitialD"], name="InitialD"
    )
    if scenario_lengths.shape != baseline_lengths.shape or not np.allclose(
        scenario_lengths, baseline_lengths, rtol=0.0, atol=1e-12
    ):
        raise ValueError("Scenario construction changed pipe lengths.")
    if scenario_initial_d.shape != baseline_initial_d.shape or not np.allclose(
        scenario_initial_d, baseline_initial_d, rtol=0.0, atol=1e-12
    ):
        raise ValueError("Scenario construction changed baseline pipe diameters.")

    constraints = copy.deepcopy(baseline_problem["Constraints"])
    if set(constraints) != set(_CONSTRAINT_KEYS):
        raise ValueError("Baseline constraints must define Pmin, Pmax, Vmin and Vmax.")
    for key in _CONSTRAINT_KEYS:
        entry = constraints[key]
        if not isinstance(entry, dict) or set(entry) != {"enabled", "value"}:
            raise ValueError(f"Invalid constraint entry for {key}.")

    return build_optimization_problem(
        wn=scenario_wn,
        Din=_as_1d_float_array(baseline_problem["Din"], name="Din"),
        Cost=_as_1d_float_array(baseline_problem["Cost"], name="Cost"),
        D_m=_as_1d_float_array(baseline_problem["D"], name="D"),
        full_lengths=baseline_lengths,
        initial_D=baseline_initial_d,
        fixed_pipes=np.asarray(baseline_problem["FixedPipes"], dtype=int).copy(),
        variable_pipes=np.asarray(baseline_problem["VariablePipes"], dtype=int).copy(),
        constraints=constraints,
        pipe_names=pipe_names,
        junction_names=junction_names,
        units=copy.deepcopy(baseline_problem["Units"]),
    )


@dataclass(frozen=True)
class ConstraintMargin:
    """Element-aligned evidence for one hydraulic constraint family."""

    enabled: bool
    threshold: float
    raw_margin: np.ndarray
    normalized_violation: np.ndarray
    minimum_margin: float | None
    attaining_element_id: str | None
    violating_count: int
    mean_normalized_violation: float


def _normalization_scale(threshold: float, values: np.ndarray) -> float:
    scale = abs(float(threshold))
    if scale < _MIN_NORMALIZATION_SCALE:
        scale = max(
            float(np.max(np.abs(values))) if values.size else 1.0,
            _MIN_NORMALIZATION_SCALE,
        )
    return scale


def calculate_constraint_margins(
    pressures: Any,
    velocities: Any,
    constraints: Mapping[str, Mapping[str, Any]],
    junction_ids: list[str] | tuple[str, ...],
    pipe_ids: list[str] | tuple[str, ...],
) -> dict[str, ConstraintMargin]:
    """Calculate signed margins and normalized violations in evaluator order.

    Positive raw margin satisfies the constraint; negative margin violates it.
    Normalization exactly follows optimization.constraints._violation/check_constraints.
    """
    pressure_values = _as_1d_float_array(pressures, name="pressures")
    velocity_values = _as_1d_float_array(velocities, name="velocities")
    junction_ids = tuple(str(item) for item in junction_ids)
    pipe_ids = tuple(str(item) for item in pipe_ids)
    if len(junction_ids) != pressure_values.size:
        raise ValueError("junction_ids length must match pressures.")
    if len(pipe_ids) != velocity_values.size:
        raise ValueError("pipe_ids length must match velocities.")
    if len(set(junction_ids)) != len(junction_ids) or len(set(pipe_ids)) != len(pipe_ids):
        raise ValueError("Element IDs must be unique within each hydraulic domain.")
    if set(constraints) != set(_CONSTRAINT_KEYS):
        raise ValueError("constraints must define Pmin, Pmax, Vmin and Vmax.")

    definitions = {
        "Pmin": (pressure_values, junction_ids, "min"),
        "Pmax": (pressure_values, junction_ids, "max"),
        "Vmin": (velocity_values, pipe_ids, "min"),
        "Vmax": (velocity_values, pipe_ids, "max"),
    }
    output: dict[str, ConstraintMargin] = {}
    for key in _CONSTRAINT_KEYS:
        entry = constraints[key]
        if not isinstance(entry, Mapping) or "enabled" not in entry or "value" not in entry:
            raise ValueError(f"Invalid constraint entry for {key}.")
        enabled = bool(entry["enabled"])
        threshold = float(entry["value"])
        if not np.isfinite(threshold):
            raise ValueError(f"{key} threshold must be finite.")
        values, element_ids, direction = definitions[key]
        margin = values - threshold if direction == "min" else threshold - values
        # Disabled families retain their signed physical margins for audit,
        # but are explicitly inactive in violation counts and aggregation.
        violations = (
            np.maximum(0.0, -margin) / _normalization_scale(threshold, values)
            if enabled else np.zeros_like(margin)
        )
        minimum = float(np.min(margin)) if margin.size else None
        attaining = (
            element_ids[int(np.argmin(margin))]
            if margin.size else None
        )
        output[key] = ConstraintMargin(
            enabled=enabled,
            threshold=threshold,
            raw_margin=margin.copy(),
            normalized_violation=violations,
            minimum_margin=minimum,
            attaining_element_id=attaining,
            violating_count=int(np.count_nonzero(margin < 0.0)) if enabled else 0,
            mean_normalized_violation=float(np.mean(violations)) if violations.size else 0.0,
        )
    return output
