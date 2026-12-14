"""Read-only orchestration for conservative Service restart assessment.

The orchestrator reads durable records and accepts observations from an
injected provider. It never performs OS operations or mutates the store.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .service_state_store import (
    NativeObservation,
    RecoveryDecision,
    RecoveryPlan,
    ResourceOperationPhase,
    ResourceOperationRecord,
    RunRecord,
    SQLiteServiceStateStore,
    plan_restart_recovery,
)


ObservationProvider = Callable[[str, str], NativeObservation]


@dataclass(frozen=True)
class RunRecoveryAssessment:
    run: RunRecord
    plan: RecoveryPlan
    journal_flag_clear: bool


@dataclass(frozen=True)
class StartupRecoveryReport:
    assessments: tuple[RunRecoveryAssessment, ...]
    journal_clear: bool
    unresolved_run_ids: tuple[str, ...]
    capacity_state: str
    mutating_operations_blocked: bool


class ServiceRecoveryOrchestrator:
    """Build startup assessments without releasing or changing any resource.

    observation_provider(run_id, resource_key) must be a read-only,
    independently authorized source of native observations. If absent, raises,
    or returns an unknown value, the resource is treated as AMBIGUOUS.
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
        assessments: list[RunRecoveryAssessment] = []
        unresolved: list[str] = []

        for run in self._store.list_recovery_candidates():
            operations = self._store.list_resource_operations(run.run_id)
            observations = self._collect_observations(run.run_id, operations)
            plan = plan_restart_recovery(run.state, operations, observations)

            # A set recovery flag is durable evidence that cleanup/reconciliation
            # has not been acknowledged. Do not clear it based only on an empty
            # journal or synthetic absence.
            journal_flag_clear = not run.recovery_required
            if not journal_flag_clear and plan.decision is RecoveryDecision.NO_PENDING_JOURNAL_WORK:
                plan = RecoveryPlan(
                    RecoveryDecision.QUARANTINE,
                    plan.reasons + (
                        "durable recovery_required flag remains set; metadata is not auto-cleared",
                    ),
                )

            assessment = RunRecoveryAssessment(
                run=run, plan=plan, journal_flag_clear=journal_flag_clear,
            )
            assessments.append(assessment)
            if plan.decision is not RecoveryDecision.NO_PENDING_JOURNAL_WORK:
                unresolved.append(run.run_id)

        journal_clear = not unresolved
        return StartupRecoveryReport(
            assessments=tuple(assessments),
            journal_clear=journal_clear,
            unresolved_run_ids=tuple(unresolved),
            # Native storage coverage and hard quota gates are still unverified.
            capacity_state="UNKNOWN",
            # Same-user Host authentication and other global gates are independent.
            mutating_operations_blocked=True,
        )

    def _collect_observations(
        self,
        run_id: str,
        operations: tuple[ResourceOperationRecord, ...],
    ) -> dict[str, NativeObservation]:
        if self._observation_provider is None:
            return {}

        observations: dict[str, NativeObservation] = {}
        pending_keys = {
            operation.resource_key
            for operation in operations
            if operation.phase is not ResourceOperationPhase.RELEASED_CONFIRMED
        }
        for resource_key in sorted(pending_keys):
            try:
                value = self._observation_provider(run_id, resource_key)
                observations[resource_key] = (
                    value if isinstance(value, NativeObservation)
                    else NativeObservation(value)
                )
            except Exception:
                # Provider failure is not evidence of absence or safe release.
                observations[resource_key] = NativeObservation.AMBIGUOUS
        return observations


__all__ = [
    "ObservationProvider",
    "RunRecoveryAssessment",
    "ServiceRecoveryOrchestrator",
    "StartupRecoveryReport",
]
