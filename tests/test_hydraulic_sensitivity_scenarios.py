from copy import deepcopy
from types import SimpleNamespace

import pytest

from wds_optimizer.hydraulics.sensitivity import (
    apply_demand_multiplier,
    apply_pipe_roughness,
    apply_reservoir_head_delta,
    build_isolated_scenario,
)


class DemandEntry:
    def __init__(self, base_value, pattern_name=None, category=None):
        self.base_value = base_value
        self.pattern_name = pattern_name
        self.category = category


class FakeNetwork:
    def __init__(self):
        self.junctions = {
            "J1": SimpleNamespace(demand_timeseries_list=[
                DemandEntry(0.01, "PAT1", "domestic"),
                DemandEntry(0.002, None, "industrial"),
            ]),
            "J2": SimpleNamespace(demand_timeseries_list=[
                DemandEntry(0.02, None, "domestic")
            ]),
        }
        self.pipes = {
            "P1": SimpleNamespace(roughness=130.0, diameter=0.2, length=100.0),
            "P2": SimpleNamespace(roughness=120.0, diameter=0.3, length=200.0),
        }
        self.reservoirs = {
            "R1": SimpleNamespace(base_head=100.0),
            "R2": SimpleNamespace(base_head=110.0),
        }
        self.options = SimpleNamespace(hydraulic=SimpleNamespace(headloss="H-W"))
        self.junction_name_list = list(self.junctions)
        self.pipe_name_list = list(self.pipes)
        self.reservoir_name_list = list(self.reservoirs)

    def get_node(self, name):
        if name in self.junctions:
            return self.junctions[name]
        return self.reservoirs[name]

    def get_link(self, name):
        return self.pipes[name]


def test_demand_multiplier_scales_each_entry_and_preserves_metadata():
    wn = FakeNetwork()
    before = [(e.pattern_name, e.category) for e in wn.junctions["J1"].demand_timeseries_list]
    applied = apply_demand_multiplier(wn, ["J1"], 1.5)
    assert applied == {"J1": (0.015, 0.003)}
    assert [(e.pattern_name, e.category) for e in wn.junctions["J1"].demand_timeseries_list] == before
    assert wn.junctions["J2"].demand_timeseries_list[0].base_value == 0.02


def test_demand_multiplier_zero_allowed_negative_and_nonfinite_rejected():
    wn = FakeNetwork()
    assert apply_demand_multiplier(wn, ["J1"], 0.0) == {"J1": (0.0, 0.0)}
    with pytest.raises(ValueError, match="non-negative"):
        apply_demand_multiplier(wn, ["J1"], -0.1)
    with pytest.raises(ValueError, match="finite"):
        apply_demand_multiplier(wn, ["J1"], float("nan"))


def test_demand_multiplier_rejects_empty_unknown_and_duplicate_targets():
    wn = FakeNetwork()
    with pytest.raises(ValueError, match="must not be empty"):
        apply_demand_multiplier(wn, [], 1.0)
    with pytest.raises(ValueError, match="Unknown junction"):
        apply_demand_multiplier(wn, ["R1"], 1.0)
    with pytest.raises(ValueError, match="duplicates"):
        apply_demand_multiplier(wn, ["J1", "J1"], 1.0)


def test_pipe_roughness_only_changes_selected_hazen_williams_pipes():
    wn = FakeNetwork()
    original_geometry = (wn.pipes["P1"].diameter, wn.pipes["P1"].length)
    assert apply_pipe_roughness(wn, ["P1"], 140.0) == {"P1": 140.0}
    assert wn.pipes["P1"].roughness == 140.0
    assert wn.pipes["P2"].roughness == 120.0
    assert (wn.pipes["P1"].diameter, wn.pipes["P1"].length) == original_geometry


def test_pipe_roughness_rejects_other_formulas_bad_values_and_nonpipes():
    wn = FakeNetwork()
    wn.options.hydraulic.headloss = "D-W"
    with pytest.raises(ValueError, match="Hazen-Williams only"):
        apply_pipe_roughness(wn, ["P1"], 130.0)
    wn.options.hydraulic.headloss = "H-W"
    with pytest.raises(ValueError, match="positive"):
        apply_pipe_roughness(wn, ["P1"], 0.0)
    with pytest.raises(ValueError, match="Unknown pipe"):
        apply_pipe_roughness(wn, ["R1"], 130.0)


def test_reservoir_head_delta_changes_only_selected_reservoirs_and_checks_bounds():
    wn = FakeNetwork()
    assert apply_reservoir_head_delta(
        wn, ["R1"], -2.5, minimum_head_m=90.0
    ) == {"R1": 97.5}
    assert wn.reservoirs["R2"].base_head == 110.0
    with pytest.raises(ValueError, match="below"):
        apply_reservoir_head_delta(wn, ["R1"], -20.0, minimum_head_m=95.0)


def test_isolated_scenario_preserves_baseline_and_records_provenance():
    baseline = FakeNetwork()
    before = deepcopy(baseline)
    scenario = build_isolated_scenario(
        baseline, parameter="demand_multiplier", target_ids=["J1"], value=1.2
    )
    assert scenario.network is not baseline
    assert scenario.network.junctions["J1"].demand_timeseries_list[0].base_value == pytest.approx(0.012)
    assert baseline.junctions["J1"].demand_timeseries_list[0].base_value == before.junctions["J1"].demand_timeseries_list[0].base_value
    assert scenario.provenance.target_ids == ("J1",)
    assert scenario.provenance.units == "dimensionless"


def test_scenario_order_does_not_cross_contaminate_baseline():
    baseline = FakeNetwork()
    first = build_isolated_scenario(
        baseline, parameter="pipe_roughness", target_ids=["P1"], value=135.0
    )
    build_isolated_scenario(
        baseline, parameter="reservoir_head_delta", target_ids=["R1"], value=5.0
    )
    repeated = build_isolated_scenario(
        baseline, parameter="pipe_roughness", target_ids=["P1"], value=135.0
    )
    assert first.network.pipes["P1"].roughness == repeated.network.pipes["P1"].roughness
    assert first.network.reservoirs["R1"].base_head == repeated.network.reservoirs["R1"].base_head


def test_scenario_rejects_unknown_parameter():
    with pytest.raises(ValueError, match="Unsupported"):
        build_isolated_scenario(
            FakeNetwork(), parameter="arbitrary_attribute", target_ids=["J1"], value=1.0
        )



def test_real_wntr_network_clone_and_adapters_preserve_baseline():
    wntr = pytest.importorskip("wntr")
    baseline = wntr.network.WaterNetworkModel()
    baseline.add_reservoir("R1", base_head=100.0)
    baseline.add_junction("J1", base_demand=0.01, elevation=0.0)
    baseline.get_node("J1").add_demand(
        base=0.002, pattern_name=None, category="industrial"
    )
    baseline.add_pipe(
        "P1", "R1", "J1", length=100.0, diameter=0.2,
        roughness=130.0, minor_loss=0.0, initial_status="OPEN",
    )
    baseline_demands = [
        (entry.base_value, entry.pattern_name, entry.category)
        for entry in baseline.get_node("J1").demand_timeseries_list
    ]

    scenario = build_isolated_scenario(
        baseline, parameter="demand_multiplier", target_ids=["J1"], value=2.0
    )
    assert scenario.network is not baseline
    assert [
        (entry.base_value, entry.pattern_name, entry.category)
        for entry in scenario.network.get_node("J1").demand_timeseries_list
    ] == [
        (base * 2.0, pattern, category)
        for base, pattern, category in baseline_demands
    ]
    assert [
        (entry.base_value, entry.pattern_name, entry.category)
        for entry in baseline.get_node("J1").demand_timeseries_list
    ] == baseline_demands

    roughness_scenario = build_isolated_scenario(
        baseline, parameter="pipe_roughness", target_ids=["P1"], value=145.0
    )
    assert roughness_scenario.network.get_link("P1").roughness == 145.0
    assert baseline.get_link("P1").roughness == 130.0

    head_scenario = build_isolated_scenario(
        baseline, parameter="reservoir_head_delta", target_ids=["R1"], value=3.0
    )
    assert head_scenario.network.get_node("R1").base_head == 103.0
    assert baseline.get_node("R1").base_head == 100.0
