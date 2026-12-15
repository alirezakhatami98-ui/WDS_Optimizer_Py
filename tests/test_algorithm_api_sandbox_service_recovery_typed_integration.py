from __future__ import annotations

import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState
from wds_optimizer.algorithm_api.sandbox.service_recovery import ServiceRecoveryOrchestrator
from wds_optimizer.algorithm_api.sandbox.service_recovery_evidence import (
    NativeIdentityEvidence, RecoveryEvidence, RecoveryEvidenceStatus,
    resource_type_for_operation,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    NativeObservation, RecoveryDecision, ResourceOperationKind,
    ResourceOperationPhase, SQLiteServiceStateStore, TransitionReason,
)

CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"
SERVICE_ID = "service-instance-01"
NOW = "2026-12-14T19:00:00Z"


def create_request():
    return {
        "protocol_version": 1, "connection_id": CONNECTION_ID,
        "sequence": 1, "request_id": str(uuid.uuid4()),
        "operation": "CreateRun", "run_id": None,
        "payload": {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": "a" * 64,
            "idempotency_key": str(uuid.uuid4()),
        },
    }


def setup_store(tmp_path, kinds=(ResourceOperationKind.CREATE_WORKSPACE,)):
    store = SQLiteServiceStateStore(tmp_path / "state.sqlite3", service_instance_id=SERVICE_ID)
    run = store.reserve_create_run(create_request(), "host-install-01", now_utc=NOW)[1]
    operations = tuple(
        store.begin_resource_operation(run.run_id, kind, f"resource-{index}", now_utc=NOW)
        for index, kind in enumerate(kinds)
    )
    return store, run, operations


def evidence_for(operation, observation=NativeObservation.OWNED_ACTIVE, **overrides):
    values = dict(
        schema_version=1,
        service_instance_id=SERVICE_ID,
        run_id=operation.run_id,
        operation_id=operation.operation_id,
        resource_key=operation.resource_key,
        resource_type=resource_type_for_operation(operation),
        observation=observation,
        observed_at_utc=NOW,
        native_identity=NativeIdentityEvidence(
            resource_type=resource_type_for_operation(operation),
            stable_id=f"native-{operation.operation_id[:8]}",
            generation="generation-01",
        ),
        evidence_status=RecoveryEvidenceStatus.COMPLETE,
    )
    if observation is NativeObservation.AMBIGUOUS:
        values["native_identity"] = None
        values["evidence_status"] = RecoveryEvidenceStatus.INCOMPLETE
    elif observation is NativeObservation.STORE_CONFLICT:
        values["observation"] = NativeObservation.AMBIGUOUS
        values["native_identity"] = None
        values["evidence_status"] = RecoveryEvidenceStatus.CONFLICT
    values.update(overrides)
    return RecoveryEvidence(**values)


def test_typed_provider_is_called_once_per_pending_operation(tmp_path):
    store, run, operations = setup_store(
        tmp_path,
        (ResourceOperationKind.CREATE_WORKSPACE, ResourceOperationKind.CREATE_PROFILE),
    )
    calls = []

    def provider(operation):
        calls.append(operation.operation_id)
        return evidence_for(operation)

    report = ServiceRecoveryOrchestrator(
        store, evidence_provider=provider, service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)

    expected_order = [
        item.operation_id for item in store.list_resource_operations(run.run_id)
    ]
    assert calls == expected_order
    assert len(calls) == len(operations)
    assert report.assessments[0].decision is RecoveryDecision.PRESERVE_ACTIVE
    assert report.unresolved_run_ids == (run.run_id,)
    assert report.mutating_operations_blocked is True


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
def test_typed_observation_maps_to_conservative_decision(tmp_path, observation, expected):
    store, _run, (operation,) = setup_store(tmp_path)
    report = ServiceRecoveryOrchestrator(
        store,
        evidence_provider=lambda _op: evidence_for(_op, observation),
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is expected


def test_wrong_service_instance_is_ambiguous_not_absent(tmp_path):
    store, _run, (operation,) = setup_store(tmp_path)
    report = ServiceRecoveryOrchestrator(
        store,
        evidence_provider=lambda op: evidence_for(op, service_instance_id="other-service"),
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is RecoveryDecision.QUARANTINE


def test_stale_evidence_is_ambiguous(tmp_path):
    store, _run, (operation,) = setup_store(tmp_path)
    report = ServiceRecoveryOrchestrator(
        store,
        evidence_provider=lambda op: evidence_for(op, observed_at_utc="2026-12-14T18:00:00Z"),
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is RecoveryDecision.QUARANTINE


def test_incomplete_evidence_is_ambiguous(tmp_path):
    store, _run, (operation,) = setup_store(tmp_path)
    incomplete = evidence_for(
        operation,
        observation=NativeObservation.AMBIGUOUS,
        native_identity=None,
        evidence_status=RecoveryEvidenceStatus.INCOMPLETE,
    )
    report = ServiceRecoveryOrchestrator(
        store, evidence_provider=lambda _op: incomplete,
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is RecoveryDecision.QUARANTINE


def test_provider_exception_and_missing_result_are_ambiguous(tmp_path):
    store, _run, _operations = setup_store(tmp_path)

    def unavailable(_operation):
        raise OSError("observation unavailable")

    report = ServiceRecoveryOrchestrator(
        store, evidence_provider=unavailable, service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is RecoveryDecision.QUARANTINE


def test_same_resource_operations_with_conflicting_evidence_are_ambiguous(tmp_path):
    store, run, (first,) = setup_store(tmp_path)
    second = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.RELEASE_WORKSPACE,
        first.resource_key, now_utc=NOW,
    )
    results = {
        first.operation_id: evidence_for(first, NativeObservation.OWNED_ACTIVE),
        second.operation_id: evidence_for(second, NativeObservation.ABSENT_CONFIRMED),
    }
    report = ServiceRecoveryOrchestrator(
        store, evidence_provider=lambda op: results[op.operation_id],
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is RecoveryDecision.QUARANTINE


def test_same_resource_operations_with_consistent_evidence_are_classified(tmp_path):
    store, run, (first,) = setup_store(tmp_path)
    second = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.RELEASE_WORKSPACE,
        first.resource_key, now_utc=NOW,
    )
    shared_identity = NativeIdentityEvidence(
        resource_type=resource_type_for_operation(first),
        stable_id="native-shared-workspace",
        generation="generation-01",
    )
    results = {
        first.operation_id: evidence_for(
            first, NativeObservation.OWNED_INACTIVE, native_identity=shared_identity,
        ),
        second.operation_id: evidence_for(
            second, NativeObservation.OWNED_INACTIVE, native_identity=shared_identity,
        ),
    }
    report = ServiceRecoveryOrchestrator(
        store, evidence_provider=lambda op: results[op.operation_id],
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)
    assert report.assessments[0].decision is RecoveryDecision.PRESERVE_FOR_CLEANUP


def test_typed_and_legacy_providers_cannot_be_combined(tmp_path):
    store, _run, _operations = setup_store(tmp_path)
    with pytest.raises(ValueError, match="Choose typed"):
        ServiceRecoveryOrchestrator(
            store, lambda _run_id, _key: NativeObservation.AMBIGUOUS,
            evidence_provider=lambda _op: None, service_instance_id=SERVICE_ID,
        )


def test_typed_provider_defaults_to_persisted_service_instance_id(tmp_path):
    store, _run, _operations = setup_store(tmp_path)
    orchestrator = ServiceRecoveryOrchestrator(store, evidence_provider=lambda _op: None)
    assert store.service_instance_id == SERVICE_ID
    assert orchestrator._service_instance_id == SERVICE_ID


def test_typed_provider_rejects_service_instance_id_not_owned_by_store(tmp_path):
    store, _run, _operations = setup_store(tmp_path)
    with pytest.raises(ValueError, match="match the durable store identity"):
        ServiceRecoveryOrchestrator(
            store, evidence_provider=lambda _op: None,
            service_instance_id="other-service",
        )



def test_same_resource_with_same_observation_but_conflicting_native_identity_is_quarantined(tmp_path):
    store, run, (first,) = setup_store(tmp_path)
    second = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.RELEASE_WORKSPACE,
        first.resource_key, now_utc=NOW,
    )
    results = {
        first.operation_id: evidence_for(first, NativeObservation.OWNED_ACTIVE),
        second.operation_id: evidence_for(second, NativeObservation.OWNED_ACTIVE),
    }
    conflicting = results[second.operation_id]
    results[second.operation_id] = RecoveryEvidence(
        schema_version=conflicting.schema_version,
        service_instance_id=conflicting.service_instance_id,
        run_id=conflicting.run_id,
        operation_id=conflicting.operation_id,
        resource_key=conflicting.resource_key,
        resource_type=conflicting.resource_type,
        observation=conflicting.observation,
        observed_at_utc=conflicting.observed_at_utc,
        native_identity=NativeIdentityEvidence(
            resource_type=conflicting.resource_type,
            stable_id="different-native-object",
            generation="generation-01",
        ),
        evidence_status=conflicting.evidence_status,
    )

    report = ServiceRecoveryOrchestrator(
        store, evidence_provider=lambda op: results[op.operation_id],
        service_instance_id=SERVICE_ID,
    ).assess_startup(now_utc=NOW)

    assert report.assessments[0].decision is RecoveryDecision.QUARANTINE
