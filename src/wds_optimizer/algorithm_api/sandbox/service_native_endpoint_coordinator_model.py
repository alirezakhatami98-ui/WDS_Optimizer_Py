"""Pure-Python lifecycle contract for a disposable no-inheritance pipe endpoint.

This model performs no Win32 calls and stores no native handles. It specifies
the required Coordinator ordering before a peer may be considered ready.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import threading


class EndpointModelError(RuntimeError):
    """Invalid or unsafe disposable-endpoint transition."""


class EndpointState(str, Enum):
    STARTING = "STARTING"
    PIPE_READY = "PIPE_READY"
    CHILD_CREATED_SUSPENDED = "CHILD_CREATED_SUSPENDED"
    JOB_MEMBERSHIP_VERIFIED = "JOB_MEMBERSHIP_VERIFIED"
    CHILD_RUNNING = "CHILD_RUNNING"
    CLIENT_CONNECTED = "CLIENT_CONNECTED"
    PEER_PID_VERIFIED = "PEER_PID_VERIFIED"
    PEER_LIVENESS_VERIFIED = "PEER_LIVENESS_VERIFIED"
    READY = "READY"
    RETIRING = "RETIRING"
    CLOSED = "CLOSED"
    QUARANTINED = "QUARANTINED"


@dataclass(frozen=True, slots=True)
class EndpointSnapshot:
    state: EndpointState
    child_pid: int | None
    process_handle_retained: bool
    thread_handle_retained: bool
    pipe_handle_noninheritable: bool
    effective_dacl_verified: bool
    job_membership_verified: bool
    child_resumed: bool
    client_connected: bool
    observed_peer_pid: int | None
    peer_process_alive: bool
    failure_code: str | None
    cleanup_completed: bool


class NativeEndpointCoordinatorModel:
    """Thread-safe fail-closed sequence model for one disposable endpoint."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state = EndpointState.STARTING
        self._child_pid: int | None = None
        self._process_handle_retained = False
        self._thread_handle_retained = False
        self._pipe_handle_noninheritable = False
        self._effective_dacl_verified = False
        self._job_membership_verified = False
        self._child_resumed = False
        self._client_connected = False
        self._observed_peer_pid: int | None = None
        self._peer_process_alive = False
        self._failure_code: str | None = None
        self._cleanup_completed = False

    @property
    def snapshot(self) -> EndpointSnapshot:
        with self._lock:
            return EndpointSnapshot(
                self._state, self._child_pid, self._process_handle_retained,
                self._thread_handle_retained, self._pipe_handle_noninheritable,
                self._effective_dacl_verified, self._job_membership_verified,
                self._child_resumed, self._client_connected,
                self._observed_peer_pid, self._peer_process_alive,
                self._failure_code, self._cleanup_completed,
            )

    def _require(self, state: EndpointState) -> None:
        if self._state is not state:
            raise EndpointModelError(
                f"Invalid endpoint transition in {self._state.value}; "
                f"expected {state.value}."
            )

    @staticmethod
    def _positive_pid(value: int, label: str) -> int:
        if type(value) is not int or value <= 0 or value > 0xFFFFFFFF:
            raise EndpointModelError(f"{label} must be a positive DWORD PID.")
        return value

    def pipe_created(self, *, handle_noninheritable: bool,
                      effective_dacl_verified: bool) -> None:
        with self._lock:
            self._require(EndpointState.STARTING)
            if handle_noninheritable is not True or effective_dacl_verified is not True:
                self._fail("PIPE_PREFLIGHT_FAILED")
                raise EndpointModelError("Pipe inheritance and effective DACL must be verified.")
            self._pipe_handle_noninheritable = True
            self._effective_dacl_verified = True
            self._state = EndpointState.PIPE_READY

    def child_created_suspended(
        self, pid: int, *, process_handle_retained: bool,
        thread_handle_retained: bool, created_suspended: bool,
        handle_inheritance_disabled: bool,
    ) -> None:
        with self._lock:
            self._require(EndpointState.PIPE_READY)
            try:
                child_pid = self._positive_pid(pid, "child_pid")
            except EndpointModelError:
                self._fail("CHILD_PID_INVALID")
                raise
            if any(value is not True for value in (
                process_handle_retained, thread_handle_retained,
                created_suspended, handle_inheritance_disabled,
            )):
                self._fail("CHILD_CREATION_INVARIANT_FAILED")
                raise EndpointModelError(
                    "Child must be retained by exact process/thread handles, "
                    "created suspended, with handle inheritance disabled."
                )
            self._child_pid = child_pid
            self._process_handle_retained = True
            self._thread_handle_retained = True
            self._state = EndpointState.CHILD_CREATED_SUSPENDED

    def job_membership_verified(self, in_expected_job: bool) -> None:
        with self._lock:
            self._require(EndpointState.CHILD_CREATED_SUSPENDED)
            if in_expected_job is not True:
                self._fail("JOB_MEMBERSHIP_FAILED")
                raise EndpointModelError("Child is not verified in the expected Job Object.")
            self._job_membership_verified = True
            self._state = EndpointState.JOB_MEMBERSHIP_VERIFIED

    def child_resumed(self, previous_suspend_count: int) -> None:
        with self._lock:
            self._require(EndpointState.JOB_MEMBERSHIP_VERIFIED)
            if type(previous_suspend_count) is not int or previous_suspend_count != 1:
                self._fail("RESUME_THREAD_INVARIANT_FAILED")
                raise EndpointModelError("ResumeThread must report exactly one prior suspend count.")
            self._child_resumed = True
            self._state = EndpointState.CHILD_RUNNING

    def client_connected(self) -> None:
        with self._lock:
            self._require(EndpointState.CHILD_RUNNING)
            self._client_connected = True
            self._state = EndpointState.CLIENT_CONNECTED

    def peer_pid_observed(self, pid: int) -> None:
        with self._lock:
            self._require(EndpointState.CLIENT_CONNECTED)
            try:
                peer_pid = self._positive_pid(pid, "peer_pid")
            except EndpointModelError:
                self._fail("PEER_PID_INVALID")
                raise
            self._observed_peer_pid = peer_pid
            if peer_pid != self._child_pid:
                self._fail("PEER_PID_MISMATCH")
                raise EndpointModelError("Connected peer PID does not match this CreateProcessW child.")
            self._state = EndpointState.PEER_PID_VERIFIED

    def peer_process_liveness_observed(self, wait_result: str) -> None:
        with self._lock:
            self._require(EndpointState.PEER_PID_VERIFIED)
            if wait_result != "WAIT_TIMEOUT":
                self._fail("PEER_PROCESS_NOT_ALIVE")
                raise EndpointModelError(
                    "Retained child process handle must be unsignaled (WAIT_TIMEOUT)."
                )
            self._peer_process_alive = True
            self._state = EndpointState.PEER_LIVENESS_VERIFIED

    def mark_ready(self) -> None:
        with self._lock:
            self._require(EndpointState.PEER_LIVENESS_VERIFIED)
            if not (
                self._process_handle_retained and self._thread_handle_retained
                and self._pipe_handle_noninheritable and self._effective_dacl_verified
                and self._job_membership_verified and self._child_resumed
                and self._client_connected and self._peer_process_alive
                and self._observed_peer_pid == self._child_pid
            ):
                self._fail("READY_PRECONDITION_FAILED")
                raise EndpointModelError("Endpoint READY preconditions are incomplete.")
            self._state = EndpointState.READY

    def request_retirement(self, reason_code: str) -> None:
        with self._lock:
            if self._state in (EndpointState.CLOSED, EndpointState.QUARANTINED):
                raise EndpointModelError("Terminal endpoint state cannot be retired again.")
            if not isinstance(reason_code, str) or not reason_code or len(reason_code) > 64:
                raise EndpointModelError("reason_code must be a bounded non-empty string.")
            self._failure_code = reason_code
            self._state = EndpointState.RETIRING

    def cleanup_succeeded(self) -> None:
        with self._lock:
            self._require(EndpointState.RETIRING)
            self._cleanup_completed = True
            self._state = EndpointState.CLOSED

    def cleanup_uncertain(self, reason_code: str = "CLEANUP_UNCERTAIN") -> None:
        with self._lock:
            if self._state in (EndpointState.CLOSED, EndpointState.QUARANTINED):
                raise EndpointModelError("Terminal endpoint state cannot be quarantined again.")
            if not isinstance(reason_code, str) or not reason_code or len(reason_code) > 64:
                raise EndpointModelError("reason_code must be a bounded non-empty string.")
            self._failure_code = reason_code
            self._state = EndpointState.QUARANTINED

    def _fail(self, reason_code: str) -> None:
        self._failure_code = reason_code
        self._state = EndpointState.RETIRING
