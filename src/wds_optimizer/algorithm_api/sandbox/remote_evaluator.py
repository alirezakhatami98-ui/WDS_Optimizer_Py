"""Worker-only Remote Evaluator façade for API v2 algorithms."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, BinaryIO

import numpy as np

from ..context import OptimizationCancelled
from ..models import EvaluationResult, OptimizationProblem
from .evaluator_rpc_dto import evaluation_from_payload
from .protocol import ProtocolSession


class WorkerRemoteEvaluator:
    """Expose the API v2 EvaluatorProtocol without exposing Host resources.

    Candidate matrices retain public orientation [NVar, NPopulation] locally
    and are serialized as candidate-major wire vectors. Counter values are
    snapshots supplied by the Host Evaluator, never locally fabricated.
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

    def evaluate(
        self, candidate: Any, *, return_hydraulics: bool = False
    ) -> EvaluationResult:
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
