"""Read-only review of durable Service recovery candidates.

This module consumes observations supplied by a separately authorized caller.
It does not discover, attach to, terminate, or release Windows resources.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .service_state_store import (
    NativeObservation,
    RecoveryDecision,
    RecoveryPlan,
    ResourceOperationPhase,
    SQLiteServiceStateStore,
    ServiceStateStoreError,
    plan_restart_recovery,
)


@dataclass(frozen=True)
class RecoveryAssessment:
    run_id: str
    run_state: str
    recovery_required: bool
    operation_count: int
    pending_operation_count: int
    decision: RecoveryDecision
    reasons: tuple[str, ...]

    @property
    def plan(self) -> RecoveryPlan:
        """Compatibility view matching the store's recovery-plan vocabulary."""
        return RecoveryPlan(self.decision, self.reasons)

    @property
    def journal_flag_clear(self) -> bool:
        """Whether the durable run-level recovery flag is cleared."""
        return not self.recovery_required


def review_recovery_candidates(
    store: SQLiteServiceStateStore,
    observations_by_run: Mapping[str, Mapping[str, NativeObservation | str]],
) -> tuple[RecoveryAssessment, ...]:
    """Build conservative assessments from durable rows and injected observations.

    Missing observations are treated as uncertainty. Extra run/resource keys
    are rejected to prevent accidental cross-run evidence attribution.
    """
    if not isinstance(store, SQLiteServiceStateStore):
        raise ServiceStateStoreError("store must be a SQLiteServiceStateStore.")
    if not isinstance(observations_by_run, Mapping):
        raise ServiceStateStoreError("observations_by_run must be a mapping.")

    candidates = store.list_recovery_candidates()
    candidate_ids = {record.run_id for record in candidates}
    unknown_runs = set(observations_by_run) - candidate_ids
    if unknown_runs:
        raise ServiceStateStoreError("Observations reference a run that is not a recovery candidate.")

    assessments: list[RecoveryAssessment] = []
    for record in candidates:
        operations = store.list_resource_operations(record.run_id)
        known_keys = {operation.resource_key for operation in operations}
        supplied = observations_by_run.get(record.run_id, {})
        if not isinstance(supplied, Mapping):
            raise ServiceStateStoreError("Per-run native observations must be a mapping.")
        if set(supplied) - known_keys:
            raise ServiceStateStoreError("Observation references an unknown resource key.")

        pending = tuple(
            operation for operation in operations
            if operation.phase is not ResourceOperationPhase.RELEASED_CONFIRMED
        )

        if record.state.value == "RELEASED" and pending:
            decision = RecoveryDecision.QUARANTINE
            reasons = ("RELEASED run has pending resource-operation journal entries",)
        elif pending and not record.recovery_required:
            decision = RecoveryDecision.QUARANTINE
            reasons = ("pending resource operations conflict with a cleared recovery flag",)
        elif record.state.value == "FAILED" and record.recovery_required and not pending:
            decision = RecoveryDecision.QUARANTINE
            reasons = (
                "FAILED run has no pending resource-operation evidence; recovery metadata is not auto-cleared without explicit cleanup confirmation",
            )
        elif record.state.value == "RELEASED" and record.recovery_required:
            decision = RecoveryDecision.QUARANTINE
            reasons = ("RELEASED run unexpectedly retains a recovery flag",)
        else:
            plan = plan_restart_recovery(
                record.state,
                operations,
                supplied,
            )
            decision = plan.decision
            reasons = plan.reasons

        assessments.append(
            RecoveryAssessment(
                run_id=record.run_id,
                run_state=record.state.value,
                recovery_required=record.recovery_required,
                operation_count=len(operations),
                pending_operation_count=len(pending),
                decision=decision,
                reasons=reasons,
            )
        )

    return tuple(assessments)


__all__ = ["RecoveryAssessment", "review_recovery_candidates"]
