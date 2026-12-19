from __future__ import annotations

import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind, ResourceEndpoint, ResourceType,
)
from _legacy_quarantine_test_support import insert_policy_v1_obligations

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store, SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_startup_review import (
    StartupRunStatus, review_v3_startup_recovery,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_evidence_review import (
    LegacyEndpointEvidenceStatus,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_evidence_review import (
    EndpointEvidenceReviewStatus,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_recovery import (
    LegacyRecoveryStatus,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


NOW = "2026-12-17T00:00:00Z"


def _database(tmp_path, *, recovery_required=0):
    path = tmp_path / "startup-review-v3.db"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-startup-test', '2026-12-16T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-startup', 'owner', 'standard-v1', ?, ?, NULL,
                   0, ?, ?, NULL, ?)""",
        (
            "a" * 64, RunState.REQUESTED.value,
            "2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z",
            recovery_required,
        ),
    )
    connection.commit()
    connection.close()
    return path


def _store_verifier(path):
    return SQLiteProductionActionV3Store(path), SQLiteProductionActionV3Verifier(path)


def _create_unresolved_action(store):
    return store.create_intent(ActionIntentRequest(
        operation_id="v3-pending-1",
        run_id="run-startup",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-startup", "workspace-v3", ResourceType.WORKSPACE,
        ),
        correlation_id="corr-v3-pending-1",
    ))


def _seed_legacy(path, *, quarantine=False):
    connection = sqlite3.connect(path)
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-pending-1', 'run-startup', 'CREATE_WORKSPACE',
                   'workspace-v2', 'WORKSPACE', 'legacy-corr-1',
                   'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    if quarantine:
        connection.execute(
            """INSERT INTO legacy_operation_quarantine
               (operation_id, run_id, reason_code, disposition, created_at_utc)
               VALUES ('legacy-pending-1', 'run-startup',
                       'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', ?)""",
            ("2026-12-16T00:00:00Z",),
        )
        insert_policy_v1_obligations(
            connection, operation_id="legacy-pending-1", run_id="run-startup",
            operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
            resource_key="workspace-v2", legacy_phase="INTENT_RECORDED",
        )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()


def test_startup_review_composes_v3_and_quarantined_archived_v2_without_merging_records(tmp_path):
    path = _database(tmp_path)
    store, verifier = _store_verifier(path)
    attempt = _create_unresolved_action(store)
    _seed_legacy(path, quarantine=True)
    v3_calls = []
    legacy_calls = []

    report = review_v3_startup_recovery(
        store, verifier, now_utc=NOW,
        v3_evidence_provider=lambda action, endpoint: (
            v3_calls.append((action.operation_id, endpoint.endpoint.resource_key)) or None
        ),
        legacy_evidence_provider=lambda operation: (
            legacy_calls.append(operation.operation_id) or None
        ),
    )

    assert report.service_instance_id == "service-startup-test"
    assert report.journal_valid
    assert report.unresolved_run_ids == ("run-startup",)
    assert len(report.run_reviews) == 1
    item = report.run_reviews[0]
    assert item.status is StartupRunStatus.LEGACY_QUARANTINE_PRESENT
    assert [row.operation_id for row in item.recovery.recovery_assessment.unresolved_action_attempts] == [
        attempt.operation_id
    ]
    assert item.legacy_recovery.status is LegacyRecoveryStatus.LEGACY_QUARANTINE_PRESENT
    assert item.legacy_evidence_suppressed_by_quarantine
    assert item.legacy_evidence is None
    assert item.recovery.endpoint_assessments[0].status is (
        EndpointEvidenceReviewStatus.EVIDENCE_NOT_AVAILABLE
    )
    assert v3_calls == [("v3-pending-1", "workspace-v3")]
    assert legacy_calls == []


def test_unresolved_legacy_quarantine_suppresses_archived_evidence_provider(tmp_path):
    path = _database(tmp_path)
    store, verifier = _store_verifier(path)
    _seed_legacy(path, quarantine=True)
    calls = []

    report = review_v3_startup_recovery(
        store, verifier, now_utc=NOW,
        legacy_evidence_provider=lambda operation: calls.append(operation.operation_id),
    )

    item = report.run_reviews[0]
    assert item.status is StartupRunStatus.LEGACY_QUARANTINE_PRESENT
    assert item.legacy_recovery.status is LegacyRecoveryStatus.LEGACY_QUARANTINE_PRESENT
    assert item.legacy_evidence_suppressed_by_quarantine
    assert item.legacy_evidence is None
    assert calls == []


def test_recovery_flag_alone_remains_operator_review_candidate(tmp_path):
    path = _database(tmp_path, recovery_required=1)
    store, verifier = _store_verifier(path)

    report = review_v3_startup_recovery(store, verifier, now_utc=NOW)

    assert len(report.run_reviews) == 1
    assert report.run_reviews[0].status is StartupRunStatus.RECOVERY_FLAG_REQUIRES_REVIEW
    assert report.requires_operator_review


def test_invalid_v3_journal_skips_both_evidence_providers(tmp_path):
    path = _database(tmp_path)
    store, verifier = _store_verifier(path)
    _create_unresolved_action(store)
    connection = sqlite3.connect(path)
    connection.execute(
        """UPDATE action_attempts SET phase='CONFIRMED', phase_version=1
           WHERE operation_id='v3-pending-1'"""
    )
    connection.commit()
    connection.close()
    calls = []

    report = review_v3_startup_recovery(
        store, verifier, now_utc=NOW,
        v3_evidence_provider=lambda *args: calls.append("v3"),
        legacy_evidence_provider=lambda *args: calls.append("legacy"),
    )

    assert not report.journal_valid
    assert report.run_reviews == ()
    assert report.requires_operator_review
    assert calls == []


def test_startup_review_keeps_one_snapshot_when_writer_commits_after_verification(
    tmp_path, monkeypatch
):
    path = _database(tmp_path, recovery_required=1)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.close()
    store, verifier = _store_verifier(path)
    original_verify = verifier.verify_connection

    def verify_then_commit_writer(read_connection):
        result = original_verify(read_connection)
        writer = SQLiteProductionActionV3Store(path)
        _create_unresolved_action(writer)
        return result

    monkeypatch.setattr(verifier, "verify_connection", verify_then_commit_writer)

    first = review_v3_startup_recovery(store, verifier, now_utc=NOW)

    # Candidate enumeration and attempt reads belong to the same snapshot.
    assert first.journal_valid
    assert first.run_reviews[0].recovery.recovery_assessment.unresolved_action_attempts == ()
    assert first.run_reviews[0].status is StartupRunStatus.RECOVERY_FLAG_REQUIRES_REVIEW

    monkeypatch.setattr(verifier, "verify_connection", original_verify)
    second = review_v3_startup_recovery(store, verifier, now_utc=NOW)
    assert [
        item.operation_id
        for item in second.run_reviews[0].recovery.recovery_assessment.unresolved_action_attempts
    ] == ["v3-pending-1"]
