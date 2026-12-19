import sqlite3
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_migration_test_harness import (
    MigrationHarnessError,
    MigrationHarnessNotCommitted,
    migrate_disposable_v2_database,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    SQLiteServiceStateStore,
)

from test_algorithm_api_sandbox_service_action_v3_migration_rename_contract import (
    _make_v2_database,
)


MIGRATION_TIME = "2026-12-19T00:00:00.000000Z"


def _snapshot_v2(path):
    connection = sqlite3.connect(path)
    try:
        tables = ("runs", "idempotency", "transition_journal", "resource_operations", "store_metadata")
        return {
            table: (
                connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall(),
                connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()[0],
            )
            for table in tables
        }
    finally:
        connection.close()


@pytest.mark.parametrize("migrated_from_v1", [False, True], ids=["fresh-v2", "v1-to-v2"])
def test_disposable_migration_preserves_service_rows_and_quarantines_every_legacy_operation(
    tmp_path, migrated_from_v1
):
    path = tmp_path / "disposable-migration.sqlite3"
    _make_v2_database(path, migrated_from_v1=migrated_from_v1)
    before = _snapshot_v2(path)
    store_before = SQLiteServiceStateStore(path, service_instance_id="service-rename-contract")

    result = migrate_disposable_v2_database(
        path, migration_timestamp_utc=MIGRATION_TIME
    )

    assert result.source_schema_version == 2
    assert result.target_schema_version == 3
    assert result.archived_operation_count == 3
    assert result.quarantine_record_count == 3
    assert not result.commit_error_observed

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='resource_operations'"
        ).fetchone() is None
        for table in ("runs", "idempotency", "transition_journal", "store_metadata"):
            assert connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() == before[table][0]
        assert connection.execute(
            "SELECT * FROM legacy_resource_operations_v2 ORDER BY rowid"
        ).fetchall() == before["resource_operations"][0]
        assert connection.execute(
            """SELECT operation_id, run_id, reason_code, disposition, created_at_utc
               FROM legacy_operation_quarantine ORDER BY operation_id"""
        ).fetchall() == [
            ("op-rename", "run-rename", "UNSEQUENCED_V2_HISTORY", "UNRESOLVED", MIGRATION_TIME),
            ("op-rename-2", "run-rename", "UNSEQUENCED_V2_HISTORY", "UNRESOLVED", MIGRATION_TIME),
            ("op-rename-3", "run-rename-2", "UNSEQUENCED_V2_HISTORY", "UNRESOLVED", MIGRATION_TIME),
        ]
        for table in (
            "action_attempts", "resource_incarnations", "resource_sequence_counters",
            "action_attempt_endpoints", "action_attempt_transitions",
            "action_attempt_prerequisites",
        ):
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()

    assert store_before.service_instance_id == "service-rename-contract"
    SQLiteProductionActionSchemaV3(path)


@pytest.mark.parametrize(
    "failpoint",
    ["after_archive_rename", "after_v3_tables", "after_quarantine", "before_commit"],
)
def test_precommit_failure_reopens_as_unchanged_valid_v2(tmp_path, failpoint):
    path = tmp_path / f"rollback-{failpoint}.sqlite3"
    _make_v2_database(path)
    before = _snapshot_v2(path)

    with pytest.raises(MigrationHarnessError):
        migrate_disposable_v2_database(
            path, migration_timestamp_utc=MIGRATION_TIME, failpoint=failpoint
        )

    assert _snapshot_v2(path) == before
    store = SQLiteServiceStateStore(path, service_instance_id="service-rename-contract")
    assert store.list_legacy_resource_operations("run-rename")[0].operation_id == "op-rename"
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        names = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "legacy_resource_operations_v2" not in names
        assert "legacy_operation_quarantine" not in names
    finally:
        connection.close()


def test_commit_error_before_durable_reopens_as_unchanged_v2(tmp_path):
    path = tmp_path / "commit-error-before-durable.sqlite3"
    _make_v2_database(path)
    before = _snapshot_v2(path)

    with pytest.raises(MigrationHarnessNotCommitted):
        migrate_disposable_v2_database(
            path,
            migration_timestamp_utc=MIGRATION_TIME,
            failpoint="commit_error_before_durable",
        )

    assert _snapshot_v2(path) == before
    store = SQLiteServiceStateStore(path, service_instance_id="service-rename-contract")
    assert store.list_legacy_resource_operations("run-rename")[0].operation_id == "op-rename"


def test_commit_error_after_durable_is_classified_as_v3(tmp_path):
    path = tmp_path / "commit-error-after-durable.sqlite3"
    _make_v2_database(path)

    result = migrate_disposable_v2_database(
        path,
        migration_timestamp_utc=MIGRATION_TIME,
        failpoint="commit_error_after_durable",
    )

    assert result.target_schema_version == 3
    assert result.commit_error_observed
    assert result.quarantine_record_count == 3
    SQLiteProductionActionSchemaV3(path)


def test_postcommit_acknowledgement_loss_is_classified_by_readonly_reopen(tmp_path):
    path = tmp_path / "commit-ambiguity.sqlite3"
    _make_v2_database(path)

    result = migrate_disposable_v2_database(
        path, migration_timestamp_utc=MIGRATION_TIME, failpoint="after_commit"
    )

    assert result.target_schema_version == 3
    assert result.commit_error_observed
    assert result.quarantine_record_count == 3
    SQLiteProductionActionSchemaV3(path)


def test_harness_refuses_database_outside_system_temp_directory():
    path = Path.cwd() / "outside-migration-harness.sqlite3"
    with pytest.raises(ValueError, match="temporary directory"):
        migrate_disposable_v2_database(
            path, migration_timestamp_utc=MIGRATION_TIME,
        )
