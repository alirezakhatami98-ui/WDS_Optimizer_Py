"""Thread-safe lifecycle state for desktop sensitivity batch execution."""
from __future__ import annotations

import threading
from typing import Any


SENSITIVITY_JOB_STATE_VERSION = 1
SENSITIVITY_JOB_STATES = frozenset({
    "accepted", "running", "cancelling", "completed", "cancelled", "failed",
})
_TERMINAL_STATES = frozenset({"completed", "cancelled", "failed"})
_MAX_JOB_ID_CHARS = 128
_MAX_ERROR_CHARS = 4000
_MAX_TOTAL_POINTS = 10_000


class SensitivityJobLifecycle:
    """Thread-safe state machine owned by one active desktop sensitivity batch."""

    def __init__(self, job_id: str, total_points: int) -> None:
        if (
            not isinstance(job_id, str)
            or not job_id.strip()
            or len(job_id) > _MAX_JOB_ID_CHARS
            or any(ord(char) < 32 for char in job_id)
        ):
            raise ValueError("job_id must be a non-empty printable string of at most 128 characters.")
        if type(total_points) is not int or not 1 <= total_points <= _MAX_TOTAL_POINTS:
            raise ValueError(f"total_points must be an integer between 1 and {_MAX_TOTAL_POINTS}.")

        self.job_id = job_id
        self.total_points = total_points
        self._status = "accepted"
        self._points_done = 0
        self._cancel_requested = False
        self._error = ""
        self._lock = threading.Lock()

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    def mark_running(self) -> None:
        """Transition accepted -> running exactly once."""
        with self._lock:
            if self._status != "accepted":
                raise ValueError(f"Cannot start a sensitivity job in state {self._status!r}.")
            self._status = "running"

    def request_cancel(self) -> bool:
        """Request cooperative cancellation; return whether state changed."""
        with self._lock:
            if self._status == "accepted":
                # A job not yet started can be cancelled without a worker.
                self._cancel_requested = True
                self._status = "cancelled"
                return True
            if self._status == "running":
                self._cancel_requested = True
                self._status = "cancelling"
                return True
            return False

    def record_point_completed(self, points_done: int) -> None:
        """Advance the completed-point count monotonically during execution."""
        with self._lock:
            if self._status not in {"running", "cancelling"}:
                raise ValueError(
                    f"Cannot record progress for a sensitivity job in state {self._status!r}."
                )
            self._validate_points_done(points_done)
            if points_done <= self._points_done:
                raise ValueError("points_done must increase monotonically.")
            self._points_done = points_done

    def finish(self, points_done: int, *, cancelled: bool | None = None) -> str:
        """Record completion, honoring whether cancellation interrupted the batch."""
        with self._lock:
            if self._status not in {"running", "cancelling"}:
                raise ValueError(f"Cannot finish a sensitivity job in state {self._status!r}.")
            self._validate_points_done(points_done)
            self._points_done = points_done
            was_cancelled = self._status == "cancelling"
            should_cancel = was_cancelled if cancelled is None else bool(cancelled)
            self._status = "cancelled" if should_cancel else "completed"
            return self._status

    def fail(self, error: str, points_done: int) -> None:
        """Record a terminal failure while retaining completed-point count."""
        with self._lock:
            if self._status in _TERMINAL_STATES:
                raise ValueError(f"Cannot fail a terminal sensitivity job in state {self._status!r}.")
            self._validate_points_done(points_done)
            if not isinstance(error, str) or not error.strip():
                raise ValueError("A failed sensitivity job requires a non-empty error message.")
            self._points_done = points_done
            self._error = error[:_MAX_ERROR_CHARS]
            self._status = "failed"

    def snapshot(self) -> dict[str, Any]:
        """Return a stable JSON-compatible lifecycle snapshot."""
        with self._lock:
            return {
                "state_version": SENSITIVITY_JOB_STATE_VERSION,
                "job_id": self.job_id,
                "status": self._status,
                "points_done": self._points_done,
                "total_points": self.total_points,
                "cancel_requested": self._cancel_requested,
                "error": self._error,
            }

    def _validate_points_done(self, points_done: int) -> None:
        if type(points_done) is not int or not 0 <= points_done <= self.total_points:
            raise ValueError(
                f"points_done must be an integer between 0 and {self.total_points}."
            )
