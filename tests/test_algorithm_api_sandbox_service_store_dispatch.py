from __future__ import annotations

import hashlib
import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import ActionV3StoreError
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle_guard import (
    SQLiteProductionV3RunLifecycleController,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_schema import (
    SQLiteActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    STORE_SCHEMA_VERSION,
    SQLiteServiceStateStore,
    ServiceStateStoreSchemaError,
)
from wds_optimizer.algorithm_api.sandbox.service_store_dispatch import (
    ServiceStoreDispatchError,
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
    inspect_service_database,
    open_service_store,
)


def _file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _production_v3_database(path):
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-dispatch-v3', '2026-12-17T00:00:00Z')"""
    )
    connection.commit()
    connection.close()
    return path


def test_inspection_of_missing_path_is_read_only_and_reports_v2_default(tmp_path):
    path = tmp_path / "not-created.sqlite3"

    inspection = inspect_service_database(path)

    assert inspection.exists is False
    assert inspection.schema_version is None
    assert inspection.user_tables == ()
    assert not path.exists()

    selection = open_service_store(path)

    assert selection.schema_version == STORE_SCHEMA_VERSION
    assert isinstance(selection.store, SQLiteServiceStateStore)
    assert selection.service_instance_id
    assert path.is_file()


def test_existing_empty_version_zero_database_selects_v2(tmp_path):
    path = tmp_path / "empty.sqlite3"
    sqlite3.connect(path).close()

    inspection = inspect_service_database(path)
    assert inspection.exists is True
    assert inspection.schema_version == 0
    assert inspection.user_tables == ()

    selection = open_service_store(path)
    assert selection.schema_version == 2
    assert isinstance(selection.store, SQLiteServiceStateStore)


def test_nonempty_unversioned_database_is_rejected_without_modification(tmp_path):
    path = tmp_path / "unversioned.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE unrelated (value TEXT)")
    connection.commit()
    connection.close()
    before = _file_digest(path)

    with pytest.raises(ServiceStoreDispatchError, match="unversioned"):
        inspect_service_database(path)
    with pytest.raises(ServiceStoreDispatchError, match="unversioned"):
        open_service_store(path)

    assert _file_digest(path) == before


def test_v1_dispatch_uses_only_the_existing_v1_to_v2_migration(tmp_path):
    path = tmp_path / "legacy-v1.sqlite3"
    SQLiteServiceStateStore(path)
    connection = sqlite3.connect(path)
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
    connection.execute("DROP TABLE resource_operations")
    connection.execute("ALTER TABLE resource_operations_v1 RENAME TO resource_operations")
    connection.execute("DROP TABLE store_metadata")
    connection.execute("PRAGMA user_version=1")
    connection.commit()
    connection.close()

    inspection = inspect_service_database(path)
    assert inspection.schema_version == 1

    selection = open_service_store(path)

    assert selection.schema_version == 2
    assert isinstance(selection.store, SQLiteServiceStateStore)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
    finally:
        connection.close()


def test_v2_inspection_is_read_only_and_dispatches_only_v2(tmp_path):
    path = tmp_path / "service-v2.sqlite3"
    store = SQLiteServiceStateStore(path, service_instance_id="service-dispatch-v2")
    before = _file_digest(path)

    inspection = inspect_service_database(path)

    assert inspection.schema_version == 2
    assert inspection.service_instance_id == "service-dispatch-v2"
    assert _file_digest(path) == before

    selection = open_service_store(path)

    assert isinstance(selection, V2ServiceStoreSelection)
    assert selection.schema_version == 2
    assert isinstance(selection.store, SQLiteServiceStateStore)
    assert selection.service_instance_id == "service-dispatch-v2"


def test_full_service_v3_inspection_is_read_only_and_dispatches_v3_stack(tmp_path):
    path = _production_v3_database(tmp_path / "service-v3.sqlite3")
    before = _file_digest(path)

    inspection = inspect_service_database(path)

    assert inspection.schema_version == 3
    assert inspection.service_instance_id == "service-dispatch-v3"
    assert _file_digest(path) == before

    selection = open_service_store(path)

    assert isinstance(selection, V3ServiceStoreSelection)
    assert selection.schema_version == 3
    assert isinstance(selection.store, SQLiteProductionActionV3Store)
    assert isinstance(selection.verifier, SQLiteProductionActionV3Verifier)
    assert isinstance(
        selection.lifecycle_controller,
        SQLiteProductionV3RunLifecycleController,
    )
    assert selection.service_instance_id == "service-dispatch-v3"
    assert selection.database_path == path.resolve()


def test_v3_dispatch_rejects_mismatched_configured_service_identity(tmp_path):
    path = _production_v3_database(tmp_path / "service-v3.sqlite3")

    with pytest.raises(ServiceStoreDispatchError, match="identity"):
        open_service_store(path, service_instance_id="another-service")


def test_reduced_isolated_v3_schema_is_not_accepted_as_production_service(tmp_path):
    path = tmp_path / "isolated-v3.sqlite3"
    SQLiteActionSchemaV3(path)
    before = _file_digest(path)

    with pytest.raises(ServiceStoreDispatchError):
        inspect_service_database(path)
    with pytest.raises(ServiceStoreDispatchError):
        open_service_store(path)

    assert _file_digest(path) == before


def test_unknown_schema_version_is_rejected_without_modification(tmp_path):
    path = tmp_path / "future.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version=999")
    connection.commit()
    connection.close()
    before = _file_digest(path)

    with pytest.raises(ServiceStoreDispatchError, match="999"):
        inspect_service_database(path)
    with pytest.raises(ServiceStoreDispatchError, match="999"):
        open_service_store(path)

    assert _file_digest(path) == before


def test_corrupt_database_is_rejected_without_replacement(tmp_path):
    path = tmp_path / "corrupt.sqlite3"
    original = b"not a sqlite database"
    path.write_bytes(original)

    with pytest.raises(ServiceStoreDispatchError):
        inspect_service_database(path)
    with pytest.raises(ServiceStoreDispatchError):
        open_service_store(path)

    assert path.read_bytes() == original


def test_v2_store_does_not_open_a_v3_database(tmp_path):
    path = _production_v3_database(tmp_path / "service-v3.sqlite3")

    with pytest.raises(ServiceStateStoreSchemaError):
        SQLiteServiceStateStore(path)

    assert inspect_service_database(path).schema_version == 3


def test_v3_production_store_does_not_open_a_v2_database(tmp_path):
    path = tmp_path / "service-v2.sqlite3"
    SQLiteServiceStateStore(path)

    with pytest.raises(ActionV3StoreError):
        SQLiteProductionActionV3Store(path)

    assert inspect_service_database(path).schema_version == 2
