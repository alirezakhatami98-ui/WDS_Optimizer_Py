"""Contract tests for the versioned browser network-map payload."""

from __future__ import annotations

import json

import numpy as np
import pytest
import wntr

from wds_optimizer.app.inp_coordinates import read_inp_coordinate_names
from wds_optimizer.app.map_payload import (
    SCHEMA_VERSION,
    build_network_map_payload,
)


NETWORK_INP = """\
[TITLE]
Network map payload fixture

[JUNCTIONS]
J1  5  0.001
J2  0  0.002

[RESERVOIRS]
R1  50

[TANKS]
T1  100  10  0  20  30  0

[PIPES]
P1  R1  J1  1000  200  100  0  Open
P2  J1  J2   800  150  100  0  Open

[COORDINATES]
R1  -100  0
J1     0  0
J2   100  50
T1   200  0

[OPTIONS]
Units      LPS
Headloss   H-W

[END]
"""


@pytest.fixture
def network(tmp_path):
    path = tmp_path / "map_payload_fixture.inp"
    path.write_text(NETWORK_INP, encoding="utf-8")
    return wntr.network.WaterNetworkModel(str(path))


@pytest.fixture
def units():
    return {
        "FlowUnit": "LPS",
        "LengthUnit": "m",
        "DiameterUnit": "mm",
        "PressureUnit": "m",
        "VelocityUnit": "m/s",
    }


def _by_id(items):
    return {item["id"]: item for item in items}


def test_payload_is_versioned_json_and_uses_semantic_identity(network, units):
    payload = build_network_map_payload(network, units=units)

    assert payload["schema_version"] == SCHEMA_VERSION == 1
    assert payload["coordinate_space"] == "model_xy"
    assert len(payload["model_revision"]) == 64
    assert len(payload["view_revision"]) == 64
    assert set(_by_id(payload["nodes"])) == {"R1", "J1", "J2", "T1"}
    assert set(_by_id(payload["links"])) == {"P1", "P2"}
    assert set(_by_id(payload["inventory"]["nodes"])) == {"R1", "J1", "J2", "T1"}
    assert set(_by_id(payload["inventory"]["links"])) == {"P1", "P2"}
    assert _by_id(payload["links"])["P1"]["source"] == "R1"
    assert _by_id(payload["links"])["P1"]["target"] == "J1"
    assert json.loads(json.dumps(payload, allow_nan=False)) == payload


def test_missing_inp_coordinate_record_is_not_treated_as_origin(tmp_path, units):
    inp = NETWORK_INP.replace("J2   100  50\\n", "")
    path = tmp_path / "missing_coordinate.inp"
    path.write_text(inp, encoding="utf-8")

    network = wntr.network.WaterNetworkModel(str(path))
    coordinate_names = read_inp_coordinate_names(path)
    payload = build_network_map_payload(
        network, units=units, coordinate_node_names=coordinate_names
    )

    # WNTR supplies (0, 0) for a node without a coordinate row. The source
    # INP provenance must override that parser default.
    assert tuple(network.get_node("J2").coordinates) == (0.0, 0.0)
    assert "J2" not in _by_id(payload["nodes"])
    assert _by_id(payload["inventory"]["nodes"])["J2"]["coordinates"] is None
    assert "P2" not in _by_id(payload["links"])
    assert _by_id(payload["inventory"]["links"])["P2"]["geometry"] is None


def test_explicit_origin_coordinate_remains_valid(tmp_path, units):
    path = tmp_path / "explicit_origin.inp"
    path.write_text(NETWORK_INP, encoding="utf-8")
    network = wntr.network.WaterNetworkModel(str(path))

    payload = build_network_map_payload(
        network,
        units=units,
        coordinate_node_names=read_inp_coordinate_names(path),
    )

    assert _by_id(payload["nodes"])["J1"]["coordinates"] == [0.0, 0.0]


def test_incomplete_coordinate_record_has_actionable_error(tmp_path):
    path = tmp_path / "incomplete_coordinate.inp"
    path.write_text(NETWORK_INP.replace("J2   100  50", "J2"), encoding="utf-8")

    with pytest.raises(ValueError, match=r"Invalid \\[COORDINATES\\].*J2.*node ID, X, and Y"):
        read_inp_coordinate_names(path)


def test_payload_contains_typed_inspector_model_attributes(network, units):
    payload = build_network_map_payload(
        network, units=units, fixed_pipe_names={"P1"}
    )
    nodes = _by_id(payload["nodes"])
    links = _by_id(payload["links"])

    assert nodes["J1"]["kind"] == "junction"
    assert nodes["J1"]["model"]["elevation"] == {
        "value": 5.0, "unit": "m", "status": "available"
    }
    assert nodes["J1"]["model"]["base_demand"]["unit"] == "m^3/s"
    assert nodes["R1"]["model"]["base_head"]["value"] == 50.0
    assert nodes["T1"]["kind"] == "tank"
    assert nodes["T1"]["model"]["diameter"]["value"] == pytest.approx(30000.0)

    assert links["P1"]["model"]["length"]["value"] == 1000.0
    assert links["P1"]["model"]["configured_diameter"]["value"] == 200.0
    assert links["P1"]["model"]["design_status"] == "fixed"
    assert links["P2"]["model"]["design_status"] == "variable"
    assert links["P1"]["model"]["initial_status"] == "Open"


def test_pipe_payload_preserves_intermediate_model_space_vertices(network, units):
    network.get_link("P1").vertices = [(25.0, 12.0)]

    payload = build_network_map_payload(network, units=units)
    pipe = _by_id(payload["links"])["P1"]

    assert pipe["geometry"] == [
        [-100.0, 0.0], [25.0, 12.0], [0.0, 0.0]
    ]


def test_invalid_pipe_vertices_are_omitted_with_diagnostics(network, units):
    network.get_link("P1").vertices = [(np.nan, 12.0)]

    payload = build_network_map_payload(network, units=units)
    pipe = _by_id(payload["links"])["P1"]

    assert pipe["geometry"] == [[-100.0, 0.0], [0.0, 0.0]]
    assert any(
        item["code"] == "invalid_pipe_vertex_coordinates"
        and item["elements"] == ["P1"]
        and item["vertex_indices"] == [0]
        for item in payload["diagnostics"]
    )


def test_payload_carries_run_values_and_visualization_metadata(network, units):
    payload = build_network_map_payload(
        network,
        mode="velocity",
        units=units,
        pressures={"J1": 24.0, "J2": 31.0},
        velocities={"P1": 0.5, "P2": 1.5},
        diameters={"P1": 200.0, "P2": 250.0},
        pmin=20.0,
        pmax=40.0,
        vmin=0.2,
        vmax=2.0,
        fixed_pipe_names={"P1"},
        run_label="GA / run 3",
    )
    nodes = _by_id(payload["nodes"])
    links = _by_id(payload["links"])
    visualization = payload["visualization"]

    assert nodes["J1"]["run"]["pressure"] == {
        "value": 24.0, "status": "available", "unit": "m"
    }
    assert links["P2"]["run"]["velocity"]["value"] == 1.5
    assert links["P2"]["run"]["solution_diameter"]["unit"] == "mm"
    assert visualization["mode"] == "velocity"
    assert visualization["variable"] == "velocity"
    assert visualization["unit"] == "m/s"
    assert visualization["color_scale"] == "RdYlGn_r"
    assert visualization["color_domain"] == [0.0, 1.0]
    assert visualization["constraints"]["vmin"]["value"] == 0.2
    assert visualization["missing_value_style"] == "neutral"
    assert payload["run_label"] == "GA / run 3"


def test_missing_and_nonfinite_run_values_are_not_converted_to_zero(network, units):
    payload = build_network_map_payload(
        network,
        mode="velocity",
        units=units,
        velocities={"P1": np.nan, "P2": None},
    )
    links = _by_id(payload["links"])

    assert links["P1"]["run"]["velocity"] == {
        "value": None, "status": "invalid", "unit": "m/s"
    }
    assert links["P2"]["run"]["velocity"] == {
        "value": None, "status": "missing", "unit": "m/s"
    }
    assert any(
        item["code"] == "invalid_result_value"
        and item["elements"] == ["P1"]
        for item in payload["diagnostics"]
    )


def test_invalid_coordinates_omit_only_affected_nodes_and_incident_pipes(
    network, units
):
    network.get_node("J2")._coordinates = (100.0, np.nan)

    payload = build_network_map_payload(network, units=units)

    assert "J2" not in _by_id(payload["nodes"])
    assert "P2" not in _by_id(payload["links"])
    inventory_nodes = _by_id(payload["inventory"]["nodes"])
    inventory_links = _by_id(payload["inventory"]["links"])
    assert inventory_nodes["J2"]["coordinates"] is None
    assert inventory_nodes["J2"]["model"]["elevation"]["value"] == 0.0
    assert inventory_links["P2"]["geometry"] is None
    assert inventory_links["P2"]["source"] == "J1"
    assert inventory_links["P2"]["target"] == "J2"
    assert "P1" in _by_id(payload["links"])
    assert any(
        item["code"] == "invalid_node_coordinates"
        and "J2" in item["elements"]
        for item in payload["diagnostics"]
    )
    assert any(
        item["code"] == "pipe_endpoint_coordinates_unavailable"
        and "P2" in item["elements"]
        for item in payload["diagnostics"]
    )


def test_model_revision_is_independent_of_mode_units_and_run(network, units):
    baseline = build_network_map_payload(network, units=units)
    changed_view = build_network_map_payload(
        network,
        mode="pressure",
        units={**units, "LengthUnit": "ft", "PressureUnit": "psi"},
        pressures={"J1": 20.0},
        pmin=10.0,
    )

    assert baseline["model_revision"] == changed_view["model_revision"]
    assert baseline["view_revision"] != changed_view["view_revision"]


def test_model_revision_changes_when_network_definition_changes(network, units):
    baseline = build_network_map_payload(network, units=units)
    network.get_node("J1").elevation = 6.0
    changed = build_network_map_payload(network, units=units)

    assert baseline["model_revision"] != changed["model_revision"]


def test_view_revision_changes_when_run_values_change(network, units):
    first = build_network_map_payload(
        network, mode="velocity", units=units, velocities={"P1": 0.5}
    )
    second = build_network_map_payload(
        network, mode="velocity", units=units, velocities={"P1": 0.8}
    )

    assert first["model_revision"] == second["model_revision"]
    assert first["view_revision"] != second["view_revision"]


def test_view_revision_changes_when_display_units_or_design_state_change(
    network, units
):
    baseline = build_network_map_payload(network, units=units)
    imperial = build_network_map_payload(
        network, units={**units, "LengthUnit": "ft", "DiameterUnit": "in"}
    )
    fixed = build_network_map_payload(
        network, units=units, fixed_pipe_names={"P1"}
    )

    assert baseline["model_revision"] == imperial["model_revision"]
    assert baseline["model_revision"] == fixed["model_revision"]
    assert baseline["view_revision"] != imperial["view_revision"]
    assert baseline["view_revision"] != fixed["view_revision"]


@pytest.mark.parametrize("mode", ["invalid", "", None])
def test_unsupported_mode_is_rejected(network, units, mode):
    with pytest.raises(ValueError, match="Unsupported map mode"):
        build_network_map_payload(network, mode=mode, units=units)


def test_unknown_result_or_fixed_pipe_names_are_rejected(network, units):
    with pytest.raises(ValueError, match="unknown element names"):
        build_network_map_payload(
            network, units=units, velocities={"P-NOT-IN-MODEL": 1.0}
        )
    with pytest.raises(ValueError, match="unknown pipes"):
        build_network_map_payload(
            network, units=units, fixed_pipe_names={"P-NOT-IN-MODEL"}
        )


def test_invalid_constraints_and_units_are_rejected(network, units):
    with pytest.raises(ValueError, match="pmin must be a finite number"):
        build_network_map_payload(network, units=units, pmin=np.inf)
    with pytest.raises(ValueError, match="Unsupported display unit for LengthUnit"):
        build_network_map_payload(
            network, units={**units, "LengthUnit": "yards"}
        )
    with pytest.raises(ValueError, match="Unsupported display unit for DiameterUnit"):
        build_network_map_payload(
            network, units={**units, "DiameterUnit": "yards"}
        )


def test_missing_result_values_are_explicit_in_preview_payload(network, units):
    payload = build_network_map_payload(network, units=units)
    nodes = _by_id(payload["nodes"])
    links = _by_id(payload["links"])

    assert nodes["J1"]["run"]["pressure"]["status"] == "missing"
    assert links["P1"]["run"]["velocity"]["status"] == "missing"
    assert links["P1"]["run"]["solution_diameter"]["status"] == "missing"
