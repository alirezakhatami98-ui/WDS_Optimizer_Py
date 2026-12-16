from __future__ import annotations

from pathlib import Path
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    ServiceProtocolError,
    validate_response,
)
from wds_optimizer.algorithm_api.sandbox.service_request_router import (
    ReadOnlyServiceRequestRouter,
)
from wds_optimizer.algorithm_api.sandbox.service_store_dispatch import (
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
)


CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
RUN_ID = "6a4e5b7c-9d10-4f21-8a32-4b5c6d7e8f90"
NOW = "2026-12-17T00:00:00Z"


def _request(operation: str, *, run_id: str | None = None, payload=None):
    if payload is None:
        payload = {}
    return {
        "protocol_version": 1,
        "connection_id": CONNECTION_ID,
        "sequence": 1,
        "request_id": str(uuid.uuid4()),
        "operation": operation,
        "run_id": run_id,
        "payload": payload,
    }


def _selection_v2():
    return V2ServiceStoreSelection(
        schema_version=2,
        database_path=Path("service-v2.sqlite"),
        service_instance_id="service-test",
        store=object(),
    )


def _selection_v3():
    return V3ServiceStoreSelection(
        schema_version=3,
        database_path=Path("service-v3.sqlite"),
        service_instance_id="service-test",
        store=object(),
        verifier=object(),
        lifecycle_controller=object(),
    )


def _run_status(run_id: str):
    return {
        "run_id": run_id,
        "state": "RUNNING",
        "failure_code": None,
        "created_at_utc": NOW,
        "updated_at_utc": NOW,
    }


def _service_status():
    return {
        "service_state": "DEGRADED",
        "capacity_state": "UNKNOWN",
        "protocol_version": 1,
    }


@pytest.mark.parametrize("selection_factory", [_selection_v2, _selection_v3])
def test_read_only_status_routes_use_exact_typed_selection(selection_factory):
    selection = selection_factory()
    calls = []

    def read_run(selected, run_id):
        calls.append(("run", selected, run_id))
        return _run_status(run_id)

    def read_service(selected):
        calls.append(("service", selected))
        return _service_status()

    router = ReadOnlyServiceRequestRouter(selection, read_run, read_service)

    run_request = _request("GetRunStatus", run_id=RUN_ID)
    run_response = router.route(run_request)
    assert validate_response(run_response, request=run_request)["payload"] == _run_status(RUN_ID)

    service_request = _request("GetServiceStatus")
    service_response = router.route(service_request)
    assert validate_response(service_response, request=service_request)["payload"] == _service_status()

    assert calls == [
        ("run", selection, RUN_ID),
        ("service", selection),
    ]


@pytest.mark.parametrize("operation,run_id,payload", [
    ("CreateRun", None, {
        "requested_profile": "standard-v1",
        "plugin_snapshot_sha256": "a" * 64,
        "idempotency_key": "7b5c6d8e-0f21-4a32-9b43-5c6d7e8f9012",
    }),
    ("StartRun", RUN_ID, {}),
    ("CancelRun", RUN_ID, {"reason": "user_request"}),
    ("ReleaseRun", RUN_ID, {}),
])
def test_state_changing_operations_fail_closed_without_provider_calls(
    operation, run_id, payload,
):
    calls = []
    router = ReadOnlyServiceRequestRouter(
        _selection_v2(),
        lambda *_: calls.append("run"),
        lambda *_: calls.append("service"),
    )
    request = _request(operation, run_id=run_id, payload=payload)

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert response["error"]["retryable"] is False
    assert calls == []
    assert validate_response(response, request=request) == response


def test_provider_failure_returns_generic_error_without_leaking_exception():
    def fail(*_):
        raise RuntimeError("C:/private/service-secret.sqlite")

    router = ReadOnlyServiceRequestRouter(_selection_v3(), fail, fail)
    request = _request("GetServiceStatus")

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"] == {
        "code": "SERVICE_UNAVAILABLE",
        "retryable": True,
        "message": "Service status is temporarily unavailable.",
    }
    assert "private" not in response["error"]["message"]


def test_invalid_provider_payload_fails_closed_as_service_unavailable():
    router = ReadOnlyServiceRequestRouter(
        _selection_v2(),
        lambda *_: {"run_id": RUN_ID},
        lambda *_: {"service_state": "RUNNING"},
    )
    request = _request("GetServiceStatus")

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_invalid_request_is_rejected_before_provider_invocation():
    calls = []
    router = ReadOnlyServiceRequestRouter(
        _selection_v2(),
        lambda *_: calls.append("run"),
        lambda *_: calls.append("service"),
    )
    request = _request("GetServiceStatus")
    request["operation"] = "ArbitraryOperation"

    with pytest.raises(ServiceProtocolError):
        router.route(request)
    assert calls == []


def test_router_rejects_untyped_store_selection():
    with pytest.raises(TypeError, match="typed v2 or v3"):
        ReadOnlyServiceRequestRouter(object(), lambda *_: {}, lambda *_: {})
