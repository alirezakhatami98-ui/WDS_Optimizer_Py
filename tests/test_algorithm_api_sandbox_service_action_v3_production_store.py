from __future__ import annotations

import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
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
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import ActionV3StoreError
from wds_optimizer.algorithm_api.sandbox.service_action_v3_verification import (
    ActionV3VerificationError,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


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
    report = SQLiteProductionActionV3Verifier(path).verify()
    assert report.valid
    assert report.action_count == 1
    assert report.endpoint_count == 1
    assert report.transition_count == 1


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
