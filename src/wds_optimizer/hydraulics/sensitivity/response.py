"""Identifier-aligned response extraction for steady-state hydraulic sensitivity."""

from __future__ import annotations

from dataclasses import dataclass

import math

from ..results import HydraulicResult


class HydraulicResponseError(ValueError):
    """Raised when a hydraulic result cannot satisfy the response contract."""


def _selected_ids(values, *, kind: str) -> tuple[str, ...]:
    if isinstance(values, str):
        raise TypeError(f"{kind} IDs must be an iterable of IDs, not a string.")
    try:
        ids = tuple(values)
    except TypeError as exc:
        raise TypeError(f"{kind} IDs must be iterable.") from exc
    if not ids:
        raise ValueError(f"{kind} selection must not be empty.")
    if any(not isinstance(item, str) or not item for item in ids):
        raise ValueError(f"{kind} IDs must be non-empty strings.")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{kind} IDs must not contain duplicates.")
    return ids


def _aligned_values(values, ids: tuple[str, ...], *, field: str) -> tuple[float, ...]:
    if values is None:
        raise HydraulicResponseError(f"Hydraulic result does not contain {field}.")
    if len(values) != len(ids):
        raise HydraulicResponseError(
            f"{field} length ({len(values)}) does not match selected ID count ({len(ids)})."
        )
    output = tuple(float(value) for value in values)
    if not all(math.isfinite(value) for value in output):
        raise HydraulicResponseError(f"{field} contains non-finite values.")
    return output


@dataclass(frozen=True)
class HydraulicSensitivityResponse:
    """Immutable, ID-aligned steady-state responses and selected-set aggregates.

    Pressure is in metres, flow is signed m^3/s, and velocity is speed in m/s.
    Tuple order exactly follows the corresponding selected ID tuple.
    """

    junction_ids: tuple[str, ...]
    pressures_m: tuple[float, ...]
    pipe_ids: tuple[str, ...]
    flows_m3_s: tuple[float, ...]
    velocities_m_s: tuple[float, ...]
    minimum_pressure_m: float
    minimum_pressure_junction_id: str
    maximum_velocity_m_s: float
    maximum_velocity_pipe_id: str
    backend: str = "wntr_epanet"
    simulation_mode: str = "steady_state"
    warnings: tuple = ()

    @property
    def pressure_by_junction(self) -> dict[str, float]:
        return dict(zip(self.junction_ids, self.pressures_m))

    @property
    def flow_by_pipe(self) -> dict[str, float]:
        return dict(zip(self.pipe_ids, self.flows_m3_s))

    @property
    def velocity_by_pipe(self) -> dict[str, float]:
        return dict(zip(self.pipe_ids, self.velocities_m_s))


def extract_hydraulic_response(
    result: HydraulicResult,
    *,
    junction_ids,
    pipe_ids,
    backend: str = "wntr_epanet",
) -> HydraulicSensitivityResponse:
    """Validate a converged raw result and bind every value to its element ID."""
    if not isinstance(result, HydraulicResult):
        raise TypeError("result must be a HydraulicResult.")
    if not result.converged:
        detail = f" Warnings: {result.warnings!r}" if result.warnings else ""
        raise HydraulicResponseError(
            f"Hydraulic scenario did not converge; no response was extracted.{detail}"
        )
    if not isinstance(backend, str) or not backend.strip():
        raise ValueError("backend must be a non-empty string.")

    nodes = _selected_ids(junction_ids, kind="junction")
    pipes = _selected_ids(pipe_ids, kind="pipe")

    pressures = _aligned_values(result.pressures, nodes, field="pressures")
    flows = _aligned_values(result.flows, pipes, field="flows")
    velocities = _aligned_values(result.velocities, pipes, field="velocities")

    min_index = min(range(len(pressures)), key=pressures.__getitem__)
    max_index = max(range(len(velocities)), key=velocities.__getitem__)

    return HydraulicSensitivityResponse(
        junction_ids=nodes,
        pressures_m=pressures,
        pipe_ids=pipes,
        flows_m3_s=flows,
        velocities_m_s=velocities,
        minimum_pressure_m=pressures[min_index],
        minimum_pressure_junction_id=nodes[min_index],
        maximum_velocity_m_s=velocities[max_index],
        maximum_velocity_pipe_id=pipes[max_index],
        backend=backend.strip(),
        warnings=tuple(result.warnings or ()),
    )
