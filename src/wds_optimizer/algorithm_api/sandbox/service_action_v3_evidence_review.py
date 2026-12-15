"""Read-only evidence assessment over a v3 recovery snapshot.

Provider results remain untrusted claims. This module never changes the journal,
Run state, legacy quarantine, or native resources.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from typing import Callable

from .service_action_v3_evidence import (
    V3EvidenceAuthority,
    V3EvidenceError,
    V3RecoveryEvidence,
    validate_v3_recovery_evidence_binding,
)
from .service_action_v3_recovery import (
    RecoveryAssessmentStatus,
    V3RecoveryAssessment,
)
from .service_action_v3_store import PersistedActionEndpoint, PersistedActionIntent


class EndpointEvidenceReviewStatus(str, Enum):
    PROVIDER_NOT_CONFIGURED = "PROVIDER_NOT_CONFIGURED"
    EVIDENCE_NOT_AVAILABLE = "EVIDENCE_NOT_AVAILABLE"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    MULTIPLE_EVIDENCE_ITEMS = "MULTIPLE_EVIDENCE_ITEMS"
    EVIDENCE_REJECTED = "EVIDENCE_REJECTED"
    ACCEPTED_UNVERIFIED = "ACCEPTED_UNVERIFIED"


@dataclass(frozen=True, slots=True)
class V3EndpointEvidenceAssessment:
    """Evidence result for exactly one persisted endpoint of one action attempt."""

    operation_id: str
    endpoint_role: str
    endpoint_ordinal: int
    resource_key: str
    resource_type: str
    resource_sequence: int
    status: EndpointEvidenceReviewStatus
    authority: V3EvidenceAuthority | None
    observation: str | None
    reason_code: str | None


@dataclass(frozen=True, slots=True)
class V3RecoveryEvidenceAssessment:
    """Evidence review attached to, but separate from, the journal assessment."""

    recovery_assessment: V3RecoveryAssessment
    endpoint_assessments: tuple[V3EndpointEvidenceAssessment, ...]

    @property
    def legacy_quarantine(self):
        """Preserve v2 quarantine as its own record family."""
        return self.recovery_assessment.unresolved_legacy_quarantine


EvidenceProvider = Callable[
    [PersistedActionIntent, PersistedActionEndpoint],
    V3RecoveryEvidence | None,
]


def review_v3_recovery_evidence(
    assessment: V3RecoveryAssessment,
    evidence_provider: EvidenceProvider | None,
    *,
    now_utc: str,
    max_age: timedelta = timedelta(minutes=5),
) -> V3RecoveryEvidenceAssessment:
    """Assess one provider result per unresolved persisted endpoint.

    Provider exceptions, missing results, duplicate/multiple results, malformed
    values, stale timestamps, and binding mismatches remain non-favorable
    classifications. No result can authenticate the provider or authorize an
    action. The caller supplies an explicit clock value for deterministic review.
    """
    if not isinstance(assessment, V3RecoveryAssessment):
        raise TypeError("assessment must be a V3RecoveryAssessment.")
    if not isinstance(now_utc, str) or not now_utc:
        raise ValueError("now_utc must be an explicit UTC timestamp.")
    if not isinstance(max_age, timedelta) or max_age <= timedelta(0):
        raise ValueError("max_age must be a positive timedelta.")

    results: list[V3EndpointEvidenceAssessment] = []
    if (
        assessment.status is RecoveryAssessmentStatus.JOURNAL_INVALID
        or not assessment.journal_valid
    ):
        return V3RecoveryEvidenceAssessment(assessment, ())

    for attempt in assessment.unresolved_action_attempts:
        for endpoint in attempt.endpoints:
            identity = dict(
                operation_id=attempt.operation_id,
                endpoint_role=endpoint.role,
                endpoint_ordinal=endpoint.ordinal,
                resource_key=endpoint.endpoint.resource_key,
                resource_type=endpoint.endpoint.resource_type.value,
                resource_sequence=endpoint.sequence,
            )
            if evidence_provider is None:
                results.append(V3EndpointEvidenceAssessment(
                    **identity,
                    status=EndpointEvidenceReviewStatus.PROVIDER_NOT_CONFIGURED,
                    authority=None,
                    observation=None,
                    reason_code="PROVIDER_NOT_CONFIGURED",
                ))
                continue

            try:
                supplied = evidence_provider(attempt, endpoint)
            except Exception:
                results.append(V3EndpointEvidenceAssessment(
                    **identity,
                    status=EndpointEvidenceReviewStatus.PROVIDER_ERROR,
                    authority=None,
                    observation=None,
                    reason_code="PROVIDER_ERROR",
                ))
                continue

            if supplied is None:
                status = EndpointEvidenceReviewStatus.EVIDENCE_NOT_AVAILABLE
                reason = "EVIDENCE_NOT_AVAILABLE"
            elif isinstance(supplied, (tuple, list)):
                status = EndpointEvidenceReviewStatus.MULTIPLE_EVIDENCE_ITEMS
                reason = "MULTIPLE_EVIDENCE_ITEMS"
            else:
                try:
                    validated = validate_v3_recovery_evidence_binding(
                        supplied,
                        attempt,
                        endpoint,
                        service_instance_id=assessment.service_instance_id,
                        now_utc=now_utc,
                        max_age=max_age,
                    )
                except (V3EvidenceError, TypeError, ValueError):
                    status = EndpointEvidenceReviewStatus.EVIDENCE_REJECTED
                    reason = "EVIDENCE_REJECTED"
                else:
                    results.append(V3EndpointEvidenceAssessment(
                        **identity,
                        status=EndpointEvidenceReviewStatus.ACCEPTED_UNVERIFIED,
                        authority=validated.authority,
                        observation=validated.observation.value,
                        reason_code=None,
                    ))
                    continue

            results.append(V3EndpointEvidenceAssessment(
                **identity,
                status=status,
                authority=None,
                observation=None,
                reason_code=reason,
            ))

    return V3RecoveryEvidenceAssessment(
        recovery_assessment=assessment,
        endpoint_assessments=tuple(results),
    )


__all__ = [
    "EndpointEvidenceReviewStatus",
    "EvidenceProvider",
    "V3EndpointEvidenceAssessment",
    "V3RecoveryEvidenceAssessment",
    "review_v3_recovery_evidence",
]
