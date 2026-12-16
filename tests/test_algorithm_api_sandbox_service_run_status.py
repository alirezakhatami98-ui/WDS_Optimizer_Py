from __future__ import annotations

import sqlite3
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle_guard import (
    SQLiteProductionV3RunLifecycleController,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    ServiceProtocolError,
    validate_response,
)
from wds_optimizer.algorithm_api.sandbox.service_request_router import (
    ReadOnlyServiceRequestRouter,
)
from wds_optimizer.algorithm_api.sandbox.service_run_status import (
    RunStatusNotFound,
    read_run_status,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    SQLiteServiceStateStore,
)
from wds_optimizer.algorithm_api.sandbox.service_store_dispatch import (
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
)


RUN_ID = "6a4e5b7c-9d10-4f21-8a32-4b5c6d7e8f90"
STAMP = "2026-12-17T00:00:00.000000Z"


def _v2_selection(path):
    store = SQLiteServiceStateStore(path, service_instance_id="service-v2-read")
    request = {
        "protocol_version": 1,
        "connection_id": "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01",
        "sequence": 1,
        "request_id": str(uuid.uuid4()),
        "operation": "CreateRun",
        "run_id": None,
        "payload": {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": "a" * 64,
            "idempotency_key": str(uuid.uuid4()),
        },
    }
    created, record = store.reserve_create_run(request, "owner-test", now_utc=STAMP)
    assert created is True
    return V2ServiceStoreSelection(
        schema_version=2,
        database_path=path,
        service_instance_id="service-v2-read",
        store=store,
    ), record.run_id


def _v3_selection(path):
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-v3-read', ?)""",
        (STAMP,),
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc,
            updated_at_utc, expires_at_utc, recovery_required)
           VALUES (?, 'owner-test', 'standard-v1', ?, 'RUNNING', NULL,
                   2, ?, ?, NULL, 0)""",
        (RUN_ID, "b" * 64, STAMP, STAMP),
    )
    connection.commit()
    connection.close()
    store = SQLiteProductionActionV3Store(path)
    verifier = SQLiteProductionActionV3Verifier(path)
    lifecycle = SQLiteProductionV3RunLifecycleController(store, verifier)
    return V3ServiceStoreSelection(
        schema_version=3,
        database_path=path,
        service_instance_id="service-v3-read",
        store=store,
        verifier=verifier,
        lifecycle_controller=lifecycle,
    )


def test_v2_run_status_reader_projects_persisted_record(tmp_path):
    selection, run_id = _v2_selection(tmp_path / "v2.sqlite3")

    payload = read_run_status(selection, run_id)

    assert payload == {
        "run_id": run_id,
        "state": "REQUESTED",
        "failure_code": None,
        "created_at_utc": STAMP,
        "updated_at_utc": STAMP,
    }


def test_v3_run_status_reader_uses_full_service_run_metadata(tmp_path):
    selection = _v3_selection(tmp_path / "v3.sqlite3")

    payload = read_run_status(selection, RUN_ID)

    assert payload == {
        "run_id": RUN_ID,
        "state": "RUNNING",
        "failure_code": None,
        "created_at_utc": STAMP,
        "updated_at_utc": STAMP,
    }


@pytest.mark.parametrize("selection_factory", [
    lambda path: _v2_selection(path)[0],
    lambda path: _v3_selection(path),
])
def test_missing_run_is_classified_as_run_not_found(tmp_path, selection_factory):
    selection = selection_factory(tmp_path / "missing.sqlite3")

    absent_run_id = "11111111-2222-4333-8444-555555555555"
    with pytest.raises(RunStatusNotFound):
        read_run_status(selection, absent_run_id)


def test_router_returns_run_not_found_for_missing_run(tmp_path):
    selection, _ = _v2_selection(tmp_path / "v2.sqlite3")
    router = ReadOnlyServiceRequestRouter(
        selection,
        read_run_status,
        lambda _: {
            "service_state": "DEGRADED",
            "capacity_state": "UNKNOWN",
            "protocol_version": 1,
        },
    )
    request = {
        "protocol_version": 1,
        "connection_id": "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01",
        "sequence": 1,
        "request_id": str(uuid.uuid4()),
        "operation": "GetRunStatus",
        "run_id": RUN_ID,
        "payload": {},
    }

    response = router.route(request)

    assert response["status"] == "error"
    assert response["error"]["code"] == "RUN_NOT_FOUND"
    assert response["error"]["retryable"] is False
    assert validate_response(response, request=request) == response


def test_v3_run_status_rejects_corrupt_lifecycle_state(tmp_path):
    selection = _v3_selection(tmp_path / "v3-corrupt.sqlite3")
    connection = sqlite3.connect(selection.database_path)
    connection.execute(
        "UPDATE runs SET state='NOT_A_STATE' WHERE run_id=?", (RUN_ID,)
    )
    connection.commit()
    connection.close()

    from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import ActionV3StoreError
    with pytest.raises(ActionV3StoreError, match="unregistered"):
        read_run_status(selection, RUN_ID)
