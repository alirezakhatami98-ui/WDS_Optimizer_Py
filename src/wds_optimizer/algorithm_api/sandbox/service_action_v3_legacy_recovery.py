"""Read-only review of archived v2 recovery history under the v3 Service schema.

Archived v2 operations and v3 action attempts are deliberately separate record
families. This adapter reads only the immutable v2 archive and the independent
v3 legacy-quarantine ledger; it never mutates either journal or native state.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import Enum
from typing import Mapping

from .service_action_v3_production_store import SQLiteProductionActionV3Store
from .service_action_v3_store import (
    ActionV3StoreError,
    LegacyQuarantineDisposition,
    LegacyQuarantineRecord,
    V3RunRecoveryCandidate,
)
from .service_state_store import (
    LegacyResourceOperationRecord,
    NativeObservation,
    RecoveryDecision,
    ResourceOperationPhase,
    plan_restart_recovery,
)


class LegacyRecoveryStatus(str, Enum):
    """Stable status labels for the archived-v2 read model."""

    LEGACY_QUARANTINE_PRESENT = "LEGACY_QUARANTINE_PRESENT"
    LEGACY_OPERATIONS_PENDING = "LEGACY_OPERATIONS_PENDING"
    NO_LEGACY_WORK = "NO_LEGACY_WORK"


@dataclass(frozen=True)
class V3LegacyRecoveryAssessment:
    run_id: str
    run_state: str
    recovery_required: bool
    archived_operation_count: int
    pending_archived_operation_count: int
    unresolved_quarantine: tuple[LegacyQuarantineRecord, ...]
    status: LegacyRecoveryStatus
    decision: RecoveryDecision | None
    reasons: tuple[str, ...]


def classify_archived_legacy_recovery(
    candidate: V3RunRecoveryCandidate,
    operations: tuple[LegacyResourceOperationRecord, ...],
    quarantine: tuple[LegacyQuarantineRecord, ...],
    observations: Mapping[str, NativeObservation | str] | None = None,
) -> V3LegacyRecoveryAssessment:
    """Classify one Run using archived v2 rows and v3 quarantine only."""
    if not isinstance(candidate, V3RunRecoveryCandidate):
        raise ActionV3StoreError("candidate must be a V3RunRecoveryCandidate.")
    if not isinstance(operations, tuple) or any(
        not isinstance(item, LegacyResourceOperationRecord) for item in operations
    ):
        raise ActionV3StoreError("operations must be a tuple of archived legacy records.")
    if not isinstance(quarantine, tuple) or any(
        not isinstance(item, LegacyQuarantineRecord) for item in quarantine
    ):
        raise ActionV3StoreError("quarantine must be a tuple of v3 legacy-quarantine records.")
    if any(item.run_id != candidate.run_id for item in operations):
        raise ActionV3StoreError("Archived operation belongs to another Run.")
    if any(item.run_id != candidate.run_id for item in quarantine):
        raise ActionV3StoreError("Legacy quarantine record belongs to another Run.")
    if len({item.operation_id for item in operations}) != len(operations):
        raise ActionV3StoreError("Archived operation IDs must be unique within a Run.")
    if len({item.operation_id for item in quarantine}) != len(quarantine):
        raise ActionV3StoreError("Legacy quarantine operation IDs must be unique within a Run.")
    if observations is None:
        observations = {}
    if not isinstance(observations, Mapping):
        raise ActionV3StoreError("observations must be a resource-key mapping.")
    known_keys = {item.resource_key for item in operations}
    if set(observations) - known_keys:
        raise ActionV3StoreError("Observation references an unknown archived resource key.")

    unresolved = tuple(
        item for item in quarantine
        if item.disposition is LegacyQuarantineDisposition.UNRESOLVED
    )
    pending = tuple(
        item for item in operations
        if item.phase is not ResourceOperationPhase.RELEASED_CONFIRMED
    )

    if unresolved:
        return V3LegacyRecoveryAssessment(
            run_id=candidate.run_id,
            run_state=candidate.state.value,
            recovery_required=candidate.recovery_required,
            archived_operation_count=len(operations),
            pending_archived_operation_count=len(pending),
            unresolved_quarantine=unresolved,
            status=LegacyRecoveryStatus.LEGACY_QUARANTINE_PRESENT,
            decision=RecoveryDecision.QUARANTINE,
            reasons=tuple(
                f"{item.operation_id}: unresolved legacy quarantine ({item.reason_code})"
                for item in unresolved
            ),
        )

    if pending and candidate.state.value == "RELEASED":
        decision = RecoveryDecision.QUARANTINE
        reasons = ("RELEASED Run has pending archived v2 resource-operation entries.",)
    elif pending and not candidate.recovery_required:
        decision = RecoveryDecision.QUARANTINE
        reasons = ("Pending archived v2 operations conflict with a cleared recovery flag.",)
    elif pending:
        plan = plan_restart_recovery(candidate.state, pending, observations)
        decision, reasons = plan.decision, plan.reasons
    elif candidate.state.value == "FAILED" and candidate.recovery_required:
        decision = RecoveryDecision.QUARANTINE
        reasons = (
            "FAILED Run has no pending archived v2 operation; legacy recovery metadata "
            "is not auto-cleared without explicit cleanup confirmation.",
        )
    elif candidate.state.value == "RELEASED" and candidate.recovery_required:
        decision = RecoveryDecision.QUARANTINE
        reasons = ("RELEASED Run unexpectedly retains a recovery flag.",)
    else:
        decision = None
        reasons = ()

    status = (
        LegacyRecoveryStatus.LEGACY_OPERATIONS_PENDING
        if pending else LegacyRecoveryStatus.NO_LEGACY_WORK
    )
    return V3LegacyRecoveryAssessment(
        run_id=candidate.run_id,
        run_state=candidate.state.value,
        recovery_required=candidate.recovery_required,
        archived_operation_count=len(operations),
        pending_archived_operation_count=len(pending),
        unresolved_quarantine=(),
        status=status,
        decision=decision,
        reasons=reasons,
    )


def review_v3_archived_legacy_recovery(
    store: SQLiteProductionActionV3Store,
    observations_by_run: Mapping[str, Mapping[str, NativeObservation | str]] | None = None,
) -> tuple[V3LegacyRecoveryAssessment, ...]:
    """Review v2 archive history for all v3 recovery candidates, without writes.

    All candidate, archive, and quarantine reads share one SQLite snapshot.
    A Run selected only because it has an unresolved v3 action attempt can have
    NO_LEGACY_WORK here; its v3 action journal is reviewed by the separate v3
    recovery reviewer and is never folded into the archived-v2 operation list.
    """
    if not isinstance(store, SQLiteProductionActionV3Store):
        raise ActionV3StoreError("store must be a SQLiteProductionActionV3Store.")
    if observations_by_run is None:
        observations_by_run = {}
    if not isinstance(observations_by_run, Mapping):
        raise ActionV3StoreError("observations_by_run must be a mapping.")

    connection = store._connect()
    try:
        connection.execute("BEGIN")
        candidates = store.list_recovery_candidates_on_connection(connection)
        candidate_ids = {item.run_id for item in candidates}
        if set(observations_by_run) - candidate_ids:
            raise ActionV3StoreError(
                "Observations reference a Run that is not a recovery candidate."
            )

        assessments = []
        for candidate in candidates:
            supplied = observations_by_run.get(candidate.run_id, {})
            if not isinstance(supplied, Mapping):
                raise ActionV3StoreError("Per-Run observations must be a mapping.")
            operations = store.list_legacy_resource_operations_on_connection(
                connection, candidate.run_id,
            )
            quarantine = store.list_legacy_quarantine_on_connection(
                connection, candidate.run_id,
            )
            assessments.append(
                classify_archived_legacy_recovery(
                    candidate, operations, quarantine, supplied,
                )
            )
        return tuple(assessments)
    except sqlite3.Error as exc:
        raise ActionV3StoreError(
            "Could not review archived v2 recovery state from one v3 database snapshot."
        ) from exc
    finally:
        if connection.in_transaction:
            connection.rollback()
        connection.close()


__all__ = [
    "LegacyRecoveryStatus",
    "V3LegacyRecoveryAssessment",
    "classify_archived_legacy_recovery",
    "review_v3_archived_legacy_recovery",
]
