"""Strict JSON serialization for the public Algorithm API v2 models.

This module is the only supported representation of API v2 model objects
on the plugin IPC boundary. It deliberately does not use pickle.
"""
from __future__ import annotations

import json
import math
from typing import Any

import numpy as np

from .models import (
    AlgorithmConfig,
    AlgorithmResult,
    ConvergenceHistory,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)

_MAX_DEPTH = 16
_MAX_ITEMS = 1_000_000
_MAX_BYTES = 16 * 1024 * 1024


class ModelWireError(ValueError):
    """A public API model cannot be represented safely on the wire."""


def _mapping(value: Any, name: str, required: set[str]) -> dict:
    if not isinstance(value, dict) or set(value) != required:
        raise ModelWireError(f"{name} must contain exactly {sorted(required)}")
    return value


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelWireError(f"{name} must be a number")
    value = float(value)
    if not math.isfinite(value):
        raise ModelWireError(f"{name} must be finite")
    return value


def _json_value(value: Any, *, depth: int = 0) -> Any:
    if depth > _MAX_DEPTH:
        raise ModelWireError("diagnostics nesting is too deep")
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ModelWireError("diagnostics must contain finite floats")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > _MAX_ITEMS:
            raise ModelWireError("diagnostics list is too large")
        return [_json_value(v, depth=depth + 1) for v in value]
    if isinstance(value, dict):
        if len(value) > _MAX_ITEMS or not all(
            isinstance(k, str) for k in value
        ):
            raise ModelWireError("diagnostics mapping is invalid or too large")
        return {
            k: _json_value(v, depth=depth + 1)
            for k, v in value.items()
        }
    raise ModelWireError(
        f"unsupported diagnostics value type: {type(value).__name__}"
    )


def _array_list(value: Any, name: str) -> list:
    arr = np.asarray(value)
    if arr.size > _MAX_ITEMS:
        raise ModelWireError(f"{name} exceeds the item limit")
    if arr.ndim != 1:
        raise ModelWireError(f"{name} must be one-dimensional")
    return arr.tolist()


def _cost_to_wire(value: float) -> float | str:
    value = float(value)
    if value == math.inf:
        return "inf"
    if not math.isfinite(value):
        raise ModelWireError("cost must be finite or positive infinity")
    return value


def _cost_from_wire(value: Any) -> float:
    if value == "inf":
        return math.inf
    return _finite_number(value, "cost")


def problem_to_wire(problem: OptimizationProblem) -> dict:
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem")
    return {
        "pipes": [
            {
                "name": p.name,
                "is_variable": p.is_variable,
                "initial_diameter": p.initial_diameter,
            }
            for p in problem.pipes
        ],
        "diameters": _array_list(problem.diameters, "diameters"),
        "junction_names": list(problem.junction_names),
        "units": problem.units,
    }


def problem_from_wire(data: Any) -> OptimizationProblem:
    data = _mapping(data, "problem", {
        "pipes", "diameters", "junction_names", "units"
    })
    if not isinstance(data["pipes"], list) or len(data["pipes"]) > _MAX_ITEMS:
        raise ModelWireError("problem.pipes must be a bounded list")
    if (
        not isinstance(data["diameters"], list)
        or len(data["diameters"]) > _MAX_ITEMS
    ):
        raise ModelWireError("problem.diameters must be a bounded list")
    if (
        not isinstance(data["junction_names"], list)
        or len(data["junction_names"]) > _MAX_ITEMS
    ):
        raise ModelWireError("problem.junction_names must be a bounded list")
    if not isinstance(data["units"], str):
        raise ModelWireError("problem.units must be a string")
    pipes = []
    for item in data["pipes"]:
        item = _mapping(item, "pipe", {
            "name", "is_variable", "initial_diameter"
        })
        pipes.append(PipeInfo(**item))
    return OptimizationProblem(
        pipes=tuple(pipes),
        diameters=data["diameters"],
        junction_names=tuple(data["junction_names"]),
        units=data["units"],
    )


def config_to_wire(config: AlgorithmConfig) -> dict:
    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig")
    return {
        "seed": config.seed,
        "population_size": config.population_size,
        "max_generations": config.max_generations,
        "params": _json_value(dict(config.params)),
    }


def config_from_wire(data: Any) -> AlgorithmConfig:
    data = _mapping(data, "config", {
        "seed", "population_size", "max_generations", "params"
    })
    params = _json_value(data["params"])
    if not isinstance(params, dict):
        raise ModelWireError("config.params must be an object")
    return AlgorithmConfig(
        seed=data["seed"],
        population_size=data["population_size"],
        max_generations=data["max_generations"],
        params=params,
    )


def evaluation_to_wire(result: EvaluationResult) -> dict:
    if not isinstance(result, EvaluationResult):
        raise TypeError("result must be an EvaluationResult")
    return {
        "cost": _cost_to_wire(result.cost),
        "violation": result.violation,
        "feasible": result.feasible,
        "converged": result.converged,
        "pressures": (
            None if result.pressures is None
            else _array_list(result.pressures, "pressures")
        ),
        "velocities": (
            None if result.velocities is None
            else _array_list(result.velocities, "velocities")
        ),
    }


def evaluation_from_wire(data: Any) -> EvaluationResult:
    data = _mapping(data, "evaluation", {
        "cost", "violation", "feasible", "converged",
        "pressures", "velocities"
    })
    return EvaluationResult(
        cost=_cost_from_wire(data["cost"]),
        violation=_finite_number(data["violation"], "violation"),
        feasible=data["feasible"],
        converged=data["converged"],
        pressures=data["pressures"],
        velocities=data["velocities"],
    )


def result_to_wire(result: AlgorithmResult) -> dict:
    if not isinstance(result, AlgorithmResult):
        raise TypeError("result must be an AlgorithmResult")
    return {
        "best_candidate": (
            None if result.best_candidate is None
            else _array_list(result.best_candidate, "best_candidate")
        ),
        "best_evaluation": (
            None if result.best_evaluation is None
            else evaluation_to_wire(result.best_evaluation)
        ),
        "convergence": {
            "best_cost": [
                _cost_to_wire(v) for v in result.convergence.best_cost
            ],
            "best_violation": _array_list(
                result.convergence.best_violation, "best_violation"
            ),
            "best_feasible": _array_list(
                result.convergence.best_feasible, "best_feasible"
            ),
        },
        "diagnostics": _json_value(result.diagnostics),
    }


def result_from_wire(data: Any) -> AlgorithmResult:
    data = _mapping(data, "result", {
        "best_candidate", "best_evaluation", "convergence", "diagnostics"
    })
    history = _mapping(data["convergence"], "convergence", {
        "best_cost", "best_violation", "best_feasible"
    })
    if not isinstance(history["best_cost"], list):
        raise ModelWireError("convergence.best_cost must be a list")
    best_cost = [_cost_from_wire(v) for v in history["best_cost"]]
    convergence = ConvergenceHistory(
        best_cost=best_cost,
        best_violation=history["best_violation"],
        best_feasible=history["best_feasible"],
    )
    candidate = data["best_candidate"]
    if candidate is not None:
        candidate = np.asarray(candidate)
        if candidate.ndim != 1 or candidate.dtype.kind not in "iu":
            raise ModelWireError("best_candidate must be an integer vector")
    evaluation = data["best_evaluation"]
    return AlgorithmResult(
        best_candidate=candidate,
        best_evaluation=(
            None if evaluation is None else evaluation_from_wire(evaluation)
        ),
        convergence=convergence,
        diagnostics=data["diagnostics"],
    )


def dumps_model(data: dict, *, max_bytes: int = _MAX_BYTES) -> bytes:
    try:
        payload = json.dumps(
            data, ensure_ascii=False, allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ModelWireError(f"model is not JSON serializable: {exc}") from None
    if len(payload) > max_bytes:
        raise ModelWireError(
            f"model payload of {len(payload)} bytes exceeds {max_bytes}"
        )
    return payload


def _reject_json_constant(value: str):
    raise ValueError(f"non-standard JSON constant {value!r} is not allowed")


def loads_model(payload: bytes, *, max_bytes: int = _MAX_BYTES) -> Any:
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    if len(payload) > max_bytes:
        raise ModelWireError("model payload exceeds the byte limit")
    try:
        return json.loads(
            payload.decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ModelWireError(f"invalid model JSON: {exc}") from None
