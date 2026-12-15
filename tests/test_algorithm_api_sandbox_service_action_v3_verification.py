import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceEndpoint,
    ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_v3_schema import SQLiteActionSchemaV3
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import SQLiteActionV3Store
from wds_optimizer.algorithm_api.sandbox.service_action_v3_verification import (
    ActionV3VerificationError,
    SQLiteActionV3Verifier,
)


def make_database(tmp_path):
    path = tmp_path / "verified.sqlite3"
    SQLiteActionSchemaV3(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO runs(run_id, state, recovery_required) VALUES ('run-1', 'PROVISIONING', 1)"
        )
    return path


def create_workspace(store):
    request = ActionIntentRequest(
        operation_id="create-workspace-1",
        run_id="run-1",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint("run-1", "workspace-1", ResourceType.WORKSPACE),
        correlation_id="corr-1",
    )
    store.create_intent(request)
    store.transition_phase(
        request.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.APPLIED_UNCONFIRMED,
    )
    store.transition_phase(
        request.operation_id,
        expected_phase=ActionPhase.APPLIED_UNCONFIRMED,
        expected_version=1,
        target_phase=ActionPhase.CONFIRMED,
    )


def test_valid_journal_passes_and_reports_table_counts(tmp_path):
    path = make_database(tmp_path)
    create_workspace(SQLiteActionV3Store(path))

    report = SQLiteActionV3Verifier(path).verify()

    assert report.valid
    assert report.schema_version == 3
    assert report.run_count == 1
    assert report.action_count == 1
    assert report.endpoint_count == 1
    assert report.transition_count == 3
    assert report.resource_count == 1
    assert report.issues == ()


def test_verifier_detects_snapshot_event_mismatch(tmp_path):
    path = make_database(tmp_path)
    create_workspace(SQLiteActionV3Store(path))
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE action_attempts SET phase='APPLIED_UNCONFIRMED' WHERE operation_id='create-workspace-1'"
        )

    report = SQLiteActionV3Verifier(path).verify()

    assert not report.valid
    assert "SNAPSHOT_EVENT_MISMATCH" in {issue.code for issue in report.issues}


def test_verifier_detects_resource_counter_mismatch(tmp_path):
    path = make_database(tmp_path)
    create_workspace(SQLiteActionV3Store(path))
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE resource_sequence_counters SET last_sequence=2 WHERE resource_key='workspace-1'"
        )

    report = SQLiteActionV3Verifier(path).verify()

    assert "RESOURCE_COUNTER_MISMATCH" in {issue.code for issue in report.issues}


def test_verifier_detects_missing_legacy_quarantine_record(tmp_path):
    path = make_database(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """INSERT INTO legacy_resource_operations_v2
               (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                phase, attempt_count, created_at_utc, updated_at_utc, result_code)
               VALUES ('legacy-1', 'run-1', 'CREATE_WORKSPACE', 'old-workspace',
                       'WORKSPACE', 'legacy-corr', 'CONFIRMED', 1, 't', 't', NULL)"""
        )

    report = SQLiteActionV3Verifier(path).verify()

    assert "LEGACY_OPERATION_NOT_QUARANTINED" in {issue.code for issue in report.issues}


def test_verifier_connection_is_read_only(tmp_path):
    path = make_database(tmp_path)
    create_workspace(SQLiteActionV3Store(path))
    before = path.read_bytes()

    report = SQLiteActionV3Verifier(path).verify()

    assert report.valid
    assert path.read_bytes() == before
    with pytest.raises(ActionV3VerificationError, match="schema-v3"):
        wrong = tmp_path / "v2.sqlite3"
        with sqlite3.connect(wrong) as connection:
            connection.execute("PRAGMA user_version=2")
        SQLiteActionV3Verifier(wrong).verify()


def test_verifier_detects_illegal_phase_edge_in_append_only_history(tmp_path):
    path = make_database(tmp_path)
    create_workspace(SQLiteActionV3Store(path))
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TRIGGER action_transitions_no_update")
        connection.execute(
            """UPDATE action_attempt_transitions
               SET from_phase='INTENT_RECORDED'
               WHERE operation_id='create-workspace-1' AND phase_version=2"""
        )

    report = SQLiteActionV3Verifier(path).verify()

    assert "ILLEGAL_PHASE_EDGE" in {issue.code for issue in report.issues}


def test_verifier_detects_resource_sequence_gap(tmp_path):
    path = make_database(tmp_path)
    store = SQLiteActionV3Store(path)
    create_workspace(store)
    request = ActionIntentRequest(
        operation_id="configure-workspace-1",
        run_id="run-1",
        kind=ActionKind.CONFIGURE_WORKSPACE_ACL,
        primary=ResourceEndpoint("run-1", "workspace-1", ResourceType.WORKSPACE),
        correlation_id="corr-2",
        prerequisite_operation_ids=("create-workspace-1",),
    )
    store.create_intent(request)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """UPDATE action_attempt_endpoints SET resource_sequence=3
               WHERE operation_id='configure-workspace-1'"""
        )

    report = SQLiteActionV3Verifier(path).verify()
    codes = {issue.code for issue in report.issues}

    assert "RESOURCE_SEQUENCE_GAP" in codes
    assert "RESOURCE_COUNTER_MISMATCH" in codes


def test_verifier_detects_missing_registry_prerequisite_edge(tmp_path):
    path = make_database(tmp_path)
    store = SQLiteActionV3Store(path)
    create_workspace(store)
    request = ActionIntentRequest(
        operation_id="configure-workspace-1",
        run_id="run-1",
        kind=ActionKind.CONFIGURE_WORKSPACE_ACL,
        primary=ResourceEndpoint("run-1", "workspace-1", ResourceType.WORKSPACE),
        correlation_id="corr-2",
        prerequisite_operation_ids=("create-workspace-1",),
    )
    store.create_intent(request)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """DELETE FROM action_attempt_prerequisites
               WHERE operation_id='configure-workspace-1'"""
        )

    report = SQLiteActionV3Verifier(path).verify()
    codes = {issue.code for issue in report.issues}

    assert "PREREQUISITE_PAYLOAD_MISMATCH" in codes
    assert "MISSING_REGISTRY_PREREQUISITE" in codes
