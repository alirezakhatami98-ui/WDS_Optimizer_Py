"""Typed physical-parameter adapters for steady-state hydraulic scenarios."""
from __future__ import annotations

import math
from collections.abc import Iterable


def _finite_scalar(value: float, name: str) -> float:
    if isinstance(value, (bool,)):
        raise ValueError(f"{name} must be a finite numeric scalar.")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite scalar.") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    return result


def _targets(
    requested: Iterable[str],
    available: Iterable[str],
    *,
    kind: str,
) -> tuple[str, ...]:
    if isinstance(requested, str):
        raise TypeError(f"{kind} target IDs must be an iterable of IDs, not a string.")
    try:
        ids = tuple(requested)
    except TypeError as exc:
        raise TypeError(f"{kind} target IDs must be iterable.") from exc
    if not ids:
        raise ValueError(f"{kind} target selection must not be empty.")
    if any(not isinstance(item, str) or not item for item in ids):
        raise ValueError(f"{kind} target IDs must be non-empty strings.")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{kind} target IDs must not contain duplicates.")
    available_ids = set(available)
    unknown = [item for item in ids if item not in available_ids]
    if unknown:
        raise ValueError(f"Unknown {kind} target IDs: {unknown}.")
    return ids


def apply_demand_multiplier(
    wn,
    target_junction_ids: Iterable[str],
    multiplier: float,
) -> dict[str, tuple[float, ...]]:
    """Scale every base demand entry once, preserving pattern/category metadata."""
    factor = _finite_scalar(multiplier, "demand multiplier")
    if factor < 0.0:
        raise ValueError("demand multiplier must be non-negative.")
    targets = _targets(target_junction_ids, wn.junction_name_list, kind="junction")
    effective = {}
    for junction_id in targets:
        entries = wn.get_node(junction_id).demand_timeseries_list
        if not entries:
            raise ValueError(
                f"Junction {junction_id!r} has no demand-timeseries entries."
            )
        scaled = []
        for entry in entries:
            base = _finite_scalar(
                entry.base_value,
                f"base demand at junction {junction_id!r}",
            )
            new_value = base * factor
            if not math.isfinite(new_value):
                raise ValueError(f"Scaled demand at junction {junction_id!r} is not finite.")
            entry.base_value = new_value
            scaled.append(new_value)
        effective[junction_id] = tuple(scaled)
    return effective


def apply_pipe_roughness(
    wn,
    target_pipe_ids: Iterable[str],
    roughness: float,
) -> dict[str, float]:
    """Set Hazen-Williams C on selected pipes; reject other headloss laws."""
    value = _finite_scalar(roughness, "pipe roughness")
    if value <= 0.0:
        raise ValueError("Hazen-Williams roughness C must be positive.")
    formula = str(wn.options.hydraulic.headloss).strip().upper()
    if formula not in {"H-W", "HW", "HAZEN-WILLIAMS"}:
        raise ValueError(
            "Phase 1 pipe roughness currently supports Hazen-Williams only; "
            f"network headloss formula is {formula!r}."
        )
    targets = _targets(target_pipe_ids, wn.pipe_name_list, kind="pipe")
    for pipe_id in targets:
        wn.get_link(pipe_id).roughness = value
    return {pipe_id: value for pipe_id in targets}


def apply_reservoir_head_delta(
    wn, target_reservoir_ids: Iterable[str], delta_head_m: float,
    *, minimum_head_m: float | None = None, maximum_head_m: float | None = None,
) -> dict[str, float]:
    """Add a head perturbation in metres; optional bounds are model-specific."""
    delta = _finite_scalar(delta_head_m, "reservoir head perturbation")
    minimum = (
        None
        if minimum_head_m is None
        else _finite_scalar(minimum_head_m, "minimum reservoir head")
    )
    maximum = (
        None
        if maximum_head_m is None
        else _finite_scalar(maximum_head_m, "maximum reservoir head")
    )
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError("minimum reservoir head must not exceed maximum.")
    targets = _targets(target_reservoir_ids, wn.reservoir_name_list, kind="reservoir")
    effective = {}
    for reservoir_id in targets:
        reservoir = wn.get_node(reservoir_id)
        base = _finite_scalar(
            reservoir.base_head,
            f"base head at reservoir {reservoir_id!r}",
        )
        new_head = base + delta
        if not math.isfinite(new_head):
            raise ValueError(f"Perturbed head at reservoir {reservoir_id!r} is not finite.")
        if minimum is not None and new_head < minimum:
            raise ValueError(
                f"Perturbed head at reservoir {reservoir_id!r} is below "
                f"the configured minimum {minimum} m."
            )
        if maximum is not None and new_head > maximum:
            raise ValueError(
                f"Perturbed head at reservoir {reservoir_id!r} is above "
                f"the configured maximum {maximum} m."
            )
        reservoir.base_head = new_head
        effective[reservoir_id] = new_head
    return effective
