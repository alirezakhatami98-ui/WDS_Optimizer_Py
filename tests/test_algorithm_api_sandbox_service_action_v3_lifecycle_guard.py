from __future__ import annotations

import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind, ActionPhase, ResourceEndpoint, ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle_guard import (
    SQLiteProductionV3RunLifecycleController,
    V3LifecycleGuardError,
    V3LifecycleTransitionConflict,
)
from _legacy_quarantine_test_support import insert_policy_v1_obligations

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store, SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState
from wds_optimizer.algorithm_api.sandbox.service_state_store import TransitionReason


def _database(tmp_path):
    path = tmp_path / "lifecycle-guard-v3.db"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-guard-test', '2026-12-16T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-guard', 'owner', 'standard-v1', ?, ?, NULL, 3, ?, ?, NULL, 1)""",
        ("c" * 64, RunState.CLEANUP_PENDING.value,
         "2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.commit()
    connection.close()
    return path


def _controller(path, *, busy_timeout_ms=5000):
    store = SQLiteProductionActionV3Store(path, busy_timeout_ms=busy_timeout_ms)
    verifier = SQLiteProductionActionV3Verifier(path)
    return store, SQLiteProductionV3RunLifecycleController(store, verifier)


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


def _materialize_workspace(store):
    created = store.create_intent(ActionIntentRequest(
        operation_id="create-guard-ws",
        run_id="run-guard",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint("run-guard", "guard-ws", ResourceType.WORKSPACE),
        correlation_id="corr-create-guard-ws",
    ))
    return _confirm(store, created)


def _close_workspace(store, created):
    release = store.create_intent(ActionIntentRequest(
        operation_id="release-guard-ws",
        run_id="run-guard",
        kind=ActionKind.RELEASE_WORKSPACE,
        primary=ResourceEndpoint("run-guard", "guard-ws", ResourceType.WORKSPACE),
        correlation_id="corr-release-guard-ws",
        prerequisite_operation_ids=(created.operation_id,),
    ))
    return _confirm(store, release)


def _set_failed(path):
    connection = sqlite3.connect(path)
    connection.execute(
        """UPDATE runs SET state=?, failure_code=?, state_version=4,
           recovery_required=1 WHERE run_id='run-guard'""",
        (RunState.FAILED.value, "CLEANUP_INCOMPLETE"),
    )
    connection.commit()
    connection.close()


def _run_snapshot(path):
    connection = sqlite3.connect(path)
    try:
        run = connection.execute(
            """SELECT state, failure_code, state_version, recovery_required
               FROM runs WHERE run_id='run-guard'"""
        ).fetchone()
        journal = connection.execute(
            """SELECT COUNT(*) FROM transition_journal
               WHERE run_id='run-guard'"""
        ).fetchone()[0]
        return run, journal
    finally:
        connection.close()


def test_release_run_requires_all_materialized_resources_closed(tmp_path):
    path = _database(tmp_path)
    store, controller = _controller(path)
    _materialize_workspace(store)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError) as error:
        controller.release_run(
            "run-guard", expected_version=3,
            reason=TransitionReason.CLEANUP_CONFIRMED,
            now_utc="2026-12-16T01:00:00Z",
        )

    assert error.value.assessment is not None
    assert error.value.assessment.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert _run_snapshot(path) == before


def test_release_run_atomically_updates_state_and_transition_journal(tmp_path):
    path = _database(tmp_path)
    store, controller = _controller(path)
    created = _materialize_workspace(store)
    _close_workspace(store, created)

    result = controller.release_run(
        "run-guard", expected_version=3,
        reason=TransitionReason.CLEANUP_CONFIRMED,
        now_utc="2026-12-16T01:00:00Z",
    )

    assert result.state is RunState.RELEASED
    assert result.state_version == 4
    assert result.recovery_required is False
    run, journal_count = _run_snapshot(path)
    assert run == (RunState.RELEASED.value, None, 4, 0)
    assert journal_count == 1


def test_failed_cleanup_uses_same_resource_closure_guard_and_rolls_back(tmp_path):
    path = _database(tmp_path)
    store, controller = _controller(path)
    _materialize_workspace(store)
    _set_failed(path)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError) as error:
        controller.mark_failed_cleanup_complete(
            "run-guard", now_utc="2026-12-16T01:00:00Z"
        )

    assert error.value.assessment is not None
    assert error.value.assessment.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert _run_snapshot(path) == before


def test_failed_cleanup_preserves_failed_terminal_state_after_closure(tmp_path):
    path = _database(tmp_path)
    store, controller = _controller(path)
    created = _materialize_workspace(store)
    _close_workspace(store, created)
    _set_failed(path)

    result = controller.mark_failed_cleanup_complete(
        "run-guard", now_utc="2026-12-16T01:00:00Z"
    )

    assert result.state is RunState.FAILED
    assert result.failure_code == "CLEANUP_INCOMPLETE"
    assert result.state_version == 4
    assert result.recovery_required is False
    assert _run_snapshot(path)[1] == 0


def test_release_rejects_stale_run_version_without_writing_journal(tmp_path):
    path = _database(tmp_path)
    _, controller = _controller(path)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError, match="state/version"):
        controller.release_run(
            "run-guard", expected_version=2,
            reason=TransitionReason.CLEANUP_CONFIRMED,
            now_utc="2026-12-16T01:00:00Z",
        )

    assert _run_snapshot(path) == before


def test_release_holds_write_reservation_across_assessment_and_terminalization(
    tmp_path, monkeypatch
):
    path = _database(tmp_path)
    store = SQLiteProductionActionV3Store(path, busy_timeout_ms=5000)
    verifier = SQLiteProductionActionV3Verifier(path)
    controller = SQLiteProductionV3RunLifecycleController(store, verifier)
    original_verify = verifier.verify_connection
    competing_writer_results = []

    def verify_while_competing_writer_attempts(connection):
        competing = sqlite3.connect(path, timeout=0.05, isolation_level=None)
        try:
            competing.execute("PRAGMA busy_timeout = 50")
            try:
                competing.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                competing_writer_results.append(str(exc))
            else:
                competing.rollback()
                pytest.fail("A competing writer acquired the database during lifecycle assessment.")
        finally:
            competing.close()
        return original_verify(connection)

    monkeypatch.setattr(verifier, "verify_connection", verify_while_competing_writer_attempts)

    result = controller.release_run(
        "run-guard",
        expected_version=3,
        reason=TransitionReason.CLEANUP_CONFIRMED,
        now_utc="2026-12-16T01:00:00Z",
    )

    assert result.state is RunState.RELEASED
    assert len(competing_writer_results) == 1
    assert "locked" in competing_writer_results[0].lower()
    assert _run_snapshot(path)[0] == (RunState.RELEASED.value, None, 4, 0)


def test_release_is_blocked_by_unresolved_action_attempt(tmp_path):
    path = _database(tmp_path)
    store, controller = _controller(path)
    pending = store.create_intent(ActionIntentRequest(
        operation_id="pending-guard-ws",
        run_id="run-guard",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint("run-guard", "pending-ws", ResourceType.WORKSPACE),
        correlation_id="corr-pending-guard-ws",
    ))
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError) as error:
        controller.release_run(
            "run-guard",
            expected_version=3,
            reason=TransitionReason.CLEANUP_CONFIRMED,
            now_utc="2026-12-16T01:00:00Z",
        )

    assert error.value.assessment is not None
    assert error.value.assessment.status is LifecycleAssessmentStatus.ACTION_ATTEMPTS_UNRESOLVED
    assert error.value.assessment.unresolved_action_operation_ids == (pending.operation_id,)
    assert _run_snapshot(path) == before


def test_release_is_blocked_by_unresolved_legacy_quarantine(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-guard', 'run-guard', 'CREATE_WORKSPACE', 'old-ws',
                   'WORKSPACE', 'old-corr', 'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-guard', 'run-guard', 'UNSEQUENCED_V2_HISTORY',
                   'UNRESOLVED', '2026-12-16T00:00:00Z')"""
    )
    insert_policy_v1_obligations(
        connection, operation_id="legacy-guard", run_id="run-guard",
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
    _, controller = _controller(path)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError) as error:
        controller.release_run(
            "run-guard",
            expected_version=3,
            reason=TransitionReason.CLEANUP_CONFIRMED,
            now_utc="2026-12-16T01:00:00Z",
        )

    assert error.value.assessment is not None
    assert error.value.assessment.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert error.value.assessment.unresolved_legacy_operation_ids == ("legacy-guard",)
    assert _run_snapshot(path) == before



def test_failed_cleanup_is_blocked_by_unresolved_action_attempt(tmp_path):
    path = _database(tmp_path)
    store, controller = _controller(path)
    pending = store.create_intent(ActionIntentRequest(
        operation_id="pending-failed-cleanup-ws",
        run_id="run-guard",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-guard", "pending-failed-cleanup-ws", ResourceType.WORKSPACE
        ),
        correlation_id="corr-pending-failed-cleanup-ws",
    ))
    _set_failed(path)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError) as error:
        controller.mark_failed_cleanup_complete(
            "run-guard", now_utc="2026-12-16T01:00:00Z"
        )

    assert error.value.assessment is not None
    assert error.value.assessment.status is LifecycleAssessmentStatus.ACTION_ATTEMPTS_UNRESOLVED
    assert error.value.assessment.unresolved_action_operation_ids == (pending.operation_id,)
    assert _run_snapshot(path) == before


def test_failed_cleanup_is_blocked_by_unresolved_legacy_quarantine(tmp_path):
    path = _database(tmp_path)
    _set_failed(path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-failed-cleanup', 'run-guard', 'CREATE_WORKSPACE',
                   'old-failed-ws', 'WORKSPACE', 'old-failed-corr',
                   'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-failed-cleanup', 'run-guard',
                   'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED',
                   '2026-12-16T00:00:00Z')"""
    )
    insert_policy_v1_obligations(
        connection, operation_id="legacy-failed-cleanup", run_id="run-guard",
        operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
        resource_key="old-failed-ws", legacy_phase="INTENT_RECORDED",
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()
    _, controller = _controller(path)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError) as error:
        controller.mark_failed_cleanup_complete(
            "run-guard", now_utc="2026-12-16T01:00:00Z"
        )

    assert error.value.assessment is not None
    assert error.value.assessment.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert error.value.assessment.unresolved_legacy_operation_ids == (
        "legacy-failed-cleanup",
    )
    assert _run_snapshot(path) == before


def test_failed_cleanup_repeated_call_is_rejected_without_mutation(tmp_path):
    path = _database(tmp_path)
    _set_failed(path)
    _, controller = _controller(path)

    first = controller.mark_failed_cleanup_complete(
        "run-guard", now_utc="2026-12-16T01:00:00Z"
    )
    after_first = _run_snapshot(path)

    with pytest.raises(V3LifecycleTransitionConflict, match="already completed"):
        controller.mark_failed_cleanup_complete(
            "run-guard", now_utc="2026-12-16T01:01:00Z"
        )

    assert first.state is RunState.FAILED
    assert first.recovery_required is False
    assert _run_snapshot(path) == after_first


def test_failed_cleanup_rejects_non_failed_run_without_mutation(tmp_path):
    path = _database(tmp_path)
    _, controller = _controller(path)
    before = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError, match="Only a FAILED Run"):
        controller.mark_failed_cleanup_complete(
            "run-guard", now_utc="2026-12-16T01:00:00Z"
        )

    assert _run_snapshot(path) == before


def test_lifecycle_guards_reject_invalid_utc_timestamps_before_writing(tmp_path):
    path = _database(tmp_path)
    _, controller = _controller(path)
    before = _run_snapshot(path)

    with pytest.raises(ValueError, match="ISO-8601 UTC timestamp"):
        controller.release_run(
            "run-guard",
            expected_version=3,
            reason=TransitionReason.CLEANUP_CONFIRMED,
            now_utc="2026-12-16T01:00:00",
        )

    assert _run_snapshot(path) == before

    _set_failed(path)
    before_failed = _run_snapshot(path)
    with pytest.raises(ValueError, match="ISO-8601 UTC timestamp"):
        controller.mark_failed_cleanup_complete(
            "run-guard", now_utc="not-a-timestamp"
        )
    assert _run_snapshot(path) == before_failed



def test_release_repeated_call_is_rejected_without_duplicate_journal_entry(tmp_path):
    path = _database(tmp_path)
    _, controller = _controller(path)

    first = controller.release_run(
        "run-guard",
        expected_version=3,
        reason=TransitionReason.CLEANUP_CONFIRMED,
        now_utc="2026-12-16T01:00:00Z",
    )
    after_first = _run_snapshot(path)

    with pytest.raises(V3LifecycleGuardError, match="Only a CLEANUP_PENDING Run"):
        controller.release_run(
            "run-guard",
            expected_version=4,
            reason=TransitionReason.CLEANUP_CONFIRMED,
            now_utc="2026-12-16T01:01:00Z",
        )

    assert first.state is RunState.RELEASED
    assert _run_snapshot(path) == after_first
