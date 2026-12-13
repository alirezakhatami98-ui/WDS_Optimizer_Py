"""Narrow Host Evaluator RPC and Worker-side Remote Evaluator for API v2.

This module contains no plugin loader or algorithm dispatcher. The Host adapter
owns the real Evaluator; the Worker façade exposes only the public API v2
EvaluatorProtocol surface and exchanges bounded DTOs over the established
run-scoped ProtocolSession.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, BinaryIO

import numpy as np

from ..context import OptimizationCancelled
from ..models import (
    AlgorithmConfig,
    EvaluationResult,
    OptimizationProblem,
    PipeInfo,
)
from .errors import SandboxProtocolError
from .protocol import ProtocolSession, ProtocolState


def problem_to_payload(problem: OptimizationProblem) -> dict[str, Any]:
    """Convert the immutable public problem model to its wire DTO."""
    if not isinstance(problem, OptimizationProblem):
        raise TypeError("problem must be an OptimizationProblem.")
    return {
        "pipes": [
            {
                "name": pipe.name,
                "is_variable": pipe.is_variable,
                "initial_diameter": pipe.initial_diameter,
            }
            for pipe in problem.pipes
        ],
        "diameters": [float(value) for value in problem.diameters],
        "junction_names": list(problem.junction_names),
        "units": problem.units,
    }


def problem_from_payload(payload: dict[str, Any]) -> OptimizationProblem:
    """Build the public Worker problem model from an already-validated DTO."""
    if not isinstance(payload, dict) or set(payload) != {
        "pipes", "diameters", "junction_names", "units"
    }:
        raise SandboxProtocolError("Problem DTO has an invalid shape.")
    try:
        pipes = tuple(
            PipeInfo(
                name=item["name"],
                is_variable=item["is_variable"],
                initial_diameter=item["initial_diameter"],
            )
            for item in payload["pipes"]
        )
        return OptimizationProblem(
            pipes=pipes,
            diameters=np.asarray(payload["diameters"], dtype=np.float64),
            junction_names=tuple(payload["junction_names"]),
            units=payload["units"],
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise SandboxProtocolError("Problem DTO could not be materialized.") from exc


def config_to_payload(config: AlgorithmConfig) -> dict[str, Any]:
    """Convert API v2 configuration to JSON-compatible scalar parameters."""
    if not isinstance(config, AlgorithmConfig):
        raise TypeError("config must be an AlgorithmConfig.")
    return {
        "seed": int(config.seed),
        "population_size": int(config.population_size),
        "max_generations": int(config.max_generations),
        "params": dict(config.params),
    }


def config_from_payload(payload: dict[str, Any]) -> AlgorithmConfig:
    """Build an API v2 config from an already-validated wire DTO."""
    if not isinstance(payload, dict) or set(payload) != {
        "seed", "population_size", "max_generations", "params"
    }:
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
    """Serialize one API v2 evaluation; +infinity is represented as null."""
    if not isinstance(result, EvaluationResult):
        raise TypeError("result must be an EvaluationResult.")
    return {
        "cost": float(result.cost) if result.converged else None,
        "violation": float(result.violation),
        "feasible": bool(result.feasible),
        "converged": bool(result.converged),
        "pressures": (
            None if result.pressures is None
            else [float(value) for value in result.pressures]
        ),
        "velocities": (
            None if result.velocities is None
            else [float(value) for value in result.velocities]
        ),
    }


def evaluation_from_payload(payload: dict[str, Any]) -> EvaluationResult:
    """Deserialize one validated evaluation DTO into the public model."""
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


class HostEvaluatorRpcAdapter:
    """Serve Worker evaluation requests using one Host-owned real Evaluator.

    The adapter never accepts a callable, method name, path, or executable
    selector from the Worker. It handles only the registered evaluate_batch
    message and closes its Evaluator when close() is called.
    """

    def __init__(
        self,
        evaluator: Any,
        session: ProtocolSession,
        *,
        reader: BinaryIO,
        writer: BinaryIO,
        close_evaluator: bool = True,
    ) -> None:
        if not isinstance(session, ProtocolSession):
            raise TypeError("session must be a ProtocolSession.")
        if not isinstance(evaluator.problem, OptimizationProblem):
            raise TypeError("Host Evaluator must expose an OptimizationProblem.")
        if not callable(getattr(evaluator, "evaluate", None)):
            raise TypeError("Host Evaluator must provide evaluate().")
        if not callable(getattr(evaluator, "evaluate_population", None)):
            raise TypeError("Host Evaluator must provide evaluate_population().")
        if not callable(getattr(evaluator, "close", None)):
            raise TypeError("Host Evaluator must provide close().")
        self._evaluator = evaluator
        self._session = session
        self._reader = reader
        self._writer = writer
        self._close_evaluator = bool(close_evaluator)
        self._closed = False

    @property
    def evaluator(self) -> Any:
        if self._closed:
            raise RuntimeError("Host Evaluator RPC adapter is closed.")
        return self._evaluator

    def serve_once(self, *, timeout_seconds: float | None = None) -> dict[str, Any]:
        """Handle exactly one Worker evaluation request and return its envelope."""
        if self._closed:
            raise RuntimeError("Host Evaluator RPC adapter is closed.")
        request = self._session.read_message(
            self._reader, "worker_to_host", timeout_seconds=timeout_seconds
        )
        if request["type"] != "evaluate_batch":
            self._session.mark_transport_failed()
            raise SandboxProtocolError(
                "Host Evaluator RPC adapter accepts only evaluate_batch requests."
            )

        payload = request["payload"]
        candidates = payload["candidates"]
        return_hydraulics = payload["return_hydraulics"]
        matrix = np.asarray(candidates, dtype=np.int64).T
        try:
            if return_hydraulics:
                results = (
                    self._evaluator.evaluate(
                        matrix[:, 0], return_hydraulics=True
                    ),
                )
            else:
                results = self._evaluator.evaluate_population(matrix)
        except OptimizationCancelled:
            if self._session.state is not ProtocolState.CANCELLING:
                raise
            response_payload = {
                "status": "cancelled",
                "results": [],
                "nfe": int(self._evaluator.nfe),
                "n_sim": int(self._evaluator.n_sim),
            }
        else:
            response_payload = {
                "status": "ok",
                "results": [evaluation_to_payload(item) for item in results],
                "nfe": int(self._evaluator.nfe),
                "n_sim": int(self._evaluator.n_sim),
            }

        return self._session.write_message(
            self._writer,
            "host_to_worker",
            "evaluation_result",
            response_payload,
            correlation_id=request["message_id"],
        )

    def close(self) -> None:
        """Close the owned Host Evaluator once; safe to call repeatedly."""
        if self._closed:
            return
        self._closed = True
        if self._close_evaluator:
            self._evaluator.close()


class WorkerRemoteEvaluator:
    """Worker-side API v2 EvaluatorProtocol façade backed by Host RPC.

    Candidate matrices retain the public API orientation [NVar, NPopulation]
    locally and are transposed to candidate-major wire vectors. The Worker
    never constructs or receives the Host Evaluator or hydraulic backend.
    """

    def __init__(
        self,
        problem: OptimizationProblem,
        session: ProtocolSession,
        *,
        reader: BinaryIO,
        writer: BinaryIO,
        timeout_seconds: float | None = None,
    ) -> None:
        if not isinstance(problem, OptimizationProblem):
            raise TypeError("problem must be an OptimizationProblem.")
        if not isinstance(session, ProtocolSession):
            raise TypeError("session must be a ProtocolSession.")
        self._problem = problem
        self._session = session
        self._reader = reader
        self._writer = writer
        self._timeout_seconds = timeout_seconds
        self._nfe = 0
        self._n_sim = 0
        self._closed = False

    @property
    def problem(self) -> OptimizationProblem:
        self._ensure_open()
        return self._problem

    @property
    def nfe(self) -> int:
        self._ensure_open()
        return self._nfe

    @property
    def n_sim(self) -> int:
        self._ensure_open()
        return self._n_sim

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("Remote Evaluator is closed.")

    def _request(
        self, candidates: Sequence[Sequence[int]], *, return_hydraulics: bool
    ) -> tuple[EvaluationResult, ...]:
        self._ensure_open()
        self._session.write_message(
            self._writer,
            "worker_to_host",
            "evaluate_batch",
            {
                "candidates": [list(candidate) for candidate in candidates],
                "return_hydraulics": return_hydraulics,
            },
        )
        response = self._session.read_message(
            self._reader,
            "host_to_worker",
            timeout_seconds=self._timeout_seconds,
        )
        payload = response["payload"]
        self._nfe = payload["nfe"]
        self._n_sim = payload["n_sim"]
        if payload["status"] == "cancelled":
            raise OptimizationCancelled()
        return tuple(evaluation_from_payload(item) for item in payload["results"])

    def evaluate(self, candidate: Any, *, return_hydraulics: bool = False) -> EvaluationResult:
        self._ensure_open()
        if not isinstance(return_hydraulics, bool):
            raise TypeError("return_hydraulics must be a bool.")
        vector = np.asarray(candidate)
        if vector.ndim != 1 or vector.dtype.kind not in ("i", "u"):
            raise ValueError("candidate must be a one-dimensional integer vector.")
        if vector.size != self._problem.n_variable_pipes:
            raise ValueError("candidate has an invalid variable-pipe dimension.")
        if np.any(vector < 0) or np.any(vector >= self._problem.n_diameters):
            raise ValueError("candidate contains an invalid diameter index.")
        results = self._request(
            [vector.astype(np.int64, copy=False).tolist()],
            return_hydraulics=return_hydraulics,
        )
        return results[0]

    def evaluate_population(self, population: Any) -> tuple[EvaluationResult, ...]:
        self._ensure_open()
        matrix = np.asarray(population)
        if matrix.ndim != 2 or matrix.dtype.kind not in ("i", "u"):
            raise ValueError("population must be a two-dimensional integer matrix.")
        if matrix.shape[0] != self._problem.n_variable_pipes or matrix.shape[1] < 1:
            raise ValueError("population has an invalid shape.")
        if np.any(matrix < 0) or np.any(matrix >= self._problem.n_diameters):
            raise ValueError("population contains an invalid diameter index.")
        candidates = matrix.T.astype(np.int64, copy=False).tolist()
        return self._request(candidates, return_hydraulics=False)

    def close(self) -> None:
        """Release only Worker-side façade state; never closes Host resources."""
        self._closed = True
