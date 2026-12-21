from types import SimpleNamespace

import numpy as np
import pytest

from wds_optimizer.hydraulics.results import HydraulicResult
from wds_optimizer.hydraulics.sensitivity.response import (
    HydraulicResponseError,
    extract_hydraulic_response,
)
from wds_optimizer.hydraulics.sensitivity.runner import run_wntr_scenario


def test_response_binds_arrays_to_ids_and_calculates_selected_aggregates():
    raw = HydraulicResult(
        pressures=np.array([32.0, 18.5, 24.0]),
        velocities=np.array([1.2, 2.8]),
        flows=np.array([0.04, -0.02]),
        converged=True,
    )
    response = extract_hydraulic_response(
        raw,
        junction_ids=("J3", "J1", "J2"),
        pipe_ids=("P2", "P1"),
    )
    assert response.pressure_by_junction == {"J3": 32.0, "J1": 18.5, "J2": 24.0}
    assert response.flow_by_pipe == {"P2": 0.04, "P1": -0.02}
    assert response.velocity_by_pipe == {"P2": 1.2, "P1": 2.8}
    assert response.minimum_pressure_m == 18.5
    assert response.minimum_pressure_junction_id == "J1"
    assert response.maximum_velocity_m_s == 2.8
    assert response.maximum_velocity_pipe_id == "P1"
    assert response.backend == "wntr_epanet"
    assert response.simulation_mode == "steady_state"


def test_aggregate_ties_resolve_to_first_selected_id_deterministically():
    raw = HydraulicResult(
        pressures=[10.0, 10.0],
        velocities=[2.0, 2.0],
        flows=[0.1, 0.2],
        converged=True,
    )
    response = extract_hydraulic_response(
        raw, junction_ids=("J2", "J1"), pipe_ids=("P2", "P1")
    )
    assert response.minimum_pressure_junction_id == "J2"
    assert response.maximum_velocity_pipe_id == "P2"


@pytest.mark.parametrize(
    ("junction_ids", "pipe_ids", "message"),
    [
        ((), ("P1",), "junction selection"),
        (("J1",), (), "pipe selection"),
        (("J1", "J1"), ("P1",), "duplicates"),
        (("J1",), ("P1", "P1"), "duplicates"),
    ],
)
def test_response_rejects_empty_or_duplicate_selections(junction_ids, pipe_ids, message):
    raw = HydraulicResult([10.0], [1.0], True, flows=[0.1])
    with pytest.raises((ValueError, TypeError), match=message):
        extract_hydraulic_response(
            raw, junction_ids=junction_ids, pipe_ids=pipe_ids
        )


def test_response_rejects_nonconvergence_and_missing_flow_output():
    failed = HydraulicResult(None, None, False, warnings=("no convergence",))
    with pytest.raises(HydraulicResponseError, match="did not converge"):
        extract_hydraulic_response(
            failed, junction_ids=("J1",), pipe_ids=("P1",)
        )

    no_flows = HydraulicResult([10.0], [1.0], True)
    with pytest.raises(HydraulicResponseError, match="does not contain flows"):
        extract_hydraulic_response(
            no_flows, junction_ids=("J1",), pipe_ids=("P1",)
        )


def test_response_rejects_array_identifier_length_mismatch_and_nonfinite():
    mismatch = HydraulicResult([10.0, 11.0], [1.0], True, flows=[0.1])
    with pytest.raises(HydraulicResponseError, match="length"):
        extract_hydraulic_response(
            mismatch, junction_ids=("J1",), pipe_ids=("P1",)
        )

    nonfinite = HydraulicResult([float("nan")], [1.0], True, flows=[0.1])
    with pytest.raises(HydraulicResponseError, match="non-finite"):
        extract_hydraulic_response(
            nonfinite, junction_ids=("J1",), pipe_ids=("P1",)
        )


def test_wntr_runner_uses_scenario_pipe_and_junction_order(monkeypatch):
    import wds_optimizer.hydraulics.sensitivity.runner as runner

    network = SimpleNamespace(
        junction_name_list=["J1", "J2"],
        pipe_name_list=["P1", "P2"],
        get_link=lambda name: SimpleNamespace(diameter={"P2": 0.2, "P1": 0.3}[name]),
    )
    scenario = SimpleNamespace(network=network, provenance=object())
    captured = {}

    def fake_run(wn, diameters, pipe_names, junction_names):
        captured["diameters"] = diameters
        captured["pipe_names"] = pipe_names
        captured["junction_names"] = junction_names
        return HydraulicResult([12.0, 14.0], [1.5, 2.5], True, flows=[0.03, -0.01])

    monkeypatch.setattr(runner, "_run_hydraulic_simulation_result", fake_run)
    response = run_wntr_scenario(
        scenario, junction_ids=("J2", "J1"), pipe_ids=("P2", "P1")
    )
    assert captured == {
        "diameters": [0.2, 0.3],
        "pipe_names": ("P2", "P1"),
        "junction_names": ("J2", "J1"),
    }
    assert response.pressure_by_junction == {"J2": 12.0, "J1": 14.0}
