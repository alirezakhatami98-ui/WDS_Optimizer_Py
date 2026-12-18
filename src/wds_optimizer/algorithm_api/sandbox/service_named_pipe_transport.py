"""Pure server-side Named Pipe transport lifecycle.

This module owns connection identity and dispatch sequencing; it creates no OS
pipe and does not provide native authentication. Native pipe accept/read/write
adapters are injected and may bind one trusted server handle to the caller
inspection adapter. The native Ctypes caller adapter remains unavailable.
"""
from __future__ import annotations

import io
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO

from .service_ipc import (
    MAX_FRAME_BYTES,
    PROTOCOL_VERSION,
    ServiceProtocolError,
    read_frame,
    validate_request,
    validate_response,
    write_frame,
)


_LOGGER = logging.getLogger(__name__)


class NamedPipeTransportError(Exception):
    pass


NativePipeAccept = Callable[[], object]
NativePipeRead = Callable[[object, int], bytes]
NativePipeWrite = Callable[[object, bytes], int]
NativePipeClose = Callable[[object], None]


@dataclass(frozen=True, slots=True)
class AcceptedPipeContext:
    native_handle: object
    connection_id: str
    handshake: dict


@dataclass(frozen=True, slots=True)
class TransportDispatchResult:
    response: dict | None
    connection_closed: bool = False


class ServerNamedPipeConnection:
    """Pure-Python connection state; close is terminal and attempted once.

    This object does not own an OS thread and cannot enforce native handle
    affinity. The injected close callback runs on the thread that wins the
    close operation. A future native backend must marshal close to a genuine
    per-instance owner thread rather than treating this callback as proof of
    thread ownership.

    The close callback must not re-enter ``close``/``close_and_raise_if_uncertain``;
    reentrant callback invocation would deadlock waiting for completion.
    """

    def __init__(
        self,
        native_handle: object,
        *,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        close: NativePipeClose,
    ) -> None:
        if native_handle is None:
            raise NamedPipeTransportError("Accepted pipe handle is missing.")
        if not callable(close):
            raise TypeError("close must be callable.")
        self.native_handle = native_handle
        self._close = close
        self.connection_id = str(uuid.uuid4())
        self.max_frame_bytes = max_frame_bytes
        self._handle_closed = False
        self._close_attempted = False
        self._close_uncertain = False
        self._request_ids: set[str] = set()
        self._next_sequence = 1
        self.closed = False
        self._lock = threading.RLock()
        self._close_complete = threading.Event()
        self._close_waiters = 0
        self._close_waiters_changed = threading.Condition(self._lock)

    @property
    def handshake(self) -> dict:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "connection_id": self.connection_id,
            "handshake": "SERVER_CONNECTION_ID",
        }

    def accept_request(self, message: object) -> dict:
        terminal_error: NamedPipeTransportError | None = None
        with self._lock:
            if self.closed:
                raise NamedPipeTransportError("Connection is closed.")
            request = validate_request(message)
            if request["connection_id"] != self.connection_id:
                terminal_error = NamedPipeTransportError(
                    "Connection identity mismatch."
                )
            elif request["sequence"] != self._next_sequence:
                terminal_error = NamedPipeTransportError(
                    "Request sequence mismatch."
                )
            elif request["request_id"] in self._request_ids:
                terminal_error = NamedPipeTransportError("Replay detected.")
            if terminal_error is not None:
                self.closed = True
            else:
                self._request_ids.add(request["request_id"])
                self._next_sequence += 1
        if terminal_error is not None:
            # A protocol violation is terminal. Do not hide uncertainty from
            # the caller if the close callback fails.
            self.close_and_raise_if_uncertain()
            raise terminal_error
        return request

    def close(self) -> None:
        with self._lock:
            self.closed = True
            if self._close_attempted:
                owns_close = False
            else:
                self._close_attempted = True
                owns_close = True
        if not owns_close:
            with self._close_waiters_changed:
                self._close_waiters += 1
                self._close_waiters_changed.notify_all()
            self._close_complete.wait()
            with self._close_waiters_changed:
                self._close_waiters -= 1
                self._close_waiters_changed.notify_all()
            return
        try:
            try:
                self._close(self.native_handle)
            except BaseException as exc:
                with self._lock:
                    self._close_uncertain = True
                if isinstance(exc, Exception):
                    _LOGGER.exception("Native pipe handle cleanup failed.")
                else:
                    _LOGGER.error("Native pipe handle cleanup aborted.")
                    raise
            else:
                with self._lock:
                    self._handle_closed = True
        finally:
            self._close_complete.set()

    @property
    def close_waiters(self) -> int:
        with self._close_waiters_changed:
            return self._close_waiters

    def wait_for_close_waiters(self, count: int, timeout: float) -> bool:
        with self._close_waiters_changed:
            return self._close_waiters_changed.wait_for(
                lambda: self._close_waiters >= count,
                timeout=timeout,
            )

    @property
    def close_attempted(self) -> bool:
        with self._lock:
            return self._close_attempted

    @property
    def handle_closed(self) -> bool:
        with self._lock:
            return self._handle_closed

    @property
    def cleanup_uncertain(self) -> bool:
        with self._lock:
            return self._close_uncertain

    def close_and_raise_if_uncertain(self) -> None:
        self.close()
        if self.cleanup_uncertain:
            raise NamedPipeTransportError("Native handle cleanup is uncertain.")

    def terminal_retire(self) -> None:
        self.close_and_raise_if_uncertain()

    @property
    def reusable(self) -> bool:
        with self._lock:
            return (
                not self.closed
                and not self._close_attempted
                and not self._handle_closed
                and not self._close_uncertain
            )



def stable_auth_error(
    request: object,
    *,
    code: str = "AUTHENTICATION_FAILED",
) -> dict:
    try:
        connection_id = request["connection_id"]
        sequence = request["sequence"]
        request_id = request["request_id"]
    except (KeyError, TypeError):
        return {
            "protocol_version": PROTOCOL_VERSION,
            "status": "error",
            "payload": {},
            "error": {
                "code": code,
                "retryable": False,
                "message": "The request could not be authenticated.",
            },
        }
    return {
        "protocol_version": PROTOCOL_VERSION,
        "connection_id": connection_id,
        "sequence": sequence,
        "request_id": request_id,
        "status": "error",
        "payload": {},
        "error": {
            "code": code,
            "retryable": False,
            "message": "The request could not be processed.",
        },
    }


class ServerNamedPipeDispatcher:
    def __init__(
        self,
        *,
        authenticate_and_dispatch: Callable[[dict, object], dict],
    ) -> None:
        if not callable(authenticate_and_dispatch):
            raise TypeError("authenticate_and_dispatch must be callable.")
        self.authenticate_and_dispatch = authenticate_and_dispatch

    def close_connection(self, connection: ServerNamedPipeConnection) -> None:
        connection.close_and_raise_if_uncertain()

    def dispatch_one(
        self,
        connection: ServerNamedPipeConnection,
        stream: BinaryIO,
    ) -> TransportDispatchResult:
        if not connection.reusable:
            raise NamedPipeTransportError("Connection is not reusable.")
        try:
            request = read_frame(stream, max_frame_bytes=connection.max_frame_bytes)
            accepted = connection.accept_request(request)
        except (EOFError, BrokenPipeError, ConnectionResetError):
            connection.close_and_raise_if_uncertain()
            return TransportDispatchResult(
                response=None,
                connection_closed=True,
            )
        except (ServiceProtocolError, NamedPipeTransportError):
            connection.close_and_raise_if_uncertain()
            raise

        try:
            response = self.authenticate_and_dispatch(
                accepted,
                connection.native_handle,
            )
        except Exception:
            # Authentication/provider failures are returned only after a valid
            # request has been accepted. The response is correlated to that
            # request; internal exception details remain in trusted logs.
            _LOGGER.exception("Unexpected authenticated Named Pipe dispatch failure.")
            response = stable_auth_error(accepted, code="INTERNAL_ERROR")
            try:
                validate_response(response, request=accepted)
                write_frame(
                    stream,
                    response,
                    max_frame_bytes=connection.max_frame_bytes,
                )
            except Exception:
                # A failed/partial write is transport failure. Never attempt a
                # second, synthetic response on a potentially desynchronized pipe.
                connection.close_and_raise_if_uncertain()
                return TransportDispatchResult(
                    response=None,
                    connection_closed=True,
                )
            connection.close_and_raise_if_uncertain()
            return TransportDispatchResult(
                response=response,
                connection_closed=True,
            )

        if not isinstance(response, dict):
            connection.close_and_raise_if_uncertain()
            raise NamedPipeTransportError("Dispatcher returned invalid response.")
        try:
            validate_response(response, request=accepted)
        except Exception:
            connection.close_and_raise_if_uncertain()
            raise
        try:
            write_frame(stream, response, max_frame_bytes=connection.max_frame_bytes)
        except Exception:
            # Once writing begins, a failed frame is not replaceable.
            connection.close_and_raise_if_uncertain()
            return TransportDispatchResult(
                response=None,
                connection_closed=True,
            )
        return TransportDispatchResult(response=response)
