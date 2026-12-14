"""Worker-only Remote Evaluator façade for API v2 algorithms."""
from __future__ import annotations

from collections.abc import Sequence
import queue
import threading
from typing import Any, BinaryIO

import numpy as np

from ..context import OptimizationCancelled
from ..models import EvaluationResult, OptimizationProblem
from .errors import SandboxProtocolError
from .evaluator_rpc_dto import evaluation_from_payload
from .protocol import ProtocolSession


class WorkerRemoteEvaluator:
    """Expose the API v2 EvaluatorProtocol without exposing Host resources.

    A single dedicated reader owns the Host-to-Worker pipe for the entire run.
    It accepts asynchronous control messages while algorithm code is executing
    between evaluator calls, and queues correlated evaluation responses for
    the synchronous Evaluator façade. No second thread reads the same pipe.
    """

    _READER_STOPPED = object()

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
        if timeout_seconds is not None and (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be positive or None.")
        self._problem = problem
        self._session = session
        self._reader = reader
        self._writer = writer
        self._timeout_seconds = timeout_seconds
        self._nfe = 0
        self._n_sim = 0
        self._closed = False
        self._cancel_requested = threading.Event()
        self._inbound: queue.Queue[Any] = queue.Queue()
        self._reader_failure: BaseException | None = None
        self._reader_thread: threading.Thread | None = None
        self._reader_start_lock = threading.Lock()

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
        if self._reader_failure is not None:
            raise self._reader_failure

    def start_control_reader(self) -> None:
        """Start asynchronous control reception before invoking algorithm code.

        The reader is also started automatically by the first evaluator call.
        """
        self._ensure_open()
        with self._reader_start_lock:
            if self._reader_thread is None:
                self._reader_thread = threading.Thread(
                    target=self._read_control_messages,
                    name="wds-worker-ipc-reader",
                    daemon=True,
                )
                self._reader_thread.start()

    def _read_control_messages(self) -> None:
        """Be the sole reader of Host-to-Worker traffic for this run."""
        try:
            while not self._closed:
                message = self._session.read_message(
                    self._reader, "host_to_worker"
                )
                message_type = message["type"]
                if message_type == "cancel":
                    self._cancel_requested.set()
                elif message_type == "evaluation_result":
                    self._inbound.put(message)
                else:
                    raise SandboxProtocolError(
                        f"Unexpected Host control message during execution: {message_type!r}."
                    )
        except Exception as exc:
            if not self._closed:
                self._reader_failure = exc
                self._inbound.put(self._READER_STOPPED)

    def is_cancelled(self) -> bool:
        """Return whether the Host has asynchronously requested cancellation."""
        self._ensure_open()
        return self._cancel_requested.is_set()

    def check_cancelled(self) -> None:
        """Cancellation callback suitable for AlgorithmContext."""
        self._ensure_open()
        self.start_control_reader()
        if self._cancel_requested.is_set():
            raise OptimizationCancelled()

    def _next_evaluation_result(self) -> dict[str, Any]:
        try:
            message = self._inbound.get(timeout=self._timeout_seconds)
        except queue.Empty as exc:
            raise TimeoutError("Timed out waiting for Host evaluation response.") from exc
        if message is self._READER_STOPPED:
            self._ensure_open()
            raise SandboxProtocolError("Worker IPC reader stopped unexpectedly.")
        return message

    def _request(
        self, candidates: Sequence[Sequence[int]], *, return_hydraulics: bool
    ) -> tuple[EvaluationResult, ...]:
        self._ensure_open()
        self.start_control_reader()
        if self._cancel_requested.is_set():
            raise OptimizationCancelled()
        self._session.write_message(
            self._writer,
            "worker_to_host",
            "evaluate_batch",
            {
                "candidates": [list(candidate) for candidate in candidates],
                "return_hydraulics": return_hydraulics,
            },
        )
        response = self._next_evaluation_result()
        payload = response["payload"]
        self._nfe = payload["nfe"]
        self._n_sim = payload["n_sim"]
        if payload["status"] == "cancelled":
            self._cancel_requested.set()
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
        """Release Worker-side façade state; endpoint ownership stays with bootstrap."""
        if self._closed:
            return
        self._closed = True
        # Close only the Worker-side inbound endpoint to unblock the sole reader.
        # Bootstrap still owns the endpoint bundle and may safely close it again.
        close_reader = getattr(self._reader, "close", None)
        if callable(close_reader):
            close_reader()
        thread = self._reader_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
