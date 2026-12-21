"""Focused regression tests for the interactive Plotly network map.

The fixture is a small EPANET network created in a temporary directory.
Its coordinates are schematic XY coordinates, not geographic coordinates.
"""
from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
import pytest
import wntr

from wds_optimizer.app.network_map import (
    build_network_figure, add_map_selection_overlay, _val_to_color, validate_map_result_alignment,
    selection_from_plotly_event, map_selection_event_state,
    validate_map_selection,
)


NETWORK_INP = """\
[TITLE]
Minimal network-map test fixture

[JUNCTIONS]
J1  0  5
J2  0  5

[RESERVOIRS]
R1  50

[PIPES]
P1  R1  J1  1000  200  100  0  Open
P2  J1  J2   800  150  100  0  Open

[COORDINATES]
R1  -100  0
J1     0  0
J2   100  50

[OPTIONS]
Units      LPS
Headloss   H-W

[END]
"""


@pytest.fixture
def network(tmp_path):
    """Return a minimal WNTR model with explicit schematic coordinates."""
    inp_path = tmp_path / "network_map_fixture.inp"
    inp_path.write_text(NETWORK_INP, encoding="utf-8")
    return wntr.network.WaterNetworkModel(str(inp_path))


@pytest.fixture
def pipe_data():
    return {"P1": 0.5, "P2": 1.5}


@pytest.fixture
def node_data():
    return {"J1": 25.0, "J2": 45.0}


def _pipe_traces(fig):
    """The builder emits one line trace per pipe, in pipe_name_list order."""
    return fig.data[:2]


def test_preview_builds_figure_with_network_topology(network):
    fig = build_network_figure(network, mode="preview")

    assert isinstance(fig, go.Figure)
    assert len(_pipe_traces(fig)) == len(network.pipe_name_list) == 2

    junctions = next(trace for trace in fig.data if trace.name == "Junctions")
    reservoirs = next(
        trace for trace in fig.data if trace.name == "Reservoir/Tank"
    )
    assert list(junctions.x) == [0.0, 100.0]
    assert list(junctions.y) == [0.0, 50.0]
    assert list(reservoirs.x) == [-100.0]
    assert list(reservoirs.y) == [0.0]
    assert fig.layout.title.text == "Network (preview)"


@pytest.mark.parametrize("mode", ["preview", "velocity", "pressure", "diameter"])
def test_all_supported_modes_build_a_figure(network, mode):
    fig = build_network_figure(network, mode=mode)

    assert isinstance(fig, go.Figure)
    assert len(_pipe_traces(fig)) == 2
    assert any(trace.name == "Junctions" for trace in fig.data)
    assert any(trace.name == "Reservoir/Tank" for trace in fig.data)
    assert fig.layout.xaxis.scaleanchor == "y"


def test_viewport_fits_valid_network_coordinates_with_padding(network):
    fig = build_network_figure(network, mode="preview")

    assert list(fig.layout.xaxis.range) == pytest.approx([-116.0, 116.0])
    assert list(fig.layout.yaxis.range) == pytest.approx([-4.0, 54.0])
    assert fig.layout.xaxis.autorange is False
    assert fig.layout.yaxis.autorange is False
    assert fig.layout.xaxis.scaleanchor == "y"
    assert fig.layout.xaxis.scaleratio == 1


def test_viewport_ignores_invalid_coordinates(network):
    network.get_node("J2")._coordinates = (1.0, np.nan)

    fig = build_network_figure(network, mode="preview")

    # J2 is excluded; R1 and J1 remain and determine the fit.
    assert list(fig.layout.xaxis.range) == pytest.approx([-108.0, 8.0])
    assert list(fig.layout.yaxis.range) == pytest.approx([-0.08, 0.08])


def test_viewport_handles_single_valid_coordinate(network):
    for name in network.node_name_list:
        network.get_node(name)._coordinates = None
    network.get_node("J1")._coordinates = (12.0, -7.0)

    fig = build_network_figure(network, mode="preview")

    assert list(fig.layout.xaxis.range) == pytest.approx([11.92, 12.08])
    assert list(fig.layout.yaxis.range) == pytest.approx([-7.08, -6.92])


def test_viewport_is_omitted_when_no_valid_coordinates(network):
    for name in network.node_name_list:
        network.get_node(name)._coordinates = None

    fig = build_network_figure(network, mode="preview")

    assert fig.layout.xaxis.range is None
    assert fig.layout.yaxis.range is None


def test_velocity_mode_uses_pipe_values_units_and_hover(network, pipe_data):
    fig = build_network_figure(
        network,
        mode="velocity",
        velocities=pipe_data,
        vmax=2.0,
        units={"VelocityUnit": "m/s"},
    )

    first_pipe = _pipe_traces(fig)[0]
    assert "Velocity: 0.500 m/s" in first_pipe.hovertemplate
    assert "Vmax=2.00 m/s" in first_pipe.hovertemplate
    assert first_pipe.line.color != _pipe_traces(fig)[1].line.color
    assert any(
        getattr(trace.marker, "showscale", False)
        for trace in fig.data
        if trace.mode == "markers"
    )


def test_diameter_mode_uses_values_and_display_unit(network):
    fig = build_network_figure(
        network,
        mode="diameter",
        diameters={"P1": 200.0, "P2": 300.0},
        units={"DiameterUnit": "mm"},
    )

    assert "Diameter: 200.000 mm" in _pipe_traces(fig)[0].hovertemplate
    assert _pipe_traces(fig)[0].line.color != _pipe_traces(fig)[1].line.color


def test_pressure_mode_uses_node_values_constraints_and_labels(
    network, node_data
):
    fig = build_network_figure(
        network,
        mode="pressure",
        pressures=node_data,
        pmin=30.0,
        pmax=50.0,
        show_labels=True,
        units={"PressureUnit": "m"},
    )

    junctions = next(trace for trace in fig.data if trace.name == "Junctions")
    assert junctions.mode == "markers+text"
    assert list(junctions.text) == ["J1", "J2"]
    assert junctions.marker.showscale is True
    assert "Pressure: %{customdata[2]:.2f} m" in junctions.hovertemplate
    assert "Pmin=30.00" in junctions.hovertemplate
    assert "Pmax=50.00" in junctions.hovertemplate
    assert list(junctions.customdata[0]) == ["node", "J1", pytest.approx(25.0)]
    assert list(junctions.customdata[1]) == ["node", "J2", pytest.approx(45.0)]


def test_single_sided_constraints_select_expected_colormaps(network, pipe_data, node_data):
    velocity = build_network_figure(
        network, mode="velocity", velocities=pipe_data, vmin=0.25
    )
    pressure = build_network_figure(
        network, mode="pressure", pressures=node_data, pmax=40.0
    )

    velocity_scale = next(
        trace.marker.colorscale for trace in velocity.data
        if trace.mode == "markers" and trace.marker.showscale
    )
    pressure_junctions = next(
        trace for trace in pressure.data if trace.name == "Junctions"
    )

    # Plotly normalizes named colorscales to explicit RGB stop tuples.
    # Check the endpoints to verify direction without depending on its
    # internal representation or the number of intermediate color stops.
    assert velocity_scale[0][1] == "rgb(165,0,38)"
    assert velocity_scale[-1][1] == "rgb(0,104,55)"
    pressure_scale = pressure_junctions.marker.colorscale
    assert pressure_scale[0][1] == "rgb(0,104,55)"
    assert pressure_scale[-1][1] == "rgb(165,0,38)"


def test_missing_pipe_value_is_rendered_as_neutral_gray(network):
    fig = build_network_figure(
        network,
        mode="velocity",
        velocities={"P1": 0.5},  # P2 intentionally missing
        vmax=2.0,
    )

    assert _pipe_traces(fig)[1].line.color == "rgba(180,180,180,0.8)"
    assert "n/a" in _pipe_traces(fig)[1].hovertemplate


def test_non_finite_pipe_value_is_rendered_as_neutral_gray(network):
    fig = build_network_figure(
        network,
        mode="velocity",
        velocities={"P1": np.nan, "P2": np.inf},
        vmax=2.0,
    )

    assert all(
        trace.line.color == "rgba(180,180,180,0.8)"
        for trace in _pipe_traces(fig)
    )


def test_fixed_pipe_indices_are_one_based_and_rendered_dashed(network, pipe_data):
    fig = build_network_figure(
        network,
        mode="velocity",
        velocities=pipe_data,
        vmax=2.0,
        fixed_pipe_indices=[1],
    )

    first, second = _pipe_traces(fig)
    assert first.line.dash == "dash"
    assert first.line.color == "rgba(230, 126, 34, 1.0)"
    assert "FIXED" in first.hovertemplate
    assert "Velocity: 0.500 m/s" in first.hovertemplate
    assert first.name == "Fixed pipe"
    assert first.showlegend is True
    assert second.line.dash in (None, "solid")
    assert "Velocity:" in second.hovertemplate


def test_fixed_pipe_hover_shows_diameter_and_unit(network):
    fig = build_network_figure(
        network,
        mode="diameter",
        diameters={"P1": 200.0, "P2": 300.0},
        fixed_pipe_indices=[2],
        units={"DiameterUnit": "mm"},
    )

    fixed_pipe = _pipe_traces(fig)[1]
    assert fixed_pipe.line.dash == "dash"
    assert "FIXED" in fixed_pipe.hovertemplate
    assert "Diameter: 300.000 mm" in fixed_pipe.hovertemplate
    assert fixed_pipe.showlegend is True


def test_fixed_pipe_hover_marks_unavailable_velocity(network):
    fig = build_network_figure(
        network,
        mode="velocity",
        velocities={"P2": np.nan},
        fixed_pipe_indices=[1],
        units={"VelocityUnit": "m/s"},
    )

    fixed_pipe = _pipe_traces(fig)[0]
    assert "FIXED" in fixed_pipe.hovertemplate
    assert "Velocity: n/a (m/s)" in fixed_pipe.hovertemplate


def test_show_labels_adds_junction_text(network):
    fig = build_network_figure(network, mode="preview", show_labels=True)
    junctions = next(trace for trace in fig.data if trace.name == "Junctions")

    assert junctions.mode == "markers+text"
    assert list(junctions.text) == ["J1", "J2"]


def test_color_helper_handles_non_finite_and_degenerate_ranges():
    assert _val_to_color(np.nan, 0.0, 1.0, "Viridis") == "rgba(180,180,180,0.8)"
    assert _val_to_color(1.0, 1.0, 1.0, "Viridis").startswith("rgba(")


def test_preview_does_not_claim_hydraulic_values(network):
    fig = build_network_figure(
        network,
        mode="preview",
        pressures={"J1": 20.0, "J2": 30.0},
        velocities={"P1": 0.2, "P2": 0.4},
    )

    assert all(
        "Velocity:" not in trace.hovertemplate
        for trace in _pipe_traces(fig)
    )
    junctions = next(trace for trace in fig.data if trace.name == "Junctions")
    assert "Pressure:" not in junctions.hovertemplate


def test_partial_coordinates_omit_only_affected_elements_and_report(network):
    # Bypass WNTR's public setter to simulate malformed imported state.
    network.get_node("J2")._coordinates = None

    fig = build_network_figure(network, mode="preview")

    junctions = next(trace for trace in fig.data if trace.name == "Junctions")
    reservoirs = next(
        trace for trace in fig.data if trace.name == "Reservoir/Tank"
    )
    assert list(junctions.customdata) == [["node", "J1"]]
    assert list(reservoirs.customdata) == [["node", "R1"]]
    assert sum(trace.mode == "lines" for trace in fig.data) == 1
    diagnostics = fig.layout.meta["coordinate_diagnostics"]
    assert any("J2" in item for item in diagnostics)
    assert any("P2" in item for item in diagnostics)


@pytest.mark.parametrize(
    "coordinates",
    [None, (1.0,), (1.0, np.nan), (np.inf, 2.0), ("bad", 2.0)],
)
def test_invalid_coordinates_are_skipped_without_failing(network, coordinates):
    # Bypass WNTR's public setter to exercise defensive map validation.
    network.get_node("J2")._coordinates = coordinates

    fig = build_network_figure(network, mode="preview")

    junctions = next(trace for trace in fig.data if trace.name == "Junctions")
    assert list(junctions.customdata) == [["node", "J1"]]
    assert fig.layout.meta["coordinate_diagnostics"]


def test_result_alignment_accepts_matching_vectors():
    validate_map_result_alignment(
        ["J1", "J2"], ["P1", "P2"],
        np.array([10.0, 20.0]), np.array([0.5, 1.0]),
        np.array([0.2, 0.3]),
    )


@pytest.mark.parametrize(
    "pressures, velocities, diameters, expected_message",
    [
        ([10.0], [0.5, 1.0], [0.2, 0.3], "junction pressure"),
        ([10.0, 20.0], [0.5], [0.2, 0.3], "pipe velocity"),
        ([10.0, 20.0], [0.5, 1.0], [0.2], "pipe diameter"),
        ([10.0, 20.0], [0.5, 1.0, 1.5], [0.2, 0.3], "pipe velocity"),
    ],
)
def test_result_alignment_rejects_short_or_long_vectors(
    pressures, velocities, diameters, expected_message
):
    with pytest.raises(ValueError, match=expected_message):
        validate_map_result_alignment(
            ["J1", "J2"], ["P1", "P2"],
            pressures, velocities, diameters,
        )


def test_node_customdata_uses_stable_semantic_identity(network):
    fig = build_network_figure(network, mode="preview")

    junctions = next(trace for trace in fig.data if trace.name == "Junctions")
    reservoirs = next(
        trace for trace in fig.data if trace.name == "Reservoir/Tank"
    )
    assert list(junctions.customdata) == [["node", "J1"], ["node", "J2"]]
    assert list(reservoirs.customdata) == [["node", "R1"]]


def test_pipe_midpoint_targets_carry_link_identity(network):
    fig = build_network_figure(network, mode="preview")
    targets = next(
        trace for trace in fig.data if trace.name == "Pipe selection targets"
    )

    assert list(targets.x) == pytest.approx([-50.0, 50.0])
    assert list(targets.y) == pytest.approx([0.0, 25.0])
    assert list(targets.customdata) == [["link", "P1"], ["link", "P2"]]
    assert targets.marker.size == 16
    assert targets.marker.line.width == 2
    assert targets.marker.color == "rgba(0, 105, 125, 0.16)"
    assert targets.hovertemplate == (
        "<b>Pipe %{customdata[1]}</b><br>Click to select<extra></extra>"
    )
    assert targets.showlegend is False


def test_validate_map_selection_accepts_current_visible_elements(network):
    assert validate_map_selection(["node", "J1"], network) == ("node", "J1")
    assert validate_map_selection(["node", "R1"], network) == ("node", "R1")
    assert validate_map_selection(["link", "P2"], network) == ("link", "P2")


@pytest.mark.parametrize(
    "identity",
    [
        None, "J1", [], ["node"], ["pump", "P1"],
        ["node", "missing"], ["link", "missing"], ["link", "J1"],
    ],
)
def test_validate_map_selection_rejects_malformed_or_unknown_identity(
    network, identity
):
    assert validate_map_selection(identity, network) is None


def test_validate_map_selection_rejects_elements_without_valid_coordinates(
    network,
):
    network.get_node("J2")._coordinates = (1.0, np.nan)
    assert validate_map_selection(["node", "J2"], network) is None
    assert validate_map_selection(["link", "P2"], network) is None


def test_selection_from_plotly_event_extracts_and_validates_identity(network):
    event = {
        "selection": {
            "points": [
                {"customdata": ["node", "J1"]},
                {"customdata": ["link", "P2"]},
            ]
        }
    }

    assert selection_from_plotly_event(event, network) == ("link", "P2")


def test_selection_from_plotly_event_rejects_untrusted_customdata(network):
    event = {"selection": {"points": [{"customdata": ["node", "not-real"]}]}}
    assert selection_from_plotly_event(event, network) is None
    assert selection_from_plotly_event({"selection": {"points": []}}, network) is None


def test_map_selection_event_state_distinguishes_empty_clear_from_missing_event(
    network,
):
    assert map_selection_event_state(None, network) == (False, None)
    assert map_selection_event_state({}, network) == (False, None)
    assert map_selection_event_state(
        {"selection": {"points": []}}, network
    ) == (True, None)


def test_map_selection_event_state_replaces_previous_pipe_with_new_node(network):
    event = {"selection": {"points": [{"customdata": ["node", "J1"]}]}}

    assert map_selection_event_state(event, network) == (True, ("node", "J1"))


def test_map_selection_event_state_clears_invalid_client_identity(network):
    event = {
        "selection": {"points": [{"customdata": ["node", "not-real"]}]}
    }

    assert map_selection_event_state(event, network) == (True, None)



def test_selected_junction_gets_noninteractive_visual_overlay(network):
    fig = build_network_figure(network, mode="pressure")
    trace_count = len(fig.data)

    add_map_selection_overlay(fig, network, ("node", "J1"))

    assert len(fig.data) == trace_count
    assert len(fig.layout.shapes) == 1
    shape = fig.layout.shapes[0]
    assert shape.type == "circle"
    assert shape.line.color == "#00A6C7"
    assert shape.layer == "above"


def test_selected_pipe_gets_line_and_midpoint_highlight(network):
    fig = build_network_figure(network, mode="velocity")
    trace_count = len(fig.data)

    add_map_selection_overlay(fig, network, ("link", "P2"))

    assert len(fig.data) == trace_count
    assert len(fig.layout.shapes) == 2
    pipe_line, midpoint_ring = fig.layout.shapes
    assert pipe_line.type == "line"
    assert (pipe_line.x0, pipe_line.y0) == (0.0, 0.0)
    assert (pipe_line.x1, pipe_line.y1) == (100.0, 50.0)
    assert pipe_line.line.width == 7
    assert pipe_line.line.dash == 'dot'
    assert midpoint_ring.type == "circle"


def test_invalid_selection_does_not_add_overlay(network):
    fig = build_network_figure(network, mode="preview")

    add_map_selection_overlay(fig, network, ("link", "not-a-pipe"))

    assert len(fig.layout.shapes) == 0



def test_network_map_has_stable_viewport_revision(network):
    fig = build_network_figure(network, mode="preview")
    assert fig.layout.uirevision == "network-map-viewport-v1"
