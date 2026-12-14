"""Execution backends for isolated steady-state hydraulic scenarios."""

from __future__ import annotations

from .response import extract_hydraulic_response
from ..fast_solver import FastEpanetSolver
from ..simulation import _run_hydraulic_simulation_result


def _validated_selections(scenario, junction_ids, pipe_ids):
    if not hasattr(scenario, "network") or not hasattr(scenario, "provenance"):
        raise TypeError("scenario must be an IsolatedHydraulicScenario.")
    if isinstance(junction_ids, str) or isinstance(pipe_ids, str):
        raise TypeError("junction_ids and pipe_ids must be iterables of IDs, not strings.")
    nodes = tuple(junction_ids)
    pipes = tuple(pipe_ids)
    if not nodes or not pipes:
        raise ValueError("Both junction_ids and pipe_ids selections must be non-empty.")
    for kind, ids in (("junction", nodes), ("pipe", pipes)):
        if any(not isinstance(item, str) or not item for item in ids):
            raise ValueError(f"{kind} IDs must be non-empty strings.")
        if len(set(ids)) != len(ids):
            raise ValueError(f"{kind} IDs must not contain duplicates.")
    network = scenario.network
    # Fail before creating a Toolkit project if a selected ID is absent or
    # belongs to the wrong element class.
    for node_id in nodes:
        if node_id not in network.junction_name_list:
            raise ValueError(f"Selected junction ID {node_id!r} is not a junction.")
    for pipe_id in pipes:
        if pipe_id not in network.pipe_name_list:
            raise ValueError(f"Selected pipe ID {pipe_id!r} is not a pipe.")
    return network, nodes, pipes


def run_wntr_scenario(
    scenario,
    *,
    junction_ids,
    pipe_ids,
):
    """Execute one isolated scenario with WNTR/EPANET and return ID-bound data."""
    network, nodes, pipes = _validated_selections(
        scenario, junction_ids, pipe_ids
    )
    diameters = [float(network.get_link(pipe_id).diameter) for pipe_id in pipes]
    raw = _run_hydraulic_simulation_result(
        network,
        diameters,
        pipes,
        nodes,
    )
    return extract_hydraulic_response(
        raw,
        junction_ids=nodes,
        pipe_ids=pipes,
        backend="wntr_epanet",
    )


def run_fast_scenario(
    scenario,
    *,
    junction_ids,
    pipe_ids,
):
    """Execute an isolated physical scenario using a fresh Fast EPANET project.

    Physical parameter changes are applied to the isolated WNTR model by the
    typed scenario adapters. The fresh FastEpanetSolver serializes that model
    to EPANET input once; no live Toolkit mutation API is needed. A new solver
    per scenario prevents state leaking between baseline/minus/plus runs.
    """
    network, nodes, pipes = _validated_selections(
        scenario, junction_ids, pipe_ids
    )
    diameters = tuple(
        float(network.get_link(pipe_id).diameter) for pipe_id in pipes
    )
    solver = FastEpanetSolver(network, pipes, nodes)
    try:
        raw = solver.solve_result(diameters)
    finally:
        solver.close()
    return extract_hydraulic_response(
        raw,
        junction_ids=nodes,
        pipe_ids=pipes,
        backend="fast_epanet",
    )
