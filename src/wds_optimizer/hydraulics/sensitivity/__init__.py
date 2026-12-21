"""Internal steady-state hydraulic sensitivity primitives."""

from .estimation import FiniteDifferenceEstimate, estimate_finite_difference
from .oat import (
    HydraulicOATResult,
    HydraulicSensitivityExecutionError,
    OATScenarioResult,
    run_oat_sensitivity,
)
from .parameters import (
    apply_demand_multiplier,
    apply_pipe_roughness,
    apply_reservoir_head_delta,
)
from .response import (
    HydraulicResponseError,
    HydraulicSensitivityResponse,
    extract_hydraulic_response,
)
from .runner import run_fast_scenario, run_wntr_scenario
from .scenario import (
    IsolatedHydraulicScenario,
    ScenarioProvenance,
    build_isolated_scenario,
)

__all__ = [
    "FiniteDifferenceEstimate",
    "HydraulicOATResult",
    "HydraulicResponseError",
    "HydraulicSensitivityExecutionError",
    "HydraulicSensitivityResponse",
    "IsolatedHydraulicScenario",
    "OATScenarioResult",
    "ScenarioProvenance",
    "apply_demand_multiplier",
    "apply_pipe_roughness",
    "apply_reservoir_head_delta",
    "build_isolated_scenario",
    "estimate_finite_difference",
    "extract_hydraulic_response",
    "run_oat_sensitivity",
    "run_fast_scenario",
    "run_wntr_scenario",
]
