"""Read-only orchestration for conservative Service startup recovery.

Typed evidence is the preferred integration path. The legacy enum provider is
retained only as a synthetic compatibility/test seam. This module never
mutates the store or operating system.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .service_recovery_evidence import RecoveryEvidence
from .service_recovery_review import (
    RecoveryAssessment, review_recovery_candidates,
    review_recovery_candidates_with_evidence,
)
from .service_state_store import (
    NativeObservation, RecoveryDecision, ResourceOperationPhase,
    LegacyResourceOperationRecord, SQLiteServiceStateStore,
)

ObservationProvider = Callable[[str, str], NativeObservation | str]
TypedEvidenceProvider = Callable[[LegacyResourceOperationRecord], RecoveryEvidence]


@dataclass(frozen=True)
class StartupRecoveryReport:
    assessments: tuple[RecoveryAssessment, ...]
    journal_clear: bool
    unresolved_run_ids: tuple[str, ...]
    capacity_state: str
    mutating_operations_blocked: bool


class ServiceRecoveryOrchestrator:
    """Build a read-only startup report from durable rows and supplied evidence.

    evidence_provider is called once per pending journal operation. Its output
    remains untrusted until binding/freshness validation succeeds. Provider
    authentication and native truth are not established here.

    observation_provider remains a legacy synthetic test seam.
    """

    def __init__(
        self,
        store: SQLiteServiceStateStore,
        observation_provider: ObservationProvider | None = None,
        *,
        evidence_provider: TypedEvidenceProvider | None = None,
        service_instance_id: str | None = None,
        evidence_max_age: timedelta = timedelta(minutes=5),
    ) -> None:
        if not isinstance(store, SQLiteServiceStateStore):
            raise TypeError("store must be a SQLiteServiceStateStore.")
        if observation_provider is not None and not callable(observation_provider):
            raise TypeError("observation_provider must be callable or None.")
        if evidence_provider is not None and not callable(evidence_provider):
            raise TypeError("evidence_provider must be callable or None.")
        if observation_provider is not None and evidence_provider is not None:
            raise ValueError("Choose typed evidence_provider or legacy observation_provider, not both.")
        if evidence_provider is not None:
            if service_instance_id is None:
                service_instance_id = store.service_instance_id
            if service_instance_id != store.service_instance_id:
                raise ValueError("service_instance_id must match the durable store identity.")
            if not isinstance(evidence_max_age, timedelta) or evidence_max_age <= timedelta(0):
                raise ValueError("evidence_max_age must be a positive timedelta.")
        self._store = store
        self._observation_provider = observation_provider
        self._evidence_provider = evidence_provider
        self._service_instance_id = service_instance_id or store.service_instance_id
        self._evidence_max_age = evidence_max_age

    def assess_startup(self, *, now_utc: str | None = None) -> StartupRecoveryReport:
        timestamp = now_utc or datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        if self._evidence_provider is not None:
            evidence_by_run: dict[str, dict[str, RecoveryEvidence]] = {}
            for run in self._store.list_legacy_recovery_candidates():
                operations = self._store.list_legacy_resource_operations(run.run_id)
                supplied: dict[str, RecoveryEvidence] = {}
                for operation in operations:
                    if operation.phase is ResourceOperationPhase.RELEASED_CONFIRMED:
                        continue
                    try:
                        item = self._evidence_provider(operation)
                        if isinstance(item, RecoveryEvidence):
                            supplied[operation.operation_id] = item
                    except Exception:
                        continue
                evidence_by_run[run.run_id] = supplied
            assessments = review_recovery_candidates_with_evidence(
                self._store, evidence_by_run,
                service_instance_id=self._service_instance_id,
                now_utc=timestamp, max_age=self._evidence_max_age,
            )
        else:
            observations_by_run: dict[str, dict[str, NativeObservation]] = {}
            for run in self._store.list_legacy_recovery_candidates():
                operations = self._store.list_legacy_resource_operations(run.run_id)
                pending_keys = {
                    op.resource_key for op in operations
                    if op.phase is not ResourceOperationPhase.RELEASED_CONFIRMED
                }
                observations: dict[str, NativeObservation] = {}
                for resource_key in sorted(pending_keys):
                    if self._observation_provider is None:
                        continue
                    try:
                        value = self._observation_provider(run.run_id, resource_key)
                        observations[resource_key] = value if isinstance(value, NativeObservation) else NativeObservation(value)
                    except Exception:
                        observations[resource_key] = NativeObservation.AMBIGUOUS
                observations_by_run[run.run_id] = observations
            assessments = review_recovery_candidates(self._store, observations_by_run)

        unresolved = tuple(
            item.run_id for item in assessments
            if item.decision is not RecoveryDecision.NO_PENDING_JOURNAL_WORK
        )
        return StartupRecoveryReport(
            assessments=assessments, journal_clear=not unresolved,
            unresolved_run_ids=unresolved, capacity_state="UNKNOWN",
            mutating_operations_blocked=True,
        )


__all__ = ["ObservationProvider", "TypedEvidenceProvider", "ServiceRecoveryOrchestrator", "StartupRecoveryReport"]
