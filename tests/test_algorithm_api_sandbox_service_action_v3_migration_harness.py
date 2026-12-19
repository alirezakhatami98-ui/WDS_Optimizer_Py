import sqlite3
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_migration_test_harness import (
    MigrationHarnessError,
    MigrationHarnessIndeterminate,
    MigrationHarnessNotCommitted,
    _classify_database,
    migrate_disposable_v2_database,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
    SQLiteProductionV3LifecycleReviewer,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    SQLiteServiceStateStore,
)

from test_algorithm_api_sandbox_service_action_v3_migration_rename_contract import (
    _capture_non_archive_service_contract,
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
    retained_contract_before_connection = sqlite3.connect(path)
    try:
        retained_contract_before = _capture_non_archive_service_contract(
            retained_contract_before_connection
        )
    finally:
        retained_contract_before_connection.close()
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

        with pytest.raises(sqlite3.IntegrityError, match="legacy archive is immutable"):
            connection.execute(
                "UPDATE legacy_resource_operations_v2 SET result_code='MUTATED' "
                "WHERE operation_id='op-rename'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="legacy archive is immutable"):
            connection.execute(
                "DELETE FROM legacy_resource_operations_v2 WHERE operation_id='op-rename'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="legacy archive is immutable"):
            connection.execute(
                "INSERT INTO legacy_resource_operations_v2 "
                "SELECT * FROM legacy_resource_operations_v2 WHERE operation_id='op-rename'"
            )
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
        assert (
            _capture_non_archive_service_contract(connection)
            == retained_contract_before
        )
    finally:
        connection.close()

    assert store_before.service_instance_id == "service-rename-contract"
    SQLiteProductionActionSchemaV3(path)


def test_migration_preserves_all_legacy_phases_and_transition_sequence_high_water(tmp_path):
    path = tmp_path / "all-phases-and-sequence.sqlite3"
    _make_v2_database(path)
    phases = (
        "APPLIED_UNCONFIRMED",
        "CONFIRMED",
        "RELEASE_INTENT_RECORDED",
    )
    connection = sqlite3.connect(path)
    try:
        for index, phase in enumerate(phases, start=4):
            connection.execute(
                """INSERT INTO resource_operations
                   (operation_id, run_id, kind, resource_key, resource_type,
                    correlation_id, phase, attempt_count, created_at_utc,
                    updated_at_utc, result_code)
                   VALUES (?, 'run-rename', 'CREATE_WORKSPACE', ?, 'WORKSPACE',
                           ?, ?, 1, ?, ?, NULL)""",
                (
                    f"op-phase-{index}",
                    f"workspace-phase-{index}",
                    f"corr-phase-{index}",
                    phase,
                    MIGRATION_TIME,
                    MIGRATION_TIME,
                ),
            )
        connection.execute(
            "UPDATE sqlite_sequence SET seq=91 WHERE name='transition_journal'"
        )
        connection.commit()
    finally:
        connection.close()

    result = migrate_disposable_v2_database(
        path, migration_timestamp_utc=MIGRATION_TIME
    )

    assert result.archived_operation_count == 6
    assert result.quarantine_record_count == 6
    connection = sqlite3.connect(path)
    try:
        observed_phases = {
            row[0] for row in connection.execute(
                "SELECT phase FROM legacy_resource_operations_v2"
            )
        }
        assert observed_phases == {
            "INTENT_RECORDED",
            "APPLIED_UNCONFIRMED",
            "CONFIRMED",
            "RELEASE_INTENT_RECORDED",
            "RELEASED_CONFIRMED",
            "AMBIGUOUS",
        }
        assert connection.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='transition_journal'"
        ).fetchone()[0] == 91
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_operation_quarantine"
        ).fetchone()[0] == 6
    finally:
        connection.close()


def test_disposable_migration_handles_empty_legacy_archive(tmp_path):
    path = tmp_path / "empty-legacy-archive.sqlite3"
    _make_v2_database(path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("DELETE FROM resource_operations")
        connection.commit()
    finally:
        connection.close()

    result = migrate_disposable_v2_database(
        path, migration_timestamp_utc=MIGRATION_TIME
    )

    assert result.archived_operation_count == 0
    assert result.quarantine_record_count == 0
    assert _classify_database(path) == "v3"
    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_resource_operations_v2"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_operation_quarantine"
        ).fetchone()[0] == 0
    finally:
        connection.close()


@pytest.mark.parametrize(
    "failpoint",
    [
        "after_archive_rename",
        "after_archive_index_replacement",
        "after_v3_tables",
        "after_v3_indexes",
        "after_quarantine",
        "after_obligations",
        "after_v3_triggers",
        "after_schema_marker",
        "after_schema_verification",
        "before_commit",
    ],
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
        assert "idx_resource_ops_run" in {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_legacy_resource_ops_run" not in {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name IN ('action_attempts', 'resource_incarnations', "
            "'resource_sequence_counters', 'action_attempt_endpoints', "
            "'action_attempt_transitions', 'action_attempt_prerequisites', "
            "'legacy_operation_quarantine')"
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_migration_validation_error_requires_readonly_v2_classification(
    tmp_path, monkeypatch
):
    path = tmp_path / "validation-error-classification.sqlite3"
    _make_v2_database(path)
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.service_action_v3_migration_test_harness._classify_database",
        lambda database_path: "indeterminate",
    )

    with pytest.raises(MigrationHarnessIndeterminate, match="did not reopen as a valid schema-v2 database"):
        migrate_disposable_v2_database(
            path,
            migration_timestamp_utc=MIGRATION_TIME,
            failpoint="after_archive_rename",
        )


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


def test_real_sqlite_busy_commit_reopens_as_unchanged_v2(tmp_path):
    path = tmp_path / "commit-busy-reader-lock.sqlite3"
    _make_v2_database(path)
    before = _snapshot_v2(path)

    with pytest.raises(MigrationHarnessNotCommitted, match="verified schema v2"):
        migrate_disposable_v2_database(
            path,
            migration_timestamp_utc=MIGRATION_TIME,
            failpoint="commit_busy_reader_lock",
        )

    assert _snapshot_v2(path) == before
    assert _classify_database(path) == "v2"


def test_real_sqlite_begin_immediate_writer_contention_leaves_v2_unchanged(tmp_path):
    path = tmp_path / "begin-immediate-busy-writer-lock.sqlite3"
    _make_v2_database(path)
    before = _snapshot_v2(path)

    with pytest.raises(MigrationHarnessError, match="source database was rolled back"):
        migrate_disposable_v2_database(
            path,
            migration_timestamp_utc=MIGRATION_TIME,
            failpoint="begin_immediate_busy_writer_lock",
        )

    assert _snapshot_v2(path) == before
    assert _classify_database(path) == "v2"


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


def test_classifier_accepts_only_complete_v2_or_v3_contracts(tmp_path):
    v2_path = tmp_path / "classify-valid-v2.sqlite3"
    _make_v2_database(v2_path)
    assert _classify_database(v2_path) == "v2"

    v3_path = tmp_path / "classify-valid-v3.sqlite3"
    _make_v2_database(v3_path)
    migrate_disposable_v2_database(
        v3_path, migration_timestamp_utc=MIGRATION_TIME
    )
    assert _classify_database(v3_path) == "v3"


@pytest.mark.parametrize(
    "case",
    [
        "unsupported-version",
        "v2-missing-table",
        "v3-missing-table",
        "v3-with-v2-marker",
        "v3-unexpected-table",
        "malformed-database",
    ],
)
def test_classifier_returns_indeterminate_for_mixed_or_corrupt_database(tmp_path, case):
    path = tmp_path / f"classify-{case}.sqlite3"
    if case == "malformed-database":
        path.write_bytes(b"not-a-sqlite-database")
        assert _classify_database(path) == "indeterminate"
        return

    _make_v2_database(path)
    if case.startswith("v3-"):
        migrate_disposable_v2_database(
            path, migration_timestamp_utc=MIGRATION_TIME
        )

    connection = sqlite3.connect(path)
    try:
        if case == "unsupported-version":
            connection.execute("PRAGMA user_version=99")
        elif case == "v2-missing-table":
            connection.execute("DROP TABLE resource_operations")
        elif case == "v3-missing-table":
            connection.execute("DROP TABLE action_attempts")
        elif case == "v3-with-v2-marker":
            connection.execute("PRAGMA user_version=2")
        elif case == "v3-unexpected-table":
            connection.execute("CREATE TABLE unexpected_migration_artifact (value TEXT)")
        connection.commit()
    finally:
        connection.close()

    assert _classify_database(path) == "indeterminate"


def test_ambiguous_commit_with_incomplete_schema_raises_indeterminate(tmp_path):
    path = tmp_path / "commit-ambiguity-indeterminate.sqlite3"
    _make_v2_database(path)

    with pytest.raises(MigrationHarnessIndeterminate):
        migrate_disposable_v2_database(
            path,
            migration_timestamp_utc=MIGRATION_TIME,
            failpoint="commit_error_indeterminate",
        )

    assert _classify_database(path) == "indeterminate"



@pytest.mark.parametrize(
    "migrated_from_v1", [False, True], ids=["fresh-v2", "v1-to-v2"]
)
def test_migration_preserves_retained_service_constraints_and_sequence_behavior(
    tmp_path, migrated_from_v1
):
    path = tmp_path / f"retained-constraints-{migrated_from_v1}.sqlite3"
    _make_v2_database(path, migrated_from_v1=migrated_from_v1)
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "UPDATE sqlite_sequence SET seq=91 WHERE name='transition_journal'"
        )
        connection.commit()
    finally:
        connection.close()

    migrate_disposable_v2_database(
        path, migration_timestamp_utc=MIGRATION_TIME
    )

    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        rejected_statements = (
            (
                """INSERT INTO idempotency
                   (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
                   VALUES ('idem-duplicate-run', ?, 'owner', 'run-rename',
                           '2026-12-19T00:00:00.000000Z')""",
                ("a" * 64,),
            ),
            (
                """INSERT INTO idempotency
                   (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
                   VALUES ('idem-orphan-run', ?, 'owner', 'missing-run',
                           '2026-12-19T00:00:00.000000Z')""",
                ("b" * 64,),
            ),
            (
                """INSERT INTO transition_journal
                   (run_id, from_state, to_state, from_version, to_version,
                    reason, timestamp_utc, failure_code)
                   VALUES ('missing-run', NULL, 'REQUESTED', NULL, 0,
                           'CREATE_RESERVED', '2026-12-19T00:00:00.000000Z', NULL)""",
                (),
            ),
            (
                """INSERT INTO store_metadata
                   (singleton_id, service_instance_id, created_at_utc)
                   VALUES (2, 'another-service', '2026-12-19T00:00:00.000000Z')""",
                (),
            ),
            (
                """INSERT INTO idempotency
                   (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
                   VALUES ('idem-rename', ?, 'owner', 'run-rename-2',
                           '2026-12-19T00:00:00.000000Z')""",
                ("c" * 64,),
            ),
        )
        for statement, parameters in rejected_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement, parameters)
            connection.rollback()

        cursor = connection.execute(
            """INSERT INTO transition_journal
               (run_id, from_state, to_state, from_version, to_version,
                reason, timestamp_utc, failure_code)
               VALUES ('run-rename', 'REQUESTED', 'PROVISIONING', 0, 1,
                       'PROVISIONING_STARTED', '2026-12-19T00:00:00.000000Z', NULL)"""
        )
        assert cursor.lastrowid == 92
        connection.commit()
        assert connection.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='transition_journal'"
        ).fetchone()[0] == 92
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


@pytest.mark.parametrize(
    "corruption",
    ["unknown-phase", "resource-type-mismatch", "foreign-key-violation"],
)
def test_migration_rejects_semantically_invalid_v2_source_without_mutation(
    tmp_path, corruption
):
    path = tmp_path / f"invalid-v2-source-{corruption}.sqlite3"
    _make_v2_database(path)
    connection = sqlite3.connect(path)
    try:
        if corruption == "unknown-phase":
            connection.execute(
                "UPDATE resource_operations SET phase='UNKNOWN_PHASE' "
                "WHERE operation_id='op-rename'"
            )
        elif corruption == "resource-type-mismatch":
            # Both values satisfy the SQL CHECK constraint; the v2 semantic
            # verifier must still reject the kind/resource-type mismatch.
            connection.execute(
                "UPDATE resource_operations SET resource_type='IPC_ENDPOINT' "
                "WHERE operation_id='op-rename'"
            )
        else:
            # Deliberately create a corrupt fixture with foreign-key enforcement
            # disabled on this fixture-building connection only.
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute(
                "UPDATE resource_operations SET run_id='missing-run' "
                "WHERE operation_id='op-rename'"
            )
        connection.commit()
    finally:
        connection.close()

    before = _snapshot_v2(path)
    with pytest.raises(MigrationHarnessIndeterminate):
        migrate_disposable_v2_database(
            path, migration_timestamp_utc=MIGRATION_TIME
        )

    # The harness must reject the source before applying any v3 DDL. Because
    # the fixture is already invalid, the correct outcome is indeterminate,
    # not a false claim that it is a valid, recoverable v2 database.
    assert _snapshot_v2(path) == before
    assert _classify_database(path) == "indeterminate"
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        names = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "resource_operations" in names
        assert "legacy_resource_operations_v2" not in names
        assert "legacy_operation_quarantine" not in names
    finally:
        connection.close()


def test_migration_preserves_terminal_failed_run_and_legacy_quarantine(tmp_path):
    path = tmp_path / "terminal-failed-run.sqlite3"
    _make_v2_database(path)
    connection = sqlite3.connect(path)
    try:
        timestamp = "2026-12-19T02:00:00.000000Z"
        failure_code = "SECURITY_GATE_UNVERIFIED"
        connection.execute(
            """INSERT INTO runs
               (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
                state, failure_code, state_version, created_at_utc, updated_at_utc,
                expires_at_utc, recovery_required)
               VALUES ('run-terminal-failed', 'owner-terminal', 'standard-v1', ?,
                       'FAILED', ?, 1, ?, ?, NULL, 1)""",
            ("9" * 64, failure_code, timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO idempotency
               (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
               VALUES ('idem-terminal-failed', ?, 'owner-terminal',
                       'run-terminal-failed', ?)""",
            ("8" * 64, timestamp),
        )
        connection.execute(
            """INSERT INTO transition_journal
               (run_id, from_state, to_state, from_version, to_version,
                reason, timestamp_utc, failure_code)
               VALUES ('run-terminal-failed', NULL, 'REQUESTED', NULL, 0,
                       'CREATE_RESERVED', ?, NULL)""",
            (timestamp,),
        )
        connection.execute(
            """INSERT INTO transition_journal
               (run_id, from_state, to_state, from_version, to_version,
                reason, timestamp_utc, failure_code)
               VALUES ('run-terminal-failed', 'REQUESTED', 'FAILED', 0, 1,
                       'FAILURE_RECORDED', ?, ?)""",
            (timestamp, failure_code),
        )
        connection.execute(
            """INSERT INTO resource_operations
               (operation_id, run_id, kind, resource_key, resource_type,
                correlation_id, phase, attempt_count, created_at_utc,
                updated_at_utc, result_code)
               VALUES ('op-terminal-failed', 'run-terminal-failed',
                       'CREATE_WORKSPACE', 'workspace-terminal-failed',
                       'WORKSPACE', 'corr-terminal-failed', 'AMBIGUOUS',
                       2, ?, ?, ?)""",
            (timestamp, timestamp, failure_code),
        )
        connection.commit()
    finally:
        connection.close()

    before = _snapshot_v2(path)
    result = migrate_disposable_v2_database(
        path, migration_timestamp_utc=MIGRATION_TIME
    )

    assert result.archived_operation_count == 4
    assert result.quarantine_record_count == 4
    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT * FROM runs WHERE run_id='run-terminal-failed'"
        ).fetchone() == next(
            row for row in before["runs"][0] if row[0] == "run-terminal-failed"
        )
        assert connection.execute(
            "SELECT * FROM idempotency WHERE idempotency_key='idem-terminal-failed'"
        ).fetchone() == next(
            row for row in before["idempotency"][0]
            if row[0] == "idem-terminal-failed"
        )
        assert connection.execute(
            "SELECT * FROM transition_journal WHERE run_id='run-terminal-failed' "
            "ORDER BY journal_id"
        ).fetchall() == [
            row for row in before["transition_journal"][0]
            if row[1] == "run-terminal-failed"
        ]
        assert connection.execute(
            "SELECT * FROM legacy_resource_operations_v2 "
            "WHERE operation_id='op-terminal-failed'"
        ).fetchone() == next(
            row for row in before["resource_operations"][0]
            if row[0] == "op-terminal-failed"
        )
        assert connection.execute(
            """SELECT operation_id, run_id, reason_code, disposition
               FROM legacy_operation_quarantine
               WHERE operation_id='op-terminal-failed'"""
        ).fetchone() == (
            "op-terminal-failed", "run-terminal-failed",
            "UNSEQUENCED_V2_HISTORY", "UNRESOLVED",
        )
        terminal_run = connection.execute(
            "SELECT state, failure_code, state_version, recovery_required "
            "FROM runs WHERE run_id='run-terminal-failed'"
        ).fetchone()
        assert terminal_run == ("FAILED", "SECURITY_GATE_UNVERIFIED", 1, 1)
    finally:
        connection.close()

    assert _classify_database(path) == "v3"
    SQLiteProductionActionSchemaV3(path)

    # Exercise the actual v3 lifecycle read model against the quarantine rows
    # emitted by the migration harness, not a separately hand-built v3 fixture.
    store = SQLiteProductionActionV3Store(path)
    verifier = SQLiteProductionActionV3Verifier(path)
    reviewer = SQLiteProductionV3LifecycleReviewer(store, verifier)
    assessment = reviewer.assess_run("run-terminal-failed")
    assert assessment.run_state is RunState.FAILED
    assert assessment.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert assessment.unresolved_legacy_operation_ids == ("op-terminal-failed",)
    assert assessment.journal_complete is False
    assert assessment.requires_operator_review is True

def test_harness_refuses_database_outside_system_temp_directory():
    path = Path.cwd() / "outside-migration-harness.sqlite3"
    with pytest.raises(ValueError, match="temporary directory"):
        migrate_disposable_v2_database(
            path, migration_timestamp_utc=MIGRATION_TIME,
        )


def test_migration_materializes_exact_policy_obligations_for_every_archived_row(tmp_path):
    import json

    from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_policy import (
        build_legacy_quarantine_obligations,
    )

    path = tmp_path / "obligation-materialization.sqlite3"
    _make_v2_database(path)
    migrate_disposable_v2_database(path, migration_timestamp_utc=MIGRATION_TIME)

    connection = sqlite3.connect(path)
    try:
        archives = connection.execute(
            """SELECT operation_id, run_id, kind, resource_type, resource_key, phase
               FROM legacy_resource_operations_v2 ORDER BY operation_id"""
        ).fetchall()
        observed = connection.execute(
            """SELECT obligation_id, operation_id, run_id, obligation_kind,
                      resource_type, resource_key, policy_version, blocks_lifecycle,
                      resolution_scope, allowed_evidence_classes_json
               FROM legacy_quarantine_obligations
               ORDER BY operation_id, obligation_kind"""
        ).fetchall()
        expected = []
        for operation_id, run_id, kind, resource_type, resource_key, phase in archives:
            for item in build_legacy_quarantine_obligations(
                operation_id=operation_id,
                run_id=run_id,
                operation_kind=kind,
                resource_type=resource_type,
                resource_key=resource_key,
                quarantine_reason_code="UNSEQUENCED_V2_HISTORY",
                legacy_phase=phase,
            ):
                expected.append((
                    item.obligation_id, item.operation_id, item.run_id,
                    item.obligation_kind, item.resource_type, item.resource_key,
                    item.policy_version, int(item.blocks_lifecycle),
                    item.resolution_scope,
                    json.dumps(item.allowed_evidence_classes, separators=(",", ":")),
                ))
        assert observed == sorted(expected, key=lambda row: (row[1], row[3]))
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_quarantine_reconciliation_events"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_quarantine_obligations WHERE blocks_lifecycle=0"
        ).fetchone()[0] == len(archives)
    finally:
        connection.close()


def test_unsupported_legacy_resource_type_aborts_migration_and_preserves_v2(tmp_path):
    path = tmp_path / "unsupported-sid.sqlite3"
    _make_v2_database(path)
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "UPDATE resource_operations SET resource_type='APPCONTAINER_SID' "
            "WHERE operation_id='op-rename'"
        )
        connection.commit()
    finally:
        connection.close()

    before = _snapshot_v2(path)
    with pytest.raises(MigrationHarnessError):
        migrate_disposable_v2_database(path, migration_timestamp_utc=MIGRATION_TIME)

    # The source remains byte-for-byte unchanged and retains the v2 marker,
    # but the v2 semantic verifier correctly refuses to classify the
    # unsupported APPCONTAINER_SID row as a valid v2 recovery source.
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
    finally:
        connection.close()
    assert _snapshot_v2(path) == before
