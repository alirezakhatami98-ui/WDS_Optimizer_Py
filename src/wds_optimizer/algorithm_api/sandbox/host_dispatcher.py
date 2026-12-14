"""Single-reader Host dispatcher for one run-scoped Worker IPC session.

The dispatcher is the sole consumer of Worker-to-Host messages once installed.
HostEvaluatorRpcAdapter is used only as a request handler through serve_request;
its standalone serve_once compatibility method must not run concurrently.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time
from typing import Any, BinaryIO, Protocol

from .run_supervisor import RunSupervisor
from .errors import SandboxIpcReadTimeout, SandboxWatchdogError


@dataclass(frozen=True)
class HostDispatchEvent:
    """One validated event observed or handled by the Host dispatcher."""

    message_type: str
    message: dict[str, Any]
    response: dict[str, Any] | None = None


class _MessageSession(Protocol):
    def read_message(
        self, reader: BinaryIO, direction: str, *, timeout_seconds: float | None = None
    ) -> dict[str, Any]: ...


class _RpcRequestHandler(Protocol):
    def serve_request(self, request: dict[str, Any]) -> dict[str, Any]: ...


class HostMessageDispatcher:
    """Own the only Host-side reader and route validated messages.

    This initial dispatcher covers the post-execute application phase:
    evaluate_batch, progress, and terminal messages. Initialization and source
    snapshot negotiation remain an explicit setup phase before construction.
    dispatch_until_terminal runs a separate deadline/cancellation watchdog.
    The watchdog never reads IPC; the dispatching thread remains the sole reader.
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

    def dispatch_once(
        self, *, timeout_seconds: float | None = None
    ) -> HostDispatchEvent:
        """Read and route exactly one Worker message."""
        if self._terminal_seen:
            raise RuntimeError("Worker terminal message has already been dispatched.")
        try:
            message = self._session.read_message(
                self._reader, "worker_to_host", timeout_seconds=timeout_seconds
            )
        except SandboxIpcReadTimeout:
            raise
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

    def run_and_cleanup(
        self,
        *,
        watchdog_interval_seconds: float = 0.05,
        cancel_grace_seconds: float = 2.0,
        watchdog_join_timeout_seconds: float = 1.0,
        clock=time.monotonic,
    ) -> HostDispatchEvent:
        """Own the post-execute dispatch-to-cleanup boundary for one run.

        Cleanup starts only after dispatch has returned or raised, which means
        a synchronous Host Evaluator RPC call has unwound before the Evaluator
        owner can be closed. RunSupervisor still requires confirmed Worker
        process exit before closing process/session/pipe resources.
        """
        try:
            event = self.dispatch_until_terminal(
                watchdog_interval_seconds=watchdog_interval_seconds,
                cancel_grace_seconds=cancel_grace_seconds,
                watchdog_join_timeout_seconds=watchdog_join_timeout_seconds,
                clock=clock,
            )
        except SandboxWatchdogError:
            # The watchdog may still be inside an RPC/cancellation action.
            # Retain both owners; closing RPC here would race that action.
            raise
        except BaseException as dispatch_error:
            try:
                self._supervisor.cleanup()
            except BaseException as cleanup_error:
                dispatch_error.add_note(
                    f"Sandbox cleanup also failed: {cleanup_error}"
                )
                raise dispatch_error from cleanup_error
            raise
        self._supervisor.cleanup()
        return event

    def dispatch_until_terminal(
        self,
        *,
        watchdog_interval_seconds: float = 0.05,
        cancel_grace_seconds: float = 2.0,
        watchdog_join_timeout_seconds: float = 1.0,
        clock=time.monotonic,
    ) -> HostDispatchEvent:
        """Dispatch until terminal while a separate watchdog services deadlines.

        The watchdog never reads IPC. The dispatching thread remains the only
        Worker-to-Host reader, including while Host Evaluator RPC is active.
        Windows pipe reads use bounded PeekNamedPipe polling so the dispatcher
        can observe watchdog failure without a second reader.
        If cancellation is not followed by a terminal message within the grace
        period, the watchdog terminates the Worker Job and confirms process exit.
        Resource cleanup remains the caller's responsibility after this method
        returns. A watchdog action that remains stuck after bounded termination
        raises SandboxWatchdogError and deliberately retains both owners.
        """
        for name, value in (
            ("watchdog_interval_seconds", watchdog_interval_seconds),
            ("cancel_grace_seconds", cancel_grace_seconds),
            ("watchdog_join_timeout_seconds", watchdog_join_timeout_seconds),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a finite positive number.")
        if not callable(clock):
            raise TypeError("clock must be callable.")
        if self._terminal_seen:
            raise RuntimeError("Dispatcher is already terminal.")

        stop_watchdog = threading.Event()
        forced_termination = threading.Event()
        watchdog_errors: list[BaseException] = []
        heartbeat_lock = threading.Lock()
        heartbeat = [time.monotonic()]
        stall_limit = max(
            float(watchdog_join_timeout_seconds),
            3.0 * float(watchdog_interval_seconds),
        )

        def mark_watchdog_progress() -> None:
            with heartbeat_lock:
                heartbeat[0] = time.monotonic()

        def watch_run() -> None:
            cancel_started_at = None
            while not stop_watchdog.wait(watchdog_interval_seconds):
                mark_watchdog_progress()
                try:
                    self._supervisor.check_deadline()
                    snapshot = self._supervisor.snapshot()
                    if snapshot.process_exit_confirmed or snapshot.phase.value in {
                        "terminal", "cleanup", "closed", "failed"
                    }:
                        return
                    if snapshot.cancel_requested:
                        if cancel_started_at is None:
                            cancel_started_at = clock()
                        elif clock() - cancel_started_at >= cancel_grace_seconds:
                            forced_termination.set()
                            self._supervisor.terminate_and_confirm_exit()
                            mark_watchdog_progress()
                            return
                    mark_watchdog_progress()
                except BaseException as exc:
                    watchdog_errors.append(exc)
                    return

        watchdog = threading.Thread(
            target=watch_run, name="wds-worker-watchdog", daemon=True
        )
        watchdog.start()
        try:
            while not self._terminal_seen:
                try:
                    event = self.dispatch_once(timeout_seconds=watchdog_interval_seconds)
                except SandboxIpcReadTimeout:
                    if watchdog_errors:
                        raise RuntimeError("Worker watchdog failed.") from watchdog_errors[0]
                    with heartbeat_lock:
                        stalled_for = time.monotonic() - heartbeat[0]
                    if stalled_for > stall_limit:
                        try:
                            self._supervisor.terminate_and_confirm_exit()
                        except BaseException as termination_error:
                            raise SandboxWatchdogError(
                                "Watchdog stalled and Worker termination could not be "
                                "confirmed; ownership is retained."
                            ) from termination_error
                        raise SandboxWatchdogError(
                            "Watchdog stalled during a cancellation/deadline action; "
                            "Worker was terminated and ownership is retained until "
                            "the action unwinds."
                        )
                    continue
                except Exception as exc:
                    snapshot = self._supervisor.snapshot()
                    termination_observed = forced_termination.is_set() or (
                        snapshot.process_exit_confirmed
                        and snapshot.terminal_message is None
                        and snapshot.outcome is not None
                        and snapshot.outcome.value in {"timed_out", "cancelled"}
                    )
                    if termination_observed:
                        if snapshot.outcome is not None and snapshot.outcome.value == "timed_out":
                            from .errors import SandboxTimeoutError
                            raise SandboxTimeoutError(
                                "Worker did not terminate cooperatively before the deadline grace expired."
                            ) from exc
                        from .errors import SandboxProcessError
                        raise SandboxProcessError(
                            "Worker required forced termination after cancellation."
                        ) from exc
                    raise
                if event.message_type in self._TERMINAL:
                    return event
            raise RuntimeError("Dispatcher is already terminal.")
        finally:
            stop_watchdog.set()
            # Never wait indefinitely for a watchdog action. If it has stopped
            # making progress, force Worker exit and retain owners if the action
            # thread still has not unwound; run_and_cleanup must not close RPC.
            watchdog.join(timeout=float(watchdog_join_timeout_seconds))
            if watchdog.is_alive():
                try:
                    self._supervisor.terminate_and_confirm_exit()
                except BaseException as termination_error:
                    raise SandboxWatchdogError(
                        "Watchdog did not stop and Worker termination was not "
                        "confirmed; ownership is retained."
                    ) from termination_error
                watchdog.join(timeout=float(watchdog_join_timeout_seconds))
                if watchdog.is_alive():
                    raise SandboxWatchdogError(
                        "Watchdog action remains active after Worker termination; "
                        "ownership is retained."
                    )
            if watchdog_errors:
                raise RuntimeError("Worker watchdog failed.") from watchdog_errors[0]
