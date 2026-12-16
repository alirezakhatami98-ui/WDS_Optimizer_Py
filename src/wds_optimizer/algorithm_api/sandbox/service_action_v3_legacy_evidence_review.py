"""Read-only evidence review for immutable archived v2 operations.

This adapter deliberately reuses the legacy v2 evidence contract. It does not
reinterpret archived operations as v3 action attempts, authenticate providers,
or authorize native cleanup, termination, release, or Worker resume.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
import re
from typing import Callable

from .service_recovery_evidence import (
    RecoveryEvidence,
    validate_recovery_evidence_binding,
)
from .service_state_store import (
    LegacyResourceOperationRecord,
    ResourceOperationPhase,
    ServiceStateStoreError,
)


class LegacyEndpointEvidenceStatus(str, Enum):
    PROVIDER_NOT_CONFIGURED = "PROVIDER_NOT_CONFIGURED"
    EVIDENCE_NOT_AVAILABLE = "EVIDENCE_NOT_AVAILABLE"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    MULTIPLE_EVIDENCE_ITEMS = "MULTIPLE_EVIDENCE_ITEMS"
    EVIDENCE_REJECTED = "EVIDENCE_REJECTED"
    ACCEPTED_UNVERIFIED = "ACCEPTED_UNVERIFIED"


@dataclass(frozen=True, slots=True)
class ArchivedOperationEvidenceAssessment:
    operation_id: str
    run_id: str
    resource_key: str
    resource_type: str
    phase: str
    status: LegacyEndpointEvidenceStatus
    observation: str | None
    reason_code: str | None


@dataclass(frozen=True, slots=True)
class ArchivedLegacyEvidenceReview:
    run_id: str
    service_instance_id: str
    operation_assessments: tuple[ArchivedOperationEvidenceAssessment, ...]

    @property
    def accepted_unverified_count(self) -> int:
        return sum(
            item.status is LegacyEndpointEvidenceStatus.ACCEPTED_UNVERIFIED
            for item in self.operation_assessments
        )


LegacyEvidenceProvider = Callable[
    [LegacyResourceOperationRecord],
    RecoveryEvidence | None,
]


def review_archived_legacy_evidence(
    *,
    run_id: str,
    service_instance_id: str,
    operations: tuple[LegacyResourceOperationRecord, ...],
    evidence_provider: LegacyEvidenceProvider | None,
    now_utc: str,
    max_age: timedelta = timedelta(minutes=5),
) -> ArchivedLegacyEvidenceReview:
    """Review pending archive rows using exact legacy evidence bindings.

    The caller must pass archived records read from the same immutable v3
    database snapshot used for its legacy recovery assessment. Provider calls
    occur only after that snapshot has been closed. A valid result is still
    UNVERIFIED because this module does not authenticate the provider.
    """
    token_pattern = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"
    if not isinstance(run_id, str) or not re.fullmatch(token_pattern, run_id):
        raise ServiceStateStoreError("run_id must be a bounded opaque token.")
    if not isinstance(service_instance_id, str) or not re.fullmatch(token_pattern, service_instance_id):
        raise ServiceStateStoreError("service_instance_id must be a bounded opaque token.")
    if not isinstance(operations, tuple) or any(
        not isinstance(item, LegacyResourceOperationRecord) for item in operations
    ):
        raise ServiceStateStoreError("operations must be archived legacy records.")
    if any(item.run_id != run_id for item in operations):
        raise ServiceStateStoreError("Archived operation belongs to another Run.")
    if len({item.operation_id for item in operations}) != len(operations):
        raise ServiceStateStoreError("Archived operation IDs must be unique.")
    if not isinstance(now_utc, str) or not now_utc:
        raise ServiceStateStoreError("now_utc must be an explicit UTC timestamp.")
    if not isinstance(max_age, timedelta) or max_age <= timedelta(0):
        raise ServiceStateStoreError("max_age must be a positive timedelta.")

    results: list[ArchivedOperationEvidenceAssessment] = []
    pending = tuple(
        item for item in operations
        if item.phase is not ResourceOperationPhase.RELEASED_CONFIRMED
    )
    for operation in pending:
        identity = dict(
            operation_id=operation.operation_id,
            run_id=operation.run_id,
            resource_key=operation.resource_key,
            resource_type=operation.resource_type,
            phase=operation.phase.value,
        )
        if evidence_provider is None:
            results.append(ArchivedOperationEvidenceAssessment(
                **identity,
                status=LegacyEndpointEvidenceStatus.PROVIDER_NOT_CONFIGURED,
                observation=None,
                reason_code="PROVIDER_NOT_CONFIGURED",
            ))
            continue
        try:
            supplied = evidence_provider(operation)
        except Exception:
            results.append(ArchivedOperationEvidenceAssessment(
                **identity,
                status=LegacyEndpointEvidenceStatus.PROVIDER_ERROR,
                observation=None,
                reason_code="PROVIDER_ERROR",
            ))
            continue

        if supplied is None:
            status = LegacyEndpointEvidenceStatus.EVIDENCE_NOT_AVAILABLE
            reason = "EVIDENCE_NOT_AVAILABLE"
        elif isinstance(supplied, (tuple, list)):
            status = LegacyEndpointEvidenceStatus.MULTIPLE_EVIDENCE_ITEMS
            reason = "MULTIPLE_EVIDENCE_ITEMS"
        else:
            try:
                validated = validate_recovery_evidence_binding(
                    supplied,
                    operation,
                    service_instance_id=service_instance_id,
                    now_utc=now_utc,
                    max_age=max_age,
                )
            except (ServiceStateStoreError, TypeError, ValueError):
                status = LegacyEndpointEvidenceStatus.EVIDENCE_REJECTED
                reason = "EVIDENCE_REJECTED"
            else:
                results.append(ArchivedOperationEvidenceAssessment(
                    **identity,
                    status=LegacyEndpointEvidenceStatus.ACCEPTED_UNVERIFIED,
                    observation=validated.observation.value,
                    reason_code=None,
                ))
                continue

        results.append(ArchivedOperationEvidenceAssessment(
            **identity,
            status=status,
            observation=None,
            reason_code=reason,
        ))

    return ArchivedLegacyEvidenceReview(
        run_id=run_id,
        service_instance_id=service_instance_id,
        operation_assessments=tuple(results),
    )


__all__ = [
    "ArchivedLegacyEvidenceReview",
    "ArchivedOperationEvidenceAssessment",
    "LegacyEndpointEvidenceStatus",
    "LegacyEvidenceProvider",
    "review_archived_legacy_evidence",
]
