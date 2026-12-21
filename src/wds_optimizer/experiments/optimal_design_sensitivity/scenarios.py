"""Typed, benchmark-specific physical scenario construction for Phase 3.

Each scenario starts from a deep copy of the immutable baseline network and
changes exactly one physical parameter family. The initial protocol supports
only the documented Hanoi and Two-loop Hazen-Williams benchmarks.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

import numpy as np


_NETWORK_BASELINES = {
    "hanoi": {"reservoir_head_m": 100.0},
    "twoloop": {"reservoir_head_m": 210.0},
}
_DEMAND_MULTIPLIERS = {"low": 0.90, "high": 1.10}
_ROUGHNESS_C = {"low": 117.0, "high": 143.0}
_RESERVOIR_HEAD_DELTA_M = {
    "hanoi": {"low": -7.0, "high": 7.0},
    "twoloop": {"low": -1.5, "high": 1.5},
}


@dataclass(frozen=True)
class PhysicalScenario:
    """One independently cloned physical network and its provenance."""

    scenario_id: str
    network: Any
    metadata: dict[str, Any]


def _headloss_formula(network: Any) -> str:
    value = getattr(network.options.hydraulic, "headloss", None)
    if value is None:
        raise ValueError("Network headloss formula is unavailable.")
    return str(value).strip().upper().replace("_", "-")


def _reservoirs(network: Any) -> tuple[str, ...]:
    names = tuple(str(name) for name in network.reservoir_name_list)
    if not names:
        raise ValueError("The benchmark network has no reservoir to perturb.")
    return names


def _demand_targets(network: Any) -> tuple[tuple[str, Any], ...]:
    targets: list[tuple[str, Any]] = []
    for junction_id in network.junction_name_list:
        junction = network.get_node(junction_id)
        demand_series = getattr(junction, "demand_timeseries_list", None)
        if demand_series is None:
            raise ValueError(
                f"Junction {junction_id!r} does not expose demand_timeseries_list."
            )
        for index, series in enumerate(demand_series):
            base_value = float(series.base_value)
            if not np.isfinite(base_value) or base_value < 0:
                raise ValueError(
                    f"Junction {junction_id!r} demand series {index} has invalid base demand."
                )
            targets.append((str(junction_id), series))
    if not targets:
        raise ValueError("No junction demand time series were found.")
    return tuple(targets)


def _build_one(
    baseline_network: Any,
    scenario_id: str,
    family: str,
    level: str,
    network_id: str,
) -> PhysicalScenario:
    network = copy.deepcopy(baseline_network)

    if family == "demand_multiplier":
        multiplier = _DEMAND_MULTIPLIERS[level]
        targets = _demand_targets(network)
        original = [float(series.base_value) for _, series in targets]
        for (_, series), value in zip(targets, original):
            series.base_value = value * multiplier
        effective = [float(series.base_value) for _, series in targets]
        metadata = {
            "family": family,
            "direction": level,
            "requested_value": multiplier,
            "unit": "dimensionless",
            "target_ids": sorted({junction_id for junction_id, _ in targets}),
            "target_series_count": len(targets),
            "effective_values": effective,
            "adapter": "all_junction_demand_base_values",
            "provenance": "Predeclared ±10% controlled stress scenario; not a measured uncertainty interval.",
        }
    elif family == "hazen_williams_roughness":
        formula = _headloss_formula(network)
        if formula not in {"H-W", "HAZEN-WILLIAMS"}:
            raise ValueError(
                f"Roughness C scenario requires Hazen-Williams headloss; got {formula!r}."
            )
        pipe_ids = tuple(str(name) for name in network.pipe_name_list)
        if not pipe_ids:
            raise ValueError("No pipes found for roughness scenario.")
        baseline_values = [float(network.get_link(name).roughness) for name in pipe_ids]
        if not np.all(np.isfinite(baseline_values)):
            raise ValueError("Baseline pipe roughness contains non-finite values.")
        if not np.allclose(baseline_values, 130.0, rtol=0.0, atol=1e-9):
            raise ValueError(
                "Benchmark roughness adapter expects C=130 on every pipe; "
                "refusing to overwrite heterogeneous baseline roughness."
            )
        requested = _ROUGHNESS_C[level]
        for pipe_id in pipe_ids:
            network.get_link(pipe_id).roughness = requested
        metadata = {
            "family": family,
            "direction": level,
            "requested_value": requested,
            "unit": "Hazen-Williams C",
            "target_ids": list(pipe_ids),
            "effective_values": [float(network.get_link(name).roughness) for name in pipe_ids],
            "adapter": "all_pipe_hazen_williams_C",
            "headloss_formula": formula,
            "provenance": "Predeclared ±10% stress scenario around benchmark C=130; not a measured uncertainty interval.",
        }
    elif family == "reservoir_head":
        baseline_head = _NETWORK_BASELINES[network_id]["reservoir_head_m"]
        reservoir_ids = _reservoirs(network)
        observed = [float(network.get_node(name).base_head) for name in reservoir_ids]
        if not np.all(np.isfinite(observed)) or not np.allclose(
            observed, baseline_head, rtol=0.0, atol=1e-9
        ):
            raise ValueError(
                f"{network_id} reservoir baseline heads must all equal {baseline_head} m; "
                f"observed {observed!r}."
            )
        delta = _RESERVOIR_HEAD_DELTA_M[network_id][level]
        for reservoir_id in reservoir_ids:
            network.get_node(reservoir_id).base_head = baseline_head + delta
        metadata = {
            "family": family,
            "direction": level,
            "requested_value": delta,
            "baseline_value": baseline_head,
            "unit": "m",
            "target_ids": list(reservoir_ids),
            "effective_values": [
                float(network.get_node(name).base_head) for name in reservoir_ids
            ],
            "adapter": "all_reservoir_base_head_delta",
            "provenance": (
                "Predeclared ±10% of static head reserve above max junction elevation "
                "and Pmin=30 m; controlled stress scenario, not an operating limit."
            ),
        }
    else:
        raise ValueError(f"Unsupported physical scenario family: {family!r}.")

    return PhysicalScenario(scenario_id, network, metadata)


def build_physical_scenarios(
    baseline_network: Any,
    network_id: str,
) -> dict[str, PhysicalScenario]:
    """Build the six approved OAT perturbations from one untouched baseline.

    Demand multiplier and Hazen-Williams C use ±10%. Reservoir-head deltas
    are network-specific: ±7 m for Hanoi and ±1.5 m for Two-loop.
    """
    if network_id not in _NETWORK_BASELINES:
        raise ValueError(f"Unsupported benchmark network: {network_id!r}.")
    scenarios: dict[str, PhysicalScenario] = {}
    definitions = (
        ("demand_low", "demand_multiplier", "low"),
        ("demand_high", "demand_multiplier", "high"),
        ("roughness_low", "hazen_williams_roughness", "low"),
        ("roughness_high", "hazen_williams_roughness", "high"),
        ("reservoir_head_low", "reservoir_head", "low"),
        ("reservoir_head_high", "reservoir_head", "high"),
    )
    for scenario_id, family, level in definitions:
        scenarios[scenario_id] = _build_one(
            baseline_network, scenario_id, family, level, network_id
        )
    return scenarios
