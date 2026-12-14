"""Host-only RPC adapter for the API v2 Evaluator.

This module is deliberately excluded from the curated Worker runtime. It owns
one Host Evaluator and serializes evaluation/cancellation decisions for a run.
"""
from __future__ import annotations

import threading
from typing import Any, BinaryIO

import numpy as np

from ..context import OptimizationCancelled
from ..models import OptimizationProblem
from .errors import SandboxProtocolError
from .evaluator_rpc_dto import evaluation_to_payload
from .protocol import EvaluationCancellationArbiter, ProtocolSession


class HostEvaluationControl:
    """Thread-safe cancellation signal shared with the Host Evaluator factory.

    Construct this before the Evaluator and pass is_cancelled as its
    cancellation_check callback. The adapter sets the signal when the run is
    cancelled; the Evaluator checks it between candidates.
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def request_cancel(self) -> bool:
        """Set cancellation once; return False when it was already set."""
        if self._event.is_set():
            return False
        self._event.set()
        return True


class HostEvaluatorRpcAdapter:
    """Serve Worker evaluation requests using one Host-owned real Evaluator.

    Only one evaluation batch may be active. A shared arbiter decides whether
    the batch response or cancellation wins. The evaluator's cancellation
    callback should be cancellation_control.is_cancelled.
    """

    def __init__(
        self,
        evaluator: Any,
        session: ProtocolSession,
        *,
        reader: BinaryIO,
        writer: BinaryIO,
        close_evaluator: bool = True,
        cancellation_control: HostEvaluationControl | None = None,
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
        if cancellation_control is not None and not isinstance(
            cancellation_control, HostEvaluationControl
        ):
            raise TypeError("cancellation_control must be a HostEvaluationControl.")
        self._evaluator = evaluator
        self._session = session
        self._reader = reader
        self._writer = writer
        self._close_evaluator = bool(close_evaluator)
        self._cancellation = cancellation_control or HostEvaluationControl()
        self._active_arbiter: EvaluationCancellationArbiter | None = None
        self._arbiter_lock = threading.Lock()
        self._cancel_lock = threading.Lock()
        self._cancel_message_sent = False
        self._cancel_requested = False
        self._closed = False

    @property
    def evaluator(self) -> Any:
        if self._closed:
            raise RuntimeError("Host Evaluator RPC adapter is closed.")
        return self._evaluator

    @property
    def cancellation_control(self) -> HostEvaluationControl:
        return self._cancellation

    def _write_cancel_once(self) -> None:
        with self._cancel_lock:
            if self._cancel_message_sent:
                return
            self._session.write_message(
                self._writer, "host_to_worker", "cancel", {}
            )
            self._cancel_message_sent = True

    def request_cancel(self) -> bool:
        """Request cooperative cancellation, preserving batch/response ordering.

        Returns True only when cancellation wins arbitration against an
        evaluation response that has not yet been reserved.
        """
        if self._closed:
            raise RuntimeError("Host Evaluator RPC adapter is closed.")
        with self._cancel_lock:
            if self._cancel_requested:
                return False
            self._cancel_requested = True
        self._cancellation.request_cancel()
        with self._arbiter_lock:
            arbiter = self._active_arbiter
            cancellation_won = arbiter.request_cancel() if arbiter is not None else True
            response_written = arbiter.response_written if arbiter is not None else False
        if cancellation_won or response_written:
            self._write_cancel_once()
        # If a response is currently reserved, serve_once writes it first and
        # then emits cancel after mark_response_written().
        return cancellation_won

    def serve_once(self, *, timeout_seconds: float | None = None) -> dict[str, Any]:
        """Compatibility entry point that reads one request then delegates.

        When HostMessageDispatcher is used, it must be the only pipe reader and
        call serve_request() instead of this method.
        """
        if self._closed:
            raise RuntimeError("Host Evaluator RPC adapter is closed.")
        request = self._session.read_message(
            self._reader, "worker_to_host", timeout_seconds=timeout_seconds
        )
        return self.serve_request(request)

    def serve_request(self, request: dict[str, Any]) -> dict[str, Any]:
        """Serve one already-validated request supplied by the sole dispatcher."""
        if self._closed:
            raise RuntimeError("Host Evaluator RPC adapter is closed.")
        if not isinstance(request, dict) or request.get("type") != "evaluate_batch":
            self._session.mark_transport_failed()
            raise SandboxProtocolError(
                "Host Evaluator RPC adapter accepts only evaluate_batch requests."
            )

        payload = request["payload"]
        matrix = np.asarray(payload["candidates"], dtype=np.int64).T
        with self._arbiter_lock:
            if self._cancellation.is_cancelled():
                raise SandboxProtocolError("Worker requested another batch after run cancellation.")
            arbiter = EvaluationCancellationArbiter()
            self._active_arbiter = arbiter
        try:
            if payload["return_hydraulics"]:
                results = (
                    self._evaluator.evaluate(matrix[:, 0], return_hydraulics=True),
                )
            else:
                results = self._evaluator.evaluate_population(matrix)
        except OptimizationCancelled:
            if not self._cancellation.is_cancelled():
                raise
            results = ()

        if arbiter.reserve_response():
            response_payload = {
                "status": "ok",
                "results": [evaluation_to_payload(item) for item in results],
                "nfe": int(self._evaluator.nfe),
                "n_sim": int(self._evaluator.n_sim),
            }
            response = self._session.write_message(
                self._writer,
                "host_to_worker",
                "evaluation_result",
                response_payload,
                correlation_id=request["message_id"],
            )
            cancel_after_response = arbiter.mark_response_written()
            with self._arbiter_lock:
                if self._active_arbiter is arbiter:
                    self._active_arbiter = None
            if cancel_after_response:
                self._write_cancel_once()
            return response

        # Cancellation won before response reservation. The cancel message is
        # emitted before this correlated empty result, as required by A2.2.
        self._write_cancel_once()
        response_payload = {
            "status": "cancelled",
            "results": [],
            "nfe": int(self._evaluator.nfe),
            "n_sim": int(self._evaluator.n_sim),
        }
        response = self._session.write_message(
            self._writer,
            "host_to_worker",
            "evaluation_result",
            response_payload,
            correlation_id=request["message_id"],
        )
        with self._arbiter_lock:
            if self._active_arbiter is arbiter:
                self._active_arbiter = None
        return response


    def close(self) -> None:
        """Close the owned Host Evaluator once; safe to call repeatedly."""
        if self._closed:
            return
        self._closed = True
        if self._close_evaluator:
            self._evaluator.close()
