import math
from pathlib import Path

import pytest

from wds_optimizer.hydraulics.sensitivity import run_oat_sensitivity


@pytest.mark.parametrize("benchmark", ["hanoi", "twoloop"])
def test_wntr_oat_demand_multiplier_on_benchmark_networks(benchmark):
    wntr = pytest.importorskip("wntr")
    root = Path(__file__).resolve().parents[1]
    inp_path = root / "benchmarks" / benchmark / f"{benchmark}.inp"
    if not inp_path.is_file():
        pytest.skip(f"benchmark fixture not found: {inp_path}")

    baseline = wntr.network.WaterNetworkModel(str(inp_path))
    junction_ids = tuple(baseline.junction_name_list)
    pipe_ids = tuple(baseline.pipe_name_list)
    original_demands = {
        node_id: tuple(
            float(entry.base_value)
            for entry in baseline.get_node(node_id).demand_timeseries_list
        )
        for node_id in junction_ids
    }

    result = run_oat_sensitivity(
        baseline,
        parameter="demand_multiplier",
        target_ids=junction_ids,
        junction_ids=junction_ids,
        pipe_ids=pipe_ids,
        step=0.01,
    )

    assert result.backend == "wntr_epanet"
    assert result.simulation_mode == "steady_state"
    assert result.baseline.parameter_value == pytest.approx(1.0)
    assert result.minus.parameter_value == pytest.approx(0.99)
    assert result.plus.parameter_value == pytest.approx(1.01)
    assert result.baseline.response.junction_ids == junction_ids
    assert result.baseline.response.pipe_ids == pipe_ids
    assert len(result.estimate_by_response) == len(junction_ids) + 2 * len(pipe_ids) + 2
    assert all(
        value == original_demands[node_id]
        for node_id, value in (
            (
                node_id,
                tuple(
                    float(entry.base_value)
                    for entry in baseline.get_node(node_id).demand_timeseries_list
                ),
            )
            for node_id in junction_ids
        )
    )
    assert all(
        estimate.stencil == "central"
        for estimate in result.estimate_by_response.values()
    )
    assert all(
        math.isfinite(estimate.derivative)
        for estimate in result.estimate_by_response.values()
    )
