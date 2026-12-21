from types import SimpleNamespace

import pytest

from wds_optimizer.hydraulics.sensitivity import (
    HydraulicResponseError,
    HydraulicSensitivityResponse,
    run_oat_sensitivity,
)
from wds_optimizer.hydraulics.sensitivity.oat import (
    HydraulicSensitivityExecutionError,
)


class _Demand:
    def __init__(self, base_value):
        self.base_value = base_value
        self.pattern_name = None
        self.category = "base"


class _Node:
    def __init__(self, base_value=10.0):
        self.demand_timeseries_list = [_Demand(base_value)]
        self.base_head = 100.0


class _Link:
    def __init__(self, roughness=130.0):
        self.roughness = roughness
        self.diameter = 0.3


class _Network:
    def __init__(self, demand=100.0, roughness=130.0):
        self.junction_name_list = ["J1"]
        self.pipe_name_list = ["P1"]
        self.reservoir_name_list = ["R1"]
        self._nodes = {"J1": _Node(demand), "R1": _Node()}
        self._links = {"P1": _Link(roughness)}
        self.options = SimpleNamespace(
            hydraulic=SimpleNamespace(headloss="H-W")
        )

    def get_node(self, name):
        return self._nodes[name]

    def get_link(self, name):
        return self._links[name]


def _response(pressure, flow=1.0, velocity=0.5):
    return HydraulicSensitivityResponse(
        junction_ids=("J1",),
        pressures_m=(pressure,),
        pipe_ids=("P1",),
        flows_m3_s=(flow,),
        velocities_m_s=(velocity,),
        minimum_pressure_m=pressure,
        minimum_pressure_junction_id="J1",
        maximum_velocity_m_s=velocity,
        maximum_velocity_pipe_id="P1",
    )


def test_oat_runs_three_isolated_scenarios_and_estimates_all_response_types(monkeypatch):
    import wds_optimizer.hydraulics.sensitivity.oat as oat

    baseline = _Network(demand=100.0)
    observed = []

    def fake_run(scenario, *, junction_ids, pipe_ids):
        factor = scenario.provenance.requested_value
        demand = scenario.network.get_node("J1").demand_timeseries_list[0].base_value
        observed.append((factor, demand))
        return _response(
            pressure=10.0 + 20.0 * factor,
            flow=0.2 + 2.0 * factor,
            velocity=0.1 + 0.5 * factor,
        )

    monkeypatch.setattr(oat, "run_wntr_scenario", fake_run)
    result = run_oat_sensitivity(
        baseline,
        parameter="demand_multiplier",
        target_ids=("J1",),
        junction_ids=("J1",),
        pipe_ids=("P1",),
        step=0.1,
    )

    assert [item[0] for item in observed] == pytest.approx([1.0, 0.9, 1.1])
    assert [item[1] for item in observed] == pytest.approx([100.0, 90.0, 110.0])
    assert baseline.get_node("J1").demand_timeseries_list[0].base_value == 100.0
    estimates = result.estimate_by_response
    assert estimates["pressure[J1]"].derivative == pytest.approx(20.0)
    assert estimates["flow[P1]"].derivative == pytest.approx(2.0)
    assert estimates["velocity[P1]"].derivative == pytest.approx(0.5)
    assert estimates["minimum_pressure"].derivative == pytest.approx(20.0)
    assert estimates["maximum_velocity"].derivative == pytest.approx(0.5)
    assert estimates["pressure[J1]"].stencil == "central"


def test_oat_uses_explicit_forward_stencil_at_demand_lower_bound(monkeypatch):
    import wds_optimizer.hydraulics.sensitivity.oat as oat

    baseline = _Network(demand=100.0)
    calls = []

    def fake_run(scenario, *, junction_ids, pipe_ids):
        value = scenario.provenance.requested_value
        calls.append(value)
        return _response(pressure=5.0 + 3.0 * value)

    monkeypatch.setattr(oat, "run_wntr_scenario", fake_run)
    result = run_oat_sensitivity(
        baseline,
        parameter="demand_multiplier",
        target_ids=("J1",),
        junction_ids=("J1",),
        pipe_ids=("P1",),
        step=1.1,
    )

    estimate = result.estimate_by_response["pressure[J1]"]
    assert calls == pytest.approx([1.0, 2.1])
    assert result.minus is None
    assert estimate.stencil == "forward"
    assert estimate.minus_unavailable_reason
    assert estimate.derivative == pytest.approx(3.0)


def test_oat_does_not_convert_hydraulic_failure_into_one_sided_estimate(monkeypatch):
    import wds_optimizer.hydraulics.sensitivity.oat as oat

    baseline = _Network()
    calls = []

    def fake_run(scenario, *, junction_ids, pipe_ids):
        value = scenario.provenance.requested_value
        calls.append(value)
        if value > 1.0:
            raise HydraulicResponseError("not converged")
        return _response(pressure=10.0 * value)

    monkeypatch.setattr(oat, "run_wntr_scenario", fake_run)
    with pytest.raises(HydraulicSensitivityExecutionError, match="not treated as a physical bound"):
        run_oat_sensitivity(
            baseline,
            parameter="demand_multiplier",
            target_ids=("J1",),
            junction_ids=("J1",),
            pipe_ids=("P1",),
            step=0.1,
        )
    assert calls == pytest.approx([1.0, 0.9, 1.1])


def test_oat_rejects_heterogeneous_roughness_for_scalar_parameter(monkeypatch):
    baseline = _Network(roughness=120.0)
    baseline.pipe_name_list = ["P1", "P2"]
    baseline._links["P2"] = _Link(130.0)

    with pytest.raises(ValueError, match="identical baseline"):
        run_oat_sensitivity(
            baseline,
            parameter="pipe_roughness",
            target_ids=("P1", "P2"),
            junction_ids=("J1",),
            pipe_ids=("P1",),
            step=5.0,
        )


def test_oat_rejects_invalid_step_and_bounds(monkeypatch):
    baseline = _Network()
    kwargs = dict(
        parameter="demand_multiplier",
        target_ids=("J1",),
        junction_ids=("J1",),
        pipe_ids=("P1",),
    )
    with pytest.raises(ValueError, match="strictly positive"):
        run_oat_sensitivity(baseline, step=0.0, **kwargs)
    with pytest.raises(ValueError, match="above maximum_parameter"):
        run_oat_sensitivity(
            baseline, step=0.1,
            maximum_parameter=0.5, **kwargs
        )


def test_oat_allows_roughness_perturbation_exactly_at_positive_custom_lower_bound(
    monkeypatch,
):
    import wds_optimizer.hydraulics.sensitivity.oat as oat

    baseline = _Network(roughness=130.0)
    calls = []

    def fake_run(scenario, *, junction_ids, pipe_ids):
        value = scenario.provenance.requested_value
        calls.append(value)
        return _response(pressure=2.0 * value)

    monkeypatch.setattr(oat, "run_wntr_scenario", fake_run)
    result = run_oat_sensitivity(
        baseline,
        parameter="pipe_roughness",
        target_ids=("P1",),
        junction_ids=("J1",),
        pipe_ids=("P1",),
        step=5.0,
        minimum_parameter=125.0,
    )

    assert calls == pytest.approx([130.0, 125.0, 135.0])
    assert result.minus is not None
    assert result.minus.parameter_value == pytest.approx(125.0)
    assert result.estimate_by_response["pressure[J1]"].stencil == "central"
    assert result.estimate_by_response["pressure[J1]"].derivative == pytest.approx(2.0)