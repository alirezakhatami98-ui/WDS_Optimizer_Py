import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_state_store import SQLiteServiceStateStore\nfrom wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    PRODUCTION_ACTION_SCHEMA_VERSION,
    ProductionActionSchemaV3Error,
    SQLiteProductionActionSchemaV3,
)


def make_schema(tmp_path, name="service-production-v3.sqlite3"):
    return SQLiteProductionActionSchemaV3(tmp_path / name)


def test_creates_full_service_schema_v3_without_dropping_service_tables(tmp_path):
    store = make_schema(tmp_path)
    reopened = SQLiteProductionActionSchemaV3(store.database_path)
    connection = sqlite3.connect(reopened.database_path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == PRODUCTION_ACTION_SCHEMA_VERSION
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert tables == {
            "runs", "idempotency", "transition_journal", "store_metadata",
            "legacy_resource_operations_v2", "legacy_operation_quarantine",
            "action_attempts", "resource_incarnations", "resource_sequence_counters",
            "action_attempt_endpoints", "action_attempt_transitions",
            "action_attempt_prerequisites",
        }
        assert connection.execute("PRAGMA table_info(runs)").fetchall()
        run_columns = tuple(row[1] for row in connection.execute("PRAGMA table_info(runs)"))
        assert run_columns == (
            "run_id", "owner_ref", "requested_profile", "plugin_snapshot_sha256",
            "state", "failure_code", "state_version", "created_at_utc",
            "updated_at_utc", "expires_at_utc", "recovery_required",
        )
        assert tuple(row[1] for row in connection.execute("PRAGMA table_info(idempotency)")) == (
            "idempotency_key", "request_digest", "owner_ref", "run_id", "created_at_utc",
        )
        assert tuple(row[1] for row in connection.execute("PRAGMA table_info(transition_journal)")) == (
            "journal_id", "run_id", "from_state", "to_state", "from_version",
            "to_version", "reason", "timestamp_utc", "failure_code",
        )
        assert tuple(row[1] for row in connection.execute("PRAGMA table_info(store_metadata)")) == (
            "singleton_id", "service_instance_id", "created_at_utc",
        )
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='resource_operations'"
        ).fetchone() is None
    finally:
        connection.close()


def test_refuses_to_initialize_over_existing_v2_database_without_modification(tmp_path):
    path = tmp_path / "existing-v2.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE runs (run_id TEXT PRIMARY KEY)")
        connection.execute("PRAGMA user_version=2")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ProductionActionSchemaV3Error, match="another schema version"):
        SQLiteProductionActionSchemaV3(path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute("PRAGMA table_info(runs)").fetchall()
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchone()[0] == "runs"
    finally:
        connection.close()


def test_full_service_schema_has_required_indexes_and_immutability_triggers(tmp_path):
    store = make_schema(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        indexes = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert {
            "idx_runs_recovery", "idx_legacy_resource_ops_run",
            "idx_action_attempts_run_order", "idx_action_endpoints_resource",
            "idx_legacy_quarantine_run",
        }.issubset(indexes)
        triggers = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            )
        }
        assert {
            "action_transitions_no_update", "action_transitions_no_delete",
            "legacy_archive_no_insert", "legacy_archive_no_update",
            "legacy_archive_no_delete",
        }.issubset(triggers)
    finally:
        connection.close()


def test_legacy_archive_rejects_insert_update_and_delete(tmp_path):
    store = make_schema(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "INSERT INTO runs VALUES ('run-1', 'owner-1', 'standard-v1', ?, "
            "'RELEASED', NULL, 1, 't', 't', NULL, 0)",
            ("a" * 64,),
        )
        connection.execute("DROP TRIGGER legacy_archive_no_insert")
        connection.execute(
            """INSERT INTO legacy_resource_operations_v2
               (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                phase, attempt_count, created_at_utc, updated_at_utc, result_code)
               VALUES ('legacy-1', 'run-1', 'CREATE_WORKSPACE', 'workspace-1',
                       'WORKSPACE', 'corr-1', 'CONFIRMED', 1, 't', 't', NULL)"""
        )
        connection.execute(
            """CREATE TRIGGER legacy_archive_no_insert
               BEFORE INSERT ON legacy_resource_operations_v2
               BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                """INSERT INTO legacy_resource_operations_v2
                   (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                    phase, attempt_count, created_at_utc, updated_at_utc, result_code)
                   VALUES ('legacy-2', 'run-1', 'CREATE_WORKSPACE', 'workspace-2',
                           'WORKSPACE', 'corr-2', 'CONFIRMED', 1, 't', 't', NULL)"""
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE legacy_resource_operations_v2 SET phase='AMBIGUOUS' WHERE operation_id='legacy-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "DELETE FROM legacy_resource_operations_v2 WHERE operation_id='legacy-1'"
            )
    finally:
        connection.close()


def test_quarantine_foreign_key_binds_operation_to_its_exact_run(tmp_path):
    store = make_schema(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        for run_id in ("run-1", "run-2"):
            connection.execute(
                "INSERT INTO runs VALUES (?, 'owner', 'standard-v1', ?, 'RELEASED', "
                "NULL, 1, 't', 't', NULL, 0)",
                (run_id, "b" * 64),
            )
        connection.execute("DROP TRIGGER legacy_archive_no_insert")
        connection.execute(
            """INSERT INTO legacy_resource_operations_v2
               (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                phase, attempt_count, created_at_utc, updated_at_utc, result_code)
               VALUES ('legacy-1', 'run-1', 'CREATE_WORKSPACE', 'workspace-1',
                       'WORKSPACE', 'corr-1', 'CONFIRMED', 1, 't', 't', NULL)"""
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO legacy_operation_quarantine
                   (operation_id, run_id, reason_code, disposition, created_at_utc)
                   VALUES ('legacy-1', 'run-2', 'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', 't')"""
            )
        connection.rollback()
        connection.execute(
            """INSERT INTO legacy_operation_quarantine
               (operation_id, run_id, reason_code, disposition, created_at_utc)
               VALUES ('legacy-1', 'run-1', 'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', 't')"""
        )
        connection.commit()
    finally:
        connection.close()


def test_verifier_rejects_missing_full_service_index_or_trigger(tmp_path):
    store = make_schema(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute("DROP INDEX idx_runs_recovery")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ProductionActionSchemaV3Error, match="indexes are incomplete"):
        SQLiteProductionActionSchemaV3(store.database_path)

    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute("CREATE INDEX idx_runs_recovery ON runs(state, recovery_required)")
        connection.execute("DROP TRIGGER legacy_archive_no_update")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ProductionActionSchemaV3Error, match="triggers are incomplete"):
        SQLiteProductionActionSchemaV3(store.database_path)


def test_constructor_requires_file_backed_database_and_existing_parent(tmp_path):
    with pytest.raises(ValueError, match="file-backed"):
        SQLiteProductionActionSchemaV3(":memory:")
    with pytest.raises(ValueError, match="parent directory"):
        SQLiteProductionActionSchemaV3(tmp_path / "missing" / "state.sqlite3")



def test_full_service_table_columns_match_the_active_v2_store_contract(tmp_path):
    v2_store = SQLiteServiceStateStore(tmp_path / "source-v2.sqlite3")
    v3_fixture = make_schema(tmp_path, "full-v3.sqlite3")
    source = sqlite3.connect(v2_store.database_path)
    target = sqlite3.connect(v3_fixture.database_path)
    try:
        table_map = {
            "runs": "runs",
            "idempotency": "idempotency",
            "transition_journal": "transition_journal",
            "store_metadata": "store_metadata",
            "resource_operations": "legacy_resource_operations_v2",
        }
        for source_table, target_table in table_map.items():
            source_info = tuple(
                tuple(row[1:]) for row in source.execute(
                    f"PRAGMA table_info({source_table})"
                )
            )
            target_info = tuple(
                tuple(row[1:]) for row in target.execute(
                    f"PRAGMA table_info({target_table})"
                )
            )
            assert target_info == source_info, (source_table, target_table)
    finally:
        source.close()
        target.close()
