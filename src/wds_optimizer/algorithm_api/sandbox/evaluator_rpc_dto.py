"""Pure JSON DTO conversion helpers shared by Host and Worker RPC endpoints."""
from __future__ import annotations

from typing import Any

import numpy as np

from ..models import AlgorithmConfig, EvaluationResult, OptimizationProblem, PipeInfo
from .errors import SandboxProtocolError


def problem_to_payload(problem: OptimizationProblem) -> dict[str, Any]:
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem.")
    return {
        "pipes": [
            {"name": p.name, "is_variable": p.is_variable, "initial_diameter": p.initial_diameter}
            for p in problem.pipes
        ],
        "diameters": [float(value) for value in problem.diameters],
        "junction_names": list(problem.junction_names),
        "units": problem.units,
    }


def problem_from_payload(payload: dict[str, Any]) -> OptimizationProblem:
    if not isinstance(payload, dict) or set(payload) != {"pipes", "diameters", "junction_names", "units"}:
        raise SandboxProtocolError("Problem DTO has an invalid shape.")
    try:
        pipes = tuple(PipeInfo(
            name=item["name"],
            is_variable=item["is_variable"],
            initial_diameter=item["initial_diameter"],
        ) for item in payload["pipes"])
        return OptimizationProblem(
            pipes=pipes,
            diameters=np.asarray(payload["diameters"], dtype=np.float64),
            junction_names=tuple(payload["junction_names"]),
            units=payload["units"],
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise SandboxProtocolError("Problem DTO could not be materialized.") from exc


def config_to_payload(config: AlgorithmConfig) -> dict[str, Any]:
    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig.")
    return {
        "seed": int(config.seed),
        "population_size": int(config.population_size),
        "max_generations": int(config.max_generations),
        "params": dict(config.params),
    }


def config_from_payload(payload: dict[str, Any]) -> AlgorithmConfig:
    if not isinstance(payload, dict) or set(payload) != {"seed", "population_size", "max_generations", "params"}:
        raise SandboxProtocolError("Config DTO has an invalid shape.")
    try:
        return AlgorithmConfig(
            seed=payload["seed"],
            population_size=payload["population_size"],
            max_generations=payload["max_generations"],
            params=payload["params"],
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise SandboxProtocolError("Config DTO could not be materialized.") from exc


def evaluation_to_payload(result: EvaluationResult) -> dict[str, Any]:
    if not isinstance(result, EvaluationResult):
        raise TypeError("result must be an EvaluationResult.")
    return {
        "cost": float(result.cost) if result.converged else None,
        "violation": float(result.violation),
        "feasible": bool(result.feasible),
        "converged": bool(result.converged),
        "pressures": None if result.pressures is None else [float(v) for v in result.pressures],
        "velocities": None if result.velocities is None else [float(v) for v in result.velocities],
    }


def evaluation_from_payload(payload: dict[str, Any]) -> EvaluationResult:
    if not isinstance(payload, dict) or set(payload) != {
        "cost", "violation", "feasible", "converged", "pressures", "velocities"
    }:
        raise SandboxProtocolError("Evaluation DTO has an invalid shape.")
    try:
        return EvaluationResult(
            cost=float("inf") if payload["cost"] is None else payload["cost"],
            violation=payload["violation"],
            feasible=payload["feasible"],
            converged=payload["converged"],
            pressures=payload["pressures"],
            velocities=payload["velocities"],
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise SandboxProtocolError("Evaluation DTO violates API v2 invariants.") from exc
