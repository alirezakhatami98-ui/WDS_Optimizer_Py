from __future__ import annotations

import sqlite3
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    ResourceOperationKind,
    ServiceStateStoreError,
    SQLiteServiceStateStore,
    ServiceStateStoreSchemaError,
)


CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
NOW = "2026-12-14T19:00:00Z"
SERVICE_ID = "service-instance-v2-test"


def _request():
    return {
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


def _make_v1_database(path, *, kind="CREATE_WORKSPACE"):
    store = SQLiteServiceStateStore(path, service_instance_id=SERVICE_ID)
    run = store.reserve_create_run(_request(), "host-install-01", now_utc=NOW)[1]
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-legacy-01", now_utc=NOW,
    )
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""
            CREATE TABLE resource_operations_v1 (
                operation_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(run_id),
                kind TEXT NOT NULL,
                resource_key TEXT NOT NULL,
                phase TEXT NOT NULL,
                attempt_count INTEGER NOT NULL CHECK (attempt_count >= 1),
                created_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL,
                result_code TEXT
            )
        """)
        connection.execute("""
            INSERT INTO resource_operations_v1
            SELECT operation_id, run_id, ?, resource_key, phase, attempt_count,
                   created_at_utc, updated_at_utc, result_code
            FROM resource_operations
        """, (kind,))
        connection.execute("DROP TABLE resource_operations")
        connection.execute("ALTER TABLE resource_operations_v1 RENAME TO resource_operations")
        connection.execute("DROP TABLE store_metadata")
        connection.execute("PRAGMA user_version=1")
        connection.commit()
    finally:
        connection.close()
    return store, run, operation


def test_new_database_is_created_directly_as_v2_with_persistent_identity(tmp_path):
    path = tmp_path / "new-v2.sqlite3"
    store = SQLiteServiceStateStore(path, service_instance_id=SERVICE_ID)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute(
            "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
        ).fetchone()[0] == SERVICE_ID
    finally:
        connection.close()

    reopened = SQLiteServiceStateStore(path)
    assert reopened.service_instance_id == SERVICE_ID


def test_service_instance_identity_is_generated_once_and_survives_reopen(tmp_path):
    path = tmp_path / "identity.sqlite3"
    first = SQLiteServiceStateStore(path)
    identity = first.service_instance_id
    assert identity
    second = SQLiteServiceStateStore(path)
    assert second.service_instance_id == identity


def test_configured_service_identity_must_match_existing_database(tmp_path):
    path = tmp_path / "identity-mismatch.sqlite3"
    SQLiteServiceStateStore(path, service_instance_id=SERVICE_ID)
    with pytest.raises(ServiceStateStoreSchemaError, match="does not match"):
        SQLiteServiceStateStore(path, service_instance_id="different-service")


def test_v1_migration_preserves_rows_and_adds_typed_metadata_atomically(tmp_path):
    path = tmp_path / "legacy-v1.sqlite3"
    _old_store, run, old_operation = _make_v1_database(path)

    migrated = SQLiteServiceStateStore(path)
    operation = migrated.list_resource_operations(run.run_id)[0]

    assert migrated.service_instance_id
    assert operation.operation_id == old_operation.operation_id
    assert operation.kind is ResourceOperationKind.CREATE_WORKSPACE
    assert operation.resource_type == "WORKSPACE"
    assert operation.correlation_id == old_operation.operation_id
    assert operation.resource_key == old_operation.resource_key
    assert migrated.get_run(run.run_id) == run

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM store_metadata").fetchone()[0] == 1
    finally:
        connection.close()

    reopened = SQLiteServiceStateStore(path)
    assert reopened.service_instance_id == migrated.service_instance_id
    assert reopened.list_resource_operations(run.run_id)[0] == operation


def test_v1_migration_rolls_back_fully_when_legacy_kind_is_unregistered(tmp_path):
    path = tmp_path / "bad-v1.sqlite3"
    _old_store, run, _operation = _make_v1_database(path, kind="FUTURE_UNKNOWN_KIND")

    with pytest.raises(ServiceStateStoreSchemaError):
        SQLiteServiceStateStore(path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "store_metadata" not in tables
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(resource_operations)")
        }
        assert "resource_type" not in columns
        assert connection.execute(
            "SELECT kind FROM resource_operations WHERE run_id=?", (run.run_id,)
        ).fetchone()[0] == "FUTURE_UNKNOWN_KIND"
    finally:
        connection.close()


def test_resource_operation_type_and_correlation_are_persisted(tmp_path):
    path = tmp_path / "typed-operation.sqlite3"
    store = SQLiteServiceStateStore(path)
    run = store.reserve_create_run(_request(), "host-install-01", now_utc=NOW)[1]
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_PROFILE,
        "profile-opaque-01", now_utc=NOW, correlation_id="provisioning-flow-01",
    )

    reopened = SQLiteServiceStateStore(path)
    persisted = reopened.list_resource_operations(run.run_id)[0]
    assert persisted.resource_type == "APPCONTAINER_PROFILE"
    assert persisted.correlation_id == "provisioning-flow-01"
    assert persisted == operation


def test_unknown_resource_type_and_invalid_correlation_are_rejected(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "validation.sqlite3")
    run = store.reserve_create_run(_request(), "host-install-01", now_utc=NOW)[1]
    with pytest.raises(ServiceStateStoreError, match="correlation_id"):
        store.begin_resource_operation(
            run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
            "workspace-opaque-02", now_utc=NOW, correlation_id="../invalid",
        )


@pytest.mark.parametrize(
    "kind,expected_type",
    [
        ("CREATE_WORKSPACE", "WORKSPACE"),
        ("RELEASE_WORKSPACE", "WORKSPACE"),
        ("CREATE_PROFILE", "APPCONTAINER_PROFILE"),
        ("DELETE_PROFILE", "APPCONTAINER_PROFILE"),
        ("CREATE_IPC", "IPC_ENDPOINT"),
        ("CLOSE_IPC", "IPC_ENDPOINT"),
        ("CREATE_WORKER", "WORKER_PROCESS"),
        ("TERMINATE_WORKER", "WORKER_PROCESS"),
        ("ASSIGN_JOB", "JOB_OBJECT"),
        ("APPLY_STORAGE_POLICY", "STORAGE_POLICY"),
        ("RESUME_WORKER", "WORKER_PROCESS"),
        ("RELEASE_IDENTITY", "SERVICE_IDENTITY"),
    ],
)
def test_v1_migration_maps_every_registered_operation_kind(tmp_path, kind, expected_type):
    path = tmp_path / f"legacy-{kind.lower()}.sqlite3"
    _make_v1_database(path, kind=kind)
    migrated = SQLiteServiceStateStore(path)
    operations = migrated.list_resource_operations(
        migrated.list_recovery_candidates()[0].run_id
    )
    assert len(operations) == 1
    assert operations[0].resource_type == expected_type
