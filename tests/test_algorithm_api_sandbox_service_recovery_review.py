from __future__ import annotations

import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    NativeObservation,
    RecoveryDecision,
    ResourceOperationKind,
    ResourceOperationPhase,
    SQLiteServiceStateStore,
    ServiceStateStoreError,
    TransitionReason,
)
from wds_optimizer.algorithm_api.sandbox.service_recovery_review import (
    review_recovery_candidates,
)


CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
NOW = "2026-12-14T19:00:00Z"


def make_store(tmp_path):
    return SQLiteServiceStateStore(tmp_path / "service-state.sqlite3")


def create_request():
    return {
        "protocol_version": 1,
        "connection_id": CONNECTION_ID,
        "sequence": 1,
        "request_id": str(uuid.uuid4()),
        "operation": "CreateRun",
        "run_id": None,
        "payload": {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": "a" * 64,
            "idempotency_key": str(uuid.uuid4()),
        },
    }


def reserve(store):
    return store.reserve_create_run(create_request(), "host-install-01", now_utc=NOW)[1]


def add_workspace_intent(store, run_id, key="workspace-opaque-01"):
    return store.begin_resource_operation(
        run_id, ResourceOperationKind.CREATE_WORKSPACE, key, now_utc=NOW
    )


def test_empty_store_has_no_recovery_assessments(tmp_path):
    assert review_recovery_candidates(make_store(tmp_path), {}) == ()


def test_nonterminal_run_without_resource_evidence_is_quarantined(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    assessments = review_recovery_candidates(store, {})
    assert len(assessments) == 1
    item = assessments[0]
    assert item.run_id == run.run_id
    assert item.run_state == RunState.REQUESTED.value
    assert item.pending_operation_count == 0
    assert item.decision is RecoveryDecision.QUARANTINE


def test_missing_observation_for_pending_operation_is_quarantined(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id)
    item = review_recovery_candidates(store, {})[0]
    assert item.operation_count == 1
    assert item.pending_operation_count == 1
    assert item.decision is RecoveryDecision.QUARANTINE


def test_owned_active_resource_is_preserved(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id)
    item = review_recovery_candidates(
        store,
        {run.run_id: {"workspace-opaque-01": NativeObservation.OWNED_ACTIVE}},
    )[0]
    assert item.decision is RecoveryDecision.PRESERVE_ACTIVE


def test_ambiguous_resource_takes_priority_over_an_active_resource(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id, "workspace-a")
    store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_PROFILE, "profile-b", now_utc=NOW
    )
    item = review_recovery_candidates(
        store,
        {
            run.run_id: {
                "workspace-a": NativeObservation.OWNED_ACTIVE,
                "profile-b": NativeObservation.AMBIGUOUS,
            }
        },
    )[0]
    assert item.decision is RecoveryDecision.QUARANTINE
    assert len(item.reasons) == 2


def test_failed_run_with_unexplained_recovery_flag_is_quarantined(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    store.transition_run(
        run.run_id,
        expected_state=RunState.REQUESTED,
        expected_version=0,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED",
        now_utc=NOW,
    )
    item = review_recovery_candidates(store, {})[0]
    assert item.run_state == RunState.FAILED.value
    assert item.recovery_required is True
    assert item.decision is RecoveryDecision.QUARANTINE
    assert "no pending resource-operation evidence" in item.reasons[0]


def test_failed_run_with_pending_resources_uses_supplied_observation(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id)
    store.transition_run(
        run.run_id,
        expected_state=RunState.REQUESTED,
        expected_version=0,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED",
        now_utc=NOW,
    )
    item = review_recovery_candidates(
        store,
        {run.run_id: {"workspace-opaque-01": NativeObservation.OWNED_INACTIVE}},
    )[0]
    assert item.decision is RecoveryDecision.PRESERVE_FOR_CLEANUP


def test_confirmed_release_is_not_reported_as_pending(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    operation = add_workspace_intent(store, run.run_id)
    for expected, target in (
        (ResourceOperationPhase.INTENT_RECORDED, ResourceOperationPhase.APPLIED_UNCONFIRMED),
        (ResourceOperationPhase.APPLIED_UNCONFIRMED, ResourceOperationPhase.CONFIRMED),
        (ResourceOperationPhase.CONFIRMED, ResourceOperationPhase.RELEASE_INTENT_RECORDED),
        (ResourceOperationPhase.RELEASE_INTENT_RECORDED, ResourceOperationPhase.RELEASED_CONFIRMED),
    ):
        store.advance_resource_operation(
            operation.operation_id,
            expected_phase=expected,
            target_phase=target,
            now_utc=NOW,
        )
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.PROVISIONING,
        reason=TransitionReason.PROVISIONING_STARTED, now_utc=NOW,
    )
    store.transition_run(
        run.run_id, expected_state=RunState.PROVISIONING, expected_version=1,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED", now_utc=NOW,
    )
    store.mark_failed_cleanup_complete(run.run_id, now_utc=NOW)
    assert review_recovery_candidates(store, {}) == ()


def test_unknown_run_observation_is_rejected(tmp_path):
    store = make_store(tmp_path)
    with pytest.raises(ServiceStateStoreError, match="not a recovery candidate"):
        review_recovery_candidates(store, {"unknown-run": {}})


def test_unknown_resource_observation_is_rejected(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id)
    with pytest.raises(ServiceStateStoreError, match="unknown resource key"):
        review_recovery_candidates(
            store, {run.run_id: {"another-run-resource": NativeObservation.ABSENT_CONFIRMED}}
        )


def test_released_resources_with_pending_journal_entry_are_still_reviewed(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id)
    # Force a conservative inconsistent record to model a crash or legacy row.
    import sqlite3
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "UPDATE runs SET state=?, state_version=1, recovery_required=0 WHERE run_id=?",
            (RunState.RELEASED.value, run.run_id),
        )
        connection.commit()
    finally:
        connection.close()

    item = review_recovery_candidates(
        store,
        {run.run_id: {"workspace-opaque-01": NativeObservation.OWNED_INACTIVE}},
    )[0]
    assert item.run_state == RunState.RELEASED.value
    assert item.decision is RecoveryDecision.QUARANTINE
    assert "pending resource-operation" in item.reasons[0]



def test_pending_resource_operation_with_cleared_recovery_flag_is_quarantined(tmp_path):
    store = make_store(tmp_path)
    run = reserve(store)
    add_workspace_intent(store, run.run_id)
    import sqlite3
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute(
            "UPDATE runs SET recovery_required=0 WHERE run_id=?", (run.run_id,)
        )
        connection.commit()
    finally:
        connection.close()

    item = review_recovery_candidates(store, {})[0]
    assert item.decision is RecoveryDecision.QUARANTINE
    assert "cleared recovery flag" in item.reasons[0]
