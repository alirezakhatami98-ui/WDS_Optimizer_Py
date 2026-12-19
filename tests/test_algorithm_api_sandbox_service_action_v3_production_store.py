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
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
    ActionV3PrerequisiteError,
    ActionV3StoreError,
    LegacyQuarantineDisposition,
    PersistedResourceIncarnation,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_verification import (
    ActionV3VerificationError,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    LegacyResourceOperationRecord,
)


def _production_database(tmp_path):
    path = tmp_path / "service-v3.db"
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
           VALUES (?, ?, ?, ?, ?, NULL, 0, ?, ?, NULL, 1)""",
        (
            "run-test-1", "owner-test-1", "standard-v1", "a" * 64,
            RunState.REQUESTED.value, "2026-12-15T00:00:00Z",
            "2026-12-15T00:00:00Z",
        ),
    )
    connection.commit()
    connection.close()
    return path


def test_production_store_persists_intent_and_verifier_accepts_full_service_schema(tmp_path):
    path = _production_database(tmp_path)
    store = SQLiteProductionActionV3Store(path)
    request = ActionIntentRequest(
        operation_id="op-workspace-1",
        run_id="run-test-1",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-test-1", "workspace-1", ResourceType.WORKSPACE
        ),
        correlation_id="corr-workspace-1",
    )

    persisted = store.create_intent(request)

    assert persisted.operation_id == "op-workspace-1"
    assert persisted.phase.value == "INTENT_RECORDED"
    assert persisted.endpoints[0].sequence == 1
    assert store.list_action_attempts("run-test-1") == (persisted,)
    assert store.list_unresolved_action_attempts("run-test-1") == (persisted,)

    completed = store.transition_phase(
        persisted.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.NO_EFFECT_CONFIRMED,
    )
    assert completed.phase is ActionPhase.NO_EFFECT_CONFIRMED
    assert store.list_unresolved_action_attempts("run-test-1") == ()

    report = SQLiteProductionActionV3Verifier(path).verify()
    assert report.valid
    assert report.action_count == 1
    assert report.endpoint_count == 1
    assert report.transition_count == 2


def test_production_store_rejects_database_with_broken_full_service_contract(tmp_path):
    path = _production_database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("DROP INDEX idx_action_attempts_run_order")
    connection.commit()
    connection.close()

    with pytest.raises(ActionV3StoreError, match="complete verified Service schema v3"):
        SQLiteProductionActionV3Store(path)


def test_production_verifier_rejects_broken_full_service_contract(tmp_path):
    path = _production_database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("DROP INDEX idx_action_attempts_run_order")
    connection.commit()
    connection.close()

    with pytest.raises(ActionV3VerificationError, match="complete production Service schema v3"):
        SQLiteProductionActionV3Verifier(path).verify()



def test_production_store_reads_legacy_quarantine_as_separate_record_type(tmp_path):
    path = _production_database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    # Simulate rows copied into the immutable archive by the migration process.
    # Production writes remain blocked; only this fixture temporarily removes
    # the INSERT guard while seeding historical data, then restores it.
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL)""",
        (
            "legacy-op-1", "run-test-1", "CREATE_WORKSPACE", "legacy-workspace",
            "WORKSPACE", "legacy-correlation", "INTENT_RECORDED",
            "2026-12-15T00:00:00Z", "2026-12-15T00:00:00Z",
        ),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES (?, ?, ?, ?, ?)""",
        (
            "legacy-op-1", "run-test-1", "UNSEQUENCED_V2_HISTORY",
            "UNRESOLVED", "2026-12-15T00:00:00Z",
        ),
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()

    store = SQLiteProductionActionV3Store(path)
    archived_operations = store.list_legacy_resource_operations("run-test-1")
    assert len(archived_operations) == 1
    assert isinstance(archived_operations[0], LegacyResourceOperationRecord)
    assert archived_operations[0].operation_id == "legacy-op-1"
    assert archived_operations[0].resource_key == "legacy-workspace"
    assert archived_operations[0].phase.value == "INTENT_RECORDED"
    assert store.list_legacy_resource_operations("unknown-run") == ()

    all_records = store.list_legacy_quarantine("run-test-1")
    unresolved = store.list_legacy_quarantine("run-test-1", unresolved_only=True)

    assert len(all_records) == 1
    assert all_records[0].operation_id == "legacy-op-1"
    assert all_records[0].reason_code == "UNSEQUENCED_V2_HISTORY"
    assert all_records[0].disposition is LegacyQuarantineDisposition.UNRESOLVED
    assert unresolved == all_records
    assert store.list_action_attempts("run-test-1") == ()
    # A terminal Run must still be surfaced when independent legacy
    # quarantine remains; do not set recovery_required to encode quarantine.
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE runs SET state=?, recovery_required=0 WHERE run_id=?",
        (RunState.RELEASED.value, "run-test-1"),
    )
    connection.commit()
    connection.close()

    candidates = store.list_recovery_candidates()
    assert len(candidates) == 1
    assert candidates[0].run_id == "run-test-1"
    assert candidates[0].state is RunState.RELEASED
    assert candidates[0].recovery_required is False



def test_recovery_candidates_include_unresolved_v3_action_even_if_flag_is_clear(tmp_path):
    path = _production_database(tmp_path)
    store = SQLiteProductionActionV3Store(path)
    request = ActionIntentRequest(
        operation_id="op-unresolved-1",
        run_id="run-test-1",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-test-1", "workspace-unresolved-1", ResourceType.WORKSPACE
        ),
        correlation_id="corr-unresolved-1",
    )
    store.create_intent(request)

    # Simulate an inconsistent/terminal snapshot: the independent action
    # predicate must still surface it for review even if the Run flag is clear.
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE runs SET state=?, recovery_required=0 WHERE run_id=?",
        (RunState.FAILED.value, "run-test-1"),
    )
    connection.commit()
    connection.close()

    candidates = store.list_recovery_candidates()
    assert len(candidates) == 1
    assert candidates[0].run_id == "run-test-1"
    assert candidates[0].state is RunState.FAILED
    assert candidates[0].recovery_required is False


def test_recovery_candidates_include_runs_with_recovery_flag(tmp_path):
    path = _production_database(tmp_path)
    store = SQLiteProductionActionV3Store(path)

    candidates = store.list_recovery_candidates()

    assert len(candidates) == 1
    assert candidates[0].run_id == "run-test-1"
    assert candidates[0].state is RunState.REQUESTED
    assert candidates[0].recovery_required is True

def test_production_store_reads_resource_incarnations_in_stable_order_and_snapshot(tmp_path):
    path = _production_database(tmp_path)
    store = SQLiteProductionActionV3Store(path)
    request = ActionIntentRequest(
        operation_id="op-workspace-reservation",
        run_id="run-test-1",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-test-1", "workspace-reservation", ResourceType.WORKSPACE
        ),
        correlation_id="corr-workspace-reservation",
    )
    store.create_intent(request)

    expected = (
        PersistedResourceIncarnation(
            run_id="run-test-1",
            resource_key="workspace-reservation",
            resource_type=ResourceType.WORKSPACE,
            created_by_operation_id="op-workspace-reservation",
            created_at_utc=store.list_action_attempts("run-test-1")[0].created_at_utc,
        ),
    )
    assert store.list_resource_incarnations("run-test-1") == expected

    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("BEGIN")
        connection.execute(
            "SELECT run_id FROM runs WHERE run_id=?", ("run-test-1",)
        ).fetchone()
        assert store.list_resource_incarnations_on_connection(
            connection, "run-test-1"
        ) == expected
        assert connection.in_transaction
    finally:
        if connection.in_transaction:
            connection.rollback()
        connection.close()

def test_archived_v2_operation_cannot_satisfy_v3_action_prerequisite(tmp_path):
    path = _production_database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-prerequisite', 'run-test-1', 'CREATE_WORKSPACE',
                   'legacy-workspace', 'WORKSPACE', 'legacy-correlation',
                   'CONFIRMED', 1, '2026-12-15T00:00:00Z',
                   '2026-12-15T00:00:00Z', NULL)"""
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-prerequisite', 'run-test-1',
                   'UNSEQUENCED_V2_HISTORY', 'RECONCILED',
                   '2026-12-15T00:00:00Z')"""
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()

    store = SQLiteProductionActionV3Store(path)
    assert store.list_legacy_resource_operations("run-test-1")[0].operation_id == (
        "legacy-prerequisite"
    )
    assert store.list_action_attempts("run-test-1") == ()

    request = ActionIntentRequest(
        operation_id="v3-release-using-legacy-prerequisite",
        run_id="run-test-1",
        kind=ActionKind.RELEASE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-test-1", "legacy-workspace", ResourceType.WORKSPACE
        ),
        correlation_id="corr-v3-release",
        prerequisite_operation_ids=("legacy-prerequisite",),
    )
    with pytest.raises(ActionV3PrerequisiteError, match="does not exist"):
        store.create_intent(request)

    assert store.list_action_attempts("run-test-1") == ()
