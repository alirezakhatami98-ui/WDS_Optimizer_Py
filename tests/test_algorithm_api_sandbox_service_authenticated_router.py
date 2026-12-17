from __future__ import annotations

from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.service_authenticated_router import (
    AuthenticatedReadOnlyServiceRouter,
)
from wds_optimizer.algorithm_api.sandbox.service_request_router import (
    ReadOnlyServiceRequestRouter,
)
from wds_optimizer.algorithm_api.sandbox.service_security import (
    ReplayRegistry,
    authenticate_local_session,
)
from wds_optimizer.algorithm_api.sandbox.service_store_dispatch import (
    V2ServiceStoreSelection,
)


CONNECTION = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
RUN = "6a4e5b7c-9d10-4f21-8a32-4b5c6d7e8f90"
REQUEST = "1b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d02"


def snapshot(*, appcontainer=False, imp=2, token_type=2, logon="S-1-5-5-0-12345"):
    from wds_optimizer.algorithm_api.sandbox.service_security import NativeTokenSnapshot
    return NativeTokenSnapshot(
        user_sid="S-1-5-21-100-200-300-1001",
        logon_sid=logon,
        authentication_id_high=0,
        authentication_id_low=123456,
        token_session_id=2,
        impersonation_level=imp,
        token_type=token_type,
        is_app_container=appcontainer,
    )


def request(operation="GetRunStatus", request_id=REQUEST):
    return {
        "protocol_version": 1,
        "connection_id": CONNECTION,
        "sequence": 1,
        "request_id": request_id,
        "operation": operation,
        "run_id": RUN if operation == "GetRunStatus" else None,
        "payload": {},
    }


def run_status(_selection, _run_id):
    return {
        "run_id": RUN,
        "state": "REQUESTED",
        "failure_code": None,
        "created_at_utc": "2026-12-17T00:00:00Z",
        "updated_at_utc": "2026-12-17T00:00:00Z",
    }


def router(snapshot_provider, owner_key):
    selection = V2ServiceStoreSelection(
        schema_version=2,
        database_path=Path("service.sqlite"),
        service_instance_id="service-test",
        store=object(),
    )
    read_only = ReadOnlyServiceRequestRouter(selection, run_status)
    return AuthenticatedReadOnlyServiceRouter(
        read_only,
        snapshot_provider,
        lambda _run_id: owner_key,
        ReplayRegistry(),
        CONNECTION,
    )


def test_authenticated_router_dispatches_matching_owner():
    caller = snapshot()
    owner = authenticate_local_session(caller)
    result = router(lambda _context: caller, owner.owner_key).route(request())
    assert result["status"] == "ok"


@pytest.mark.parametrize(
    "caller",
    [None, snapshot(appcontainer=True), snapshot(imp=1), snapshot(token_type=1)],
)
def test_authenticated_router_rejects_missing_or_invalid_caller(caller):
    result = router(
        lambda _context: caller,
        authenticate_local_session(snapshot()).owner_key,
    ).route(request())
    assert result["error"]["code"] == "AUTHENTICATION_FAILED"


def test_authenticated_router_rejects_cross_session_owner():
    caller = snapshot()
    result = router(lambda _context: caller, "owner-v1:other").route(request())
    assert result["error"]["code"] == "AUTHORIZATION_DENIED"


def test_authenticated_router_replay_is_connection_scoped():
    caller = snapshot()
    auth_router = router(lambda _context: caller, authenticate_local_session(caller).owner_key)
    assert auth_router.route(request())["status"] == "ok"
    result = auth_router.route(request())
    assert result["error"]["code"] == "AUTHENTICATION_FAILED"


def test_authenticated_router_rejects_client_selected_different_connection():
    caller = snapshot()
    auth_router = router(
        lambda _context: caller,
        authenticate_local_session(caller).owner_key,
    )
    wrong = request()
    wrong["connection_id"] = "3b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d03"
    result = auth_router.route(wrong)
    assert result["error"]["code"] == "AUTHENTICATION_FAILED"


def test_authenticated_router_contains_unexpected_provider_exception():
    auth_router = router(
        lambda _context: (_ for _ in ()).throw(
            RuntimeError("native secret implementation detail")
        ),
        "owner-v1:any",
    )
    result = auth_router.route(request())
    assert result["error"]["code"] == "AUTHENTICATION_FAILED"
    assert "native secret" not in str(result)
