import math

import pytest

from wds_optimizer.hydraulics.sensitivity.estimation import (
    FiniteDifferenceEstimate,
    estimate_finite_difference,
)


def test_central_difference_matches_linear_analytic_derivative():
    estimate = estimate_finite_difference(
        baseline_parameter=4.0,
        baseline_response=13.0,
        minus_parameter=3.5,
        minus_response=11.5,
        plus_parameter=4.5,
        plus_response=14.5,
        parameter_unit="m",
        response_unit="m",
    )
    assert isinstance(estimate, FiniteDifferenceEstimate)
    assert estimate.derivative == pytest.approx(3.0)
    assert estimate.stencil == "central"
    assert estimate.derivative_unit == "m/m"
    assert estimate.minus_step == pytest.approx(0.5)
    assert estimate.plus_step == pytest.approx(0.5)


def test_nonuniform_central_difference_matches_quadratic_derivative():
    # f(x)=x^2+2x; f'(3)=8. The non-uniform three-point stencil is exact.
    f = lambda x: x * x + 2.0 * x
    estimate = estimate_finite_difference(
        baseline_parameter=3.0,
        baseline_response=f(3.0),
        minus_parameter=2.0,
        minus_response=f(2.0),
        plus_parameter=3.5,
        plus_response=f(3.5),
    )
    assert estimate.derivative == pytest.approx(8.0)
    assert estimate.stencil == "central"
    assert estimate.minus_step == pytest.approx(1.0)
    assert estimate.plus_step == pytest.approx(0.5)


def test_forward_difference_requires_explicit_opposite_side_reason():
    estimate = estimate_finite_difference(
        baseline_parameter=0.0,
        baseline_response=2.0,
        plus_parameter=0.1,
        plus_response=2.3,
        minus_unavailable_reason="lower physical bound",
    )
    assert estimate.derivative == pytest.approx(3.0)
    assert estimate.stencil == "forward"
    assert estimate.minus_step is None
    assert estimate.plus_step == pytest.approx(0.1)
    assert estimate.relative_sensitivity is None
    assert "baseline parameter" in estimate.relative_omission_reason

    with pytest.raises(ValueError, match="minus_unavailable_reason"):
        estimate_finite_difference(
            baseline_parameter=0.0,
            baseline_response=2.0,
            plus_parameter=0.1,
            plus_response=2.3,
        )


def test_backward_difference_and_relative_sensitivity():
    estimate = estimate_finite_difference(
        baseline_parameter=10.0,
        baseline_response=20.0,
        minus_parameter=9.0,
        minus_response=18.0,
        plus_unavailable_reason="upper model-specific bound",
    )
    assert estimate.derivative == pytest.approx(2.0)
    assert estimate.stencil == "backward"
    assert estimate.relative_sensitivity == pytest.approx(1.0)
    assert estimate.relative_omission_reason is None


def test_relative_sensitivity_omitted_for_zero_or_near_zero_response():
    estimate = estimate_finite_difference(
        baseline_parameter=2.0,
        baseline_response=1e-10,
        minus_parameter=1.0,
        minus_response=0.0,
        plus_parameter=3.0,
        plus_response=2e-10,
        response_zero_tolerance=1e-9,
    )
    assert estimate.relative_sensitivity is None
    assert "response" in estimate.relative_omission_reason


@pytest.mark.parametrize(
    "kwargs",
    [
        {"baseline_parameter": float("nan"), "baseline_response": 1.0,
         "plus_parameter": 2.0, "plus_response": 2.0,
         "minus_unavailable_reason": "lower bound"},
        {"baseline_parameter": 1.0, "baseline_response": float("inf"),
         "plus_parameter": 2.0, "plus_response": 2.0,
         "minus_unavailable_reason": "lower bound"},
        {"baseline_parameter": 1.0, "baseline_response": 1.0,
         "plus_parameter": 1.0, "plus_response": 2.0,
         "minus_unavailable_reason": "lower bound"},
        {"baseline_parameter": 1.0, "baseline_response": 1.0,
         "minus_parameter": 2.0, "minus_response": 2.0,
         "plus_unavailable_reason": "upper bound"},
        {"baseline_parameter": 1.0, "baseline_response": 1.0},
    ],
)
def test_invalid_baselines_or_perturbations_are_rejected(kwargs):
    with pytest.raises(ValueError):
        estimate_finite_difference(**kwargs)


def test_missing_opposite_side_reason_prevents_failure_fallback():
    with pytest.raises(ValueError, match="plus_unavailable_reason"):
        estimate_finite_difference(
            baseline_parameter=1.0,
            baseline_response=5.0,
            minus_parameter=0.5,
            minus_response=4.0,
        )


def test_invalid_units_and_negative_zero_tolerance_are_rejected():
    with pytest.raises(ValueError, match="parameter_unit"):
        estimate_finite_difference(
            baseline_parameter=1.0,
            baseline_response=2.0,
            plus_parameter=2.0,
            plus_response=3.0,
            minus_unavailable_reason="lower bound",
            parameter_unit=" ",
        )
    with pytest.raises(ValueError, match="non-negative"):
        estimate_finite_difference(
            baseline_parameter=1.0,
            baseline_response=2.0,
            plus_parameter=2.0,
            plus_response=3.0,
            minus_unavailable_reason="lower bound",
            parameter_zero_tolerance=-1.0,
        )
