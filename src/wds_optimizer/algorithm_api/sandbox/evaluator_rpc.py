"""Host-only RPC adapter for the API v2 Evaluator.

This module is deliberately excluded from the curated Worker runtime. It owns
one Host Evaluator and handles only the closed evaluate_batch protocol message.
"""
from __future__ import annotations

from typing import Any, BinaryIO

import numpy as np

from ..models import OptimizationProblem
from .errors import SandboxProtocolError
from .evaluator_rpc_dto import evaluation_to_payload
from .protocol import ProtocolSession


class HostEvaluatorRpcAdapter:
    """Serve Worker evaluation requests using one Host-owned real Evaluator."""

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
        """Handle exactly one Worker evaluation request."""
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
        matrix = np.asarray(payload["candidates"], dtype=np.int64).T
        if payload["return_hydraulics"]:
            results = (
                self._evaluator.evaluate(matrix[:, 0], return_hydraulics=True),
            )
        else:
            results = self._evaluator.evaluate_population(matrix)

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
