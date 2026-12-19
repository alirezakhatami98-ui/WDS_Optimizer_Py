from __future__ import annotations

import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind, ResourceEndpoint, ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_recovery import (
    LegacyRecoveryStatus,
    review_v3_archived_legacy_recovery,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import ActionV3StoreError
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    NativeObservation, RecoveryDecision, ResourceOperationPhase,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


def _database(tmp_path):
    path = tmp_path / "legacy-recovery-v3.db"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-test-1', '2026-12-15T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-test-1', 'owner-test-1', 'standard-v1', ?, ?, NULL,
                   0, ?, ?, NULL, 1)""",
        (
            "a" * 64, RunState.REQUESTED.value,
            "2026-12-15T00:00:00Z", "2026-12-15T00:00:00Z",
        ),
    )
    connection.commit()
    connection.close()
    return path


def _seed_archive(path, *, phase="INTENT_RECORDED", disposition=None):
    connection = sqlite3.connect(path)
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-op-1', 'run-test-1', 'CREATE_WORKSPACE',
                   'legacy-workspace', 'WORKSPACE', 'legacy-correlation',
                   ?, 1, ?, ?, NULL)""",
        (
            phase, "2026-12-15T00:00:00Z", "2026-12-15T00:00:00Z",
        ),
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    if disposition is not None:
        connection.execute(
            """INSERT INTO legacy_operation_quarantine
               (operation_id, run_id, reason_code, disposition, created_at_utc)
               VALUES ('legacy-op-1', 'run-test-1', 'UNSEQUENCED_V2_HISTORY',
                       ?, '2026-12-15T00:00:00Z')""",
            (disposition,),
        )
    connection.commit()
    connection.close()


def _snapshot(path):
    connection = sqlite3.connect(path)
    try:
        return (
            connection.execute("SELECT COUNT(*) FROM legacy_resource_operations_v2").fetchone()[0],
            connection.execute("SELECT COUNT(*) FROM legacy_operation_quarantine").fetchone()[0],
            connection.execute("SELECT state, recovery_required FROM runs").fetchone(),
        )
    finally:
        connection.close()


def test_v3_action_only_candidate_is_not_misclassified_as_archived_v2_work(tmp_path):
    path = _database(tmp_path)
    store = SQLiteProductionActionV3Store(path)
    store.create_intent(ActionIntentRequest(
        operation_id="v3-action-1",
        run_id="run-test-1",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-test-1", "v3-workspace", ResourceType.WORKSPACE,
        ),
        correlation_id="v3-correlation-1",
    ))
    connection = sqlite3.connect(path)
    connection.execute("UPDATE runs SET recovery_required=0 WHERE run_id='run-test-1'")
    connection.commit()
    connection.close()

    assessments = review_v3_archived_legacy_recovery(store)

    assert len(assessments) == 1
    item = assessments[0]
    assert item.status is LegacyRecoveryStatus.NO_LEGACY_WORK
    assert item.archived_operation_count == 0
    assert item.pending_archived_operation_count == 0
    assert item.decision is None
    # The v3 attempt remains in its own journal and is not copied into this read model.
    assert len(store.list_action_attempts("run-test-1")) == 1


def test_unresolved_v3_quarantine_blocks_legacy_review_even_for_released_run(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path, disposition="UNRESOLVED")
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE runs SET state=?, recovery_required=0 WHERE run_id='run-test-1'",
        (RunState.RELEASED.value,),
    )
    connection.commit()
    connection.close()
    store = SQLiteProductionActionV3Store(path)

    item = review_v3_archived_legacy_recovery(store)[0]

    assert item.status is LegacyRecoveryStatus.LEGACY_QUARANTINE_PRESENT
    assert item.decision is RecoveryDecision.QUARANTINE
    assert item.pending_archived_operation_count == 1
    assert item.unresolved_quarantine[0].operation_id == "legacy-op-1"


def test_archived_v2_pending_operation_uses_supplied_observation(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path)
    store = SQLiteProductionActionV3Store(path)

    item = review_v3_archived_legacy_recovery(
        store,
        {"run-test-1": {"legacy-workspace": NativeObservation.OWNED_ACTIVE}},
    )[0]

    assert item.status is LegacyRecoveryStatus.LEGACY_OPERATIONS_PENDING
    assert item.archived_operation_count == 1
    assert item.pending_archived_operation_count == 1
    assert item.decision is RecoveryDecision.PRESERVE_ACTIVE


def test_missing_observation_for_archived_operation_fails_closed(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path)
    store = SQLiteProductionActionV3Store(path)

    item = review_v3_archived_legacy_recovery(store)[0]

    assert item.decision is RecoveryDecision.QUARANTINE
    assert "no authoritative observation" in item.reasons[0]


def test_released_archive_row_with_immutable_quarantine_seed_remains_blocked(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path, phase=ResourceOperationPhase.RELEASED_CONFIRMED.value,
                  disposition="UNRESOLVED")
    store = SQLiteProductionActionV3Store(path)

    item = review_v3_archived_legacy_recovery(store)[0]

    assert item.status is LegacyRecoveryStatus.LEGACY_QUARANTINE_PRESENT
    assert item.archived_operation_count == 1
    assert item.pending_archived_operation_count == 0
    assert len(item.unresolved_quarantine) == 1
    assert item.decision is RecoveryDecision.QUARANTINE


def test_unknown_run_or_resource_observations_are_rejected(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path)
    store = SQLiteProductionActionV3Store(path)

    with pytest.raises(ActionV3StoreError, match="not a recovery candidate"):
        review_v3_archived_legacy_recovery(store, {"another-run": {}})
    with pytest.raises(ActionV3StoreError, match="unknown archived resource key"):
        review_v3_archived_legacy_recovery(
            store,
            {"run-test-1": {"different-resource": NativeObservation.ABSENT_CONFIRMED}},
        )


def test_review_does_not_mutate_archive_quarantine_or_run_state(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path, disposition="UNRESOLVED")
    store = SQLiteProductionActionV3Store(path)
    before = _snapshot(path)

    review_v3_archived_legacy_recovery(store)

    assert _snapshot(path) == before



def test_snapshot_scoped_candidate_archive_and_quarantine_reads_require_active_transaction(tmp_path):
    path = _database(tmp_path)
    _seed_archive(path, disposition="UNRESOLVED")
    store = SQLiteProductionActionV3Store(path)
    connection = store._connect()
    try:
        with pytest.raises(ActionV3StoreError, match="active read transaction"):
            store.list_recovery_candidates_on_connection(connection)
        connection.execute("BEGIN")
        candidates = store.list_recovery_candidates_on_connection(connection)
        archived = store.list_legacy_resource_operations_on_connection(
            connection, "run-test-1",
        )
        quarantine = store.list_legacy_quarantine_on_connection(
            connection, "run-test-1",
        )
        assert len(candidates) == 1
        assert len(archived) == 1
        assert len(quarantine) == 1
    finally:
        if connection.in_transaction:
            connection.rollback()
        connection.close()
