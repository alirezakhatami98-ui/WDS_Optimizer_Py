"""Read-only orchestration for conservative Service startup recovery.

This layer gathers observations from an injected provider and delegates
classification to service_recovery_review. It never mutates the store or OS.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .service_recovery_review import RecoveryAssessment, review_recovery_candidates
from .service_state_store import (
    NativeObservation,
    RecoveryDecision,
    ResourceOperationPhase,
    SQLiteServiceStateStore,
)


ObservationProvider = Callable[[str, str], NativeObservation | str]


@dataclass(frozen=True)
class StartupRecoveryReport:
    assessments: tuple[RecoveryAssessment, ...]
    journal_clear: bool
    unresolved_run_ids: tuple[str, ...]
    capacity_state: str
    mutating_operations_blocked: bool


class ServiceRecoveryOrchestrator:
    """Build a read-only startup report from durable rows and injected evidence.

    observation_provider(run_id, resource_key) must be a read-only,
    independently authorized source of native observations. Provider failures
    and unknown values become AMBIGUOUS; they never imply resource absence.
    """

    def __init__(
        self,
        store: SQLiteServiceStateStore,
        observation_provider: ObservationProvider | None = None,
    ) -> None:
        if not isinstance(store, SQLiteServiceStateStore):
            raise TypeError("store must be a SQLiteServiceStateStore.")
        if observation_provider is not None and not callable(observation_provider):
            raise TypeError("observation_provider must be callable or None.")
        self._store = store
        self._observation_provider = observation_provider

    def assess_startup(self) -> StartupRecoveryReport:
        observations_by_run: dict[str, dict[str, NativeObservation]] = {}
        for run in self._store.list_recovery_candidates():
            operations = self._store.list_resource_operations(run.run_id)
            pending_keys = {
                operation.resource_key
                for operation in operations
                if operation.phase is not ResourceOperationPhase.RELEASED_CONFIRMED
            }
            observations: dict[str, NativeObservation] = {}
            for resource_key in sorted(pending_keys):
                if self._observation_provider is None:
                    continue
                try:
                    value = self._observation_provider(run.run_id, resource_key)
                    observations[resource_key] = (
                        value if isinstance(value, NativeObservation)
                        else NativeObservation(value)
                    )
                except Exception:
                    observations[resource_key] = NativeObservation.AMBIGUOUS
            observations_by_run[run.run_id] = observations

        assessments = review_recovery_candidates(self._store, observations_by_run)
        unresolved = tuple(
            item.run_id for item in assessments
            if item.decision is not RecoveryDecision.NO_PENDING_JOURNAL_WORK
        )
        return StartupRecoveryReport(
            assessments=assessments,
            journal_clear=not unresolved,
            unresolved_run_ids=unresolved,
            # Native storage coverage and hard quota gates remain unverified.
            capacity_state="UNKNOWN",
            # Host authentication and other global security gates are independent.
            mutating_operations_blocked=True,
        )


__all__ = [
    "ObservationProvider",
    "ServiceRecoveryOrchestrator",
    "StartupRecoveryReport",
]
