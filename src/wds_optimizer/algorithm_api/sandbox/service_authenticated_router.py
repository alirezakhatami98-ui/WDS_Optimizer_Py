"""Authenticated wrapper for the read-only Service request router.

This module supplies the missing P4.2 integration seam: a caller snapshot
provider is invoked, the snapshot is authenticated, replay is scoped to the
connection, and Run status is owner-authorized before the existing read-only
router dispatches. Native snapshot providers remain responsible for OS
inspection and impersonation/revert discipline.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import logging
from typing import Any

from .service_ipc import (
    PROTOCOL_VERSION,
    ServiceOperation,
    validate_request,
    validate_response,
)
from .errors import SandboxError
from .service_request_router import ReadOnlyServiceRequestRouter
from .service_security import (
    AuthenticatedOwner,
    NativeTokenSnapshot,
    ReplayRegistry,
    ServiceSecurityError,
    authenticate_local_session,
    authorize_run,
)


CallerSnapshotProvider = Callable[[Mapping[str, Any]], NativeTokenSnapshot]
RunOwnerReader = Callable[[str], str]
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuthenticatedReadOnlyServiceRouter:
    read_only_router: ReadOnlyServiceRequestRouter
    caller_snapshot_provider: CallerSnapshotProvider
    run_owner_reader: RunOwnerReader
    replay_registry: ReplayRegistry
    server_connection_id: str

    def __post_init__(self) -> None:
        if not callable(self.caller_snapshot_provider):
            raise TypeError("caller_snapshot_provider must be callable.")
        if not callable(self.run_owner_reader):
            raise TypeError("run_owner_reader must be callable.")
        if not isinstance(self.replay_registry, ReplayRegistry):
            raise TypeError("replay_registry must be a ReplayRegistry.")
        if not isinstance(self.server_connection_id, str) or not self.server_connection_id:
            raise TypeError("server_connection_id must be server-generated.")

    def route(self, request: Mapping[str, Any], native_context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        try:
            validated = validate_request(dict(request))
            if validated["connection_id"] != self.server_connection_id:
                raise ServiceSecurityError(
                    "Request connection_id does not match the accepted connection."
                )
            snapshot = self.caller_snapshot_provider(native_context or {})
            if not isinstance(snapshot, NativeTokenSnapshot):
                raise ServiceSecurityError("Caller snapshot is missing or malformed.")
            owner = authenticate_local_session(snapshot)
            self.replay_registry.check_and_record(
                self.server_connection_id, validated["request_id"]
            )
            operation = ServiceOperation(validated["operation"])
            if operation is ServiceOperation.GET_RUN_STATUS:
                run_owner_key = self.run_owner_reader(validated["run_id"])
                authorize_run(
                    owner,
                    AuthenticatedOwner(owner_key=run_owner_key),
                    operation.value,
                    ("GetRunStatus",),
                )
            elif operation is not ServiceOperation.GET_SERVICE_STATUS:
                raise ServiceSecurityError("Operation is not enabled.")
            return self.read_only_router.route(validated)
        except (ServiceSecurityError, SandboxError, TypeError, ValueError) as exc:
            _LOGGER.warning(
                "Authenticated Service request rejected.",
                exc_info=(type(exc), exc, exc.__traceback__),
            )
            code = (
                "AUTHORIZATION_DENIED"
                if isinstance(exc, ServiceSecurityError)
                and "owner/session mismatch" in str(exc)
                else "AUTHENTICATION_FAILED"
            )
            return self._auth_error(request, code)
        except Exception as exc:
            _LOGGER.exception(
                "Unexpected authenticated Service request failure.",
                exc_info=(type(exc), exc, exc.__traceback__),
            )
            return self._auth_error(request, "AUTHENTICATION_FAILED")

    @staticmethod
    def _auth_error(request: Mapping[str, Any], code: str) -> dict[str, Any]:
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
                    "code": "AUTHENTICATION_FAILED",
                    "retryable": False,
                    "message": "The caller identity could not be authenticated.",
                },
            }
        response = {
            "protocol_version": PROTOCOL_VERSION,
            "connection_id": connection_id,
            "sequence": sequence,
            "request_id": request_id,
            "status": "error",
            "payload": {},
            "error": {
                "code": code,
                "retryable": False,
                "message": (
                    "The caller is not authorized."
                    if code == "AUTHORIZATION_DENIED"
                    else "The caller identity could not be authenticated."
                ),
            },
        }
        try:
            return validate_response(response, request=request)
        except Exception:
            return response
