from __future__ import annotations

import hashlib
import sqlite3
import uuid

from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    CapacityState, ServiceState, validate_response,
)
from wds_optimizer.algorithm_api.sandbox.service_request_router import (
    open_versioned_read_only_router,
)
from wds_optimizer.algorithm_api.sandbox.service_store_dispatch import (
    ServiceStoreDispatchError,
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    SQLiteServiceStateStore,
    TransitionReason,
)


STAMP = "2026-12-19T00:00:00.000000Z"
CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
RUN_ID = "6a4e5b7c-9d10-4f21-8a32-4b5c6d7e8f90"


def _request(operation: str, *, run_id: str | None = None) -> dict:
    return {
        "protocol_version": 1,
        "connection_id": CONNECTION_ID,
        "sequence": 1,
        "request_id": str(uuid.uuid4()),
        "operation": operation,
        "run_id": run_id,
        "payload": {},
    }


def _seed_v2_run(store: SQLiteServiceStateStore) -> str:
    request = {
        "protocol_version": 1,
        "connection_id": CONNECTION_ID,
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
    created, record = store.reserve_create_run(
        request, "versioned-router-test", now_utc=STAMP,
    )
    assert created is True
    return record.run_id


def _seed_v3_database(path) -> None:
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'versioned-router-v3', ?)""",
        (STAMP,),
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES (?, 'owner', 'standard-v1', ?, 'RUNNING', NULL,
                   2, ?, ?, NULL, 0)""",
        (RUN_ID, "b" * 64, STAMP, STAMP),
    )
    connection.commit()
    connection.close()


def test_v2_selection_does_not_expose_v3_lifecycle_or_action_writer_api(tmp_path):
    path = tmp_path / "service-v2-boundary.sqlite3"
    router = open_versioned_read_only_router(
        path, service_instance_id="versioned-router-v2-boundary",
    )

    selection = router.selection
    assert isinstance(selection, V2ServiceStoreSelection)
    assert not hasattr(selection, "lifecycle_controller")
    assert isinstance(selection.store, SQLiteServiceStateStore)
    assert hasattr(selection.store, "begin_resource_operation")
    assert hasattr(selection.store, "advance_resource_operation")
    assert not hasattr(selection.store, "create_intent")
    assert not hasattr(selection.store, "transition_phase")


def test_factory_composes_v2_store_run_reader_and_status_router(tmp_path):
    path = tmp_path / "service-v2.sqlite3"
    router = open_versioned_read_only_router(
        path, service_instance_id="versioned-router-v2",
    )

    assert isinstance(router.selection, V2ServiceStoreSelection)
    assert router.selection.schema_version == 2
    run_id = _seed_v2_run(router.selection.store)

    run_request = _request("GetRunStatus", run_id=run_id)
    run_response = router.route(run_request)
    assert validate_response(run_response, request=run_request)["payload"] == {
        "run_id": run_id,
        "state": "REQUESTED",
        "failure_code": None,
        "created_at_utc": STAMP,
        "updated_at_utc": STAMP,
    }

    service_request = _request("GetServiceStatus")
    service_response = router.route(service_request)
    payload = validate_response(service_response, request=service_request)["payload"]
    assert payload["service_state"] == ServiceState.DEGRADED.value
    assert payload["capacity_state"] == CapacityState.UNKNOWN.value


def test_factory_composes_full_v3_stack_and_keeps_native_readiness_unverified(
    tmp_path,
):
    path = tmp_path / "service-v3.sqlite3"
    _seed_v3_database(path)

    router = open_versioned_read_only_router(path)

    assert isinstance(router.selection, V3ServiceStoreSelection)
    assert router.selection.schema_version == 3
    assert router.selection.lifecycle_controller is not None

    run_request = _request("GetRunStatus", run_id=RUN_ID)
    run_response = router.route(run_request)
    assert validate_response(run_response, request=run_request)["payload"] == {
        "run_id": RUN_ID,
        "state": "RUNNING",
        "failure_code": None,
        "created_at_utc": STAMP,
        "updated_at_utc": STAMP,
    }

    service_request = _request("GetServiceStatus")
    service_response = router.route(service_request)
    payload = validate_response(service_response, request=service_request)["payload"]
    assert payload["service_state"] == ServiceState.DEGRADED.value
    assert payload["capacity_state"] == CapacityState.UNKNOWN.value


def test_v3_selection_binds_lifecycle_controller_to_its_selected_store(tmp_path):
    path = tmp_path / "service-v3-lifecycle-binding.sqlite3"
    _seed_v3_database(path)

    router = open_versioned_read_only_router(path)
    selection = router.selection

    assert isinstance(selection, V3ServiceStoreSelection)
    controller = selection.lifecycle_controller
    assert controller._store is selection.store
    assert controller._verifier is selection.verifier
    assert selection.store.database_path.resolve() == path.resolve()
    assert selection.verifier.database_path.resolve() == path.resolve()


def test_v3_lifecycle_controller_is_callable_through_versioned_selection(tmp_path):
    path = tmp_path / "service-v3-lifecycle-release.sqlite3"
    _seed_v3_database(path)
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE runs SET state='CLEANUP_PENDING', state_version=3 WHERE run_id=?",
        (RUN_ID,),
    )
    connection.commit()
    connection.close()

    router = open_versioned_read_only_router(path)
    selection = router.selection
    assert isinstance(selection, V3ServiceStoreSelection)

    result = selection.lifecycle_controller.release_run(
        RUN_ID,
        expected_version=3,
        reason=TransitionReason.CLEANUP_CONFIRMED,
        now_utc="2026-12-19T01:00:00.000000Z",
    )

    assert result.state.value == "RELEASED"
    assert result.state_version == 4
    assert result.recovery_required is False

    connection = sqlite3.connect(path)
    try:
        run = connection.execute(
            "SELECT state, state_version, recovery_required FROM runs WHERE run_id=?",
            (RUN_ID,),
        ).fetchone()
        journal = connection.execute(
            "SELECT from_state, to_state, from_version, to_version, reason "
            "FROM transition_journal WHERE run_id=?",
            (RUN_ID,),
        ).fetchall()
    finally:
        connection.close()

    assert run == ("RELEASED", 4, 0)
    assert journal == [(
        "CLEANUP_PENDING", "RELEASED", 3, 4, "CLEANUP_CONFIRMED",
    )]


def test_factory_rejects_unknown_schema_without_modifying_database(tmp_path):
    path = tmp_path / "future.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version=999")
    connection.commit()
    connection.close()
    before = hashlib.sha256(path.read_bytes()).digest()

    try:
        open_versioned_read_only_router(path)
    except ServiceStoreDispatchError:
        pass
    else:
        raise AssertionError("Unsupported schema unexpectedly produced a router.")

    assert hashlib.sha256(path.read_bytes()).digest() == before
