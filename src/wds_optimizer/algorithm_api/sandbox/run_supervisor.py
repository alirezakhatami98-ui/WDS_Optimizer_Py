"""Host-side ownership coordinator for one sandbox Worker run.

This layer joins the pure lifecycle ledger to injected resource owners. It does
not create or resume a process, read IPC, or dispatch protocol messages. The
caller remains the sole Host-to-Worker protocol dispatcher and must report
terminal/transport observations here. Native launch remains behind the ACL and
hard-storage gates.
"""
from __future__ import annotations

import threading
from typing import Protocol

from .supervisor import RunSupervisorState, SupervisorPhase


class _WorkerOwner(Protocol):
    def wait_for_exit(self, timeout_ms: int) -> int | None: ...
    def terminate_and_wait(self, timeout_ms: int) -> int: ...
    def close(self, *, timeout_ms: int = 5000) -> None: ...


class _RpcOwner(Protocol):
    def request_cancel(self) -> bool: ...
    def close(self) -> None: ...


class RunSupervisor:
    """Coordinate cancellation, process-exit confirmation, and resource cleanup.

    Ownership is transferred to this object at construction. The Worker owner
    is responsible for process, Job, ProtocolSession, and pipe handles; the RPC
    owner is responsible for the Host Evaluator. No resource is considered
    released until both owners close successfully after confirmed process exit.
    """

    def __init__(
        self,
        state: RunSupervisorState,
        *,
        worker: _WorkerOwner,
        rpc: _RpcOwner | None = None,
        cleanup_timeout_ms: int = 5000,
    ) -> None:
        if not isinstance(state, RunSupervisorState):
            raise TypeError("state must be a RunSupervisorState.")
        if worker is None or not callable(getattr(worker, "terminate_and_wait", None)):
            raise TypeError("worker must provide terminate_and_wait().")
        if not callable(getattr(worker, "close", None)):
            raise TypeError("worker must provide close().")
        if rpc is not None and (
            not callable(getattr(rpc, "request_cancel", None))
            or not callable(getattr(rpc, "close", None))
        ):
            raise TypeError("rpc must provide request_cancel() and close().")
        if (
            isinstance(cleanup_timeout_ms, bool)
            or not isinstance(cleanup_timeout_ms, int)
            or not 0 <= cleanup_timeout_ms <= 0xFFFFFFFF
        ):
            raise ValueError("cleanup_timeout_ms must be a Windows DWORD.")
        self._state = state
        self._worker = worker
        self._rpc = rpc
        self._cleanup_timeout_ms = cleanup_timeout_ms
        self._closed = False
        self._deadline_action_lock = threading.Lock()
        self._deadline_action_started = False

    @property
    def state(self) -> RunSupervisorState:
        return self._state

    def record_terminal(self, message_type: str) -> None:
        """Record a terminal message already validated by the IPC dispatcher."""
        self._state.record_terminal(message_type)

    def record_transport_failure(self) -> None:
        """Record EOF/broken pipe; no terminal message is synthesized."""
        self._state.mark_transport_failed()

    def request_cancel(self) -> bool:
        """Request cooperative cancellation, falling back to Job teardown.

        Returns True only when a new cooperative cancel was sent successfully.
        A transport failure immediately falls back to termination with a
        confirmed process-exit wait; failures retain resource ownership.
        """
        before = self._state.snapshot()
        if before.process_exit_confirmed or before.phase in (
            # A terminal result has already won the lifecycle race. Let the
            # Worker exit normally; cleanup applies a bounded wait first.
            SupervisorPhase.TERMINAL,
            SupervisorPhase.CLEANUP,
            SupervisorPhase.CLOSED,
        ):
            return False
        can_send = self._state.request_cancel()
        if not can_send:
            after = self._state.snapshot()
            # Another caller may have won the cancellation race. Do not
            # terminate a live Worker merely because this call was a duplicate.
            if after.cancel_requested and after.transport_usable:
                return False
        if can_send and self._rpc is not None:
            try:
                return bool(self._rpc.request_cancel())
            except Exception:
                self._state.mark_transport_failed()
        self.terminate_and_confirm_exit()
        return False

    def check_deadline(self) -> bool:
        """Apply the Host deadline and send cooperative cancellation if possible."""
        if not self._state.check_deadline():
            return False
        with self._deadline_action_lock:
            if self._deadline_action_started:
                return True
            self._deadline_action_started = True
        snapshot = self._state.snapshot()
        if snapshot.process_exit_confirmed:
            return True
        if snapshot.transport_usable and self._rpc is not None:
            try:
                self._rpc.request_cancel()
                return True
            except Exception:
                self._state.mark_transport_failed()
        self.terminate_and_confirm_exit()
        return True

    def wait_for_exit(self, timeout_ms: int) -> int | None:
        """Wait without terminating; intended only after an authorized resume."""
        if (
            isinstance(timeout_ms, bool)
            or not isinstance(timeout_ms, int)
            or not 0 <= timeout_ms <= 0xFFFFFFFF
        ):
            raise ValueError("timeout_ms must be a Windows DWORD.")
        wait = getattr(self._worker, "wait_for_exit", None)
        if not callable(wait):
            raise RuntimeError("Worker owner does not support non-terminating waits.")
        exit_code = wait(timeout_ms)
        if exit_code is not None:
            self._state.record_process_exit(exit_code)
        return exit_code

    def terminate_and_confirm_exit(self) -> int:
        """Terminate the Job and require an affirmative process-exit result."""
        snapshot = self._state.snapshot()
        if snapshot.process_exit_confirmed:
            assert snapshot.process_exit_code is not None
            return snapshot.process_exit_code
        exit_code = self._worker.terminate_and_wait(self._cleanup_timeout_ms)
        self._state.record_process_exit(exit_code)
        return exit_code

    def cleanup(self) -> None:
        """Close evaluator, process/session/pipe owners, then release the ledger."""
        if self._closed:
            return
        if not self._state.snapshot().process_exit_confirmed:
            # A terminal message normally means the Worker is about to exit.
            # Give it the bounded graceful-exit window before forcing Job teardown.
            try:
                exit_code = self.wait_for_exit(self._cleanup_timeout_ms)
            except Exception:
                exit_code = None
            if exit_code is None:
                self.terminate_and_confirm_exit()
        self._state.begin_cleanup()
        errors: list[str] = []
        if self._rpc is not None:
            try:
                self._rpc.close()
            except Exception as exc:
                errors.append(f"Host Evaluator cleanup failed: {exc}")
        try:
            self._worker.close(timeout_ms=self._cleanup_timeout_ms)
        except Exception as exc:
            errors.append(f"Worker resource cleanup failed: {exc}")
        if errors:
            self._state.record_cleanup_failure("; ".join(errors))
            raise RuntimeError("Sandbox run cleanup was incomplete: " + "; ".join(errors))
        self._state.mark_resources_released()
        self._closed = True

    def snapshot(self):
        return self._state.snapshot()
