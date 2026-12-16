from __future__ import annotations

from pathlib import Path
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    CapacityState, PROTOCOL_VERSION, ServiceProtocolError, ServiceState,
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


def test_get_service_status_recomputes_assessment_for_exact_selection(
    monkeypatch,
):
    import wds_optimizer.algorithm_api.sandbox.service_request_router as module

    selection = _selection_v3()
    calls = []

    class Assessment:
        class Readiness:
            service_state = ServiceState.DEGRADED
            capacity_state = CapacityState.UNKNOWN
            protocol_version = PROTOCOL_VERSION
        readiness = Readiness()

    def assess(selected):
        calls.append(selected)
        return Assessment()

    monkeypatch.setattr(module, "assess_service_startup", assess)
    router = ReadOnlyServiceRequestRouter(selection, lambda *_: {})

    for _ in range(2):
        request = _request("GetServiceStatus")
        response = router.route(request)
        assert validate_response(response, request=request)["payload"] == {
            "service_state": "DEGRADED",
            "capacity_state": "UNKNOWN",
            "protocol_version": 1,
        }

    assert calls == [selection, selection]


@pytest.mark.parametrize("selection_factory", [_selection_v2, _selection_v3])
def test_get_run_status_uses_explicit_read_only_reader(selection_factory):
    selection = selection_factory()
    calls = []

    def read_run(selected, run_id):
        calls.append((selected, run_id))
        return _run_status(run_id)

    router = ReadOnlyServiceRequestRouter(selection, read_run)
    request = _request("GetRunStatus", run_id=RUN_ID)

    response = router.route(request)

    assert validate_response(response, request=request)["payload"] == _run_status(RUN_ID)
    assert calls == [(selection, RUN_ID)]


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
    )
    request = _request(operation, run_id=run_id, payload=payload)

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert response["error"]["retryable"] is False
    assert calls == []
    assert validate_response(response, request=request) == response


def test_run_reader_failure_returns_generic_error_without_leaking_exception():
    def fail(*_):
        raise RuntimeError("C:/private/service-secret.sqlite")

    router = ReadOnlyServiceRequestRouter(_selection_v3(), fail)
    request = _request("GetRunStatus", run_id=RUN_ID)

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"] == {
        "code": "SERVICE_UNAVAILABLE",
        "retryable": True,
        "message": "Run status is temporarily unavailable.",
    }
    assert "private" not in response["error"]["message"]


def test_startup_assessment_failure_returns_generic_error(monkeypatch):
    import wds_optimizer.algorithm_api.sandbox.service_request_router as module

    def fail(*_):
        raise RuntimeError("private database path must not escape")

    monkeypatch.setattr(module, "assess_service_startup", fail)
    router = ReadOnlyServiceRequestRouter(_selection_v3(), lambda *_: {})
    request = _request("GetServiceStatus")

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"] == {
        "code": "SERVICE_UNAVAILABLE",
        "retryable": True,
        "message": "Service status is temporarily unavailable.",
    }
    assert "private" not in response["error"]["message"]


def test_invalid_startup_assessment_projection_fails_closed(monkeypatch):
    import wds_optimizer.algorithm_api.sandbox.service_request_router as module

    monkeypatch.setattr(module, "assess_service_startup", lambda *_: object())
    router = ReadOnlyServiceRequestRouter(_selection_v2(), lambda *_: {})
    request = _request("GetServiceStatus")

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_invalid_request_is_rejected_before_assessment_or_reader_invocation(
    monkeypatch,
):
    import wds_optimizer.algorithm_api.sandbox.service_request_router as module

    calls = []
    monkeypatch.setattr(
        module, "assess_service_startup", lambda *_: calls.append("assessment")
    )
    router = ReadOnlyServiceRequestRouter(
        _selection_v2(), lambda *_: calls.append("run")
    )
    request = _request("GetServiceStatus")
    request["operation"] = "ArbitraryOperation"

    with pytest.raises(ServiceProtocolError):
        router.route(request)
    assert calls == []


def test_router_rejects_untyped_store_selection():
    with pytest.raises(TypeError, match="typed v2 or v3"):
        ReadOnlyServiceRequestRouter(object(), lambda *_: {})
