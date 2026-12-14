from __future__ import annotations

import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState
from wds_optimizer.algorithm_api.sandbox.service_recovery import ServiceRecoveryOrchestrator
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    NativeObservation, RecoveryDecision, ResourceOperationKind,
    ResourceOperationPhase, SQLiteServiceStateStore, TransitionReason,
)

CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
NOW = "2026-12-14T19:00:00Z"


def create_request(*, key=None, sequence=1):
    return {
        "protocol_version": 1, "connection_id": CONNECTION_ID,
        "sequence": sequence, "request_id": str(uuid.uuid4()),
        "operation": "CreateRun", "run_id": None,
        "payload": {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": "a" * 64,
            "idempotency_key": key or str(uuid.uuid4()),
        },
    }


def reserve(store, *, sequence=1):
    return store.reserve_create_run(
        create_request(sequence=sequence), "host-install-01", now_utc=NOW,
    )[1]


def add_operation(store, run_id, key, *, kind=ResourceOperationKind.CREATE_WORKSPACE):
    return store.begin_resource_operation(run_id, kind, key, now_utc=NOW)


def fail_run(store, run):
    store.transition_run(
        run.run_id, expected_state=RunState.REQUESTED, expected_version=0,
        target_state=RunState.FAILED,
        reason=TransitionReason.FAILURE_RECORDED,
        failure_code="PROVISIONING_FAILED", now_utc=NOW,
    )


def confirm_release(store, operation):
    for expected, target in (
        (ResourceOperationPhase.INTENT_RECORDED, ResourceOperationPhase.APPLIED_UNCONFIRMED),
        (ResourceOperationPhase.APPLIED_UNCONFIRMED, ResourceOperationPhase.CONFIRMED),
        (ResourceOperationPhase.CONFIRMED, ResourceOperationPhase.RELEASE_INTENT_RECORDED),
        (ResourceOperationPhase.RELEASE_INTENT_RECORDED, ResourceOperationPhase.RELEASED_CONFIRMED),
    ):
        store.advance_resource_operation(
            operation.operation_id, expected_phase=expected,
            target_phase=target, now_utc=NOW,
        )


def test_empty_store_has_clear_recovery_journal_but_mutations_stay_blocked(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    report = ServiceRecoveryOrchestrator(store).assess_startup()
    assert report.assessments == ()
    assert report.journal_clear is True
    assert report.unresolved_run_ids == ()
    assert report.capacity_state == "UNKNOWN"
    assert report.mutating_operations_blocked is True


def test_missing_observation_provider_quarantines_pending_resource(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    add_operation(store, run.run_id, "workspace-01")
    report = ServiceRecoveryOrchestrator(store).assess_startup()
    assert report.journal_clear is False
    assert report.unresolved_run_ids == (run.run_id,)
    assert report.assessments[0].plan.decision is RecoveryDecision.QUARANTINE
    assert "no authoritative observation" in report.assessments[0].plan.reasons[0]


@pytest.mark.parametrize(
    "observation,expected",
    [
        (NativeObservation.OWNED_ACTIVE, RecoveryDecision.PRESERVE_ACTIVE),
        (NativeObservation.OWNED_INACTIVE, RecoveryDecision.PRESERVE_FOR_CLEANUP),
        (NativeObservation.ABSENT_CONFIRMED, RecoveryDecision.REQUIRES_RECONCILIATION),
        (NativeObservation.AMBIGUOUS, RecoveryDecision.QUARANTINE),
        (NativeObservation.STORE_CONFLICT, RecoveryDecision.QUARANTINE),
    ],
)
def test_provider_observation_is_mapped_to_conservative_decision(tmp_path, observation, expected):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    add_operation(store, run.run_id, "workspace-02")
    report = ServiceRecoveryOrchestrator(
        store, lambda run_id, key: observation,
    ).assess_startup()
    assert report.assessments[0].plan.decision is expected
    assert report.unresolved_run_ids == (run.run_id,)
    assert report.mutating_operations_blocked is True


def test_provider_exception_is_converted_to_ambiguous_not_absent(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    add_operation(store, run.run_id, "workspace-03")

    def unavailable(_run_id, _key):
        raise OSError("native inspection unavailable")

    report = ServiceRecoveryOrchestrator(store, unavailable).assess_startup()
    assert report.assessments[0].plan.decision is RecoveryDecision.QUARANTINE


def test_unregistered_provider_value_is_converted_to_ambiguous(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    add_operation(store, run.run_id, "workspace-04")
    report = ServiceRecoveryOrchestrator(
        store, lambda _run_id, _key: "DELETED_MAYBE",
    ).assess_startup()
    assert report.assessments[0].plan.decision is RecoveryDecision.QUARANTINE


def test_provider_is_called_once_per_unique_resource_key(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    add_operation(store, run.run_id, "workspace-05")
    add_operation(
        store, run.run_id, "workspace-05",
        kind=ResourceOperationKind.RELEASE_WORKSPACE,
    )
    calls = []

    def provider(run_id, key):
        calls.append((run_id, key))
        return NativeObservation.OWNED_INACTIVE

    report = ServiceRecoveryOrchestrator(store, provider).assess_startup()
    assert calls == [(run.run_id, "workspace-05")]
    assert report.assessments[0].plan.decision is RecoveryDecision.PRESERVE_FOR_CLEANUP


def test_nonterminal_run_without_operation_evidence_is_quarantined(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    report = ServiceRecoveryOrchestrator(
        store, lambda _run_id, _key: NativeObservation.ABSENT_CONFIRMED,
    ).assess_startup()
    assert report.assessments[0].plan.decision is RecoveryDecision.QUARANTINE
    assert report.unresolved_run_ids == (run.run_id,)


def test_failed_run_with_unacknowledged_recovery_flag_is_not_auto_cleared(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    fail_run(store, run)
    report = ServiceRecoveryOrchestrator(store).assess_startup()
    assessment = report.assessments[0]
    assert assessment.plan.decision is RecoveryDecision.QUARANTINE
    assert assessment.journal_flag_clear is False
    assert "metadata is not auto-cleared" in assessment.plan.reasons[-1]


def test_failed_run_with_confirmed_resource_release_is_still_not_auto_cleared(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    operation = add_operation(store, run.run_id, "workspace-06")
    confirm_release(store, operation)
    fail_run(store, run)
    report = ServiceRecoveryOrchestrator(store).assess_startup()
    assert report.assessments[0].plan.decision is RecoveryDecision.QUARANTINE
    assert report.unresolved_run_ids == (run.run_id,)


def test_failed_run_after_explicit_cleanup_completion_is_not_a_candidate(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    operation = add_operation(store, run.run_id, "workspace-07")
    confirm_release(store, operation)
    fail_run(store, run)
    store.mark_failed_cleanup_complete(run.run_id, now_utc=NOW)
    report = ServiceRecoveryOrchestrator(store).assess_startup()
    assert report.assessments == ()
    assert report.journal_clear is True
    assert report.mutating_operations_blocked is True


def test_released_run_with_unconfirmed_operation_is_still_assessed(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    add_operation(store, run.run_id, "workspace-08")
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
    report = ServiceRecoveryOrchestrator(
        store, lambda _run_id, _key: NativeObservation.AMBIGUOUS,
    ).assess_startup()
    assert report.assessments[0].plan.decision is RecoveryDecision.QUARANTINE


def test_assessment_does_not_mutate_run_or_resource_journals(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    run = reserve(store)
    operation = add_operation(store, run.run_id, "workspace-09")
    before_run = store.get_run(run.run_id)
    before_operations = store.list_resource_operations(run.run_id)
    before_history = store.transition_history(run.run_id)
    ServiceRecoveryOrchestrator(
        store, lambda _run_id, _key: NativeObservation.OWNED_ACTIVE,
    ).assess_startup()
    assert store.get_run(run.run_id) == before_run
    assert store.list_resource_operations(run.run_id) == before_operations
    assert store.transition_history(run.run_id) == before_history
    assert operation.phase is ResourceOperationPhase.INTENT_RECORDED


def test_multiple_runs_aggregate_unresolved_ids_without_enabling_mutations(tmp_path):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3")
    first = reserve(store, sequence=1)
    second = reserve(store, sequence=2)
    add_operation(store, first.run_id, "workspace-10")
    add_operation(store, second.run_id, "workspace-11")
    report = ServiceRecoveryOrchestrator(
        store,
        lambda run_id, key: (
            NativeObservation.OWNED_ACTIVE
            if key == "workspace-10"
            else NativeObservation.AMBIGUOUS
        ),
    ).assess_startup()
    assert set(report.unresolved_run_ids) == {first.run_id, second.run_id}
    assert len(report.assessments) == 2
    assert report.journal_clear is False
    assert report.capacity_state == "UNKNOWN"
    assert report.mutating_operations_blocked is True


def test_invalid_store_argument_is_rejected(tmp_path):
    with pytest.raises(TypeError, match="SQLiteServiceStateStore"):
        ServiceRecoveryOrchestrator(object())
