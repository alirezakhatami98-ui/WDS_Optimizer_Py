"""Reference execution for isolated steady-state hydraulic scenarios."""

from __future__ import annotations

from .response import extract_hydraulic_response
from ..simulation import _run_hydraulic_simulation_result


def run_wntr_scenario(
    scenario,
    *,
    junction_ids,
    pipe_ids,
):
    """Execute one isolated scenario with WNTR/EPANET and return ID-bound data.

    The scenario network is owned by the caller and is not shared with the
    baseline. Only the selected pipe/junction ordering is passed to the
    structured simulator, so output arrays are aligned to these exact IDs.
    """
    if not hasattr(scenario, "network") or not hasattr(scenario, "provenance"):
        raise TypeError("scenario must be an IsolatedHydraulicScenario.")

    network = scenario.network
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
