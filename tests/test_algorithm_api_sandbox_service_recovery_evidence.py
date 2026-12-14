from __future__ import annotations

from datetime import timedelta

import pytest

from wds_optimizer.algorithm_api.sandbox.service_recovery_evidence import (
    EVIDENCE_SCHEMA_VERSION,
    NativeIdentityEvidence,
    RecoveryEvidence,
    RecoveryEvidenceStatus,
    RecoveryResourceType,
    resource_type_for_operation,
    validate_recovery_evidence_binding,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    NativeObservation,
    ResourceOperationKind,
    ResourceOperationPhase,
    ResourceOperationRecord,
    ServiceStateStoreError,
    resource_type_value_for_kind,
)


NOW = "2026-12-14T20:30:00Z"
SERVICE_ID = "service-install-01"
_DEFAULT_IDENTITY = object()


def operation(
    *,
    operation_id="operation-01",
    run_id="run-01",
    resource_key="resource-01",
    kind=ResourceOperationKind.CREATE_WORKSPACE,
):
    return ResourceOperationRecord(
        operation_id=operation_id,
        run_id=run_id,
        kind=kind,
        resource_key=resource_key,
        phase=ResourceOperationPhase.INTENT_RECORDED,
        attempt_count=1,
        created_at_utc="2026-12-14T20:00:00Z",
        updated_at_utc="2026-12-14T20:00:00Z",
        result_code=None,
        resource_type=resource_type_value_for_kind(kind),
        correlation_id=operation_id,
    )


def evidence(
    op=None,
    *,
    service_instance_id=SERVICE_ID,
    run_id=None,
    operation_id=None,
    resource_key=None,
    resource_type=None,
    observation=NativeObservation.OWNED_ACTIVE,
    observed_at_utc=NOW,
    identity=_DEFAULT_IDENTITY,
    status=RecoveryEvidenceStatus.COMPLETE,
    schema_version=EVIDENCE_SCHEMA_VERSION,
):
    op = op or operation()
    resource_type = resource_type or resource_type_for_operation(op)
    if identity is _DEFAULT_IDENTITY:
        identity = NativeIdentityEvidence(
            resource_type=resource_type,
            stable_id="native-object-01",
            generation="generation-01",
            attributes=(("source", "synthetic-test"),),
        )
    return RecoveryEvidence(
        schema_version=schema_version,
        service_instance_id=service_instance_id,
        run_id=run_id or op.run_id,
        operation_id=operation_id or op.operation_id,
        resource_key=resource_key or op.resource_key,
        resource_type=resource_type,
        observation=observation,
        observed_at_utc=observed_at_utc,
        native_identity=identity,
        evidence_status=status,
    )


def validate(item, op=None, **kwargs):
    return validate_recovery_evidence_binding(
        item, op or operation(), service_instance_id=SERVICE_ID,
        now_utc=NOW, **kwargs,
    )


def test_complete_evidence_validates_exact_durable_binding():
    op = operation()
    item = evidence(op)
    assert validate(item, op) is item


@pytest.mark.parametrize(
    "field,value",
    [
        ("service_instance_id", "service-install-02"),
        ("run_id", "run-02"),
        ("operation_id", "operation-02"),
        ("resource_key", "resource-02"),
        ("resource_type", RecoveryResourceType.IPC_ENDPOINT),
    ],
)
def test_cross_instance_run_operation_resource_or_type_evidence_is_rejected(field, value):
    op = operation()
    item = evidence(op, **{field: value})
    with pytest.raises(ServiceStateStoreError, match="does not match"):
        validate(item, op)


def test_stale_evidence_is_rejected():
    op = operation()
    item = evidence(op, observed_at_utc="2026-12-14T20:00:00Z")
    with pytest.raises(ServiceStateStoreError, match="stale"):
        validate(item, op, max_age=timedelta(minutes=1))


def test_future_evidence_is_rejected():
    op = operation()
    item = evidence(op, observed_at_utc="2026-12-14T20:31:00Z")
    with pytest.raises(ServiceStateStoreError, match="future"):
        validate(item, op)


@pytest.mark.parametrize(
    "kind,expected",
    [
        (ResourceOperationKind.CREATE_WORKSPACE, RecoveryResourceType.WORKSPACE),
        (ResourceOperationKind.RELEASE_WORKSPACE, RecoveryResourceType.WORKSPACE),
        (ResourceOperationKind.CREATE_PROFILE, RecoveryResourceType.APPCONTAINER_PROFILE),
        (ResourceOperationKind.DELETE_PROFILE, RecoveryResourceType.APPCONTAINER_PROFILE),
        (ResourceOperationKind.CREATE_IPC, RecoveryResourceType.IPC_ENDPOINT),
        (ResourceOperationKind.CLOSE_IPC, RecoveryResourceType.IPC_ENDPOINT),
        (ResourceOperationKind.CREATE_WORKER, RecoveryResourceType.WORKER_PROCESS),
        (ResourceOperationKind.TERMINATE_WORKER, RecoveryResourceType.WORKER_PROCESS),
        (ResourceOperationKind.ASSIGN_JOB, RecoveryResourceType.JOB_OBJECT),
        (ResourceOperationKind.APPLY_STORAGE_POLICY, RecoveryResourceType.STORAGE_POLICY),
        (ResourceOperationKind.RESUME_WORKER, RecoveryResourceType.WORKER_PROCESS),
        (ResourceOperationKind.RELEASE_IDENTITY, RecoveryResourceType.SERVICE_IDENTITY),
    ],
)
def test_every_registered_operation_kind_has_a_closed_resource_type(kind, expected):
    assert resource_type_for_operation(operation(kind=kind)) is expected


def test_native_identity_requires_matching_resource_type():
    wrong_identity = NativeIdentityEvidence(
        RecoveryResourceType.WORKSPACE, "native-object-01", "generation-01",
    )
    with pytest.raises(ServiceStateStoreError, match="does not match"):
        evidence(resource_type=RecoveryResourceType.IPC_ENDPOINT, identity=wrong_identity)


def test_native_identity_rejects_duplicate_attribute_keys():
    with pytest.raises(ServiceStateStoreError, match="unique"):
        NativeIdentityEvidence(
            RecoveryResourceType.WORKSPACE,
            "native-object-01",
            "generation-01",
            (("volume", "one"), ("volume", "two")),
        )


def test_native_identity_rejects_unbounded_or_untyped_attributes():
    with pytest.raises(ServiceStateStoreError, match="key/value"):
        NativeIdentityEvidence(
            RecoveryResourceType.WORKSPACE,
            "native-object-01",
            "generation-01",
            (("volume", "one", "extra"),),
        )


def test_unknown_schema_version_fails_closed():
    with pytest.raises(ServiceStateStoreError, match="schema version"):
        evidence(schema_version=EVIDENCE_SCHEMA_VERSION + 1)


def test_unregistered_observation_fails_closed():
    with pytest.raises(ServiceStateStoreError, match="observation"):
        evidence(observation="ABSENT_CONFIRMED")


@pytest.mark.parametrize(
    "status,observation",
    [
        (RecoveryEvidenceStatus.INCOMPLETE, NativeObservation.OWNED_ACTIVE),
        (RecoveryEvidenceStatus.CONFLICT, NativeObservation.ABSENT_CONFIRMED),
    ],
)
def test_incomplete_or_conflicting_evidence_cannot_claim_favorable_observation(status, observation):
    with pytest.raises(ServiceStateStoreError, match="must be AMBIGUOUS"):
        evidence(status=status, observation=observation)


def test_complete_evidence_requires_typed_native_identity():
    with pytest.raises(ServiceStateStoreError, match="requires native identity"):
        evidence(identity=None, status=RecoveryEvidenceStatus.COMPLETE)


def test_ambiguous_observation_cannot_be_marked_complete():
    with pytest.raises(ServiceStateStoreError, match="ambiguous/conflict"):
        evidence(observation=NativeObservation.AMBIGUOUS)


def test_wrong_operation_record_type_is_rejected():
    with pytest.raises(ServiceStateStoreError, match="ResourceOperationRecord"):
        validate_recovery_evidence_binding(
            evidence(), object(), service_instance_id=SERVICE_ID, now_utc=NOW,
        )


def test_provider_identity_is_not_part_of_evidence_claim():
    item = evidence()
    assert not hasattr(item, "authority")
    assert not hasattr(item, "provider_authenticated")


def test_incomplete_evidence_is_rejected_by_durable_binding_validator():
    op = operation()
    item = evidence(
        op,
        observation=NativeObservation.AMBIGUOUS,
        status=RecoveryEvidenceStatus.INCOMPLETE,
    )
    with pytest.raises(ServiceStateStoreError, match="incomplete or conflicting"):
        validate(item, op)


def test_conflicting_evidence_is_rejected_by_durable_binding_validator():
    op = operation()
    item = evidence(
        op,
        observation=NativeObservation.AMBIGUOUS,
        status=RecoveryEvidenceStatus.CONFLICT,
    )
    with pytest.raises(ServiceStateStoreError, match="incomplete or conflicting"):
        validate(item, op)


def test_absence_claim_still_requires_complete_identity_bound_evidence():
    op = operation()
    item = evidence(op, observation=NativeObservation.ABSENT_CONFIRMED)
    assert validate(item, op).observation is NativeObservation.ABSENT_CONFIRMED
