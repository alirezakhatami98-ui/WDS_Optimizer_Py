"""Pure, fail-closed model for Service startup readiness.

This module classifies supplied gate observations. It does not inspect the OS,
authenticate a peer, verify native evidence, select a Store, or perform recovery.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from .service_ipc import CapacityState, PROTOCOL_VERSION, ServiceState


class StartupReadinessError(ValueError):
    """Startup gate input is incomplete, inconsistent, or malformed."""


class StartupGate(str, Enum):
    DATABASE_SELECTION = "DATABASE_SELECTION"
    JOURNAL_INTEGRITY = "JOURNAL_INTEGRITY"
    RECOVERY_REVIEW = "RECOVERY_REVIEW"
    SERVICE_PROCESS_IDENTITY = "SERVICE_PROCESS_IDENTITY"
    SERVICE_CODE_INTEGRITY = "SERVICE_CODE_INTEGRITY"
    PRIVATE_DATA_ACL = "PRIVATE_DATA_ACL"
    AUTHENTICATED_TRANSPORT = "AUTHENTICATED_TRANSPORT"
    HOST_AUTHENTICATION = "HOST_AUTHENTICATION"
    NATIVE_EVIDENCE_AUTHORITY = "NATIVE_EVIDENCE_AUTHORITY"
    STORAGE_ENFORCEMENT = "STORAGE_ENFORCEMENT"
    RESOURCE_POLICY_VERIFICATION = "RESOURCE_POLICY_VERIFICATION"
    CAPACITY_ACCOUNTING = "CAPACITY_ACCOUNTING"


class StartupGateStatus(str, Enum):
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    FAILED = "FAILED"


_ISSUE_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


@dataclass(frozen=True, slots=True)
class StartupGateResult:
    gate: StartupGate
    status: StartupGateStatus
    issue_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.gate, StartupGate):
            raise StartupReadinessError("gate must be a registered StartupGate.")
        if not isinstance(self.status, StartupGateStatus):
            raise StartupReadinessError("status must be a registered StartupGateStatus.")
        if self.status is StartupGateStatus.VERIFIED and self.issue_code is not None:
            raise StartupReadinessError("A verified gate cannot carry an issue code.")
        if self.issue_code is not None and (
            not isinstance(self.issue_code, str)
            or not _ISSUE_CODE_RE.fullmatch(self.issue_code)
        ):
            raise StartupReadinessError("issue_code must be a bounded uppercase token.")


@dataclass(frozen=True, slots=True)
class ServiceStartupReadiness:
    service_state: ServiceState
    capacity_state: CapacityState
    protocol_version: int
    gate_results: tuple[StartupGateResult, ...]
    operator_review_required: bool
    issue_codes: tuple[str, ...]


def evaluate_service_startup_readiness(
    gate_results: Iterable[StartupGateResult],
    *,
    operator_review_required: bool,
    capacity_state: CapacityState | None = None,
) -> ServiceStartupReadiness:
    """Classify readiness from one explicit result for every mandatory gate.

    READY requires every gate VERIFIED and no operator review. Capacity stays
    UNKNOWN unless the capacity-accounting gate is VERIFIED and an authoritative
    AVAILABLE/AT_LIMIT value is supplied. No status is inferred from DB health.
    """
    if type(operator_review_required) is not bool:
        raise StartupReadinessError("operator_review_required must be a bool.")

    try:
        supplied = tuple(gate_results)
    except TypeError as exc:
        raise StartupReadinessError("gate_results must be iterable.") from exc
    if any(not isinstance(item, StartupGateResult) for item in supplied):
        raise StartupReadinessError("Every gate result must be a StartupGateResult.")

    by_gate: dict[StartupGate, StartupGateResult] = {}
    for item in supplied:
        if item.gate in by_gate:
            raise StartupReadinessError("Duplicate startup gate result.")
        by_gate[item.gate] = item

    expected = set(StartupGate)
    if set(by_gate) != expected:
        missing = expected - set(by_gate)
        extra = set(by_gate) - expected
        raise StartupReadinessError(
            "Startup gate set is incomplete or invalid "
            f"(missing={len(missing)}, extra={len(extra)})."
        )

    ordered = tuple(by_gate[gate] for gate in StartupGate)
    failed = any(item.status is StartupGateStatus.FAILED for item in ordered)
    unverified = any(item.status is StartupGateStatus.UNVERIFIED for item in ordered)

    if failed:
        service_state = ServiceState.UNAVAILABLE
    elif unverified or operator_review_required:
        service_state = ServiceState.DEGRADED
    else:
        service_state = ServiceState.READY

    capacity_gate = by_gate[StartupGate.CAPACITY_ACCOUNTING]
    capacity_prerequisites = (
        StartupGate.DATABASE_SELECTION,
        StartupGate.JOURNAL_INTEGRITY,
        StartupGate.RECOVERY_REVIEW,
        StartupGate.NATIVE_EVIDENCE_AUTHORITY,
        StartupGate.STORAGE_ENFORCEMENT,
        StartupGate.RESOURCE_POLICY_VERIFICATION,
    )
    if capacity_gate.status is StartupGateStatus.VERIFIED:
        if any(
            by_gate[gate].status is not StartupGateStatus.VERIFIED
            for gate in capacity_prerequisites
        ):
            raise StartupReadinessError(
                "Capacity accounting cannot be VERIFIED while a prerequisite gate is not VERIFIED."
            )
        if not isinstance(capacity_state, CapacityState) or capacity_state not in (
            CapacityState.AVAILABLE, CapacityState.AT_LIMIT
        ):
            raise StartupReadinessError(
                "Verified capacity accounting requires a typed AVAILABLE or AT_LIMIT value."
            )
        resolved_capacity = capacity_state
    else:
        if capacity_state is not None:
            raise StartupReadinessError(
                "Capacity cannot be asserted unless capacity accounting is VERIFIED."
            )
        resolved_capacity = CapacityState.UNKNOWN

    issue_codes = tuple(
        item.issue_code for item in ordered if item.issue_code is not None
    )
    if operator_review_required:
        issue_codes += ("OPERATOR_REVIEW_REQUIRED",)

    return ServiceStartupReadiness(
        service_state=service_state,
        capacity_state=resolved_capacity,
        protocol_version=PROTOCOL_VERSION,
        gate_results=ordered,
        operator_review_required=operator_review_required,
        issue_codes=issue_codes,
    )


__all__ = [
    "StartupReadinessError",
    "StartupGate",
    "StartupGateStatus",
    "StartupGateResult",
    "ServiceStartupReadiness",
    "evaluate_service_startup_readiness",
]
