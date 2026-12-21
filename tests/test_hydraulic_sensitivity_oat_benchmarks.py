import math
from pathlib import Path

import numpy as np
import pytest

from wds_optimizer.hydraulics.fast_solver import FastEpanetSolver
from wds_optimizer.hydraulics.simulation import _run_hydraulic_simulation_result
from wds_optimizer.hydraulics.sensitivity import run_oat_sensitivity


def _assert_pipe_flow_velocity_identity(network, response):
    """Check |Q| = |V| A using SI flow, velocity, and diameter values."""
    diameters_m = np.asarray(
        [float(network.get_link(pipe_id).diameter) for pipe_id in response.pipe_ids],
        dtype=float,
    )
    area_m2 = np.pi * np.square(diameters_m) / 4.0
    expected_flow_m3_s = np.asarray(response.velocities_m_s) * area_m2
    # EPANET exposes flow and velocity through separately rounded result
    # fields. Their continuity residual is therefore bounded by the combined
    # output precision, not machine precision. Benchmark observations show a
    # maximum relative residual of 5.56e-6; 1e-5 is a narrow allowance above
    # that measured quantization while still detecting material unit/order
    # errors.
    np.testing.assert_allclose(
        np.abs(response.flows_m3_s),
        expected_flow_m3_s,
        atol=1e-8,
        rtol=1e-5,
    )


def _assert_uniform_reservoir_head_translation(result, step):
    """Equal shifts at every reservoir translate pressure, not pipe hydraulics."""
    baseline = result.baseline.response
    minus = result.minus.response
    plus = result.plus.response
    np.testing.assert_allclose(
        np.asarray(plus.pressures_m) - np.asarray(baseline.pressures_m),
        step,
        atol=1e-2,
        rtol=0,
    )
    np.testing.assert_allclose(
        np.asarray(minus.pressures_m) - np.asarray(baseline.pressures_m),
        -step,
        atol=1e-2,
        rtol=0,
    )
    for perturbed in (minus, plus):
        np.testing.assert_allclose(
            perturbed.flows_m3_s,
            baseline.flows_m3_s,
            atol=1e-6,
            rtol=1e-6,
        )
        np.testing.assert_allclose(
            perturbed.velocities_m_s,
            baseline.velocities_m_s,
            atol=1e-6,
            rtol=1e-6,
        )


@pytest.mark.parametrize("benchmark", ["hanoi", "twoloop"])
@pytest.mark.parametrize(
    ("parameter", "step", "expected_pressure_slope"),
    [
        ("demand_multiplier", 0.01, "negative"),
        ("pipe_roughness", 1.3, "positive"),
        ("reservoir_head_delta", 0.1, "unit"),
    ],
)
def test_wntr_oat_parameter_families_on_benchmark_networks(
    benchmark, parameter, step, expected_pressure_slope
):
    wntr = pytest.importorskip("wntr")
    root = Path(__file__).resolve().parents[1]
    inp_path = root / "benchmarks" / benchmark / f"{benchmark}.inp"
    if not inp_path.is_file():
        pytest.skip(f"benchmark fixture not found: {inp_path}")

    baseline = wntr.network.WaterNetworkModel(str(inp_path))
    junction_ids = tuple(baseline.junction_name_list)
    pipe_ids = tuple(baseline.pipe_name_list)

    if parameter == "demand_multiplier":
        target_ids = junction_ids
        original_state = {
            node_id: tuple(
                float(entry.base_value)
                for entry in baseline.get_node(node_id).demand_timeseries_list
            )
            for node_id in junction_ids
        }
    elif parameter == "pipe_roughness":
        target_ids = pipe_ids
        original_state = {
            pipe_id: float(baseline.get_link(pipe_id).roughness)
            for pipe_id in pipe_ids
        }
    else:
        target_ids = tuple(baseline.reservoir_name_list)
        assert target_ids
        original_state = {
            reservoir_id: float(baseline.get_node(reservoir_id).base_head)
            for reservoir_id in target_ids
        }

    result = run_oat_sensitivity(
        baseline,
        parameter=parameter,
        target_ids=target_ids,
        junction_ids=junction_ids,
        pipe_ids=pipe_ids,
        step=step,
    )

    assert result.backend == "wntr_epanet"
    assert result.simulation_mode == "steady_state"
    assert result.minus is not None
    assert result.plus is not None
    assert result.baseline.response.junction_ids == junction_ids
    assert result.baseline.response.pipe_ids == pipe_ids
    assert len(result.estimate_by_response) == len(junction_ids) + 2 * len(pipe_ids) + 2
    assert all(
        estimate.stencil == "central"
        and math.isfinite(estimate.derivative)
        for estimate in result.estimate_by_response.values()
    )
    for role in ("baseline", "minus", "plus"):
        _assert_pipe_flow_velocity_identity(
            baseline, getattr(result, role).response
        )
    if parameter == "reservoir_head_delta":
        _assert_uniform_reservoir_head_translation(result, step)

    # Repeat at half the perturbation size. This is a numerical stability
    # check, not a claim that every response derivative is globally converged.
    half_step_result = run_oat_sensitivity(
        baseline,
        parameter=parameter,
        target_ids=target_ids,
        junction_ids=junction_ids,
        pipe_ids=pipe_ids,
        step=step / 2.0,
    )
    assert half_step_result.minus is not None
    assert half_step_result.plus is not None
    # Compare every response-family derivative, not only the selected-set
    # minimum-pressure aggregate. The absolute floor accounts for the fact
    # that finite differences amplify the solver's raw-output resolution;
    # it scales inversely with the original parameter step. The 5% relative
    # criterion remains the principal local two-scale consistency gate.
    for response_key, estimate in result.estimate_by_response.items():
        half_estimate = half_step_result.estimate_by_response[response_key]
        if response_key.startswith("pressure[") or response_key == "minimum_pressure":
            raw_output_tolerance = 1e-3  # m, aligned with benchmark pressure parity
        elif response_key.startswith("flow["):
            raw_output_tolerance = 1e-8  # m^3/s, aligned with flow parity
        else:
            raw_output_tolerance = 1e-4  # m/s, aligned with velocity parity
        derivative_absolute_floor = 3.0 * raw_output_tolerance / step
        assert half_estimate.derivative == pytest.approx(
            estimate.derivative,
            rel=0.05,
            abs=derivative_absolute_floor,
        ), (
            f"two-scale derivative instability for {response_key} "
            f"on {benchmark}/{parameter}: full={estimate.derivative!r}, "
            f"half={half_estimate.derivative!r}, "
            f"absolute_floor={derivative_absolute_floor!r}"
        )

    minimum_pressure_slope = result.estimate_by_response["minimum_pressure"].derivative
    if expected_pressure_slope == "negative":
        assert minimum_pressure_slope < 0.0
    elif expected_pressure_slope == "positive":
        assert minimum_pressure_slope > 0.0
    else:
        # Raising every reservoir head by the same delta translates the
        # steady-state pressure field by that delta without changing gradients.
        assert minimum_pressure_slope == pytest.approx(1.0, rel=0.02, abs=0.02)

    if parameter == "demand_multiplier":
        current_state = {
            node_id: tuple(
                float(entry.base_value)
                for entry in baseline.get_node(node_id).demand_timeseries_list
            )
            for node_id in junction_ids
        }
    elif parameter == "pipe_roughness":
        current_state = {
            pipe_id: float(baseline.get_link(pipe_id).roughness)
            for pipe_id in pipe_ids
        }
    else:
        current_state = {
            reservoir_id: float(baseline.get_node(reservoir_id).base_head)
            for reservoir_id in target_ids
        }
    assert current_state == original_state

    # An identical repeat must reproduce every raw response and derivative.
    # This checks deterministic execution at the same parameter step, distinct
    # from the half-step numerical-stability comparison above.
    repeated_result = run_oat_sensitivity(
        baseline,
        parameter=parameter,
        target_ids=target_ids,
        junction_ids=junction_ids,
        pipe_ids=pipe_ids,
        step=step,
    )
    for role in ("baseline", "minus", "plus"):
        first_response = getattr(result, role).response
        repeated_response = getattr(repeated_result, role).response
        assert repeated_response.pressures_m == pytest.approx(
            first_response.pressures_m, rel=1e-10, abs=1e-10
        )
        assert repeated_response.flows_m3_s == pytest.approx(
            first_response.flows_m3_s, rel=1e-10, abs=1e-10
        )
        assert repeated_response.velocities_m_s == pytest.approx(
            first_response.velocities_m_s, rel=1e-10, abs=1e-10
        )
    assert repeated_result.estimate_by_response.keys() == result.estimate_by_response.keys()
    for response_key, estimate in result.estimate_by_response.items():
        assert repeated_result.estimate_by_response[response_key].derivative == pytest.approx(
            estimate.derivative, rel=1e-10, abs=1e-10
        )


@pytest.mark.parametrize("benchmark", ["hanoi", "twoloop"])
def test_fast_epanet_matches_wntr_for_baseline_steady_state(benchmark):
    """Compare pressure, signed flow, and velocity in canonical SI units."""
    wntr = pytest.importorskip("wntr")
    root = Path(__file__).resolve().parents[1]
    inp_path = root / "benchmarks" / benchmark / f"{benchmark}.inp"
    if not inp_path.is_file():
        pytest.skip(f"benchmark fixture not found: {inp_path}")

    network = wntr.network.WaterNetworkModel(str(inp_path))
    pipe_ids = tuple(network.pipe_name_list)
    junction_ids = tuple(network.junction_name_list)
    diameters = tuple(
        float(network.get_link(pipe_id).diameter) for pipe_id in pipe_ids
    )

    reference = _run_hydraulic_simulation_result(
        network, diameters, pipe_ids, junction_ids
    )
    assert reference.converged

    solver = FastEpanetSolver(network, pipe_ids, junction_ids)
    try:
        fast = solver.solve_result(diameters)
    finally:
        solver.close()

    assert fast.converged
    # Match the existing Fast Solver startup-validation tolerances.
    np.testing.assert_allclose(fast.pressures, reference.pressures, atol=1e-3, rtol=0)
    np.testing.assert_allclose(fast.velocities, reference.velocities, atol=1e-4, rtol=0)
    assert fast.flows is not None
    np.testing.assert_allclose(
        fast.flows, reference.flows, atol=1e-8, rtol=1e-6
    )



@pytest.mark.parametrize("benchmark", ["hanoi", "twoloop"])
@pytest.mark.parametrize(
    ("parameter", "step"),
    [
        ("demand_multiplier", 0.01),
        ("pipe_roughness", 1.3),
        ("reservoir_head_delta", 0.1),
    ],
)
def test_fast_oat_matches_wntr_for_physical_parameter_scenarios(
    benchmark, parameter, step
):
    """Cross-validate baseline/minus/plus responses and derivatives per family."""
    wntr = pytest.importorskip("wntr")
    root = Path(__file__).resolve().parents[1]
    inp_path = root / "benchmarks" / benchmark / f"{benchmark}.inp"
    if not inp_path.is_file():
        pytest.skip(f"benchmark fixture not found: {inp_path}")

    baseline = wntr.network.WaterNetworkModel(str(inp_path))
    junction_ids = tuple(baseline.junction_name_list)
    pipe_ids = tuple(baseline.pipe_name_list)
    if parameter == "demand_multiplier":
        target_ids = junction_ids
    elif parameter == "pipe_roughness":
        target_ids = pipe_ids
    else:
        target_ids = tuple(baseline.reservoir_name_list)

    reference = run_oat_sensitivity(
        baseline,
        parameter=parameter,
        target_ids=target_ids,
        junction_ids=junction_ids,
        pipe_ids=pipe_ids,
        step=step,
        backend="wntr_epanet",
    )
    fast = run_oat_sensitivity(
        baseline,
        parameter=parameter,
        target_ids=target_ids,
        junction_ids=junction_ids,
        pipe_ids=pipe_ids,
        step=step,
        backend="fast_epanet",
    )

    assert fast.backend == "fast_epanet"
    assert reference.backend == "wntr_epanet"
    for role in ("baseline", "minus", "plus"):
        reference_response = getattr(reference, role).response
        fast_response = getattr(fast, role).response
        _assert_pipe_flow_velocity_identity(baseline, reference_response)
        _assert_pipe_flow_velocity_identity(baseline, fast_response)
        np.testing.assert_allclose(
            fast_response.pressures_m,
            reference_response.pressures_m,
            atol=1e-3,
            rtol=0,
        )
        np.testing.assert_allclose(
            fast_response.flows_m3_s,
            reference_response.flows_m3_s,
            atol=1e-8,
            rtol=1e-6,
        )
        np.testing.assert_allclose(
            fast_response.velocities_m_s,
            reference_response.velocities_m_s,
            atol=1e-4,
            rtol=0,
        )

    if parameter == "reservoir_head_delta":
        _assert_uniform_reservoir_head_translation(reference, step)
        _assert_uniform_reservoir_head_translation(fast, step)

    assert fast.estimate_by_response.keys() == reference.estimate_by_response.keys()
    for response_key, reference_estimate in reference.estimate_by_response.items():
        fast_estimate = fast.estimate_by_response[response_key]
        # Compare derivatives at a tolerance scaled to the corresponding
        # response family; raw scenario parity above remains the stricter
        # primary gate for the backend contract.
        if response_key.startswith("pressure[") or response_key == "minimum_pressure":
            absolute_tolerance = 2e-2 / step
        elif response_key.startswith("flow["):
            absolute_tolerance = 2e-8 / step
        else:
            absolute_tolerance = 2e-4 / step
        assert fast_estimate.derivative == pytest.approx(
            reference_estimate.derivative,
            rel=1e-3,
            abs=absolute_tolerance,
        )
