"""Tests for the pure read-only network element inspector model."""

from __future__ import annotations

import pytest
import wntr

from wds_optimizer.app.map_inspector import build_element_inspector


NETWORK_INP = """\
[TITLE]
Inspector fixture

[JUNCTIONS]
J1  5  0.001

[RESERVOIRS]
R1  50

[TANKS]
T1  100  10  0  20  30  0

[PIPES]
P1  R1  J1  1000  200  100  0  Open

[COORDINATES]
R1  0  0
J1  100  0
T1  200  0

[OPTIONS]
Units      LPS
Headloss   H-W

[END]
"""


@pytest.fixture
def network(tmp_path):
    path = tmp_path / "inspector.inp"
    path.write_text(NETWORK_INP, encoding="utf-8")
    return wntr.network.WaterNetworkModel(str(path))


def _fields(model, section_index=0):
    return {
        item["label"]: item["value"]
        for item in model["sections"][section_index]["fields"]
    }


def test_junction_inspector_separates_model_and_run_values(network):
    model = build_element_inspector(
        network,
        ("node", "J1"),
        units={"LengthUnit": "m", "PressureUnit": "m"},
        pressures={"J1": 24.5},
        pmin=20.0,
        pmax=30.0,
        run_label="GA / run 2",
    )

    assert model["title"] == "Junction · J1"
    static = _fields(model)
    run = _fields(model, 1)
    assert static["Element type"] == "Junction"
    assert static["Elevation"] == "5.000 m"
    assert "Base demand" in static
    assert run["Simulated pressure"] == "24.500 m"
    assert run["Pressure constraint status"] == "Within enabled pressure limits"
    assert model["sections"][1]["title"] == "GA / run 2"


def test_junction_missing_run_value_is_explicit(network):
    model = build_element_inspector(network, ("node", "J1"))
    run = _fields(model, 1)
    assert run["Simulated pressure"] == "Not available"
    assert run["Pressure constraint status"] == "Not available"


def test_reservoir_inspector_does_not_label_head_as_pressure(network):
    model = build_element_inspector(
        network, ("node", "R1"), units={"LengthUnit": "m"}
    )

    fields = _fields(model)
    assert model["title"] == "Reservoir · R1"
    assert fields["Base head"] == "50.000 m"
    assert "Simulated pressure" not in fields


def test_tank_inspector_exposes_configured_geometry(network):
    model = build_element_inspector(
        network,
        ("node", "T1"),
        units={"LengthUnit": "m", "DiameterUnit": "mm"},
    )

    fields = _fields(model)
    assert model["title"] == "Tank · T1"
    assert fields["Elevation"] == "100.000 m"
    assert fields["Initial level"] == "10.000 m"
    assert fields["Minimum level"] == "0.000 m"
    assert fields["Maximum level"] == "20.000 m"
    assert fields["Diameter"] == "30,000.000 mm"
    assert fields["Minimum volume"] == "0.000 m³"


def test_pipe_inspector_distinguishes_configured_and_solution_diameter(network):
    model = build_element_inspector(
        network,
        ("link", "P1"),
        units={"LengthUnit": "m", "DiameterUnit": "mm", "VelocityUnit": "m/s"},
        velocities={"P1": 1.25},
        diameters={"P1": 250.0},
        fixed_pipe_names={"P1"},
        run_label="PSO / run 1",
    )

    static = _fields(model)
    run = _fields(model, 1)
    assert model["title"] == "Pipe · P1"
    assert static["Start node"] == "R1"
    assert static["End node"] == "J1"
    assert static["Length"] == "1,000.000 m"
    assert static["Configured diameter"] == "200.000 mm"
    assert static["Design status"] == "Fixed"
    assert run["Simulated velocity"] == "1.250 m/s"
    assert run["Optimized solution diameter"] == "250.000 mm"


def test_pipe_missing_run_values_are_explicit(network):
    model = build_element_inspector(network, ("link", "P1"))
    run = _fields(model, 1)
    assert run["Simulated velocity"] == "Not available"
    assert run["Optimized solution diameter"] == "Not available"


@pytest.mark.parametrize("identity", [None, ("node", "missing"), ("link", "missing")])
def test_stale_or_invalid_identity_returns_none(network, identity):
    assert build_element_inspector(network, identity) is None

def test_pipe_design_status_is_unknown_without_optimization_snapshot(network):
    model = build_element_inspector(network, ("link", "P1"))
    assert _fields(model)["Design status"] == "Not available (no optimization snapshot)"


@pytest.mark.parametrize(
    "pressure, expected",
    [(10.0, "Below Pmin"), (35.0, "Above Pmax")],
)
def test_junction_pressure_constraint_status(network, pressure, expected):
    model = build_element_inspector(
        network,
        ("node", "J1"),
        pressures={"J1": pressure},
        pmin=20.0,
        pmax=30.0,
    )
    assert _fields(model, 1)["Pressure constraint status"] == expected
