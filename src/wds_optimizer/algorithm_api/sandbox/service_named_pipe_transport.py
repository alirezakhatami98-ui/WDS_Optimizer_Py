"""Pure server-side Named Pipe transport lifecycle.

This module owns connection identity and dispatch sequencing; it creates no OS
pipe and does not provide native authentication. Native pipe accept/read/write
adapters are injected and may bind one trusted server handle to the caller
inspection adapter. The native Ctypes caller adapter remains unavailable.
"""
from __future__ import annotations

import io
import logging
import uuid
from collections.abc import Callable, Iterable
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


@dataclass(frozen=True, slots=True)
class TransportDispatchResult:
    response: dict
    connection_closed: bool = False


class ServerNamedPipeConnection:
    def __init__(
        self,
        native_handle: object,
        *,
        connection_id: str | None = None,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        read: Callable[[object], bytes] | None = None,
        write: Callable[[object, bytes], int] | None = None,
    ) -> None:
        if native_handle is None:
            raise NamedPipeTransportError("Accepted pipe handle is missing.")
        self.native_handle = native_handle
        self.connection_id = connection_id or str(uuid.uuid4())
        self.max_frame_bytes = max_frame_bytes
        self._read = read
        self._write = write
        self._request_ids: set[str] = set()
        self._next_sequence = 1
        self.closed = False

    def accept_request(self, message: object) -> dict:
        if self.closed:
            raise NamedPipeTransportError("Connection is closed.")
        request = validate_request(message)
        if request["connection_id"] != self.connection_id:
            self.closed = True
            raise NamedPipeTransportError(
                "Connection identity mismatch."
            )
        if request["sequence"] != self._next_sequence:
            self.closed = True
            raise NamedPipeTransportError("Request sequence mismatch.")
        if request["request_id"] in self._request_ids:
            self.closed = True
            raise NamedPipeTransportError("Replay detected.")
        self._request_ids.add(request["request_id"])
        self._next_sequence += 1
        return request

    def close(self) -> None:
        self.closed = True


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
        close: NativePipeClose,
    ) -> None:
        if not callable(authenticate_and_dispatch):
            raise TypeError("authenticate_and_dispatch must be callable.")
        if not callable(close):
            raise TypeError("close must be callable.")
        self.authenticate_and_dispatch = authenticate_and_dispatch
        self.close = close

    def close_connection(self, connection: ServerNamedPipeConnection) -> None:
        try:
            self.close(connection.native_handle)
        except Exception:
            _LOGGER.exception("Native pipe handle cleanup failed.")
            raise
        finally:
            connection.close()

    def dispatch_one(
        self,
        connection: ServerNamedPipeConnection,
        stream: BinaryIO,
    ) -> TransportDispatchResult:
        try:
            request = read_frame(stream, max_frame_bytes=connection.max_frame_bytes)
            accepted = connection.accept_request(request)
            response = self.authenticate_and_dispatch(
                accepted,
                connection.native_handle,
            )
            if not isinstance(response, dict):
                raise NamedPipeTransportError("Dispatcher returned invalid response.")
            write_frame(stream, response, max_frame_bytes=connection.max_frame_bytes)
            return TransportDispatchResult(response=response)
        except (EOFError, BrokenPipeError, ConnectionResetError):
            connection.close()
            return TransportDispatchResult(
                response=stable_auth_error({}, code="SERVICE_UNAVAILABLE"),
                connection_closed=True,
            )
        except (ServiceProtocolError, NamedPipeTransportError):
            connection.close()
            raise
        except Exception:
            _LOGGER.exception("Unexpected Named Pipe dispatch failure.")
            connection.close()
            return TransportDispatchResult(
                response=stable_auth_error({}, code="INTERNAL_ERROR"),
                connection_closed=True,
            )
