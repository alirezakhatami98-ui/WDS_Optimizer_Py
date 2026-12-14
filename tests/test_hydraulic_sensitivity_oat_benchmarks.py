import math
from pathlib import Path

import pytest

from wds_optimizer.hydraulics.sensitivity import run_oat_sensitivity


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
    half_step_slope = half_step_result.estimate_by_response[
        "minimum_pressure"
    ].derivative
    assert half_step_slope == pytest.approx(
        result.estimate_by_response["minimum_pressure"].derivative,
        rel=0.05,
        abs=1e-6,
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
