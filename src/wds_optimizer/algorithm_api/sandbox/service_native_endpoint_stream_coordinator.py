"""Bounded overlapped byte-stream I/O for a verified disposable pipe peer."""
from __future__ import annotations
import ctypes
import threading
import time
from typing import Any
from .service_native_endpoint_connection_coordinator import VerifiedNativePipePeer
from .service_win32_named_pipe_api import OVERLAPPED, PipeIoCompletionStatus, PipeIoStartStatus
from .service_win32_process_supervisor_api import WAIT_OBJECT_0, WAIT_TIMEOUT
from .service_native_endpoint_lifecycle import endpoint_is_quarantined, endpoint_is_retiring, mark_endpoint_retiring, quarantine_endpoint

_WAIT_FAILED = 0xFFFFFFFF
_CLEANUP_WAIT_MS = 5000
_MAX_TIMEOUT_MS = 120000
_MAX_BYTES = 65536

class NativeEndpointStreamError(RuntimeError):
    """Stream transfer failed or native cleanup could not be established."""

class NativeEndpointStreamCoordinator:
    """Owner-thread-bound exact reads and complete writes on a verified endpoint."""
    def __init__(self, *, process_api: Any, pipe_api: Any) -> None:
        if process_api is None or pipe_api is None:
            raise TypeError("process_api and pipe_api are required.")
        self._process_api, self._pipe_api = process_api, pipe_api

    def _assert_owner_thread(self) -> None:
        current = threading.get_native_id()
        for label, api in (("process", self._process_api), ("pipe", self._pipe_api)):
            if getattr(api, "owner_thread_id", None) != current:
                raise NativeEndpointStreamError(
                    f"{label} adapter must be used on its constructing owner OS thread."
                )

    @staticmethod
    def _validate(endpoint: Any, verified_peer: Any, timeout_ms: int) -> tuple[int, int]:
        if getattr(endpoint, "_closed", True):
            raise NativeEndpointStreamError("Endpoint is closed or not prepared.")
        if endpoint_is_quarantined(endpoint) or endpoint_is_retiring(endpoint):
            raise NativeEndpointStreamError("Endpoint is quarantined or retiring and cannot be reused.")
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= _MAX_TIMEOUT_MS:
            raise ValueError("timeout_ms must be between 1 and 120000.")
        expected_pid = getattr(endpoint, "process_id", None)
        pipe, process = getattr(endpoint, "pipe_handle", None), getattr(endpoint, "process_handle", None)
        if (type(expected_pid) is not int or type(verified_peer) is not VerifiedNativePipePeer
                or verified_peer.process_id != expected_pid
                or verified_peer.endpoint_identity is not getattr(endpoint, "_capability_identity", None)
                or verified_peer.pipe_handle != pipe
                or verified_peer.process_handle != process):
            raise NativeEndpointStreamError("A verified peer bound to this exact endpoint handle pair is required before stream I/O.")
        if type(pipe) is not int or pipe <= 0 or type(process) is not int or process <= 0:
            raise NativeEndpointStreamError("Endpoint handles are invalid.")
        return pipe, process

    def write_all(self, endpoint: Any, data: bytes, *, verified_peer: Any, timeout_ms: int = 30000) -> int:
        self._assert_owner_thread()
        pipe, process = self._validate(endpoint, verified_peer, timeout_ms)
        if not isinstance(data, bytes) or not data:
            raise ValueError("data must be non-empty bytes.")
        if len(data) > _MAX_BYTES:
            raise ValueError("data cannot exceed the 64 KiB prototype transfer cap.")
        offset, deadline = 0, time.monotonic() + timeout_ms / 1000.0
        while offset < len(data):
            chunk = data[offset:]
            buffer = ctypes.create_string_buffer(chunk, len(chunk))
            count = self._transfer(endpoint, pipe, process, buffer, len(chunk), True, deadline)
            if count <= 0 or count > len(chunk):
                raise NativeEndpointStreamError("WriteFile returned an invalid byte count.")
            offset += count
        return offset

    def read_exact(self, endpoint: Any, size: int, *, verified_peer: Any, timeout_ms: int = 30000) -> bytes:
        self._assert_owner_thread()
        pipe, process = self._validate(endpoint, verified_peer, timeout_ms)
        if type(size) is not int or not 1 <= size <= _MAX_BYTES:
            raise ValueError("size must be between 1 and 65536.")
        output, deadline = bytearray(), time.monotonic() + timeout_ms / 1000.0
        while len(output) < size:
            remaining = size - len(output)
            buffer = ctypes.create_string_buffer(remaining)
            count = self._transfer(endpoint, pipe, process, buffer, remaining, False, deadline)
            if count <= 0 or count > remaining:
                raise NativeEndpointStreamError("ReadFile returned zero bytes or an invalid byte count (EOF).")
            output.extend(buffer.raw[:count])
        return bytes(output)

    def _transfer(self, endpoint: Any, pipe: int, process: int, buffer: Any, size: int,
                  write: bool, deadline: float) -> int:
        event, pending = 0, False
        event_close_attempted = False
        ov = OVERLAPPED()
        operation = "WriteFile" if write else "ReadFile"
        try:
            if time.monotonic() >= deadline:
                raise NativeEndpointStreamError(f"{operation} deadline expired.")
            event = self._pipe_api.create_event(manual_reset=True)
            ov.hEvent = event
            starter = self._pipe_api.write_file if write else self._pipe_api.read_file
            started = starter(pipe, buffer, size, ov)
            if started.status is PipeIoStartStatus.COMPLETED:
                count = started.bytes_transferred
            elif started.status is PipeIoStartStatus.PENDING:
                pending = True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise NativeEndpointStreamError(f"{operation} deadline expired.")
                wait_ms = max(1, min(_MAX_TIMEOUT_MS, int(remaining * 1000)))
                result = self._pipe_api.wait_for_multiple_objects(
                    (process, event), wait_all=False, timeout_ms=wait_ms
                )
                if result == WAIT_OBJECT_0:
                    raise NativeEndpointStreamError(f"Child exited while {operation} was pending.")
                if result == WAIT_TIMEOUT:
                    raise NativeEndpointStreamError(f"{operation} deadline expired.")
                if result == _WAIT_FAILED:
                    raise NativeEndpointStreamError(f"WaitForMultipleObjects failed during {operation}.")
                if result != WAIT_OBJECT_0 + 1:
                    raise NativeEndpointStreamError(f"Unexpected {operation} wait result: 0x{result:08X}.")
                completion = self._pipe_api.get_overlapped_result(pipe, ov)
                if completion.status is PipeIoCompletionStatus.PENDING:
                    raise NativeEndpointStreamError(f"{operation} event signaled without terminal completion.")
                pending = False
                if completion.status is PipeIoCompletionStatus.TERMINAL_ERROR:
                    detail = " EOF/peer disconnect" if not write else " peer disconnect"
                    raise NativeEndpointStreamError(
                        f"{operation} reached terminal pipe error {completion.error_code}.{detail}"
                    )
                if completion.status is PipeIoCompletionStatus.CANCELLED:
                    raise NativeEndpointStreamError(f"{operation} was cancelled.")
                count = completion.bytes_transferred
            else:
                raise NativeEndpointStreamError(f"{operation} returned an unknown start status.")
            if type(count) is not int or not 0 <= count <= size:
                raise NativeEndpointStreamError(f"{operation} returned an invalid byte count.")
            if count == 0:
                detail = " (EOF)" if not write else ""
                raise NativeEndpointStreamError(f"{operation} returned zero bytes{detail}.")
            if self._process_api.wait_for_single_object(process, 0) != WAIT_TIMEOUT:
                raise NativeEndpointStreamError("Retained child process handle is no longer unsignaled.")
            event_close_attempted = True
            self._pipe_api.close_handle(event)
            event = 0
            return count
        except BaseException as primary:
            cleanup = []
            if pending:
                try:
                    # ERROR_NOT_FOUND is not completion: wait for the event and
                    # query the terminal OVERLAPPED result before releasing anything.
                    self._pipe_api.cancel_io(pipe, ov)
                    drained = self._pipe_api.wait_for_multiple_objects(
                        (event,), wait_all=False, timeout_ms=_CLEANUP_WAIT_MS
                    )
                    if drained != WAIT_OBJECT_0:
                        raise NativeEndpointStreamError(
                            f"{operation} did not drain after cancellation."
                        )
                    completion = self._pipe_api.get_overlapped_result(pipe, ov)
                    if completion.status is PipeIoCompletionStatus.PENDING:
                        raise NativeEndpointStreamError(
                            f"{operation} remained pending after event signal."
                        )
                    pending = False
                except BaseException as exc:
                    quarantine_endpoint(
                        endpoint,
                        f"{operation} terminal completion could not be established.",
                        buffer, ov, event, self._pipe_api, self._process_api, primary, exc,
                    )
                    raise NativeEndpointStreamError(
                        f"{operation} failed with outstanding I/O; endpoint quarantined."
                    ) from exc
            # No OVERLAPPED operation remains pending beyond this point.
            try:
                self._pipe_api.disconnect_named_pipe(pipe)
            except BaseException as exc:
                cleanup.append(exc)
            if event:
                if event_close_attempted:
                    # A failed CloseHandle does not prove the handle remains
                    # open. Never retry: retain the uncertain value and quarantine.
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
                    f"{operation} reached terminal I/O but endpoint cleanup failed.",
                    buffer, ov, event, self._pipe_api, self._process_api, primary, *cleanup,
                )
                raise NativeEndpointStreamError(
                    f"{operation} failed and cleanup is uncertain; endpoint quarantined."
                ) from cleanup[0]
            # This failure path disconnects the one-shot pipe; never permit reuse.
            mark_endpoint_retiring(endpoint)
            raise primary
        finally:
            # Keep both objects alive until terminal completion or quarantine.
            _ = buffer, ov
