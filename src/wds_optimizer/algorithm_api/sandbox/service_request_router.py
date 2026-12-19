"""Read-only Service request routing over an explicit schema-specific Store.

This module is a pure in-process router. It is not a transport server, peer
authenticator, authorization boundary, durable idempotency implementation, or
native-operation authority. Only the two status operations are routable;
state-changing operations fail closed without invoking providers.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .service_ipc import (
    PROTOCOL_VERSION,
    ServiceOperation,
    validate_request,
    validate_response,
)
from .service_run_status import RunStatusNotFound, read_run_status
from .service_startup_assessment import assess_service_startup
from .service_store_dispatch import (
    ServiceStoreSelection,
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
    open_service_store,
)


RunStatusReader = Callable[[ServiceStoreSelection, str], Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class ReadOnlyServiceRequestRouter:
    """Route requests to read-only, version-specific status projections.

    Run status uses the supplied read-only reader. Service status is derived
    from a fresh startup assessment of the exact selected Store on every
    request; no injected provider or cached readiness snapshot is used.
    Unproven native gates remain UNVERIFIED and capacity remains UNKNOWN.
    """

    selection: ServiceStoreSelection
    read_run_status: RunStatusReader

    def __post_init__(self) -> None:
        if not isinstance(
            self.selection, (V2ServiceStoreSelection, V3ServiceStoreSelection)
        ):
            raise TypeError("selection must be a typed v2 or v3 Service Store selection.")
        if not callable(self.read_run_status):
            raise TypeError("read_run_status must be callable.")

    def route(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """Return a protocol-valid response; never perform a state mutation."""
        validated = validate_request(dict(request))
        operation = ServiceOperation(validated["operation"])

        if operation is ServiceOperation.GET_RUN_STATUS:
            try:
                payload = dict(self.read_run_status(
                    self.selection, validated["run_id"]
                ))
                return self._success(validated, payload)
            except RunStatusNotFound:
                return self._error(
                    validated,
                    "RUN_NOT_FOUND",
                    retryable=False,
                    message="The requested Run does not exist.",
                )
            except Exception:
                return self._error(
                    validated,
                    "SERVICE_UNAVAILABLE",
                    retryable=True,
                    message="Run status is temporarily unavailable.",
                )

        if operation is ServiceOperation.GET_SERVICE_STATUS:
            try:
                assessment = assess_service_startup(self.selection)
                readiness = assessment.readiness
                payload = {
                    "service_state": readiness.service_state.value,
                    "capacity_state": readiness.capacity_state.value,
                    "protocol_version": readiness.protocol_version,
                }
                return self._success(validated, payload)
            except Exception:
                return self._error(
                    validated,
                    "SERVICE_UNAVAILABLE",
                    retryable=True,
                    message="Service status is temporarily unavailable.",
                )

        return self._error(
            validated,
            "SERVICE_UNAVAILABLE",
            retryable=False,
            message="This Service operation is not enabled by the read-only request router.",
        )

    @staticmethod
    def _success(request: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
        response = {
            "protocol_version": PROTOCOL_VERSION,
            "connection_id": request["connection_id"],
            "sequence": request["sequence"],
            "request_id": request["request_id"],
            "status": "ok",
            "payload": dict(payload),
            "error": None,
        }
        return validate_response(response, request=request)

    @staticmethod
    def _error(
        request: Mapping[str, Any],
        code: str,
        *,
        retryable: bool,
        message: str,
    ) -> dict[str, Any]:
        response = {
            "protocol_version": PROTOCOL_VERSION,
            "connection_id": request["connection_id"],
            "sequence": request["sequence"],
            "request_id": request["request_id"],
            "status": "error",
            "payload": {},
            "error": {
                "code": code,
                "retryable": retryable,
                "message": message,
            },
        }
        return validate_response(response, request=request)


def open_versioned_read_only_router(
    database_path: str | Path,
    *,
    busy_timeout_ms: int = 5000,
    service_instance_id: str | None = None,
) -> ReadOnlyServiceRequestRouter:
    """Compose the version-specific Store, status reader, and read-only router.

    Store opening retains the dispatch contract: a missing/empty database may
    initialize as v2 and a v1 database may use the established v1->v2
    migration. A v3 database opens only the full-Service v3 stack. No v2->v3
    migration is attempted. The router itself exposes only status operations.
    """
    selection = open_service_store(
        database_path,
        busy_timeout_ms=busy_timeout_ms,
        service_instance_id=service_instance_id,
    )
    return ReadOnlyServiceRequestRouter(selection, read_run_status)


__all__ = [
    "ReadOnlyServiceRequestRouter",
    "RunStatusReader",
    "open_versioned_read_only_router",
]
