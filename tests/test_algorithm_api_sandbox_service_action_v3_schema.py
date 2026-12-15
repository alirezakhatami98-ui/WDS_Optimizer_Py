import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_schema import (
    ACTION_SCHEMA_VERSION,
    ActionSchemaV3Error,
    SQLiteActionSchemaV3,
)


def make_schema(tmp_path, name="action-v3.sqlite3"):
    return SQLiteActionSchemaV3(tmp_path / name)


def test_creates_and_reopens_isolated_v3_schema(tmp_path):
    store = make_schema(tmp_path)
    assert store.database_path.exists()

    reopened = SQLiteActionSchemaV3(store.database_path)
    connection = sqlite3.connect(reopened.database_path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == ACTION_SCHEMA_VERSION
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {
            "runs",
            "legacy_resource_operations_v2",
            "legacy_operation_quarantine",
            "action_attempts",
            "resource_incarnations",
            "resource_sequence_counters",
            "action_attempt_endpoints",
            "action_attempt_transitions",
            "action_attempt_prerequisites",
        }.issubset(names)
    finally:
        connection.close()


@pytest.mark.parametrize("version", [1, 2, 4, 999])
def test_refuses_to_initialize_or_migrate_another_schema_version(tmp_path, version):
    path = tmp_path / f"version-{version}.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute(f"PRAGMA user_version = {version}")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ActionSchemaV3Error, match="another schema version"):
        SQLiteActionSchemaV3(path)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version
    finally:
        connection.close()


def test_refuses_nonempty_unversioned_database_without_modifying_it(tmp_path):
    path = tmp_path / "nonempty.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE caller_data (value TEXT)")
        connection.execute("INSERT INTO caller_data VALUES ('preserve-me')")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(ActionSchemaV3Error, match="non-empty"):
        SQLiteActionSchemaV3(path)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT value FROM caller_data").fetchone()[0] == "preserve-me"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
    finally:
        connection.close()


def test_resource_endpoint_requires_exact_incarnation_binding(tmp_path):
    store = make_schema(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO runs(run_id, state, recovery_required) VALUES ('run-1', 'REQUESTED', 1)"
        )
        connection.execute(
            """INSERT INTO action_attempts
               (operation_id, run_id, kind, phase, phase_version, correlation_id,
                semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
               VALUES ('op-1', 'run-1', 'CREATE_WORKSPACE', 'INTENT_RECORDED', 0,
                       'corr-1', ?, '{}', 't', 't')""",
            ("a" * 64,),
        )
        connection.execute(
            """INSERT INTO resource_incarnations
               (resource_key, run_id, resource_type, created_by_operation_id, created_at_utc)
               VALUES ('workspace-1', 'run-1', 'WORKSPACE', 'op-1', 't')"""
        )
        connection.execute(
            """INSERT INTO action_attempt_endpoints
               (operation_id, endpoint_role, endpoint_ordinal, run_id, resource_key,
                resource_type, resource_sequence)
               VALUES ('op-1', 'PRIMARY', 0, 'run-1', 'workspace-1', 'WORKSPACE', 1)"""
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO action_attempt_endpoints
                   (operation_id, endpoint_role, endpoint_ordinal, run_id, resource_key,
                    resource_type, resource_sequence)
                   VALUES ('op-1', 'RELATED', 0, 'run-1', 'workspace-1', 'WORKSPACE', 1)"""
            )
    finally:
        connection.close()


def test_legacy_archive_rejects_update_and_delete(tmp_path):
    store = make_schema(tmp_path)
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "INSERT INTO runs(run_id, state, recovery_required) VALUES ('run-1', 'RELEASED', 0)"
        )
        connection.execute(
            """INSERT INTO legacy_resource_operations_v2
               (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                phase, attempt_count, created_at_utc, updated_at_utc, result_code)
               VALUES ('legacy-1', 'run-1', 'CREATE_WORKSPACE', 'workspace-1',
                       'WORKSPACE', 'corr-1', 'CONFIRMED', 1, 't', 't', NULL)"""
        )
        connection.commit()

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


def test_schema_v3_constructor_requires_file_backed_existing_parent(tmp_path):
    with pytest.raises(ValueError, match="file-backed"):
        SQLiteActionSchemaV3(":memory:")
    with pytest.raises(ValueError, match="parent directory"):
        SQLiteActionSchemaV3(tmp_path / "missing" / "state.sqlite3")
