"""Pure per-run Supervisor lifecycle state machine.

This first A3.4 slice deliberately does not launch or resume a Windows Worker.
It models authoritative run outcomes, Host-monotonic deadlines, terminal-message
ordering, process-exit confirmation, and resource-release eligibility. Native
process/Job/pipe ownership is integrated in a later slice behind security gates.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
import threading
import time
from typing import Callable


class SupervisorPhase(str, Enum):
    NEW = "new"
    PREPARED = "prepared"
    RUNNING = "running"
    CANCELLING = "cancelling"
    TERMINAL = "terminal"
    CLEANUP = "cleanup"
    CLOSED = "closed"
    FAILED = "failed"


class RunOutcome(str, Enum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    WORKER_FAILED = "worker_failed"
    WORKER_CRASHED = "worker_crashed"
    TRANSPORT_FAILED = "transport_failed"
    SETUP_FAILED = "setup_failed"
    CLEANUP_FAILED = "cleanup_failed"


@dataclass(frozen=True)
class SupervisorSnapshot:
    phase: SupervisorPhase
    outcome: RunOutcome | None
    prior_outcome: RunOutcome | None
    deadline: float
    cancel_requested: bool
    transport_usable: bool
    terminal_message: str | None
    process_exit_code: int | None
    process_exit_confirmed: bool
    resources_released: bool
    cleanup_error: str | None


class RunSupervisorState:
    """Thread-safe state/ownership ledger for one Worker run.

    The caller supplies one Host monotonic clock. No Worker timestamp is ever
    accepted. This class contains no native API calls and cannot resume a
    suspended process.
    """

    _TERMINAL_MESSAGES = {
        "complete": RunOutcome.COMPLETED,
        "cancelled": RunOutcome.CANCELLED,
        "failure": RunOutcome.WORKER_FAILED,
    }

    def __init__(
        self,
        timeout_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
            raise TypeError("timeout_seconds must be a finite positive number.")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a finite positive number.")
        if not callable(clock):
            raise TypeError("clock must be callable.")
        self._clock = clock
        self._deadline = float(clock()) + float(timeout_seconds)
        if not math.isfinite(self._deadline):
            raise ValueError("clock must return a finite monotonic value.")
        self._phase = SupervisorPhase.NEW
        self._outcome: RunOutcome | None = None
        self._prior_outcome: RunOutcome | None = None
        self._cancel_requested = False
        self._transport_usable = True
        self._terminal_message: str | None = None
        self._process_exit_code: int | None = None
        self._process_exit_confirmed = False
        self._resources_released = False
        self._cleanup_error: str | None = None
        self._lock = threading.RLock()

    def snapshot(self) -> SupervisorSnapshot:
        with self._lock:
            return SupervisorSnapshot(
                phase=self._phase,
                outcome=self._outcome,
                prior_outcome=self._prior_outcome,
                deadline=self._deadline,
                cancel_requested=self._cancel_requested,
                transport_usable=self._transport_usable,
                terminal_message=self._terminal_message,
                process_exit_code=self._process_exit_code,
                process_exit_confirmed=self._process_exit_confirmed,
                resources_released=self._resources_released,
                cleanup_error=self._cleanup_error,
            )

    def mark_prepared(self) -> None:
        with self._lock:
            self._require_phase(SupervisorPhase.NEW)
            self._phase = SupervisorPhase.PREPARED

    def mark_running(self) -> bool:
        """Enter RUNNING unless the Host deadline has already elapsed."""
        with self._lock:
            self._require_phase(SupervisorPhase.PREPARED)
            if self._expire_deadline_locked():
                return False
            self._phase = SupervisorPhase.RUNNING
            return True

    def request_cancel(self) -> bool:
        """Record one cooperative cancel request; duplicate calls are no-ops.

        The return value says whether the caller may send the cancel frame.
        If transport is unavailable, the caller must use process/Job teardown.
        """
        with self._lock:
            if self._cancel_requested or self._phase in (
                SupervisorPhase.TERMINAL, SupervisorPhase.CLEANUP,
                SupervisorPhase.CLOSED, SupervisorPhase.FAILED,
            ):
                return False
            self._cancel_requested = True
            if self._outcome is None:
                self._outcome = RunOutcome.CANCELLED
            self._phase = SupervisorPhase.CANCELLING
            return self._transport_usable

    def check_deadline(self) -> bool:
        """Return True once the Host monotonic deadline has expired."""
        with self._lock:
            return self._expire_deadline_locked()

    def _expire_deadline_locked(self) -> bool:
        if self._clock() < self._deadline:
            return False
        if self._phase in (
            SupervisorPhase.TERMINAL, SupervisorPhase.CLEANUP,
            SupervisorPhase.CLOSED, SupervisorPhase.FAILED,
        ):
            return False
        if self._outcome is None or self._outcome is RunOutcome.CANCELLED:
            self._outcome = RunOutcome.TIMED_OUT
        self._cancel_requested = True
        self._phase = SupervisorPhase.CANCELLING
        return True

    def mark_transport_failed(self) -> None:
        """Record EOF/broken pipe without fabricating a terminal message."""
        with self._lock:
            self._transport_usable = False
            if self._outcome not in (RunOutcome.TIMED_OUT, RunOutcome.CANCELLED):
                self._outcome = RunOutcome.TRANSPORT_FAILED
            if self._phase not in (SupervisorPhase.CLOSED, SupervisorPhase.CLEANUP):
                self._phase = SupervisorPhase.FAILED

    def record_terminal(self, message_type: str) -> None:
        """Record exactly one protocol terminal message from the Worker."""
        if message_type not in self._TERMINAL_MESSAGES:
            raise ValueError("message_type must be complete, cancelled, or failure.")
        with self._lock:
            if self._terminal_message is not None:
                raise RuntimeError("A Worker terminal message has already been recorded.")
            if self._phase not in (SupervisorPhase.RUNNING, SupervisorPhase.CANCELLING):
                raise RuntimeError("A terminal message is not valid in the current phase.")
            self._terminal_message = message_type
            mapped = self._TERMINAL_MESSAGES[message_type]
            if self._outcome is None:
                self._outcome = mapped
            elif self._outcome is RunOutcome.CANCELLED and message_type == "cancelled":
                self._outcome = RunOutcome.CANCELLED
            elif self._outcome is RunOutcome.TIMED_OUT:
                # A cooperative cancelled terminal after the deadline confirms
                # shutdown, but does not rewrite the authoritative timeout.
                pass
            elif self._outcome is RunOutcome.TRANSPORT_FAILED:
                pass
            elif self._outcome is not mapped:
                raise RuntimeError("Terminal message conflicts with the authoritative run outcome.")
            self._phase = SupervisorPhase.TERMINAL

    def record_process_exit(self, exit_code: int) -> None:
        """Confirm process exit; a missing terminal message is never success."""
        if isinstance(exit_code, bool) or not isinstance(exit_code, int):
            raise TypeError("exit_code must be an integer.")
        with self._lock:
            if self._process_exit_confirmed:
                if self._process_exit_code != exit_code:
                    raise RuntimeError("Conflicting process exit codes were reported.")
                return
            self._process_exit_code = exit_code
            self._process_exit_confirmed = True
            if self._terminal_message is None and self._outcome not in (
                RunOutcome.TIMED_OUT, RunOutcome.CANCELLED,
                RunOutcome.TRANSPORT_FAILED,
            ):
                self._outcome = (
                    RunOutcome.WORKER_CRASHED if exit_code != 0
                    else RunOutcome.TRANSPORT_FAILED
                )
            elif self._terminal_message is not None and exit_code != 0:
                # A non-zero exit invalidates an otherwise successful terminal
                # completion. Preserve explicit cancellation, timeout, and
                # Worker-declared failure as the more specific outcomes.
                if self._outcome is RunOutcome.COMPLETED:
                    self._outcome = RunOutcome.WORKER_CRASHED
            self._transport_usable = False
            self._phase = (
                SupervisorPhase.TERMINAL
                if self._terminal_message is not None
                else SupervisorPhase.FAILED
            )

    def record_setup_failure(self, *, process_created: bool = False) -> None:
        """Record setup failure; declare no-process only when that is known.

        If process creation may have succeeded, the caller must later confirm
        its exit before cleanup can release process-related resources.
        """
        if not isinstance(process_created, bool):
            raise TypeError("process_created must be a bool.")
        with self._lock:
            if self._phase is not SupervisorPhase.NEW:
                raise RuntimeError("Setup failure can only be recorded before preparation.")
            self._outcome = RunOutcome.SETUP_FAILED
            self._phase = SupervisorPhase.FAILED
            self._transport_usable = False
            if not process_created:
                self._process_exit_confirmed = True

    def begin_cleanup(self) -> None:
        """Cleanup of process-owned resources requires confirmed process exit."""
        with self._lock:
            if not self._process_exit_confirmed:
                raise RuntimeError("Cannot release run resources before process exit is confirmed.")
            if self._phase is SupervisorPhase.CLOSED:
                return
            if self._phase not in (SupervisorPhase.TERMINAL, SupervisorPhase.FAILED):
                raise RuntimeError("Cleanup cannot begin from the current phase.")
            self._phase = SupervisorPhase.CLEANUP

    def mark_resources_released(self) -> None:
        with self._lock:
            if self._phase is SupervisorPhase.CLOSED and self._resources_released:
                return
            if self._phase is not SupervisorPhase.CLEANUP:
                raise RuntimeError("Resources can only be released during cleanup.")
            if not self._process_exit_confirmed:
                raise RuntimeError("Process exit must be confirmed before releasing resources.")
            self._resources_released = True
            self._phase = SupervisorPhase.CLOSED

    def record_cleanup_failure(self, error: str) -> None:
        if not isinstance(error, str) or not error.strip():
            raise ValueError("error must be a non-empty string.")
        with self._lock:
            if self._phase not in (SupervisorPhase.CLEANUP, SupervisorPhase.FAILED):
                raise RuntimeError("Cleanup failure is not valid in the current phase.")
            if self._resources_released:
                raise RuntimeError("Cleanup already completed; it cannot later fail.")
            self._prior_outcome = self._outcome
            self._outcome = RunOutcome.CLEANUP_FAILED
            self._cleanup_error = error
            self._phase = SupervisorPhase.FAILED

    def _require_phase(self, expected: SupervisorPhase) -> None:
        if self._phase is not expected:
            raise RuntimeError(
                f"Expected phase {expected.value!r}, got {self._phase.value!r}."
            )
