"""Pure local finite-difference estimation for hydraulic sensitivity."""

from __future__ import annotations

import math
from dataclasses import dataclass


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


def _optional_pair(x_value, y_value, *, side: str):
    if (x_value is None) != (y_value is None):
        raise ValueError(
            f"{side} parameter and response values must either both be present or both be absent."
        )
    if x_value is None:
        return None
    return (
        _finite(x_value, f"{side} parameter value"),
        _finite(y_value, f"{side} response value"),
    )


@dataclass(frozen=True)
class FiniteDifferenceEstimate:
    """Scalar derivative estimate with stencil and normalization provenance."""

    derivative: float
    derivative_unit: str
    stencil: str
    baseline_parameter: float
    baseline_response: float
    minus_step: float | None
    plus_step: float | None
    minus_parameter: float | None
    minus_response: float | None
    plus_parameter: float | None
    plus_response: float | None
    relative_sensitivity: float | None
    relative_omission_reason: str | None
    minus_unavailable_reason: str | None = None
    plus_unavailable_reason: str | None = None


def estimate_finite_difference(
    *,
    baseline_parameter: float,
    baseline_response: float,
    minus_parameter: float | None = None,
    minus_response: float | None = None,
    plus_parameter: float | None = None,
    plus_response: float | None = None,
    minus_unavailable_reason: str | None = None,
    plus_unavailable_reason: str | None = None,
    parameter_unit: str = "parameter_unit",
    response_unit: str = "response_unit",
    parameter_zero_tolerance: float = 0.0,
    response_zero_tolerance: float = 0.0,
) -> FiniteDifferenceEstimate:
    """Estimate dy/dx using a central or explicitly justified one-sided stencil.

    If both perturbations are present, a three-point central derivative is
    calculated for potentially unequal positive/negative step sizes. If only
    one perturbation is present, the opposite side must carry an explicit
    unavailability reason (for example, a declared physical bound). This
    prevents a generic solver failure from silently triggering a one-sided
    estimate.
    """
    x0 = _finite(baseline_parameter, "baseline parameter")
    y0 = _finite(baseline_response, "baseline response")
    minus = _optional_pair(minus_parameter, minus_response, side="minus")
    plus = _optional_pair(plus_parameter, plus_response, side="plus")

    if minus is None and plus is None:
        raise ValueError("At least one valid perturbed parameter/response pair is required.")

    if minus is not None:
        xm, ym = minus
        if not xm < x0:
            raise ValueError("minus_parameter must be strictly below baseline_parameter.")
        hm = x0 - xm
    else:
        hm = None

    if plus is not None:
        xp, yp = plus
        if not xp > x0:
            raise ValueError("plus_parameter must be strictly above baseline_parameter.")
        hp = xp - x0
    else:
        hp = None

    if minus is not None and plus is not None:
        # Three-point derivative for a non-uniform central stencil.
        derivative = (
            hm * hm * (yp - y0) + hp * hp * (y0 - ym)
        ) / (hm * hp * (hm + hp))
        stencil = "central"
    elif plus is not None:
        if not isinstance(minus_unavailable_reason, str) or not minus_unavailable_reason.strip():
            raise ValueError(
                "A forward estimate requires minus_unavailable_reason; "
                "one-sided stencils must be explicitly justified."
            )
        derivative = (yp - y0) / hp
        stencil = "forward"
    else:
        if not isinstance(plus_unavailable_reason, str) or not plus_unavailable_reason.strip():
            raise ValueError(
                "A backward estimate requires plus_unavailable_reason; "
                "one-sided stencils must be explicitly justified."
            )
        derivative = (y0 - ym) / hm
        stencil = "backward"

    if not math.isfinite(derivative):
        raise ValueError("Finite-difference derivative is not finite.")

    parameter_tol = _finite(parameter_zero_tolerance, "parameter_zero_tolerance")
    response_tol = _finite(response_zero_tolerance, "response_zero_tolerance")
    if parameter_tol < 0.0 or response_tol < 0.0:
        raise ValueError("zero tolerances must be non-negative.")

    if abs(x0) <= parameter_tol:
        relative = None
        omission = "baseline parameter is zero or within parameter_zero_tolerance"
    elif abs(y0) <= response_tol:
        relative = None
        omission = "baseline response is zero or within response_zero_tolerance"
    else:
        relative = derivative * x0 / y0
        if not math.isfinite(relative):
            relative = None
            omission = "relative sensitivity is non-finite"
        else:
            omission = None

    if not isinstance(parameter_unit, str) or not parameter_unit.strip():
        raise ValueError("parameter_unit must be a non-empty string.")
    if not isinstance(response_unit, str) or not response_unit.strip():
        raise ValueError("response_unit must be a non-empty string.")

    return FiniteDifferenceEstimate(
        derivative=derivative,
        derivative_unit=f"{response_unit.strip()}/{parameter_unit.strip()}",
        stencil=stencil,
        baseline_parameter=x0,
        baseline_response=y0,
        minus_step=hm,
        plus_step=hp,
        minus_parameter=None if minus is None else minus[0],
        minus_response=None if minus is None else minus[1],
        plus_parameter=None if plus is None else plus[0],
        plus_response=None if plus is None else plus[1],
        relative_sensitivity=relative,
        relative_omission_reason=omission,
        minus_unavailable_reason=minus_unavailable_reason,
        plus_unavailable_reason=plus_unavailable_reason,
    )
