"""Pure-Python lifecycle façade for the disposable native endpoint prototype."""
from __future__ import annotations

from enum import Enum
import threading
from typing import Any

from .service_native_endpoint_connection_coordinator import VerifiedNativePipePeer
from .service_native_endpoint_lifecycle import (
    endpoint_is_quarantined, endpoint_is_retiring, quarantine_endpoint,
)

_MAX_BYTES = 65536
_MAX_TIMEOUT_MS = 120000


class NativeEndpointOrchestratorError(RuntimeError):
    """Invalid lifecycle transition or unsafe orchestration result."""


class NativeEndpointOrchestratorState(str, Enum):
    NEW = "NEW"
    PREPARING = "PREPARING"
    PREPARED = "PREPARED"
    CONNECTING = "CONNECTING"
    PEER_VERIFIED = "PEER_VERIFIED"
    RETIRING = "RETIRING"
    CLOSED = "CLOSED"
    QUARANTINED = "QUARANTINED"


class NativeEndpointOrchestrator:
    """One-shot owner-thread façade over Launch, Connection, Stream, and Lifecycle.

    PEER_VERIFIED means exact-child PID binding at check time only. It is not
    authentication, authorization, or production session readiness.
    """

    def __init__(self, *, launch_coordinator: Any, connection_coordinator: Any,
                 stream_coordinator: Any) -> None:
        for name, value in (("launch_coordinator", launch_coordinator),
                            ("connection_coordinator", connection_coordinator),
                            ("stream_coordinator", stream_coordinator)):
            if value is None:
                raise TypeError(f"{name} is required.")
        self._launch = launch_coordinator
        self._connection = connection_coordinator
        self._stream = stream_coordinator
        self._owner_thread_id = threading.get_native_id()
        self._state = NativeEndpointOrchestratorState.NEW
        self._endpoint: Any | None = None
        self._verified_peer: VerifiedNativePipePeer | None = None
        self._last_error: BaseException | None = None
        self._in_call = False

    @property
    def state(self) -> NativeEndpointOrchestratorState:
        return self._state

    @property
    def last_error(self) -> BaseException | None:
        return self._last_error

    def _enter(self) -> None:
        if threading.get_native_id() != self._owner_thread_id:
            raise NativeEndpointOrchestratorError(
                "Orchestrator must be used on its constructing owner OS thread."
            )
        if self._in_call:
            raise NativeEndpointOrchestratorError(
                "Concurrent or re-entrant Orchestrator calls are not supported."
            )
        self._in_call = True

    def _leave(self) -> None:
        self._in_call = False

    def _require_state(self, *allowed: NativeEndpointOrchestratorState) -> None:
        if self._state not in allowed:
            expected = ", ".join(item.value for item in allowed)
            raise NativeEndpointOrchestratorError(
                f"Invalid Orchestrator state {self._state.value}; expected {expected}."
            )

    def _sync_quarantine(self) -> bool:
        if self._endpoint is not None and endpoint_is_quarantined(self._endpoint):
            self._state = NativeEndpointOrchestratorState.QUARANTINED
            return True
        return False

    def _retire_after_safe_failure(self, primary: BaseException) -> None:
        assert self._endpoint is not None
        self._last_error = primary
        if self._sync_quarantine():
            return
        if not endpoint_is_retiring(self._endpoint):
            quarantine_endpoint(
                self._endpoint,
                "Lower-level failure did not establish safe endpoint retirement.",
                primary,
            )
            self._state = NativeEndpointOrchestratorState.QUARANTINED
            return
        self._state = NativeEndpointOrchestratorState.RETIRING
        try:
            self._endpoint.close()
        except BaseException as cleanup_error:
            if not self._sync_quarantine():
                # Long-lived PreparedNativeEndpoint.close() permits retry after
                # partial handle release; per-operation event-close failures do not.
                self._state = NativeEndpointOrchestratorState.RETIRING
            raise primary from cleanup_error
        self._state = NativeEndpointOrchestratorState.CLOSED
        self._verified_peer = None

    def prepare(self) -> Any:
        self._enter()
        try:
            self._require_state(NativeEndpointOrchestratorState.NEW)
            self._state = NativeEndpointOrchestratorState.PREPARING
            try:
                endpoint = self._launch.prepare()
            except BaseException as primary:
                self._last_error = primary
                disposition = getattr(primary, "native_endpoint_cleanup_state", None)
                self._state = (
                    NativeEndpointOrchestratorState.CLOSED
                    if disposition == "safe"
                    else NativeEndpointOrchestratorState.QUARANTINED
                )
                raise
            if endpoint is None or getattr(endpoint, "_closed", True):
                primary = NativeEndpointOrchestratorError(
                    "Launch did not return a live PreparedNativeEndpoint."
                )
                self._last_error = primary
                if endpoint is not None:
                    quarantine_endpoint(endpoint, "Launch returned an invalid endpoint.", primary)
                    self._state = NativeEndpointOrchestratorState.QUARANTINED
                else:
                    self._state = NativeEndpointOrchestratorState.CLOSED
                raise primary
            if endpoint_is_quarantined(endpoint) or endpoint_is_retiring(endpoint):
                primary = NativeEndpointOrchestratorError(
                    "Launch returned an endpoint that is already retiring or quarantined."
                )
                self._last_error = primary
                quarantine_endpoint(endpoint, str(primary), primary)
                self._state = NativeEndpointOrchestratorState.QUARANTINED
                raise primary
            self._endpoint = endpoint
            self._state = NativeEndpointOrchestratorState.PREPARED
            return endpoint
        finally:
            self._leave()

    def connect_and_verify(self, *, timeout_ms: int = 30000) -> VerifiedNativePipePeer:
        self._enter()
        try:
            self._require_state(NativeEndpointOrchestratorState.PREPARED)
            if type(timeout_ms) is not int or not 1 <= timeout_ms <= _MAX_TIMEOUT_MS:
                raise ValueError("timeout_ms must be between 1 and 120000.")
            assert self._endpoint is not None
            self._state = NativeEndpointOrchestratorState.CONNECTING
            try:
                peer = self._connection.connect_and_verify(self._endpoint, timeout_ms=timeout_ms)
            except BaseException as primary:
                self._retire_after_safe_failure(primary)
                raise
            if (type(peer) is not VerifiedNativePipePeer
                    or type(getattr(self._endpoint, "process_id", None)) is not int
                    or peer.process_id != self._endpoint.process_id
                    or peer.endpoint_identity is not getattr(self._endpoint, "_capability_identity", None)
                    or peer.pipe_handle != getattr(self._endpoint, "pipe_handle", None)
                    or peer.process_handle != getattr(self._endpoint, "process_handle", None)):
                primary = NativeEndpointOrchestratorError(
                    "Connection returned no exact-child PID-bound peer capability."
                )
                self._last_error = primary
                quarantine_endpoint(self._endpoint, str(primary), peer)
                self._state = NativeEndpointOrchestratorState.QUARANTINED
                raise primary
            self._verified_peer = peer
            self._state = NativeEndpointOrchestratorState.PEER_VERIFIED
            return peer
        finally:
            self._leave()

    def _assert_io_ready(self) -> tuple[Any, VerifiedNativePipePeer]:
        self._require_state(NativeEndpointOrchestratorState.PEER_VERIFIED)
        assert self._endpoint is not None and self._verified_peer is not None
        if self._sync_quarantine():
            self._require_state(NativeEndpointOrchestratorState.PEER_VERIFIED)
        if endpoint_is_retiring(self._endpoint):
            self._state = NativeEndpointOrchestratorState.RETIRING
            raise NativeEndpointOrchestratorError("Endpoint is retiring and cannot accept stream I/O.")
        return self._endpoint, self._verified_peer

    @staticmethod
    def _validate_timeout(timeout_ms: int) -> None:
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= _MAX_TIMEOUT_MS:
            raise ValueError("timeout_ms must be between 1 and 120000.")

    def write_all(self, data: bytes, *, timeout_ms: int = 30000) -> int:
        self._enter()
        try:
            endpoint, peer = self._assert_io_ready()
            self._validate_timeout(timeout_ms)
            if not isinstance(data, bytes) or not data or len(data) > _MAX_BYTES:
                raise ValueError("data must be non-empty bytes no larger than 65536 bytes.")
            try:
                return self._stream.write_all(endpoint, data, verified_peer=peer, timeout_ms=timeout_ms)
            except BaseException as primary:
                self._retire_after_safe_failure(primary)
                raise
        finally:
            self._leave()

    def read_exact(self, size: int, *, timeout_ms: int = 30000) -> bytes:
        self._enter()
        try:
            endpoint, peer = self._assert_io_ready()
            self._validate_timeout(timeout_ms)
            if type(size) is not int or not 1 <= size <= _MAX_BYTES:
                raise ValueError("size must be between 1 and 65536.")
            try:
                return self._stream.read_exact(endpoint, size, verified_peer=peer, timeout_ms=timeout_ms)
            except BaseException as primary:
                self._retire_after_safe_failure(primary)
                raise
        finally:
            self._leave()

    def close(self) -> None:
        self._enter()
        try:
            self._require_state(
                NativeEndpointOrchestratorState.PREPARED,
                NativeEndpointOrchestratorState.PEER_VERIFIED,
                NativeEndpointOrchestratorState.RETIRING,
            )
            assert self._endpoint is not None
            if self._sync_quarantine():
                raise NativeEndpointOrchestratorError("Quarantined endpoint cannot be ordinarily closed.")
            self._state = NativeEndpointOrchestratorState.RETIRING
            try:
                self._endpoint.close()
            except BaseException as exc:
                self._last_error = exc
                if not self._sync_quarantine():
                    self._state = NativeEndpointOrchestratorState.RETIRING
                raise
            self._state = NativeEndpointOrchestratorState.CLOSED
            self._verified_peer = None
        finally:
            self._leave()
