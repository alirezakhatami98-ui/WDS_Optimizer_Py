from __future__ import annotations

import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind, ActionPhase, ResourceEndpoint, ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
    SQLiteProductionV3LifecycleReviewer,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store, SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


def _database(tmp_path):
    path = tmp_path / "lifecycle-v3.db"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-lifecycle-test', '2026-12-16T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-life', 'owner', 'standard-v1', ?, ?, NULL, 0, ?, ?, NULL, 1)""",
        ("a" * 64, RunState.REQUESTED.value,
         "2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.commit()
    connection.close()
    return path


def _reviewer(path):
    store = SQLiteProductionActionV3Store(path)
    verifier = SQLiteProductionActionV3Verifier(path)
    return store, SQLiteProductionV3LifecycleReviewer(store, verifier)


def _create_workspace(store, operation_id="create-ws"):
    return store.create_intent(ActionIntentRequest(
        operation_id=operation_id,
        run_id="run-life",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint("run-life", "workspace-1", ResourceType.WORKSPACE),
        correlation_id=f"corr-{operation_id}",
    ))


def _confirm(store, attempt):
    applied = store.transition_phase(
        attempt.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.APPLIED_UNCONFIRMED,
    )
    return store.transition_phase(
        applied.operation_id,
        expected_phase=ActionPhase.APPLIED_UNCONFIRMED,
        expected_version=1,
        target_phase=ActionPhase.CONFIRMED,
    )


def test_lifecycle_requires_confirmed_closure_for_materialized_workspace(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _confirm(store, _create_workspace(store))

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert result.unresolved_action_operation_ids == ()
    assert result.unclosed_resources[0].resource_key == "workspace-1"
    assert result.unclosed_resources[0].confirmed_create_operation_ids == ("create-ws",)


def test_lifecycle_accepts_exact_confirmed_workspace_closure(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    created = _confirm(store, _create_workspace(store))
    release = store.create_intent(ActionIntentRequest(
        operation_id="release-ws",
        run_id="run-life",
        kind=ActionKind.RELEASE_WORKSPACE,
        primary=ResourceEndpoint("run-life", "workspace-1", ResourceType.WORKSPACE),
        correlation_id="corr-release-ws",
        prerequisite_operation_ids=(created.operation_id,),
    ))
    _confirm(store, release)

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert result.unclosed_resources == ()


def test_lifecycle_does_not_require_closure_when_all_create_attempts_confirm_no_effect(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    attempt = _create_workspace(store)
    store.transition_phase(
        attempt.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.NO_EFFECT_CONFIRMED,
    )

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert result.unclosed_resources == ()


def test_lifecycle_reports_unresolved_attempt_separately_from_resource_closure(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _create_workspace(store)

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.ACTION_ATTEMPTS_UNRESOLVED
    assert result.unresolved_action_operation_ids == ("create-ws",)
    # It is not classified as materialized until a Create attempt is CONFIRMED.
    assert result.unclosed_resources == ()


def test_lifecycle_keeps_legacy_quarantine_as_an_independent_blocker(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-life', 'run-life', 'CREATE_WORKSPACE', 'old-ws',
                   'WORKSPACE', 'old-corr', 'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-life', 'run-life', 'UNSEQUENCED_V2_HISTORY',
                   'UNRESOLVED', '2026-12-16T00:00:00Z')"""
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()
    _, reviewer = _reviewer(path)

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert result.unresolved_legacy_operation_ids == ("legacy-life",)
