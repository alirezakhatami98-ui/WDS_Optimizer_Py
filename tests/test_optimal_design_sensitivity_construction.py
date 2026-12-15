import copy

import numpy as np
import pytest

from wds_optimizer.experiments.optimal_design_sensitivity.construction import (
    build_scenario_problem,
    calculate_constraint_margins,
    generate_run_seeds,
)
from wds_optimizer.optimization.constraints import check_constraints


def test_seed_schedule_matches_existing_run_experiment_procedure():
    actual = generate_run_seeds(42, 30)
    rng = np.random.default_rng(42)
    expected = rng.integers(0, 2**32 - 1, size=30, dtype=np.int64)
    expected = np.unique(expected)
    while len(expected) < 30:
        extra = rng.integers(0, 2**32 - 1, size=30 - len(expected))
        expected = np.unique(np.concatenate([expected, extra]))
    expected = tuple(int(seed) for seed in expected[:30])
    assert actual == expected
    assert actual == generate_run_seeds(42, 30)
    assert len(actual) == len(set(actual)) == 30


@pytest.mark.parametrize(
    "master_seed,count",
    [(-1, 3), (True, 3), (42, 0), (42, -1), (42, True)],
)
def test_seed_schedule_rejects_invalid_arguments(master_seed, count):
    with pytest.raises(ValueError):
        generate_run_seeds(master_seed, count)


class _Link:
    def __init__(self, length, diameter):
        self.length = length
        self.diameter = diameter


class _Network:
    def __init__(self, *, demand=1.0):
        self.pipe_name_list = ["p1", "p2"]
        self.junction_name_list = ["j1"]
        self.links = {"p1": _Link(100.0, 0.3), "p2": _Link(200.0, 0.4)}
        self.demand = demand

    def get_link(self, name):
        return self.links[name]


def _baseline_problem():
    wn = _Network()
    return {
        "wn": wn,
        "pipe_names": ["p1", "p2"],
        "junction_names": ["j1"],
        "Din": np.array([0.1, 0.2]),
        "Cost": np.array([1.0, 2.0]),
        "D": np.array([0.1, 0.2]),
        "NP": 2,
        "L": np.array([100.0, 200.0]),
        "InitialD": np.array([0.3, 0.4]),
        "FixedPipes": np.array([], dtype=int),
        "VariablePipes": np.array([0, 1]),
        "Constraints": {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": False, "value": 3.0},
        },
        "Units": {"System": "SI"},
    }


def test_scenario_problem_isolated_and_preserves_optimization_inputs():
    baseline = _baseline_problem()
    scenario = copy.deepcopy(baseline["wn"])
    scenario.demand = 1.1
    built = build_scenario_problem(baseline, scenario)

    assert built["wn"] is not scenario
    assert built["wn"] is not baseline["wn"]
    assert built["wn"].demand == pytest.approx(1.1)
    assert built["pipe_names"] == baseline["pipe_names"]
    assert built["junction_names"] == baseline["junction_names"]
    for key in ("Din", "Cost", "D", "L", "InitialD", "FixedPipes", "VariablePipes"):
        assert np.array_equal(built[key], baseline[key])
        assert not np.shares_memory(built[key], baseline[key])
    assert built["Constraints"] == baseline["Constraints"]
    assert built["Constraints"] is not baseline["Constraints"]
    assert built["Units"] == baseline["Units"]
    assert built["Units"] is not baseline["Units"]


def test_scenario_problem_rejects_changed_topology_or_pipe_design_baseline():
    baseline = _baseline_problem()
    changed_topology = _Network()
    changed_topology.pipe_name_list = ["p2", "p1"]
    with pytest.raises(ValueError, match="pipe IDs/order"):
        build_scenario_problem(baseline, changed_topology)

    changed_diameter = _Network()
    changed_diameter.links["p1"].diameter = 0.31
    with pytest.raises(ValueError, match="diameters"):
        build_scenario_problem(baseline, changed_diameter)


def _constraints():
    return {
        "Pmin": {"enabled": True, "value": 30.0},
        "Pmax": {"enabled": True, "value": 80.0},
        "Vmin": {"enabled": True, "value": 0.0},
        "Vmax": {"enabled": True, "value": 2.0},
    }


def test_constraint_margins_align_ids_and_match_aggregate_check():
    pressures = np.array([25.0, 40.0, 90.0])
    velocities = np.array([0.0, 2.5])
    constraints = _constraints()
    margins = calculate_constraint_margins(
        pressures, velocities, constraints,
        ["j1", "j2", "j3"], ["p1", "p2"],
    )

    assert margins["Pmin"].attaining_element_id == "j1"
    assert margins["Pmin"].minimum_margin == pytest.approx(-5.0)
    assert margins["Pmin"].violating_count == 1
    assert margins["Pmax"].attaining_element_id == "j3"
    assert margins["Vmax"].attaining_element_id == "p2"
    assert margins["Vmin"].violating_count == 0

    expected_violation, expected_feasible = check_constraints(
        pressures, velocities, constraints, True
    )
    calculated_violation = sum(
        item.mean_normalized_violation
        for item in margins.values() if item.enabled
    )
    assert calculated_violation == pytest.approx(expected_violation)
    assert (calculated_violation == 0.0) is expected_feasible


def test_disabled_constraint_margins_are_reported_but_not_aggregated():
    constraints = _constraints()
    constraints["Pmax"]["enabled"] = False
    margins = calculate_constraint_margins(
        [25.0, 40.0], [1.0], constraints, ["j1", "j2"], ["p1"]
    )
    assert margins["Pmax"].enabled is False
    assert margins["Pmax"].violating_count == 0
    # check_constraints averages each enabled family over its own
    # element domain: the Pmin violation is 5/30 at one of two junctions.
    calculated = sum(
        item.mean_normalized_violation
        for item in margins.values() if item.enabled
    )
    expected, feasible = check_constraints(
        [25.0, 40.0], [1.0], constraints, True
    )
    assert calculated == pytest.approx(5.0 / (30.0 * 2))
    assert calculated == pytest.approx(expected)
    assert feasible is False


def test_constraint_margin_rejects_misaligned_or_nonfinite_inputs():
    with pytest.raises(ValueError, match="length"):
        calculate_constraint_margins(
            [30.0], [1.0], _constraints(), ["j1", "j2"], ["p1"]
        )
    with pytest.raises(ValueError, match="finite"):
        calculate_constraint_margins(
            [float("nan")], [1.0], _constraints(), ["j1"], ["p1"]
        )
