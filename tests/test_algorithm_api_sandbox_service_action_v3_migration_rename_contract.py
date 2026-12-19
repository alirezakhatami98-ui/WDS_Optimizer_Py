from __future__ import annotations

import re
import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    SQLiteServiceStateStore,
)


def _make_v2_database(path, *, migrated_from_v1: bool = False):
    SQLiteServiceStateStore(path, service_instance_id="service-rename-contract")
    if migrated_from_v1:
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
                SELECT operation_id, run_id, kind, resource_key, phase, attempt_count,
                       created_at_utc, updated_at_utc, result_code
                FROM resource_operations
            """)
            connection.execute("DROP TABLE resource_operations")
            connection.execute(
                "ALTER TABLE resource_operations_v1 RENAME TO resource_operations"
            )
            connection.execute("DROP TABLE store_metadata")
            connection.execute("PRAGMA user_version=1")
            connection.commit()
        finally:
            connection.close()
        SQLiteServiceStateStore(path, service_instance_id="service-rename-contract")

    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """INSERT INTO runs
               (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
                state, failure_code, state_version, created_at_utc, updated_at_utc,
                expires_at_utc, recovery_required)
               VALUES ('run-rename', 'owner', 'standard-v1', ?, 'REQUESTED',
                       NULL, 0, '2026-12-16T00:00:00.000000Z', '2026-12-16T00:00:00.000000Z', NULL, 1)""",
            ("c" * 64,),
        )
        connection.execute(
            """INSERT INTO idempotency
               (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
               VALUES ('idem-rename', ?, 'owner', 'run-rename',
                       '2026-12-16T00:00:00.000000Z')""",
            ("d" * 64,),
        )
        connection.execute(
            """INSERT INTO runs
               (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
                state, failure_code, state_version, created_at_utc, updated_at_utc,
                expires_at_utc, recovery_required)
               VALUES ('run-rename-2', 'owner-2', 'standard-v1', ?, 'PROVISIONING',
                       NULL, 1, '2026-12-16T01:00:00.000000Z', '2026-12-16T01:00:00.000000Z', NULL, 1)""",
            ("e" * 64,),
        )
        connection.execute(
            """INSERT INTO idempotency
               (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
               VALUES ('idem-rename-2', ?, 'owner-2', 'run-rename-2',
                       '2026-12-16T01:00:00.000000Z')""",
            ("f" * 64,),
        )
        connection.execute(
            """INSERT INTO transition_journal
               (run_id, from_state, to_state, from_version, to_version,
                reason, timestamp_utc, failure_code)
               VALUES ('run-rename', NULL, 'REQUESTED', NULL, 0,
                       'CREATE_RESERVED', '2026-12-16T00:00:00.000000Z', NULL)"""
        )
        connection.execute(
            """INSERT INTO resource_operations
               (operation_id, run_id, kind, resource_key, resource_type,
                correlation_id, phase, attempt_count, created_at_utc,
                updated_at_utc, result_code)
               VALUES ('op-rename', 'run-rename', 'CREATE_WORKSPACE',
                       'workspace-rename', 'WORKSPACE', 'corr-rename',
                       'RELEASED_CONFIRMED', 2, '2026-12-16T00:00:00.000000Z',
                       '2026-12-16T00:00:00.000000Z', NULL)"""
        )
        connection.execute(
            """INSERT INTO transition_journal
               (run_id, from_state, to_state, from_version, to_version,
                reason, timestamp_utc, failure_code)
               VALUES ('run-rename-2', NULL, 'REQUESTED', NULL, 0,
                       'CREATE_RESERVED', '2026-12-16T01:00:00.000000Z', NULL)"""
        )
        connection.execute(
            """INSERT INTO transition_journal
               (run_id, from_state, to_state, from_version, to_version,
                reason, timestamp_utc, failure_code)
               VALUES ('run-rename-2', 'REQUESTED', 'PROVISIONING', 0, 1,
                       'PROVISIONING_STARTED', '2026-12-16T01:00:00.000000Z', NULL)"""
        )
        connection.execute(
            """INSERT INTO resource_operations
               (operation_id, run_id, kind, resource_key, resource_type,
                correlation_id, phase, attempt_count, created_at_utc,
                updated_at_utc, result_code)
               VALUES ('op-rename-2', 'run-rename', 'CREATE_PROFILE',
                       'profile-rename', 'APPCONTAINER_PROFILE', 'corr-rename-2',
                       'AMBIGUOUS', 3, '2026-12-16T00:30:00.000000Z',
                       '2026-12-16T00:45:00.000000Z', 'SECURITY_GATE_UNVERIFIED')"""
        )
        connection.execute(
            """INSERT INTO resource_operations
               (operation_id, run_id, kind, resource_key, resource_type,
                correlation_id, phase, attempt_count, created_at_utc,
                updated_at_utc, result_code)
               VALUES ('op-rename-3', 'run-rename-2', 'CREATE_IPC',
                       'ipc-rename', 'IPC_ENDPOINT', 'corr-rename-3',
                       'INTENT_RECORDED', 1, '2026-12-16T01:00:00.000000Z',
                       '2026-12-16T01:00:00.000000Z', NULL)"""
        )
        connection.commit()
    finally:
        connection.close()


def _normalized_table_sql(connection, table_name: str) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    assert row is not None
    normalized = row[0].replace(table_name, "resource_operations").replace(chr(34), "")
    return " ".join(normalized.split())

def _normalized_index_sql(sql: str | None, table_name: str) -> str | None:
    if sql is None:
        return None
    # SQLite rewrites this identifier when the owning table is renamed.
    normalized = sql.replace(f'"{table_name}"', "resource_operations")
    normalized = normalized.replace(table_name, "resource_operations")
    # The migration intentionally replaces the legacy index object with a
    # canonical v3 name; compare its SQL semantics independently of that name.
    normalized = re.sub(
        r"(?i)(CREATE\\s+(?:UNIQUE\\s+)?INDEX\\s+)(?:\\"[^\\"]+\\"|\\[[^\\]]+\\]|\\x60[^\\x60]+\\x60|\\S+)",
        r"\\1archive_lookup_index",
        normalized,
        count=1,
    )
    return " ".join(normalized.split())

def _normalized_index_name(name: str, table_name: str) -> str:
    autoindex_prefix = f"sqlite_autoindex_{table_name}_"
    if name.startswith(autoindex_prefix):
        return f"sqlite_autoindex_resource_operations_{name[len(autoindex_prefix):]}"
    return name


@pytest.mark.parametrize("migrated_from_v1", [False, True], ids=["fresh-v2", "v1-to-v2"])
def test_transactional_rename_preserves_v2_operation_table_contract(tmp_path, migrated_from_v1):
    path = tmp_path / "rename-contract.sqlite3"
    _make_v2_database(path, migrated_from_v1=migrated_from_v1)

    connection = sqlite3.connect(path)
    try:
        before_sql = _normalized_table_sql(connection, "resource_operations")
        before_rows = connection.execute(
            "SELECT * FROM resource_operations ORDER BY operation_id"
        ).fetchall()
        before_indexes = sorted(
            (
                _normalized_index_name(row[1], "resource_operations"),
                bool(row[2]),
                row[3],
                bool(row[4]),
                tuple(
                    (item[0], item[1], item[2])
                    for item in connection.execute(f"PRAGMA index_info({row[1]})")
                ),
                _normalized_index_sql(
                    connection.execute(
                        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
                        (row[1],),
                    ).fetchone()[0],
                    "resource_operations",
                ),
            )
            for row in connection.execute("PRAGMA index_list(resource_operations)")
        )

        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2"
        )

        assert connection.execute(
            "SELECT * FROM legacy_resource_operations_v2 ORDER BY operation_id"
        ).fetchall() == before_rows
        assert _normalized_table_sql(
            connection, "legacy_resource_operations_v2"
        ) == before_sql

        after_indexes = sorted(
            (
                _normalized_index_name(row[1], "legacy_resource_operations_v2"),
                bool(row[2]),
                row[3],
                bool(row[4]),
                tuple(
                    (item[0], item[1], item[2])
                    for item in connection.execute(f"PRAGMA index_info({row[1]})")
                ),
                _normalized_index_sql(
                    connection.execute(
                        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
                        (row[1],),
                    ).fetchone()[0],
                    "legacy_resource_operations_v2",
                ),
            )
            for row in connection.execute(
                "PRAGMA index_list(legacy_resource_operations_v2)"
            )
        )
        assert after_indexes == before_indexes
        assert connection.execute(
            "PRAGMA foreign_key_list(legacy_resource_operations_v2)"
        ).fetchall()[0][2] == "runs"
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='resource_operations'"
        ).fetchone() is None
        connection.commit()
    finally:
        connection.close()

    # The committed rename must survive a fresh connection and retain the rows.
    reopened = sqlite3.connect(path)
    try:
        assert reopened.execute(
            "SELECT operation_id, run_id, resource_type, phase FROM legacy_resource_operations_v2 ORDER BY operation_id"
        ).fetchall() == [
            ("op-rename", "run-rename", "WORKSPACE", "RELEASED_CONFIRMED"),
            ("op-rename-2", "run-rename", "APPCONTAINER_PROFILE", "AMBIGUOUS"),
            ("op-rename-3", "run-rename-2", "IPC_ENDPOINT", "INTENT_RECORDED"),
        ]
        assert reopened.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        reopened.close()


def test_transactional_rename_rebuilds_archive_lookup_index_to_v3_name(tmp_path):
    path = tmp_path / "rename-index-contract.sqlite3"
    _make_v2_database(path)

    connection = sqlite3.connect(path)
    try:
        before = connection.execute(
            "PRAGMA index_list(resource_operations)"
        ).fetchall()
        source_index = next(row for row in before if row[1] == "idx_resource_ops_run")
        source_columns = tuple(
            row[2] for row in connection.execute(
                "PRAGMA index_info(idx_resource_ops_run)"
            )
        )
        source_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            ("idx_resource_ops_run",),
        ).fetchone()[0]
        assert source_columns == ("run_id", "phase")
        assert source_index[2] == 0
        assert source_index[4] == 0

        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2"
        )
        connection.execute("DROP INDEX idx_resource_ops_run")
        connection.execute(
            "CREATE INDEX idx_legacy_resource_ops_run "
            "ON legacy_resource_operations_v2(run_id, phase)"
        )

        renamed_indexes = {
            row[1]: row
            for row in connection.execute(
                "PRAGMA index_list(legacy_resource_operations_v2)"
            )
        }
        assert "idx_resource_ops_run" not in renamed_indexes
        target_index = renamed_indexes["idx_legacy_resource_ops_run"]
        target_columns = tuple(
            row[2] for row in connection.execute(
                "PRAGMA index_info(idx_legacy_resource_ops_run)"
            )
        )
        target_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            ("idx_legacy_resource_ops_run",),
        ).fetchone()[0]

        assert target_index[2] == source_index[2]
        assert target_index[3] == source_index[3]
        assert target_index[4] == source_index[4]
        assert target_columns == source_columns
        assert _normalized_index_sql(
            target_sql, "legacy_resource_operations_v2"
        ) == _normalized_index_sql(source_sql, "resource_operations")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        connection.commit()
    finally:
        connection.close()


def test_transactional_rename_rolls_back_to_a_valid_v2_table(tmp_path):
    path = tmp_path / "rename-rollback.sqlite3"
    _make_v2_database(path)

    connection = sqlite3.connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2"
        )
        connection.execute("DROP INDEX idx_resource_ops_run")
        connection.execute(
            "CREATE INDEX idx_legacy_resource_ops_run "
            "ON legacy_resource_operations_v2(run_id, phase)"
        )
        connection.rollback()
    finally:
        connection.close()

    store = SQLiteServiceStateStore(path, service_instance_id="service-rename-contract")
    assert store.list_legacy_resource_operations("run-rename")[0].operation_id == "op-rename"

    reopened = sqlite3.connect(path)
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == 2
        index_names = {
            row[0] for row in reopened.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_resource_ops_run" in index_names
        assert "idx_legacy_resource_ops_run" not in index_names
        assert reopened.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='resource_operations'"
        ).fetchone() is not None
        assert reopened.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='legacy_resource_operations_v2'"
        ).fetchone() is None
        assert reopened.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        reopened.close()


def _capture_non_archive_service_contract(connection):
    tables = ("runs", "idempotency", "transition_journal", "store_metadata")
    snapshot = {}
    for table in tables:
        table_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()[0]
        rows = connection.execute(
            f"SELECT * FROM {table} ORDER BY rowid"
        ).fetchall()
        indexes = []
        for index in connection.execute(f"PRAGMA index_list({table})"):
            index_name = index[1]
            index_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
                (index_name,),
            ).fetchone()[0]
            index_columns = tuple(
                tuple(item)
                for item in connection.execute(f"PRAGMA index_info({index_name})")
            )
            indexes.append((
                index_name, bool(index[2]), index[3], bool(index[4]),
                index_columns, index_sql,
            ))
        foreign_keys = tuple(
            tuple(row) for row in connection.execute(f"PRAGMA foreign_key_list({table})")
        )
        triggers = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE type='trigger' AND tbl_name=? ORDER BY name",
                (table,),
            )
        )
        snapshot[table] = (
            table_sql, tuple(rows), tuple(sorted(indexes)), foreign_keys, triggers,
        )

    # AUTOINCREMENT state is stored outside the table rows in sqlite_sequence.
    sequence_exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone()
    snapshot["sqlite_sequence"] = (
        tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT name, seq FROM sqlite_sequence ORDER BY name"
            )
        )
        if sequence_exists is not None
        else None
    )
    return snapshot


@pytest.mark.parametrize("migrated_from_v1", [False, True], ids=["fresh-v2", "v1-to-v2"])
def test_transactional_rename_preserves_other_service_tables_and_data(tmp_path, migrated_from_v1):
    path = tmp_path / "rename-service-preservation.sqlite3"
    _make_v2_database(path, migrated_from_v1=migrated_from_v1)

    connection = sqlite3.connect(path)
    try:
        before = _capture_non_archive_service_contract(connection)
        assert before["runs"][1]
        assert before["idempotency"][1]
        assert before["transition_journal"][1]
        assert before["store_metadata"][1]

        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2"
        )

        assert _capture_non_archive_service_contract(connection) == before
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        connection.commit()
    finally:
        connection.close()

    reopened = sqlite3.connect(path)
    try:
        assert reopened.execute("PRAGMA user_version").fetchone()[0] == 2
        assert _capture_non_archive_service_contract(reopened) == before
        assert reopened.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        reopened.close()
