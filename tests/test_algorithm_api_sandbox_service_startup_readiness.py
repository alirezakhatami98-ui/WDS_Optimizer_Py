from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    CapacityState, ServiceState,
)
from wds_optimizer.algorithm_api.sandbox.service_startup_readiness import (
    ServiceStartupReadiness,
    StartupGate,
    StartupGateResult,
    StartupGateStatus,
    StartupReadinessError,
    evaluate_service_startup_readiness,
)


def _gates(status: StartupGateStatus = StartupGateStatus.VERIFIED):
    return tuple(StartupGateResult(gate, status) for gate in StartupGate)


def test_all_verified_gates_without_review_produce_ready_and_explicit_capacity():
    report = evaluate_service_startup_readiness(
        _gates(), operator_review_required=False,
        capacity_state=CapacityState.AVAILABLE,
    )
    assert isinstance(report, ServiceStartupReadiness)
    assert report.service_state is ServiceState.READY
    assert report.capacity_state is CapacityState.AVAILABLE
    assert report.issue_codes == ()


def test_verified_capacity_can_report_at_limit():
    report = evaluate_service_startup_readiness(
        _gates(), operator_review_required=False,
        capacity_state=CapacityState.AT_LIMIT,
    )
    assert report.capacity_state is CapacityState.AT_LIMIT


def test_any_unverified_gate_degrades_service_and_keeps_capacity_unknown():
    gates = tuple(
        StartupGateResult(gate, StartupGateStatus.UNVERIFIED)
        if gate in (StartupGate.HOST_AUTHENTICATION, StartupGate.CAPACITY_ACCOUNTING)
        else StartupGateResult(gate, StartupGateStatus.VERIFIED)
        for gate in StartupGate
    )
    report = evaluate_service_startup_readiness(
        gates, operator_review_required=False,
    )
    assert report.service_state is ServiceState.DEGRADED
    assert report.capacity_state is CapacityState.UNKNOWN


def test_operator_review_degrades_even_when_all_gates_are_verified():
    report = evaluate_service_startup_readiness(
        _gates(), operator_review_required=True,
        capacity_state=CapacityState.AVAILABLE,
    )
    assert report.service_state is ServiceState.DEGRADED
    assert report.issue_codes == ("OPERATOR_REVIEW_REQUIRED",)


def test_failed_gate_makes_service_unavailable():
    gates = tuple(
        StartupGateResult(
            gate, StartupGateStatus.FAILED, "JOURNAL_INVALID"
        ) if gate is StartupGate.JOURNAL_INTEGRITY
        else StartupGateResult(
            gate, StartupGateStatus.UNVERIFIED
        ) if gate is StartupGate.CAPACITY_ACCOUNTING
        else StartupGateResult(gate, StartupGateStatus.VERIFIED)
        for gate in StartupGate
    )
    report = evaluate_service_startup_readiness(
        gates, operator_review_required=False,
    )
    assert report.service_state is ServiceState.UNAVAILABLE
    assert report.capacity_state is CapacityState.UNKNOWN
    assert report.issue_codes == ("JOURNAL_INVALID",)


def test_gate_results_must_be_complete():
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            _gates()[:-1], operator_review_required=False,
        )


def test_duplicate_gate_is_rejected():
    gates = _gates()
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            gates + (gates[0],), operator_review_required=False,
        )


def test_capacity_cannot_be_asserted_without_verified_accounting():
    gates = tuple(
        StartupGateResult(gate, StartupGateStatus.UNVERIFIED)
        if gate is StartupGate.CAPACITY_ACCOUNTING
        else StartupGateResult(gate, StartupGateStatus.VERIFIED)
        for gate in StartupGate
    )
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            gates, operator_review_required=False,
            capacity_state=CapacityState.AVAILABLE,
        )


def test_verified_capacity_requires_authoritative_non_unknown_value():
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            _gates(), operator_review_required=False,
            capacity_state=CapacityState.UNKNOWN,
        )


@pytest.mark.parametrize("bad", [0, 1, None, "false"])
def test_operator_review_flag_requires_bool(bad):
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            _gates(), operator_review_required=bad,
        )


def test_verified_gate_cannot_have_issue_code():
    with pytest.raises(StartupReadinessError):
        StartupGateResult(
            StartupGate.DATABASE_SELECTION,
            StartupGateStatus.VERIFIED,
            "NOT_ALLOWED",
        )


def test_issue_code_is_bounded_uppercase_token():
    with pytest.raises(StartupReadinessError):
        StartupGateResult(
            StartupGate.DATABASE_SELECTION,
            StartupGateStatus.FAILED,
            "path leaked",
        )


def test_capacity_state_must_be_a_registered_enum_not_a_raw_string():
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            _gates(), operator_review_required=False,
            capacity_state="AVAILABLE",
        )


def test_capacity_accounting_cannot_be_verified_when_journal_is_unverified():
    gates = tuple(
        StartupGateResult(gate, StartupGateStatus.UNVERIFIED)
        if gate is StartupGate.JOURNAL_INTEGRITY
        else StartupGateResult(gate, StartupGateStatus.VERIFIED)
        for gate in StartupGate
    )
    with pytest.raises(StartupReadinessError):
        evaluate_service_startup_readiness(
            gates, operator_review_required=False,
            capacity_state=CapacityState.AVAILABLE,
        )
