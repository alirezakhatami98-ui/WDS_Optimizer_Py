from __future__ import annotations

from datetime import timedelta

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_evidence_review import (
    LegacyEndpointEvidenceStatus,
    review_archived_legacy_evidence,
)
from wds_optimizer.algorithm_api.sandbox.service_recovery_evidence import (
    EVIDENCE_SCHEMA_VERSION,
    NativeIdentityEvidence,
    RecoveryEvidence,
    RecoveryEvidenceStatus,
    resource_type_for_operation,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    LegacyResourceOperationRecord,
    NativeObservation,
    ResourceOperationKind,
    ResourceOperationPhase,
    ServiceStateStoreError,
    resource_type_value_for_kind,
)


NOW = "2026-12-16T20:30:00Z"
SERVICE_ID = "service-test-01"


def operation(*, operation_id="operation-01", phase=ResourceOperationPhase.INTENT_RECORDED):
    kind = ResourceOperationKind.CREATE_WORKSPACE
    return LegacyResourceOperationRecord(
        operation_id=operation_id,
        run_id="run-test-01",
        kind=kind,
        resource_key="workspace-01",
        phase=phase,
        attempt_count=1,
        created_at_utc="2026-12-16T20:00:00Z",
        updated_at_utc="2026-12-16T20:00:00Z",
        result_code=None,
        resource_type=resource_type_value_for_kind(kind),
        correlation_id=operation_id,
    )


def evidence(item, *, service_instance_id=SERVICE_ID, observed_at_utc=NOW):
    resource_type = resource_type_for_operation(item)
    return RecoveryEvidence(
        schema_version=EVIDENCE_SCHEMA_VERSION,
        service_instance_id=service_instance_id,
        run_id=item.run_id,
        operation_id=item.operation_id,
        resource_key=item.resource_key,
        resource_type=resource_type,
        observation=NativeObservation.OWNED_ACTIVE,
        observed_at_utc=observed_at_utc,
        native_identity=NativeIdentityEvidence(
            resource_type=resource_type,
            stable_id="native-workspace-01",
            generation="generation-01",
        ),
        evidence_status=RecoveryEvidenceStatus.COMPLETE,
    )


def review(operations, provider, **kwargs):
    return review_archived_legacy_evidence(
        run_id="run-test-01",
        service_instance_id=SERVICE_ID,
        operations=operations,
        evidence_provider=provider,
        now_utc=NOW,
        **kwargs,
    )


def test_valid_archived_evidence_is_accepted_but_remains_unverified():
    item = operation()
    result = review((item,), lambda archived: evidence(archived))
    assert result.accepted_unverified_count == 1
    assessment = result.operation_assessments[0]
    assert assessment.status is LegacyEndpointEvidenceStatus.ACCEPTED_UNVERIFIED
    assert assessment.observation == NativeObservation.OWNED_ACTIVE.value


def test_missing_provider_and_missing_evidence_fail_closed():
    item = operation()
    no_provider = review((item,), None)
    missing = review((item,), lambda archived: None)
    assert no_provider.operation_assessments[0].status is LegacyEndpointEvidenceStatus.PROVIDER_NOT_CONFIGURED
    assert missing.operation_assessments[0].status is LegacyEndpointEvidenceStatus.EVIDENCE_NOT_AVAILABLE


def test_provider_exception_and_multiple_results_fail_closed():
    item = operation()

    def raises(_):
        raise RuntimeError("synthetic provider failure")

    failed = review((item,), raises)
    multiple = review((item,), lambda _: (evidence(item), evidence(item)))
    assert failed.operation_assessments[0].status is LegacyEndpointEvidenceStatus.PROVIDER_ERROR
    assert multiple.operation_assessments[0].status is LegacyEndpointEvidenceStatus.MULTIPLE_EVIDENCE_ITEMS


def test_wrong_run_service_operation_or_resource_binding_is_rejected():
    item = operation()
    wrong_service = evidence(item, service_instance_id="service-other-01")
    result = review((item,), lambda _: wrong_service)
    assert result.operation_assessments[0].status is LegacyEndpointEvidenceStatus.EVIDENCE_REJECTED


def test_stale_evidence_is_rejected():
    item = operation()
    stale = evidence(item, observed_at_utc="2026-12-16T20:00:00Z")
    result = review((item,), lambda _: stale, max_age=timedelta(minutes=1))
    assert result.operation_assessments[0].status is LegacyEndpointEvidenceStatus.EVIDENCE_REJECTED


def test_released_archive_rows_are_not_sent_to_provider():
    released = operation(phase=ResourceOperationPhase.RELEASED_CONFIRMED)
    calls = []
    result = review((released,), lambda item: calls.append(item))
    assert calls == []
    assert result.operation_assessments == ()


def test_duplicate_ids_cross_run_rows_and_invalid_inputs_are_rejected():
    item = operation()
    with pytest.raises(ServiceStateStoreError, match="unique"):
        review((item, item), lambda _: evidence(item))
    foreign = LegacyResourceOperationRecord(
        **{**item.__dict__, "run_id": "run-other-01"}
    )
    with pytest.raises(ServiceStateStoreError, match="another Run"):
        review((foreign,), lambda _: None)


def test_no_native_cleanup_or_authority_claim_is_exposed():
    item = operation()
    result = review((item,), lambda archived: evidence(archived))
    assessment = result.operation_assessments[0]
    assert not hasattr(assessment, "authority")
    assert not hasattr(assessment, "authorized_action")
    assert not hasattr(result, "cleanup")
