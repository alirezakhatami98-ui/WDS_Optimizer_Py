"""Read-only aggregate startup recovery review for the full Service schema v3.

Candidate enumeration, journal verification, v3 action reads, archived-v2
operation reads, and legacy-quarantine reads share one SQLite snapshot.
Evidence providers are invoked only after that snapshot has been closed.
No result authenticates a provider or authorizes native cleanup or execution.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from typing import Callable

from .service_action_v3_evidence import V3RecoveryEvidence
from .service_action_v3_evidence_review import (
    EvidenceProvider,
    V3RecoveryEvidenceAssessment,
    review_v3_recovery_evidence,
)
from .service_action_v3_legacy_evidence_review import (
    ArchivedLegacyEvidenceReview,
    LegacyEvidenceProvider,
    review_archived_legacy_evidence,
)
from .service_action_v3_legacy_recovery import (
    V3LegacyRecoveryAssessment,
    classify_archived_legacy_recovery,
)
from .service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from .service_action_v3_recovery import (
    RecoveryAssessmentError,
    RecoveryAssessmentStatus,
    V3RecoveryAssessment,
)
from .service_action_v3_store import (
    ActionV3StoreError,
    V3RunRecoveryCandidate,
)
from .service_state_store import LegacyResourceOperationRecord


class StartupReviewError(RuntimeError):
    """The aggregate startup review could not be completed safely."""


class StartupRunStatus(str, Enum):
    JOURNAL_INVALID = "JOURNAL_INVALID"
    LEGACY_QUARANTINE_PRESENT = "LEGACY_QUARANTINE_PRESENT"
    ACTION_ATTEMPTS_REQUIRE_REVIEW = "ACTION_ATTEMPTS_REQUIRE_REVIEW"
    LEGACY_RECOVERY_REQUIRES_REVIEW = "LEGACY_RECOVERY_REQUIRES_REVIEW"
    RECOVERY_FLAG_REQUIRES_REVIEW = "RECOVERY_FLAG_REQUIRES_REVIEW"
    NO_UNRESOLVED_RECORDS = "NO_UNRESOLVED_RECORDS"


@dataclass(frozen=True, slots=True)
class V3StartupRunReview:
    candidate: V3RunRecoveryCandidate
    recovery: V3RecoveryEvidenceAssessment
    legacy_recovery: V3LegacyRecoveryAssessment
    legacy_evidence: ArchivedLegacyEvidenceReview | None
    legacy_evidence_suppressed_by_quarantine: bool
    status: StartupRunStatus

    @property
    def requires_operator_review(self) -> bool:
        # Even ACCEPTED_UNVERIFIED evidence is not authority to take action.
        return self.status is not StartupRunStatus.NO_UNRESOLVED_RECORDS


@dataclass(frozen=True, slots=True)
class V3StartupRecoveryReport:
    service_instance_id: str
    journal_valid: bool
    verification_issue_codes: tuple[str, ...]
    run_reviews: tuple[V3StartupRunReview, ...]

    @property
    def requires_operator_review(self) -> bool:
        return any(item.requires_operator_review for item in self.run_reviews)

    @property
    def unresolved_run_ids(self) -> tuple[str, ...]:
        return tuple(
            item.candidate.run_id
            for item in self.run_reviews
            if item.requires_operator_review
        )


@dataclass(frozen=True, slots=True)
class _RunSnapshot:
    candidate: V3RunRecoveryCandidate
    recovery: V3RecoveryAssessment
    archived_operations: tuple[LegacyResourceOperationRecord, ...]
    legacy_recovery: V3LegacyRecoveryAssessment


def review_v3_startup_recovery(
    store: SQLiteProductionActionV3Store,
    verifier: SQLiteProductionActionV3Verifier,
    *,
    now_utc: str,
    v3_evidence_provider: EvidenceProvider | None = None,
    legacy_evidence_provider: LegacyEvidenceProvider | None = None,
    max_age: timedelta = timedelta(minutes=5),
) -> V3StartupRecoveryReport:
    """Compose v3 and archived-v2 recovery reviews without changing state.

    All database-derived inputs are captured from one read snapshot. Both
    evidence-provider families run after the connection is rolled back/closed.
    Unresolved legacy quarantine suppresses archived-v2 evidence collection;
    it is never overridden or reconciled by an evidence result.
    """
    if not isinstance(store, SQLiteProductionActionV3Store):
        raise TypeError("store must be a SQLiteProductionActionV3Store.")
    if not isinstance(verifier, SQLiteProductionActionV3Verifier):
        raise TypeError("verifier must be a SQLiteProductionActionV3Verifier.")
    if store.database_path.resolve() != verifier.database_path.resolve():
        raise ValueError("store and verifier must target the same database file.")
    if not isinstance(now_utc, str) or not now_utc:
        raise ValueError("now_utc must be an explicit UTC timestamp.")
    if not isinstance(max_age, timedelta) or max_age <= timedelta(0):
        raise ValueError("max_age must be a positive timedelta.")

    connection: sqlite3.Connection | None = None
    snapshots: list[_RunSnapshot] = []
    service_instance_id: str | None = None
    journal_valid = False
    issue_codes: tuple[str, ...] = ()
    try:
        # Use the store's configured, schema-checked connection factory.
        connection = store._connect()
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        metadata = connection.execute(
            "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
        ).fetchone()
        if (
            metadata is None
            or not isinstance(metadata[0], str)
            or not metadata[0]
        ):
            raise StartupReviewError("The Service instance identity is missing or invalid.")
        service_instance_id = metadata[0]

        candidates = store.list_recovery_candidates_on_connection(connection)
        verification = verifier.verify_connection(connection)
        journal_valid = bool(verification.valid)
        if not journal_valid:
            issue_codes = tuple(issue.code for issue in verification.issues)

        for candidate in candidates:
            archived = store.list_legacy_resource_operations_on_connection(
                connection, candidate.run_id,
            )
            quarantine = store.list_legacy_quarantine_on_connection(
                connection, candidate.run_id,
            )
            if journal_valid:
                unresolved_actions = store.list_unresolved_action_attempts_on_connection(
                    connection, candidate.run_id,
                )
                unresolved_quarantine = tuple(
                    item for item in quarantine
                    if item.disposition.value == "UNRESOLVED"
                )
                if unresolved_quarantine:
                    recovery_status = RecoveryAssessmentStatus.LEGACY_QUARANTINE_PRESENT
                elif unresolved_actions:
                    recovery_status = RecoveryAssessmentStatus.ACTION_ATTEMPTS_REQUIRE_REVIEW
                else:
                    recovery_status = RecoveryAssessmentStatus.NO_UNRESOLVED_RECORDS
                recovery = V3RecoveryAssessment(
                    run_id=candidate.run_id,
                    service_instance_id=service_instance_id,
                    status=recovery_status,
                    journal_valid=True,
                    unresolved_action_attempts=unresolved_actions,
                    unresolved_legacy_quarantine=unresolved_quarantine,
                    verification_issue_codes=(),
                )
            else:
                recovery = V3RecoveryAssessment(
                    run_id=candidate.run_id,
                    service_instance_id=service_instance_id,
                    status=RecoveryAssessmentStatus.JOURNAL_INVALID,
                    journal_valid=False,
                    unresolved_action_attempts=(),
                    unresolved_legacy_quarantine=(),
                    verification_issue_codes=issue_codes,
                )
            legacy_recovery = classify_archived_legacy_recovery(
                candidate, archived, quarantine,
            )
            snapshots.append(_RunSnapshot(
                candidate=candidate,
                recovery=recovery,
                archived_operations=archived,
                legacy_recovery=legacy_recovery,
            ))
    except StartupReviewError:
        raise
    except (sqlite3.Error, ActionV3StoreError, RecoveryAssessmentError, ValueError, TypeError) as exc:
        raise StartupReviewError(
            "Could not capture the aggregate startup recovery snapshot."
        ) from exc
    finally:
        if connection is not None:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    assert service_instance_id is not None
    run_reviews: list[V3StartupRunReview] = []
    for snapshot in snapshots:
        recovery_evidence = review_v3_recovery_evidence(
            snapshot.recovery,
            v3_evidence_provider if journal_valid else None,
            now_utc=now_utc,
            max_age=max_age,
        )
        quarantine_blocks_legacy_evidence = bool(
            snapshot.legacy_recovery.unresolved_quarantine
        )
        legacy_evidence = None
        if journal_valid and not quarantine_blocks_legacy_evidence:
            legacy_evidence = review_archived_legacy_evidence(
                run_id=snapshot.candidate.run_id,
                service_instance_id=service_instance_id,
                operations=snapshot.archived_operations,
                evidence_provider=legacy_evidence_provider,
                now_utc=now_utc,
                max_age=max_age,
            )

        if not journal_valid:
            status = StartupRunStatus.JOURNAL_INVALID
        elif snapshot.legacy_recovery.unresolved_quarantine:
            status = StartupRunStatus.LEGACY_QUARANTINE_PRESENT
        elif snapshot.recovery.unresolved_action_attempts:
            status = StartupRunStatus.ACTION_ATTEMPTS_REQUIRE_REVIEW
        elif snapshot.legacy_recovery.decision is not None:
            status = StartupRunStatus.LEGACY_RECOVERY_REQUIRES_REVIEW
        elif snapshot.candidate.recovery_required:
            status = StartupRunStatus.RECOVERY_FLAG_REQUIRES_REVIEW
        else:
            status = StartupRunStatus.NO_UNRESOLVED_RECORDS

        run_reviews.append(V3StartupRunReview(
            candidate=snapshot.candidate,
            recovery=recovery_evidence,
            legacy_recovery=snapshot.legacy_recovery,
            legacy_evidence=legacy_evidence,
            legacy_evidence_suppressed_by_quarantine=quarantine_blocks_legacy_evidence,
            status=status,
        ))

    return V3StartupRecoveryReport(
        service_instance_id=service_instance_id,
        journal_valid=journal_valid,
        verification_issue_codes=issue_codes,
        run_reviews=tuple(run_reviews),
    )


__all__ = [
    "StartupReviewError",
    "StartupRunStatus",
    "V3StartupRecoveryReport",
    "V3StartupRunReview",
    "review_v3_startup_recovery",
]
