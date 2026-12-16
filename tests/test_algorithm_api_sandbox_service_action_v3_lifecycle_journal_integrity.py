from __future__ import annotations

import sqlite3

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ResourceEndpoint,
    ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
    SQLiteProductionV3LifecycleReviewer,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


def _database(tmp_path):
    path = tmp_path / "lifecycle-integrity.db"
    SQLiteProductionActionSchemaV3(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """INSERT INTO store_metadata
               (singleton_id, service_instance_id, created_at_utc)
               VALUES (1, 'service-integrity-test', '2026-12-16T00:00:00Z')"""
        )
        connection.execute(
            """INSERT INTO runs
               (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
                state, failure_code, state_version, created_at_utc, updated_at_utc,
                expires_at_utc, recovery_required)
               VALUES ('run-integrity', 'owner', 'standard-v1', ?, ?, NULL,
                       0, ?, ?, NULL, 1)""",
            (
                "a" * 64,
                RunState.REQUESTED.value,
                "2026-12-16T00:00:00Z",
                "2026-12-16T00:00:00Z",
            ),
        )
    return path


def _create_workspace(path):
    store = SQLiteProductionActionV3Store(path)
    store.create_intent(ActionIntentRequest(
        operation_id="create-integrity-ws",
        run_id="run-integrity",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint(
            "run-integrity", "workspace-integrity", ResourceType.WORKSPACE
        ),
        correlation_id="corr-integrity-ws",
    ))
    return store


def _reviewer(path):
    return SQLiteProductionV3LifecycleReviewer(
        SQLiteProductionActionV3Store(path),
        SQLiteProductionActionV3Verifier(path),
    )


def test_lifecycle_reviewer_rejects_endpoint_type_that_disagrees_with_registry_and_payload(
    tmp_path,
):
    path = _database(tmp_path)
    _create_workspace(path)

    with sqlite3.connect(path) as connection:
        triggers = connection.execute(
            """SELECT name FROM sqlite_master
               WHERE type='trigger' AND tbl_name='action_attempt_endpoints'"""
        ).fetchall()
        for (trigger_name,) in triggers:
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute(
            """UPDATE action_attempt_endpoints
               SET resource_type='IPC_ENDPOINT'
               WHERE operation_id='create-integrity-ws'"""
        )
        # Keep the composite endpoint -> incarnation foreign key internally
        # consistent so the production store can open the database. The
        # incarnation now disagrees with its CREATE_WORKSPACE creator and the
        # immutable action payload, which is the semantic corruption under test.
        connection.execute(
            """UPDATE resource_incarnations
               SET resource_type='IPC_ENDPOINT'
               WHERE resource_key='workspace-integrity'"""
        )

    assessment = _reviewer(path).assess_run("run-integrity")

    assert assessment.status is LifecycleAssessmentStatus.JOURNAL_INVALID
    assert assessment.journal_valid is False
    assert {
        "REGISTRY_ENDPOINT_SHAPE_MISMATCH",
        "ENDPOINT_PAYLOAD_MISMATCH",
        "CREATOR_BINDING_MISMATCH",
    }.issubset(set(assessment.verification_issue_codes))


def test_lifecycle_reviewer_rejects_missing_primary_endpoint(tmp_path):
    path = _database(tmp_path)
    _create_workspace(path)

    with sqlite3.connect(path) as connection:
        triggers = connection.execute(
            """SELECT name FROM sqlite_master
               WHERE type='trigger' AND tbl_name='action_attempt_endpoints'"""
        ).fetchall()
        for (trigger_name,) in triggers:
            connection.execute(f'DROP TRIGGER "{trigger_name}"')
        connection.execute(
            """DELETE FROM action_attempt_endpoints
               WHERE operation_id='create-integrity-ws'"""
        )

    assessment = _reviewer(path).assess_run("run-integrity")

    assert assessment.status is LifecycleAssessmentStatus.JOURNAL_INVALID
    assert assessment.journal_valid is False
    assert "REGISTRY_ENDPOINT_SHAPE_MISMATCH" in assessment.verification_issue_codes
    assert "ENDPOINT_PAYLOAD_MISMATCH" in assessment.verification_issue_codes
    assert "CREATOR_BINDING_MISMATCH" in assessment.verification_issue_codes
