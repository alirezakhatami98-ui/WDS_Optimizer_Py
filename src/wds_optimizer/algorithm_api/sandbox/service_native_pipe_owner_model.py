"""Pure lifecycle model for a future native Named Pipe instance owner.

No Win32 calls or native handles are used here. This model defines sequencing
and failure invariants for the later native implementation.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import threading


class NativePipeOwnerModelError(RuntimeError):
    """Invalid or unsafe owner-model transition."""


class NativePipeOwnerState(str, Enum):
    STARTING = "STARTING"
    LISTENING = "LISTENING"
    CONNECTED = "CONNECTED"
    HANDSHAKE = "HANDSHAKE"
    IO_PENDING = "IO_PENDING"
    AUTHENTICATING = "AUTHENTICATING"
    AUTHENTICATED = "AUTHENTICATED"
    RETIRING = "RETIRING"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"
    QUARANTINED = "QUARANTINED"
    FAIL_STOP = "FAIL_STOP"


class PipeIoDirection(str, Enum):
    READ = "READ"
    WRITE = "WRITE"


@dataclass(frozen=True, slots=True)
class NativePipeOwnerSnapshot:
    state: NativePipeOwnerState
    pending_operation_id: str | None
    pending_direction: PipeIoDirection | None
    cancellation_requested: bool
    hello_received: bool
    hello_ack_sent: bool
    auth_complete_sent: bool
    thread_exited: bool
    supervisor_termination_observed: bool


class NativePipeOwnerModel:
    """Thread-safe closed state machine for one future native pipe instance."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state = NativePipeOwnerState.STARTING
        self._pending_operation_id: str | None = None
        self._pending_direction: PipeIoDirection | None = None
        self._phase_before_io: NativePipeOwnerState | None = None
        self._last_completed_direction: PipeIoDirection | None = None
        self._cancel_requested = False
        self._hello_received = False
        self._hello_ack_sent = False
        self._auth_complete_sent = False
        self._thread_exited = False
        self._supervisor_termination_observed = False
        self._used_operation_ids: set[str] = set()

    @property
    def snapshot(self) -> NativePipeOwnerSnapshot:
        with self._lock:
            return NativePipeOwnerSnapshot(
                self._state, self._pending_operation_id, self._pending_direction,
                self._cancel_requested, self._hello_received, self._hello_ack_sent,
                self._auth_complete_sent, self._thread_exited,
                self._supervisor_termination_observed,
            )

    def _require(self, *states: NativePipeOwnerState) -> None:
        if self._state not in states:
            raise NativePipeOwnerModelError(
                f"Transition is invalid in {self._state.value}; expected "
                + ", ".join(s.value for s in states) + "."
            )

    def pipe_created(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.STARTING)
            self._state = NativePipeOwnerState.LISTENING

    def connect_completed(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.LISTENING)
            self._state = NativePipeOwnerState.CONNECTED

    def begin_handshake(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.CONNECTED)
            self._state = NativePipeOwnerState.HANDSHAKE

    def begin_io(self, direction: PipeIoDirection | str, operation_id: str) -> None:
        try:
            direction = PipeIoDirection(direction)
        except (TypeError, ValueError) as exc:
            raise NativePipeOwnerModelError("Unknown pipe I/O direction.") from exc
        if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 128:
            raise NativePipeOwnerModelError("operation_id must be a non-empty bounded string.")
        with self._lock:
            if self._state is NativePipeOwnerState.HANDSHAKE:
                if not self._hello_received and direction is not PipeIoDirection.READ:
                    raise NativePipeOwnerModelError("HELLO must be read before HELLO_ACK is written.")
                if self._hello_received and not self._hello_ack_sent and direction is not PipeIoDirection.WRITE:
                    raise NativePipeOwnerModelError("No pipe read is allowed between HELLO and authentication.")
                if self._hello_ack_sent:
                    raise NativePipeOwnerModelError("Authentication must begin after HELLO_ACK.")
            elif self._state is NativePipeOwnerState.AUTHENTICATED:
                if not self._auth_complete_sent and direction is not PipeIoDirection.WRITE:
                    raise NativePipeOwnerModelError("AUTH_COMPLETE must be written before application reads.")
            else:
                self._require(NativePipeOwnerState.HANDSHAKE, NativePipeOwnerState.AUTHENTICATED)
            if operation_id in self._used_operation_ids:
                raise NativePipeOwnerModelError("operation_id cannot be reused in one pipe instance.")
            self._used_operation_ids.add(operation_id)
            self._phase_before_io = self._state
            self._last_completed_direction = None
            self._pending_operation_id = operation_id
            self._pending_direction = direction
            self._cancel_requested = False
            self._state = NativePipeOwnerState.IO_PENDING

    def complete_io(self, operation_id: str, *, bytes_transferred: int,
                    bytes_requested: int, cancelled: bool = False,
                    failed: bool = False) -> None:
        if type(bytes_transferred) is not int or type(bytes_requested) is not int:
            raise NativePipeOwnerModelError("I/O byte counts must be exact integers.")
        if bytes_requested <= 0 or not 0 <= bytes_transferred <= bytes_requested:
            raise NativePipeOwnerModelError("I/O byte counts are outside the requested range.")
        with self._lock:
            self._require(NativePipeOwnerState.IO_PENDING, NativePipeOwnerState.RETIRING)
            if operation_id != self._pending_operation_id:
                raise NativePipeOwnerModelError("Completion does not match the outstanding operation.")
            phase = self._phase_before_io
            completed_direction = self._pending_direction
            self._pending_operation_id = None
            self._pending_direction = None
            self._phase_before_io = None
            terminal = cancelled or failed or self._cancel_requested or self._state is NativePipeOwnerState.RETIRING
            self._cancel_requested = False
            if terminal:
                self._last_completed_direction = None
                self._state = NativePipeOwnerState.RETIRING
            else:
                assert phase is not None and completed_direction is not None
                self._last_completed_direction = completed_direction
                self._state = phase

    def mark_hello_received(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.HANDSHAKE)
            if (self._pending_operation_id is not None or self._hello_received
                    or self._last_completed_direction is not PipeIoDirection.READ):
                raise NativePipeOwnerModelError("HELLO requires a completed read and may be recorded only once.")
            self._last_completed_direction = None
            self._hello_received = True

    def mark_hello_ack_sent(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.HANDSHAKE)
            if (self._pending_operation_id is not None or not self._hello_received
                    or self._hello_ack_sent or self._last_completed_direction is not PipeIoDirection.WRITE):
                raise NativePipeOwnerModelError("HELLO_ACK requires a completed write in this state.")
            self._last_completed_direction = None
            self._hello_ack_sent = True

    def begin_authentication(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.HANDSHAKE)
            if self._pending_operation_id is not None or not self._hello_received or not self._hello_ack_sent:
                raise NativePipeOwnerModelError("Authentication requires completed HELLO and HELLO_ACK.")
            self._state = NativePipeOwnerState.AUTHENTICATING

    def authentication_succeeded(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.AUTHENTICATING)
            self._state = NativePipeOwnerState.AUTHENTICATED

    def mark_auth_complete_sent(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.AUTHENTICATED)
            if (self._pending_operation_id is not None or self._auth_complete_sent
                    or self._last_completed_direction is not PipeIoDirection.WRITE):
                raise NativePipeOwnerModelError("AUTH_COMPLETE requires a completed write in this state.")
            self._last_completed_direction = None
            self._auth_complete_sent = True

    def request_cancellation(self, operation_id: str) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.IO_PENDING)
            if operation_id != self._pending_operation_id:
                raise NativePipeOwnerModelError("Cancellation does not match the outstanding operation.")
            self._cancel_requested = True

    def request_retirement(self) -> None:
        with self._lock:
            self._require(
                NativePipeOwnerState.STARTING, NativePipeOwnerState.LISTENING,
                NativePipeOwnerState.CONNECTED, NativePipeOwnerState.HANDSHAKE,
                NativePipeOwnerState.IO_PENDING, NativePipeOwnerState.AUTHENTICATING,
                NativePipeOwnerState.AUTHENTICATED,
            )
            if self._pending_operation_id is not None:
                self._cancel_requested = True
            self._state = NativePipeOwnerState.RETIRING

    def authentication_failed(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.AUTHENTICATING)
            self._state = NativePipeOwnerState.RETIRING

    def revert_failed(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.AUTHENTICATING)
            self._state = NativePipeOwnerState.FAIL_STOP

    def begin_closing(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.RETIRING)
            if self._pending_operation_id is not None:
                raise NativePipeOwnerModelError("Observe terminal I/O completion before close.")
            self._state = NativePipeOwnerState.CLOSING

    def close_succeeded(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.CLOSING)
            self._state = NativePipeOwnerState.CLOSED

    def cleanup_uncertain(self) -> None:
        with self._lock:
            self._require(
                NativePipeOwnerState.STARTING, NativePipeOwnerState.LISTENING,
                NativePipeOwnerState.CONNECTED, NativePipeOwnerState.HANDSHAKE,
                NativePipeOwnerState.IO_PENDING, NativePipeOwnerState.AUTHENTICATING,
                NativePipeOwnerState.AUTHENTICATED, NativePipeOwnerState.RETIRING,
                NativePipeOwnerState.CLOSING,
            )
            self._state = NativePipeOwnerState.QUARANTINED

    def supervisor_termination_observed(self) -> None:
        with self._lock:
            self._require(NativePipeOwnerState.FAIL_STOP)
            self._supervisor_termination_observed = True

    def owner_thread_exited(self) -> None:
        with self._lock:
            self._require(
                NativePipeOwnerState.CLOSED, NativePipeOwnerState.QUARANTINED,
                NativePipeOwnerState.FAIL_STOP,
            )
            self._thread_exited = True
