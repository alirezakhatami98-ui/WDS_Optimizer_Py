from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceEndpoint,
    ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_evidence import (
    V3_EVIDENCE_SCHEMA_VERSION,
    V3EvidenceAuthority,
    V3EvidenceStatus,
    V3NativeIdentityEvidence,
    V3RecoveryEvidence,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_evidence_review import (
    EndpointEvidenceReviewStatus,
    review_v3_recovery_evidence,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_recovery import (
    RecoveryAssessmentStatus,
    V3RecoveryAssessment,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
    PersistedActionEndpoint,
    PersistedActionIntent,
)

NOW = "2026-12-15T20:00:00Z"
SERVICE_ID = "service-instance-01"


def _attempt():
    endpoint = PersistedActionEndpoint(
        role="primary",
        ordinal=0,
        endpoint=ResourceEndpoint("run-01", "workspace-01", ResourceType.WORKSPACE),
        sequence=2,
    )
    return PersistedActionIntent(
        operation_id="operation-01",
        run_id="run-01",
        kind=ActionKind.CREATE_WORKSPACE,
        phase=ActionPhase.APPLIED_UNCONFIRMED,
        phase_version=1,
        correlation_id="correlation-01",
        semantic_digest="a" * 64,
        journal_order=1,
        endpoints=(endpoint,),
        prerequisite_operation_ids=(),
        created_at_utc=NOW,
        updated_at_utc=NOW,
    )


def _assessment(attempt=None, *, status=RecoveryAssessmentStatus.ACTION_ATTEMPTS_REQUIRE_REVIEW,
                journal_valid=True, legacy=()):
    attempt = attempt or _attempt()
    return V3RecoveryAssessment(
        run_id="run-01",
        service_instance_id=SERVICE_ID,
        status=status,
        journal_valid=journal_valid,
        unresolved_action_attempts=(attempt,),
        unresolved_legacy_quarantine=tuple(legacy),
        verification_issue_codes=(),
    )


def _evidence(attempt, endpoint, **overrides):
    values = dict(
        schema_version=V3_EVIDENCE_SCHEMA_VERSION,
        service_instance_id=SERVICE_ID,
        run_id=attempt.run_id,
        operation_id=attempt.operation_id,
        action_kind=attempt.kind,
        endpoint_role=endpoint.role,
        endpoint_ordinal=endpoint.ordinal,
        resource_key=endpoint.endpoint.resource_key,
        resource_type=endpoint.endpoint.resource_type,
        resource_sequence=endpoint.sequence,
        observation=__import__(
            "wds_optimizer.algorithm_api.sandbox.service_state_store",
            fromlist=["NativeObservation"],
        ).NativeObservation.OWNED_ACTIVE,
        observed_at_utc=NOW,
        native_identity=V3NativeIdentityEvidence(
            endpoint.endpoint.resource_type,
            "native-object-01",
            "generation-01",
        ),
        evidence_status=V3EvidenceStatus.COMPLETE,
    )
    values.update(overrides)
    if "resource_type" in overrides and "native_identity" not in overrides:
        values["native_identity"] = V3NativeIdentityEvidence(
            overrides["resource_type"], "native-object-01", "generation-01"
        )
    return V3RecoveryEvidence(**values)


def test_missing_provider_is_reported_for_each_endpoint_without_claiming_absence():
    assessment = _assessment()
    result = review_v3_recovery_evidence(assessment, None, now_utc=NOW)

    assert result.recovery_assessment is assessment
    assert len(result.endpoint_assessments) == 1
    item = result.endpoint_assessments[0]
    assert item.status is EndpointEvidenceReviewStatus.PROVIDER_NOT_CONFIGURED
    assert item.reason_code == "PROVIDER_NOT_CONFIGURED"
    assert item.observation is None
    assert item.authority is None


def test_exact_fresh_complete_evidence_is_accepted_but_remains_unverified():
    assessment = _assessment()
    attempt = assessment.unresolved_action_attempts[0]
    endpoint = attempt.endpoints[0]

    result = review_v3_recovery_evidence(
        assessment,
        lambda received_attempt, received_endpoint: _evidence(
            received_attempt, received_endpoint
        ),
        now_utc=NOW,
    )

    item = result.endpoint_assessments[0]
    assert item.status is EndpointEvidenceReviewStatus.ACCEPTED_UNVERIFIED
    assert item.authority is V3EvidenceAuthority.UNVERIFIED
    assert item.observation == "OWNED_ACTIVE"
    assert item.reason_code is None


def test_missing_provider_result_and_provider_exception_are_non_favorable():
    assessment = _assessment()
    missing = review_v3_recovery_evidence(
        assessment, lambda _attempt, _endpoint: None, now_utc=NOW
    )
    failed = review_v3_recovery_evidence(
        assessment,
        lambda _attempt, _endpoint: (_ for _ in ()).throw(RuntimeError("private detail")),
        now_utc=NOW,
    )

    assert missing.endpoint_assessments[0].status is EndpointEvidenceReviewStatus.EVIDENCE_NOT_AVAILABLE
    assert failed.endpoint_assessments[0].status is EndpointEvidenceReviewStatus.PROVIDER_ERROR
    assert failed.endpoint_assessments[0].reason_code == "PROVIDER_ERROR"


def test_binding_mismatch_and_stale_evidence_are_rejected():
    assessment = _assessment()
    attempt = assessment.unresolved_action_attempts[0]
    endpoint = attempt.endpoints[0]

    mismatch = review_v3_recovery_evidence(
        assessment,
        lambda a, e: _evidence(a, e, resource_sequence=e.sequence + 1),
        now_utc=NOW,
    )
    stale = review_v3_recovery_evidence(
        assessment,
        lambda a, e: _evidence(a, e, observed_at_utc="2026-12-15T19:00:00Z"),
        now_utc=NOW,
        max_age=timedelta(minutes=1),
    )

    assert mismatch.endpoint_assessments[0].status is EndpointEvidenceReviewStatus.EVIDENCE_REJECTED
    assert stale.endpoint_assessments[0].status is EndpointEvidenceReviewStatus.EVIDENCE_REJECTED


def test_multiple_or_duplicate_evidence_items_are_rejected():
    assessment = _assessment()

    def duplicate(attempt, endpoint):
        item = _evidence(attempt, endpoint)
        return (item, item)

    result = review_v3_recovery_evidence(assessment, duplicate, now_utc=NOW)

    assert result.endpoint_assessments[0].status is EndpointEvidenceReviewStatus.MULTIPLE_EVIDENCE_ITEMS
    assert result.endpoint_assessments[0].authority is None


def test_each_endpoint_requires_its_own_exact_evidence_and_sequence():
    attempt = _attempt()
    second = PersistedActionEndpoint(
        role="related",
        ordinal=0,
        endpoint=ResourceEndpoint("run-01", "profile-01", ResourceType.APPCONTAINER_PROFILE),
        sequence=5,
    )
    attempt = replace(attempt, endpoints=(attempt.endpoints[0], second))
    assessment = _assessment(attempt)
    calls = []

    def provider(received_attempt, endpoint):
        calls.append((endpoint.role, endpoint.ordinal, endpoint.sequence))
        if endpoint.role == "primary":
            return _evidence(received_attempt, endpoint)
        # Reusing the first endpoint's evidence for another endpoint must fail.
        return _evidence(received_attempt, received_attempt.endpoints[0])

    result = review_v3_recovery_evidence(assessment, provider, now_utc=NOW)

    assert calls == [("primary", 0, 2), ("related", 0, 5)]
    assert [item.status for item in result.endpoint_assessments] == [
        EndpointEvidenceReviewStatus.ACCEPTED_UNVERIFIED,
        EndpointEvidenceReviewStatus.EVIDENCE_REJECTED,
    ]


def test_invalid_journal_skips_provider_and_returns_no_endpoint_evidence():
    assessment = _assessment(status=RecoveryAssessmentStatus.JOURNAL_INVALID, journal_valid=False)
    called = []

    result = review_v3_recovery_evidence(
        assessment,
        lambda *_args: called.append(True),
        now_utc=NOW,
    )

    assert called == []
    assert result.endpoint_assessments == ()


def test_legacy_quarantine_remains_separate_from_v3_endpoint_evidence():
    legacy = object()
    assessment = _assessment(legacy=(legacy,))
    result = review_v3_recovery_evidence(assessment, None, now_utc=NOW)

    assert result.legacy_quarantine == (legacy,)
    assert result.recovery_assessment.unresolved_action_attempts == assessment.unresolved_action_attempts
    assert len(result.endpoint_assessments) == 1
