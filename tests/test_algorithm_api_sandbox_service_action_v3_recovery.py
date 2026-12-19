from __future__ import annotations

import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceEndpoint,
    ResourceType,
)
from _legacy_quarantine_test_support import insert_policy_v1_obligations

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_recovery import (
    RecoveryAssessmentError,
    RecoveryAssessmentStatus,
    SQLiteProductionV3RecoveryReviewer,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


def _database(tmp_path):
    path = tmp_path / "recovery-v3.db"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-test', '2026-12-15T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-1', 'owner-1', 'standard-v1', ?, ?, NULL, 0, ?, ?, NULL, 1)""",
        ("a" * 64, RunState.REQUESTED.value,
         "2026-12-15T00:00:00Z", "2026-12-15T00:00:00Z"),
    )
    connection.commit()
    connection.close()
    return path


def _reviewer(path):
    store = SQLiteProductionActionV3Store(path)
    verifier = SQLiteProductionActionV3Verifier(path)
    return store, SQLiteProductionV3RecoveryReviewer(store, verifier)


def _intent(store):
    return store.create_intent(
        ActionIntentRequest(
            operation_id="op-1",
            run_id="run-1",
            kind=ActionKind.CREATE_WORKSPACE,
            primary=ResourceEndpoint("run-1", "workspace-1", ResourceType.WORKSPACE),
            correlation_id="corr-1",
        )
    )


def test_recovery_reviewer_reports_no_unresolved_records_without_claiming_native_safety(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    intent = _intent(store)
    store.transition_phase(
        intent.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.NO_EFFECT_CONFIRMED,
    )

    result = reviewer.assess_run("run-1")

    assert result.status is RecoveryAssessmentStatus.NO_UNRESOLVED_RECORDS
    assert result.service_instance_id == 'service-test'
    assert result.journal_valid
    assert result.unresolved_action_attempts == ()
    assert result.unresolved_legacy_quarantine == ()
    assert result.requires_operator_review is False


def test_recovery_reviewer_classifies_unresolved_v3_action_attempt_separately(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _intent(store)

    result = reviewer.assess_run("run-1")

    assert result.status is RecoveryAssessmentStatus.ACTION_ATTEMPTS_REQUIRE_REVIEW
    assert [item.operation_id for item in result.unresolved_action_attempts] == ["op-1"]
    assert result.unresolved_legacy_quarantine == ()
    assert result.requires_operator_review


def test_recovery_reviewer_classifies_legacy_quarantine_without_merging_it_into_v3(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-1', 'run-1', 'CREATE_WORKSPACE', 'old-ws',
                   'WORKSPACE', 'old-corr', 'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-15T00:00:00Z", "2026-12-15T00:00:00Z"),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-1', 'run-1', 'UNSEQUENCED_V2_HISTORY',
                   'UNRESOLVED', '2026-12-15T00:00:00Z')"""
    )
    insert_policy_v1_obligations(
        connection, operation_id="legacy-1", run_id="run-1",
        operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
        resource_key="old-ws", legacy_phase="INTENT_RECORDED",
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()
    store, reviewer = _reviewer(path)

    result = reviewer.assess_run("run-1")

    assert result.status is RecoveryAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert result.unresolved_action_attempts == ()
    assert [item.operation_id for item in result.unresolved_legacy_quarantine] == ["legacy-1"]


def test_recovery_reviewer_fails_closed_on_invalid_journal_and_unknown_run(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _intent(store)
    connection = sqlite3.connect(path)
    connection.execute(
        """UPDATE action_attempts SET phase='CONFIRMED', phase_version=1
           WHERE operation_id='op-1'"""
    )
    connection.commit()
    connection.close()

    result = reviewer.assess_run("run-1")
    assert result.status is RecoveryAssessmentStatus.JOURNAL_INVALID
    assert not result.journal_valid
    assert "SNAPSHOT_EVENT_MISMATCH" in result.verification_issue_codes

    with pytest.raises(RecoveryAssessmentError, match="persisted Service Run"):
        reviewer.assess_run("missing-run")



def test_recovery_reviewer_uses_one_snapshot_when_writer_commits_after_verification(
    tmp_path, monkeypatch
):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.close()
    store, reviewer = _reviewer(path)
    verifier = reviewer._verifier
    original_verify = verifier.verify_connection

    def verify_then_commit_writer(read_connection):
        report = original_verify(read_connection)
        writer = SQLiteProductionActionV3Store(path)
        writer.create_intent(
            ActionIntentRequest(
                operation_id="op-concurrent",
                run_id="run-1",
                kind=ActionKind.CREATE_WORKSPACE,
                primary=ResourceEndpoint(
                    "run-1", "workspace-concurrent", ResourceType.WORKSPACE
                ),
                correlation_id="corr-concurrent",
            )
        )
        return report

    monkeypatch.setattr(verifier, "verify_connection", verify_then_commit_writer)

    first = reviewer.assess_run("run-1")

    # The writer committed after the verifier read, but the reviewer must keep
    # classifying the original snapshot rather than mixing in the new action.
    assert first.status is RecoveryAssessmentStatus.NO_UNRESOLVED_RECORDS
    assert first.unresolved_action_attempts == ()

    monkeypatch.setattr(verifier, "verify_connection", original_verify)
    second = reviewer.assess_run("run-1")
    assert second.status is RecoveryAssessmentStatus.ACTION_ATTEMPTS_REQUIRE_REVIEW
    assert [item.operation_id for item in second.unresolved_action_attempts] == [
        "op-concurrent"
    ]


def test_recovery_reviewer_requires_store_and_verifier_for_same_database(tmp_path):
    first_dir = tmp_path / "first"
    first_dir.mkdir()
    first = _database(first_dir)
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second = _database(second_dir)
    store = SQLiteProductionActionV3Store(first)
    verifier = SQLiteProductionActionV3Verifier(second)

    with pytest.raises(ValueError, match="same database"):
        SQLiteProductionV3RecoveryReviewer(store, verifier)
