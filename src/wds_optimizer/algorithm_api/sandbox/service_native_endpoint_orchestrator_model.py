"""Pure-Python lifecycle transition model for the native endpoint prototype.

This module deliberately has no Win32, handle, coordinator, or thread dependency.
The runtime composition façade lives in service_native_endpoint_orchestrator.
"""
from __future__ import annotations

from enum import Enum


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


class NativeEndpointOrchestratorStateModel:
    """State-only transition policy; owns no endpoint or native resources.

    PEER_VERIFIED means exact-child process binding at check time only. It is
    not authentication, authorization, or production session readiness.
    """

    _TERMINAL = frozenset({
        NativeEndpointOrchestratorState.CLOSED,
        NativeEndpointOrchestratorState.QUARANTINED,
    })

    def __init__(self) -> None:
        self._state = NativeEndpointOrchestratorState.NEW

    @property
    def state(self) -> NativeEndpointOrchestratorState:
        return self._state

    def require(self, *allowed: NativeEndpointOrchestratorState) -> None:
        if self._state not in allowed:
            expected = ", ".join(item.value for item in allowed)
            raise NativeEndpointOrchestratorError(
                f"Invalid Orchestrator state {self._state.value}; expected {expected}."
            )

    def begin_prepare(self) -> None:
        self.require(NativeEndpointOrchestratorState.NEW)
        self._state = NativeEndpointOrchestratorState.PREPARING

    def mark_prepared(self) -> None:
        self.require(NativeEndpointOrchestratorState.PREPARING)
        self._state = NativeEndpointOrchestratorState.PREPARED

    def record_launch_failure(self, cleanup_state: str | None) -> None:
        self.require(NativeEndpointOrchestratorState.PREPARING)
        self._state = (
            NativeEndpointOrchestratorState.CLOSED
            if cleanup_state == "safe"
            else NativeEndpointOrchestratorState.QUARANTINED
        )

    def begin_connect(self) -> None:
        self.require(NativeEndpointOrchestratorState.PREPARED)
        self._state = NativeEndpointOrchestratorState.CONNECTING

    def mark_peer_verified(self) -> None:
        self.require(NativeEndpointOrchestratorState.CONNECTING)
        self._state = NativeEndpointOrchestratorState.PEER_VERIFIED

    def begin_retirement(self) -> None:
        self.require(
            NativeEndpointOrchestratorState.PREPARED,
            NativeEndpointOrchestratorState.CONNECTING,
            NativeEndpointOrchestratorState.PEER_VERIFIED,
            NativeEndpointOrchestratorState.RETIRING,
        )
        self._state = NativeEndpointOrchestratorState.RETIRING

    def mark_closed(self) -> None:
        self.require(NativeEndpointOrchestratorState.RETIRING)
        self._state = NativeEndpointOrchestratorState.CLOSED

    def mark_quarantined(self) -> None:
        self.require(
            NativeEndpointOrchestratorState.PREPARING,
            NativeEndpointOrchestratorState.PREPARED,
            NativeEndpointOrchestratorState.CONNECTING,
            NativeEndpointOrchestratorState.PEER_VERIFIED,
            NativeEndpointOrchestratorState.RETIRING,
        )
        self._state = NativeEndpointOrchestratorState.QUARANTINED
