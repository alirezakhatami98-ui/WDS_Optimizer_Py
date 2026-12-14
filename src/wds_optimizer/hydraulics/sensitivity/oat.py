"""Sequential one-at-a-time orchestration for steady-state hydraulics."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .estimation import FiniteDifferenceEstimate, estimate_finite_difference
from .response import HydraulicResponseError, HydraulicSensitivityResponse
from .scenario import ScenarioProvenance
from .runner import run_fast_scenario, run_wntr_scenario


class HydraulicSensitivityExecutionError(RuntimeError):
    """A required hydraulic scenario failed; no derivative is reported."""


@dataclass(frozen=True)
class OATScenarioResult:
    role: str
    parameter_value: float
    provenance: ScenarioProvenance
    response: HydraulicSensitivityResponse


@dataclass(frozen=True)
class HydraulicOATResult:
    parameter: str
    target_ids: tuple[str, ...]
    parameter_unit: str
    baseline_parameter: float
    requested_step: float
    minimum_parameter: float | None
    maximum_parameter: float | None
    baseline: OATScenarioResult
    minus: OATScenarioResult | None
    plus: OATScenarioResult | None
    estimates: tuple[tuple[str, FiniteDifferenceEstimate], ...]
    backend: str = "wntr_epanet"
    simulation_mode: str = "steady_state"

    @property
    def estimate_by_response(self) -> dict[str, FiniteDifferenceEstimate]:
        return dict(self.estimates)


def _finite(value, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite numeric scalar.")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite numeric scalar.") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    return result


def _baseline_value(network, parameter: str, target_ids: tuple[str, ...]) -> float:
    if parameter == "demand_multiplier":
        return 1.0
    if parameter == "reservoir_head_delta":
        return 0.0
    if parameter == "pipe_roughness":
        values = tuple(float(network.get_link(item).roughness) for item in target_ids)
        if not values or not all(math.isfinite(item) and item > 0 for item in values):
            raise ValueError("Selected pipe roughness values must be finite and positive.")
        first = values[0]
        if any(not math.isclose(item, first, rel_tol=1e-12, abs_tol=1e-12) for item in values[1:]):
            raise ValueError(
                "A scalar pipe_roughness OAT parameter requires identical baseline "
                "Hazen-Williams C values on all selected pipes. Split heterogeneous "
                "targets into separate analyses."
            )
        return first
    raise ValueError(f"Unsupported hydraulic sensitivity parameter {parameter!r}.")


def _response_values(response):
    values = {}
    units = {}
    for element_id, value in zip(response.junction_ids, response.pressures_m):
        key = f"pressure[{element_id}]"
        values[key] = value
        units[key] = "m"
    for element_id, value in zip(response.pipe_ids, response.flows_m3_s):
        key = f"flow[{element_id}]"
        values[key] = value
        units[key] = "m^3/s"
    for element_id, value in zip(response.pipe_ids, response.velocities_m_s):
        key = f"velocity[{element_id}]"
        values[key] = value
        units[key] = "m/s"
    values["minimum_pressure"] = response.minimum_pressure_m
    units["minimum_pressure"] = "m"
    values["maximum_velocity"] = response.maximum_velocity_m_s
    units["maximum_velocity"] = "m/s"
    return values, units


def run_oat_sensitivity(
    baseline_network,
    *,
    parameter: str,
    target_ids,
    junction_ids,
    pipe_ids,
    step: float,
    minimum_parameter: float | None = None,
    maximum_parameter: float | None = None,
    parameter_zero_tolerance: float = 0.0,
    response_zero_tolerance: float = 0.0,
    backend: str = "wntr_epanet",
) -> HydraulicOATResult:
    """Run baseline and admissible +/- scenarios from the same pristine model.

    The requested step is absolute in the parameter's canonical coordinate.
    Demand multiplier defaults to x0=1, reservoir-head delta to x0=0, and
    Hazen-Williams roughness to the common selected-pipe baseline C value.
    Bounds are bounds on that parameter coordinate (reservoir head therefore
    uses a delta-from-baseline coordinate). A side outside a declared bound
    is not run and may justify a labelled one-sided stencil. A hydraulic
    non-convergence is never reclassified as a bound. The explicit backend
    selects either the WNTR reference runner or a fresh Fast EPANET project
    for every isolated scenario; no implicit fallback is performed.
    """
    from .scenario import build_isolated_scenario

    if backend not in {"wntr_epanet", "fast_epanet"}:
        raise ValueError("backend must be 'wntr_epanet' or 'fast_epanet'.")
    scenario_runner = run_wntr_scenario if backend == "wntr_epanet" else run_fast_scenario

    if isinstance(target_ids, str):
        raise TypeError("target_ids must be an iterable of IDs, not a string.")
    targets = tuple(target_ids)
    if not targets:
        raise ValueError("target_ids must not be empty.")
    if any(not isinstance(item, str) or not item for item in targets):
        raise ValueError("target_ids must contain non-empty strings.")
    if len(set(targets)) != len(targets):
        raise ValueError("target_ids must not contain duplicates.")

    h = _finite(step, "step")
    if h <= 0:
        raise ValueError("step must be strictly positive.")

    inferred = _baseline_value(baseline_network, parameter, targets)
    x0 = inferred
    lower = None if minimum_parameter is None else _finite(
        minimum_parameter, "minimum_parameter"
    )
    upper = None if maximum_parameter is None else _finite(
        maximum_parameter, "maximum_parameter"
    )
    if parameter == "demand_multiplier":
        lower = 0.0 if lower is None else lower
    elif parameter == "pipe_roughness":
        lower = 0.0 if lower is None else lower
    if parameter in {"demand_multiplier", "pipe_roughness"} and lower is not None and lower < 0:
        raise ValueError("minimum_parameter must be non-negative for this parameter.")
    if lower is not None and upper is not None and lower >= upper:
        raise ValueError("minimum_parameter must be below maximum_parameter.")
    if lower is not None and x0 < lower:
        raise ValueError("baseline parameter is below minimum_parameter.")
    if upper is not None and x0 > upper:
        raise ValueError("baseline parameter is above maximum_parameter.")
    if parameter == "demand_multiplier" and x0 < 0:
        raise ValueError("demand multiplier baseline must be non-negative.")
    if parameter == "pipe_roughness" and x0 <= 0:
        raise ValueError("Hazen-Williams roughness baseline must be positive.")

    if parameter == "demand_multiplier":
        parameter_unit = "dimensionless"
    elif parameter == "pipe_roughness":
        parameter_unit = "Hazen-Williams C"
    else:
        parameter_unit = "m"

    def execute(role: str, value: float) -> OATScenarioResult:
        scenario = build_isolated_scenario(
            baseline_network,
            parameter=parameter,
            target_ids=targets,
            value=value,
        )
        try:
            response = scenario_runner(
                scenario, junction_ids=junction_ids, pipe_ids=pipe_ids
            )
        except HydraulicResponseError as exc:
            raise HydraulicSensitivityExecutionError(
                f"Required {role} scenario at {value:g} failed; "
                "the failure is not treated as a physical bound, so no "
                "one-sided fallback is permitted."
            ) from exc
        return OATScenarioResult(
            role=role,
            parameter_value=value,
            provenance=scenario.provenance,
            response=response,
        )

    baseline = execute("baseline", x0)

    minus_value = x0 - h
    plus_value = x0 + h
    minus_reason = None
    plus_reason = None
    if lower is not None and (
        minus_value < lower
        or (parameter == "pipe_roughness" and minus_value <= lower)
    ):
        minus_reason = (
            f"requested minus step crosses the declared lower bound {lower:g}"
        )
    if upper is not None and plus_value > upper:
        plus_reason = (
            f"requested plus step crosses the declared upper bound {upper:g}"
        )

    minus = None if minus_reason else execute("minus", minus_value)
    plus = None if plus_reason else execute("plus", plus_value)

    baseline_values, response_units = _response_values(baseline.response)
    minus_values = _response_values(minus.response)[0] if minus else {}
    plus_values = _response_values(plus.response)[0] if plus else {}

    scenarios = tuple(item for item in (minus, plus) if item is not None)
    for item in scenarios:
        if (item.response.backend != baseline.response.backend or
                item.response.simulation_mode != baseline.response.simulation_mode):
            raise HydraulicSensitivityExecutionError(
                "OAT scenarios returned inconsistent backend or simulation-mode metadata."
            )

    estimates = []
    for response_key, y0 in baseline_values.items():
        estimate = estimate_finite_difference(
            baseline_parameter=x0,
            baseline_response=y0,
            minus_parameter=minus.parameter_value if minus else None,
            minus_response=minus_values.get(response_key) if minus else None,
            plus_parameter=plus.parameter_value if plus else None,
            plus_response=plus_values.get(response_key) if plus else None,
            minus_unavailable_reason=minus_reason,
            plus_unavailable_reason=plus_reason,
            parameter_unit=parameter_unit,
            response_unit=response_units[response_key],
            parameter_zero_tolerance=parameter_zero_tolerance,
            response_zero_tolerance=response_zero_tolerance,
        )
        estimates.append((response_key, estimate))

    return HydraulicOATResult(
        parameter=parameter,
        target_ids=targets,
        parameter_unit=parameter_unit,
        baseline_parameter=x0,
        requested_step=h,
        minimum_parameter=lower,
        maximum_parameter=upper,
        baseline=baseline,
        minus=minus,
        plus=plus,
        estimates=tuple(estimates),
        backend=baseline.response.backend,
        simulation_mode=baseline.response.simulation_mode,
    )
