"""Version-specific, read-only startup recovery assessment adapters.

This module connects the typed Store selection to the existing v2/v3 recovery
reviewers and feeds only their conservative results into the pure readiness
classifier. It never authenticates native evidence or enables capacity.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .service_action_v3_startup_review import (
    StartupReviewError,
    V3StartupRecoveryReport,
    review_v3_startup_recovery,
)
from .service_recovery import (
    ServiceRecoveryOrchestrator,
    StartupRecoveryReport as V2StartupRecoveryReport,
)
from .service_startup_readiness import (
    ServiceStartupReadiness,
    StartupGate,
    StartupGateResult,
    StartupGateStatus,
    evaluate_service_startup_readiness,
)
from .service_store_dispatch import (
    ServiceStoreSelection,
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
)


@dataclass(frozen=True, slots=True)
class ServiceStartupAssessment:
    """Immutable readiness and recovery summary for one selected Store."""

    schema_version: int
    service_instance_id: str
    readiness: ServiceStartupReadiness
    review_completed: bool
    unresolved_run_ids: tuple[str, ...]
    recovery_issue_code: str | None


_NATIVE_GATES = (
    (StartupGate.SERVICE_PROCESS_IDENTITY, "SERVICE_IDENTITY_UNVERIFIED"),
    (StartupGate.SERVICE_CODE_INTEGRITY, "SERVICE_CODE_INTEGRITY_UNVERIFIED"),
    (StartupGate.PRIVATE_DATA_ACL, "PRIVATE_DATA_ACL_UNVERIFIED"),
    (StartupGate.AUTHENTICATED_TRANSPORT, "AUTHENTICATED_TRANSPORT_UNVERIFIED"),
    (StartupGate.HOST_AUTHENTICATION, "HOST_AUTHENTICATION_UNVERIFIED"),
    (StartupGate.NATIVE_EVIDENCE_AUTHORITY, "NATIVE_EVIDENCE_AUTHORITY_UNVERIFIED"),
    (StartupGate.STORAGE_ENFORCEMENT, "STORAGE_ENFORCEMENT_UNVERIFIED"),
    (StartupGate.RESOURCE_POLICY_VERIFICATION, "RESOURCE_POLICY_UNVERIFIED"),
    (StartupGate.CAPACITY_ACCOUNTING, "CAPACITY_ACCOUNTING_UNVERIFIED"),
)


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _validate_now(now_utc: str | None) -> str:
    value = _utc_now() if now_utc is None else now_utc
    if not isinstance(value, str) or not value:
        raise ValueError("now_utc must be a non-empty UTC timestamp.")
    return value


def assess_service_startup(
    selection: ServiceStoreSelection,
    *,
    now_utc: str | None = None,
) -> ServiceStartupAssessment:
    """Run the selected version's read-only startup reviewer and classify gates.

    No native evidence provider is accepted here: the current provider
    interfaces are not authenticated authority boundaries. Consequently all
    OS/native gates remain UNVERIFIED and capacity remains UNKNOWN.
    """
    if not isinstance(selection, (V2ServiceStoreSelection, V3ServiceStoreSelection)):
        raise TypeError("selection must be a typed v2 or v3 Service Store selection.")
    timestamp = _validate_now(now_utc)

    gates: dict[StartupGate, StartupGateResult] = {
        StartupGate.DATABASE_SELECTION: StartupGateResult(
            StartupGate.DATABASE_SELECTION, StartupGateStatus.VERIFIED
        ),
    }
    unresolved_run_ids: tuple[str, ...] = ()
    review_completed = False
    recovery_issue_code: str | None = None
    operator_review_required = False

    if isinstance(selection, V2ServiceStoreSelection):
        try:
            report: V2StartupRecoveryReport = ServiceRecoveryOrchestrator(
                selection.store
            ).assess_startup(now_utc=timestamp)
            review_completed = True
            unresolved_run_ids = report.unresolved_run_ids
            operator_review_required = bool(unresolved_run_ids)
            gates[StartupGate.JOURNAL_INTEGRITY] = StartupGateResult(
                StartupGate.JOURNAL_INTEGRITY, StartupGateStatus.VERIFIED
            )
            gates[StartupGate.RECOVERY_REVIEW] = StartupGateResult(
                StartupGate.RECOVERY_REVIEW,
                StartupGateStatus.UNVERIFIED if operator_review_required
                else StartupGateStatus.VERIFIED,
                "RECOVERY_REQUIRES_OPERATOR_REVIEW" if operator_review_required else None,
            )
        except Exception:
            recovery_issue_code = "V2_STARTUP_REVIEW_FAILED"
            operator_review_required = True
            gates[StartupGate.JOURNAL_INTEGRITY] = StartupGateResult(
                StartupGate.JOURNAL_INTEGRITY,
                StartupGateStatus.FAILED,
                "V2_JOURNAL_REVIEW_FAILED",
            )
            gates[StartupGate.RECOVERY_REVIEW] = StartupGateResult(
                StartupGate.RECOVERY_REVIEW,
                StartupGateStatus.FAILED,
                recovery_issue_code,
            )
    else:
        try:
            report: V3StartupRecoveryReport = review_v3_startup_recovery(
                selection.store, selection.verifier, now_utc=timestamp,
            )
            review_completed = True
            unresolved_run_ids = report.unresolved_run_ids
            operator_review_required = report.requires_operator_review
            if report.journal_valid:
                gates[StartupGate.JOURNAL_INTEGRITY] = StartupGateResult(
                    StartupGate.JOURNAL_INTEGRITY, StartupGateStatus.VERIFIED
                )
                gates[StartupGate.RECOVERY_REVIEW] = StartupGateResult(
                    StartupGate.RECOVERY_REVIEW,
                    StartupGateStatus.UNVERIFIED if operator_review_required
                    else StartupGateStatus.VERIFIED,
                    "RECOVERY_REQUIRES_OPERATOR_REVIEW" if operator_review_required else None,
                )
            else:
                operator_review_required = True
                gates[StartupGate.JOURNAL_INTEGRITY] = StartupGateResult(
                    StartupGate.JOURNAL_INTEGRITY,
                    StartupGateStatus.FAILED,
                    "V3_JOURNAL_INVALID",
                )
                gates[StartupGate.RECOVERY_REVIEW] = StartupGateResult(
                    StartupGate.RECOVERY_REVIEW,
                    StartupGateStatus.FAILED,
                    "V3_STARTUP_REVIEW_BLOCKED",
                )
                recovery_issue_code = "V3_JOURNAL_INVALID"
        except (StartupReviewError, Exception):
            recovery_issue_code = "V3_STARTUP_REVIEW_FAILED"
            operator_review_required = True
            gates[StartupGate.JOURNAL_INTEGRITY] = StartupGateResult(
                StartupGate.JOURNAL_INTEGRITY,
                StartupGateStatus.FAILED,
                "V3_JOURNAL_REVIEW_FAILED",
            )
            gates[StartupGate.RECOVERY_REVIEW] = StartupGateResult(
                StartupGate.RECOVERY_REVIEW,
                StartupGateStatus.FAILED,
                recovery_issue_code,
            )

    for gate, issue_code in _NATIVE_GATES:
        gates[gate] = StartupGateResult(
            gate, StartupGateStatus.UNVERIFIED, issue_code
        )

    readiness = evaluate_service_startup_readiness(
        tuple(gates[gate] for gate in StartupGate),
        operator_review_required=operator_review_required,
    )
    return ServiceStartupAssessment(
        schema_version=selection.schema_version,
        service_instance_id=selection.service_instance_id,
        readiness=readiness,
        review_completed=review_completed,
        unresolved_run_ids=unresolved_run_ids,
        recovery_issue_code=recovery_issue_code,
    )


__all__ = ["ServiceStartupAssessment", "assess_service_startup"]
