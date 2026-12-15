"""Read-only review of durable Service recovery candidates.

Legacy enum observations remain a synthetic test seam. The typed-evidence entry
point validates operation-specific evidence before adapting it to the existing
conservative classifier. Neither path performs native discovery or cleanup.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Mapping

from .service_recovery_evidence import (
    NativeIdentityEvidence, RecoveryEvidence, validate_recovery_evidence_binding,
)
from .service_state_store import (
    NativeObservation, RecoveryDecision, RecoveryPlan, ResourceOperationPhase,
    SQLiteServiceStateStore, ServiceStateStoreError, plan_restart_recovery,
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
        return RecoveryPlan(self.decision, self.reasons)

    @property
    def journal_flag_clear(self) -> bool:
        return not self.recovery_required


def review_recovery_candidates(
    store: SQLiteServiceStateStore,
    observations_by_run: Mapping[str, Mapping[str, NativeObservation | str]],
) -> tuple[RecoveryAssessment, ...]:
    """Review candidates using legacy synthetic observations keyed by resource."""
    if not isinstance(store, SQLiteServiceStateStore):
        raise ServiceStateStoreError("store must be a SQLiteServiceStateStore.")
    if not isinstance(observations_by_run, Mapping):
        raise ServiceStateStoreError("observations_by_run must be a mapping.")
    candidates = store.list_legacy_recovery_candidates()
    candidate_ids = {record.run_id for record in candidates}
    if set(observations_by_run) - candidate_ids:
        raise ServiceStateStoreError("Observations reference a run that is not a recovery candidate.")

    assessments: list[RecoveryAssessment] = []
    for record in candidates:
        operations = store.list_legacy_resource_operations(record.run_id)
        known_keys = {operation.resource_key for operation in operations}
        supplied = observations_by_run.get(record.run_id, {})
        if not isinstance(supplied, Mapping):
            raise ServiceStateStoreError("Per-run native observations must be a mapping.")
        if set(supplied) - known_keys:
            raise ServiceStateStoreError("Observation references an unknown resource key.")
        pending = tuple(op for op in operations if op.phase is not ResourceOperationPhase.RELEASED_CONFIRMED)

        if record.state.value == "RELEASED" and pending:
            decision, reasons = RecoveryDecision.QUARANTINE, ("RELEASED run has pending resource-operation journal entries",)
        elif pending and not record.recovery_required:
            decision, reasons = RecoveryDecision.QUARANTINE, ("pending resource operations conflict with a cleared recovery flag",)
        elif record.state.value == "FAILED" and record.recovery_required and not pending:
            decision = RecoveryDecision.QUARANTINE
            reasons = ("FAILED run has no pending resource-operation evidence; recovery metadata is not auto-cleared without explicit cleanup confirmation",)
        elif record.state.value == "RELEASED" and record.recovery_required:
            decision, reasons = RecoveryDecision.QUARANTINE, ("RELEASED run unexpectedly retains a recovery flag",)
        else:
            plan = plan_restart_recovery(record.state, operations, supplied)
            decision, reasons = plan.decision, plan.reasons

        assessments.append(RecoveryAssessment(
            run_id=record.run_id, run_state=record.state.value,
            recovery_required=record.recovery_required, operation_count=len(operations),
            pending_operation_count=len(pending), decision=decision, reasons=reasons,
        ))
    return tuple(assessments)


def review_recovery_candidates_with_evidence(
    store: SQLiteServiceStateStore,
    evidence_by_run: Mapping[str, Mapping[str, RecoveryEvidence]],
    *,
    service_instance_id: str,
    now_utc: str,
    max_age: timedelta = timedelta(minutes=5),
) -> tuple[RecoveryAssessment, ...]:
    """Review with complete evidence bound to each durable journal operation.

    Inner mappings use operation_id. Invalid, stale, incomplete, or mismatched
    evidence is downgraded to AMBIGUOUS. Operations sharing a resource key must
    agree on the observation.
    """
    if not isinstance(store, SQLiteServiceStateStore):
        raise ServiceStateStoreError("store must be a SQLiteServiceStateStore.")
    if not isinstance(evidence_by_run, Mapping):
        raise ServiceStateStoreError("evidence_by_run must be a mapping.")
    candidates = store.list_legacy_recovery_candidates()
    candidate_ids = {record.run_id for record in candidates}
    if set(evidence_by_run) - candidate_ids:
        raise ServiceStateStoreError("Evidence references a run that is not a recovery candidate.")

    observations_by_run: dict[str, dict[str, NativeObservation]] = {}
    for record in candidates:
        operations = store.list_legacy_resource_operations(record.run_id)
        pending = tuple(op for op in operations if op.phase is not ResourceOperationPhase.RELEASED_CONFIRMED)
        supplied = evidence_by_run.get(record.run_id, {})
        if not isinstance(supplied, Mapping):
            raise ServiceStateStoreError("Per-run recovery evidence must be a mapping.")
        pending_ids = {op.operation_id for op in pending}
        if set(supplied) - pending_ids:
            raise ServiceStateStoreError("Evidence references an unknown or non-pending operation.")

        by_resource: dict[str, list[tuple[NativeObservation, NativeIdentityEvidence | None]]] = {}
        for operation in pending:
            item = supplied.get(operation.operation_id)
            observation = NativeObservation.AMBIGUOUS
            native_identity = None
            if item is not None:
                try:
                    validate_recovery_evidence_binding(
                        item, operation, service_instance_id=service_instance_id,
                        now_utc=now_utc, max_age=max_age,
                    )
                    observation = item.observation
                    native_identity = item.native_identity
                except (ServiceStateStoreError, TypeError, ValueError):
                    observation = NativeObservation.AMBIGUOUS
            by_resource.setdefault(operation.resource_key, []).append(
                (observation, native_identity)
            )

        observations_by_run[record.run_id] = {}
        for key, values in by_resource.items():
            first_observation, first_identity = values[0]
            consistent = all(
                observation is first_observation and identity == first_identity
                for observation, identity in values
            )
            observations_by_run[record.run_id][key] = (
                first_observation if consistent else NativeObservation.AMBIGUOUS
            )

    return review_recovery_candidates(store, observations_by_run)


__all__ = ["RecoveryAssessment", "review_recovery_candidates", "review_recovery_candidates_with_evidence"]
