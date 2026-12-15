from __future__ import annotations

from types import SimpleNamespace

import pytest

from wds_optimizer.experiments.optimal_design_sensitivity.scenarios import (
    build_physical_scenarios,
)


class _Demand:
    def __init__(self, base_value):
        self.base_value = base_value


class _Link:
    def __init__(self, length=100.0, diameter=0.3, roughness=130.0):
        self.length = length
        self.diameter = diameter
        self.roughness = roughness


class _Node:
    def __init__(self, *, demand=0.0, base_head=None):
        self.demand_timeseries_list = [_Demand(demand)] if base_head is None else []
        if base_head is not None:
            self.base_head = base_head


class _Network:
    def __init__(self, *, headloss="H-W", reservoir_head=100.0):
        self.options = SimpleNamespace(
            hydraulic=SimpleNamespace(headloss=headloss)
        )
        self.pipe_name_list = ["P1", "P2"]
        self.junction_name_list = ["J1", "J2"]
        self.reservoir_name_list = ["R1"]
        self._links = {name: _Link() for name in self.pipe_name_list}
        self._nodes = {
            "J1": _Node(demand=0.01),
            "J2": _Node(demand=0.02),
            "R1": _Node(base_head=reservoir_head),
        }

    def get_link(self, name):
        return self._links[name]

    def get_node(self, name):
        return self._nodes[name]


def test_builds_six_independent_oat_scenarios_without_mutating_baseline():
    baseline = _Network()
    scenarios = build_physical_scenarios(baseline, "hanoi")

    assert tuple(scenarios) == (
        "demand_low", "demand_high", "roughness_low",
        "roughness_high", "reservoir_head_low", "reservoir_head_high",
    )
    assert [baseline.get_node("J1").demand_timeseries_list[0].base_value,
            baseline.get_node("J2").demand_timeseries_list[0].base_value] == [0.01, 0.02]
    assert baseline.get_link("P1").roughness == 130.0
    assert baseline.get_node("R1").base_head == 100.0

    low_demand = scenarios["demand_low"].network
    high_demand = scenarios["demand_high"].network
    assert low_demand.get_node("J1").demand_timeseries_list[0].base_value == pytest.approx(0.009)
    assert high_demand.get_node("J2").demand_timeseries_list[0].base_value == pytest.approx(0.022)
    assert scenarios["demand_low"].metadata["family"] == "demand_multiplier"
    assert scenarios["demand_low"].metadata["target_series_count"] == 2

    assert scenarios["roughness_low"].network.get_link("P1").roughness == 117.0
    assert scenarios["roughness_high"].network.get_link("P2").roughness == 143.0
    assert scenarios["roughness_low"].metadata["headloss_formula"] == "H-W"

    assert scenarios["reservoir_head_low"].network.get_node("R1").base_head == 93.0
    assert scenarios["reservoir_head_high"].network.get_node("R1").base_head == 107.0


def test_two_loop_reservoir_head_uses_network_specific_delta():
    baseline = _Network(reservoir_head=210.0)
    scenarios = build_physical_scenarios(baseline, "twoloop")

    assert scenarios["reservoir_head_low"].network.get_node("R1").base_head == 208.5
    assert scenarios["reservoir_head_high"].network.get_node("R1").base_head == 211.5


def test_roughness_scenarios_reject_non_hazen_williams_network():
    with pytest.raises(ValueError, match="requires Hazen-Williams"):
        build_physical_scenarios(_Network(headloss="D-W"), "hanoi")


def test_roughness_scenarios_reject_heterogeneous_baseline_values():
    network = _Network()
    network.get_link("P2").roughness = 125.0

    with pytest.raises(ValueError, match="expects C=130"):
        build_physical_scenarios(network, "hanoi")


def test_reservoir_scenario_rejects_unexpected_baseline_head():
    with pytest.raises(ValueError, match="baseline heads must all equal"):
        build_physical_scenarios(_Network(reservoir_head=99.0), "hanoi")


def test_unknown_benchmark_network_is_rejected():
    with pytest.raises(ValueError, match="Unsupported benchmark"):
        build_physical_scenarios(_Network(), "nytp")
