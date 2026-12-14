"""Single-reader Host dispatcher for one run-scoped Worker IPC session.

The dispatcher is the sole consumer of Worker-to-Host messages once installed.
HostEvaluatorRpcAdapter is used only as a request handler through serve_request;
its standalone serve_once compatibility method must not run concurrently.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, BinaryIO, Protocol

from .run_supervisor import RunSupervisor


@dataclass(frozen=True)
class HostDispatchEvent:
    """One validated event observed or handled by the Host dispatcher."""

    message_type: str
    message: dict[str, Any]
    response: dict[str, Any] | None = None


class _MessageSession(Protocol):
    def read_message(
        self, reader: BinaryIO, direction: str
    ) -> dict[str, Any]: ...


class _RpcRequestHandler(Protocol):
    def serve_request(self, request: dict[str, Any]) -> dict[str, Any]: ...


class HostMessageDispatcher:
    """Own the only Host-side reader and route validated messages.

    This initial dispatcher covers the post-execute application phase:
    evaluate_batch, progress, and terminal messages. Initialization and source
    snapshot negotiation remain an explicit setup phase before construction.
    Deadline checks are explicit calls by the outer Host run loop; this class
    does not use ProtocolSession's timeout read because a read timeout currently
    marks that session failed.
    """

    _TERMINAL = frozenset({"complete", "cancelled", "failure"})

    def __init__(
        self,
        session: _MessageSession,
        *,
        reader: BinaryIO,
        rpc_handler: _RpcRequestHandler,
        supervisor: RunSupervisor,
    ) -> None:
        if not callable(getattr(session, "read_message", None)):
            raise TypeError("session must provide read_message().")
        if reader is None or not callable(getattr(reader, "read", None)):
            raise TypeError("reader must provide read().")
        if not callable(getattr(rpc_handler, "serve_request", None)):
            raise TypeError("rpc_handler must provide serve_request().")
        if not isinstance(supervisor, RunSupervisor):
            raise TypeError("supervisor must be a RunSupervisor.")
        self._session = session
        self._reader = reader
        self._rpc = rpc_handler
        self._supervisor = supervisor
        self._terminal_seen = False

    @property
    def terminal_seen(self) -> bool:
        return self._terminal_seen

    def request_cancel(self) -> bool:
        """Delegate cancellation through the Supervisor/RPC arbiter."""
        return self._supervisor.request_cancel()

    def check_deadline(self) -> bool:
        """Apply the Host monotonic deadline; caller must invoke periodically."""
        return self._supervisor.check_deadline()

    def dispatch_once(self) -> HostDispatchEvent:
        """Read and route exactly one Worker message."""
        if self._terminal_seen:
            raise RuntimeError("Worker terminal message has already been dispatched.")
        try:
            message = self._session.read_message(self._reader, "worker_to_host")
        except Exception:
            self._supervisor.record_transport_failure()
            raise

        message_type = message["type"]
        if message_type == "evaluate_batch":
            response = self._rpc.serve_request(message)
            return HostDispatchEvent(message_type, message, response)
        if message_type == "progress":
            return HostDispatchEvent(message_type, message)
        if message_type in self._TERMINAL:
            self._supervisor.record_terminal(message_type)
            self._terminal_seen = True
            return HostDispatchEvent(message_type, message)
        # ProtocolSession should reject this before returning. Keep a defensive
        # closed-dispatch check in case a nonstandard session implementation is
        # injected by a test or embedding application.
        self._supervisor.record_transport_failure()
        raise RuntimeError(f"Unsupported Worker message type: {message_type!r}.")

    def dispatch_until_terminal(self) -> HostDispatchEvent:
        """Dispatch sequentially until one validated terminal message arrives."""
        while not self._terminal_seen:
            event = self.dispatch_once()
            if event.message_type in self._TERMINAL:
                return event
        raise RuntimeError("Dispatcher is already terminal.")
