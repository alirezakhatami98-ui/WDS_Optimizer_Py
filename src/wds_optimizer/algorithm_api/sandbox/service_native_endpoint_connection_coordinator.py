"""Bounded overlapped connection and exact-child PID verification."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any
import threading

from .service_win32_named_pipe_api import OVERLAPPED, PipeIoCompletionStatus, PipeIoStartStatus
from .service_win32_process_supervisor_api import WAIT_OBJECT_0, WAIT_TIMEOUT
from .service_native_endpoint_lifecycle import endpoint_is_quarantined, endpoint_is_retiring, mark_endpoint_retiring, quarantine_endpoint

_WAIT_FAILED = 0xFFFFFFFF
_CLEANUP_WAIT_MS = 5000
_MAX_CONNECT_WAIT_MS = 120000


class NativeEndpointConnectionError(RuntimeError):
    """Connection, peer binding, or overlapped-I/O cleanup failed."""


@dataclass(frozen=True, slots=True)
class VerifiedNativePipePeer:
    process_id: int
    endpoint_identity: object
    pipe_handle: int
    process_handle: int


class NativeEndpointConnectionCoordinator:
    """Connect one retained child and bind the server-side peer to its exact PID."""

    def __init__(self, *, process_api: Any, pipe_api: Any) -> None:
        if process_api is None or pipe_api is None:
            raise TypeError("process_api and pipe_api are required.")
        self._process_api, self._pipe_api = process_api, pipe_api

    def _assert_owner_thread(self) -> None:
        current = threading.get_native_id()
        for label, api in (("process", self._process_api), ("pipe", self._pipe_api)):
            if getattr(api, "owner_thread_id", None) != current:
                raise NativeEndpointConnectionError(
                    f"{label} adapter must be used on its constructing owner OS thread."
                )

    def connect_and_verify(self, endpoint: Any, *, timeout_ms: int = 30000) -> VerifiedNativePipePeer:
        """Connect under a bounded deadline; drain pending I/O before releasing OVERLAPPED."""
        self._assert_owner_thread()
        if getattr(endpoint, "_closed", True):
            raise NativeEndpointConnectionError("Endpoint is closed or not prepared.")
        if endpoint_is_quarantined(endpoint) or endpoint_is_retiring(endpoint):
            raise NativeEndpointConnectionError("Endpoint is quarantined or retiring and cannot be reused.")
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= _MAX_CONNECT_WAIT_MS:
            raise ValueError("timeout_ms must be between 1 and 120000.")
        pipe, process, expected_pid = endpoint.pipe_handle, endpoint.process_handle, endpoint.process_id
        if type(expected_pid) is not int or not 1 <= expected_pid <= 0xFFFFFFFF:
            raise NativeEndpointConnectionError("Retained child PID is invalid.")

        event = 0
        event_close_attempted = False
        ov = OVERLAPPED()
        pending = connected = False
        try:
            event = self._pipe_api.create_event(manual_reset=True)
            ov.hEvent = event
            start = self._pipe_api.connect_named_pipe(pipe, ov)
            if start is PipeIoStartStatus.PENDING:
                pending = True
                result = self._pipe_api.wait_for_multiple_objects(
                    (process, event), wait_all=False, timeout_ms=timeout_ms
                )
                if result == WAIT_OBJECT_0:
                    raise NativeEndpointConnectionError("Child exited while ConnectNamedPipe was pending.")
                if result == WAIT_OBJECT_0 + 1:
                    completion = self._pipe_api.get_overlapped_result(pipe, ov)
                    if completion.status is PipeIoCompletionStatus.PENDING:
                        raise NativeEndpointConnectionError("Connect event signaled without terminal I/O completion.")
                    pending = False
                    if completion.status is PipeIoCompletionStatus.CANCELLED:
                        raise NativeEndpointConnectionError("ConnectNamedPipe was cancelled.")
                    connected = True
                elif result == WAIT_TIMEOUT:
                    raise NativeEndpointConnectionError("ConnectNamedPipe deadline expired.")
                elif result == _WAIT_FAILED:
                    raise NativeEndpointConnectionError("WaitForMultipleObjects failed.")
                else:
                    raise NativeEndpointConnectionError(f"Unexpected connect wait result: 0x{result:08X}.")
            elif start is PipeIoStartStatus.COMPLETED:
                connected = True
            else:
                raise NativeEndpointConnectionError("ConnectNamedPipe returned an unknown status.")

            peer_pid = self._pipe_api.get_named_pipe_client_process_id(pipe)
            if peer_pid != expected_pid:
                raise NativeEndpointConnectionError(
                "Connected peer PID does not match the exact CreateProcessW child "
                f"(expected={expected_pid}, observed={peer_pid})."
            )
            if self._process_api.wait_for_single_object(process, 0) != WAIT_TIMEOUT:
                raise NativeEndpointConnectionError("Retained child process handle is not independently unsignaled.")
            event_close_attempted = True
            self._pipe_api.close_handle(event)
            event = 0
            identity = getattr(endpoint, "_capability_identity", None)
            if identity is None:
                raise NativeEndpointConnectionError("Endpoint has no stable capability identity.")
            return VerifiedNativePipePeer(peer_pid, identity, pipe, process)
        except BaseException as primary:
            cleanup: list[BaseException] = []
            if pending:
                try:
                    # Cancellation success (including ERROR_NOT_FOUND) is not
                    # terminal evidence. Drain and query before releasing OVERLAPPED.
                    self._pipe_api.cancel_io(pipe, ov)
                    waited = self._pipe_api.wait_for_multiple_objects(
                        (event,), wait_all=False, timeout_ms=_CLEANUP_WAIT_MS
                    )
                    if waited != WAIT_OBJECT_0:
                        raise NativeEndpointConnectionError(
                            "Pending connect did not drain after cancellation."
                        )
                    completion = self._pipe_api.get_overlapped_result(pipe, ov)
                    if completion.status is PipeIoCompletionStatus.PENDING:
                        raise NativeEndpointConnectionError(
                            "Connect remained pending after event signal."
                        )
                    pending = False
                    connected = completion.status is PipeIoCompletionStatus.COMPLETED
                except BaseException as exc:
                    quarantine_endpoint(
                        endpoint,
                        "ConnectNamedPipe terminal completion could not be established.",
                        ov, event, self._pipe_api, self._process_api, primary, exc,
                    )
                    raise NativeEndpointConnectionError(
                        "Connection failed with outstanding I/O; endpoint quarantined."
                    ) from exc
            if connected:
                try:
                    self._pipe_api.disconnect_named_pipe(pipe)
                except BaseException as exc:
                    cleanup.append(exc)
            if event:
                if event_close_attempted:
                    # CloseHandle failure leaves handle state uncertain; do not retry.
                    cleanup.append(primary)
                else:
                    try:
                        event_close_attempted = True
                        self._pipe_api.close_handle(event)
                        event = 0
                    except BaseException as exc:
                        cleanup.append(exc)
            if cleanup:
                quarantine_endpoint(
                    endpoint,
                    "ConnectNamedPipe reached terminal I/O but endpoint cleanup failed.",
                    ov, event, self._pipe_api, self._process_api, primary, *cleanup,
                )
                raise NativeEndpointConnectionError(
                    "Connection failed and cleanup is uncertain; endpoint quarantined."
                ) from cleanup[0]
            # This is a one-shot connection attempt; even clean failure retires it.
            mark_endpoint_retiring(endpoint)
            raise primary
