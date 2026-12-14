"""Independent hydraulic scenario construction and provenance."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from .parameters import (
    apply_demand_multiplier,
    apply_pipe_roughness,
    apply_reservoir_head_delta,
)


@dataclass(frozen=True)
class ScenarioProvenance:
    parameter: str
    target_ids: tuple[str, ...]
    requested_value: float
    effective_values: tuple[tuple[str, float | tuple[float, ...]], ...]
    units: str
    headloss_formula: str | None = None


@dataclass(frozen=True)
class IsolatedHydraulicScenario:
    """A scenario-owned mutable network and immutable parameter metadata."""
    network: Any
    provenance: ScenarioProvenance


def build_isolated_scenario(
    baseline_network, *, parameter: str, target_ids: tuple[str, ...] | list[str],
    value: float, minimum_head_m: float | None = None,
    maximum_head_m: float | None = None,
) -> IsolatedHydraulicScenario:
    """Deep-copy the baseline and apply exactly one typed perturbation."""
    if isinstance(target_ids, str):
        raise TypeError("target_ids must be an iterable of IDs, not a string.")
    try:
        targets = tuple(target_ids)
    except TypeError as exc:
        raise TypeError("target_ids must be iterable.") from exc
    scenario_network = copy.deepcopy(baseline_network)

    if parameter == "demand_multiplier":
        values = apply_demand_multiplier(scenario_network, targets, value)
        units = "dimensionless"
        formula = None
        effective = tuple((key, tuple(items)) for key, items in values.items())
    elif parameter == "pipe_roughness":
        values = apply_pipe_roughness(scenario_network, targets, value)
        units = "Hazen-Williams C"
        formula = str(scenario_network.options.hydraulic.headloss).strip().upper()
        effective = tuple(values.items())
    elif parameter == "reservoir_head_delta":
        values = apply_reservoir_head_delta(
            scenario_network, targets, value,
            minimum_head_m=minimum_head_m, maximum_head_m=maximum_head_m,
        )
        units = "m"
        formula = None
        effective = tuple(values.items())
    else:
        raise ValueError(f"Unsupported hydraulic sensitivity parameter {parameter!r}.")

    return IsolatedHydraulicScenario(
        network=scenario_network,
        provenance=ScenarioProvenance(
            parameter=parameter,
            target_ids=targets,
            requested_value=float(value),
            effective_values=effective,
            units=units,
            headloss_formula=formula,
        ),
    )
