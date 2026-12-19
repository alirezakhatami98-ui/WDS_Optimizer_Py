import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_chain import (
    ChainEventState,
    LegacyQuarantineChainError,
    decision_digest,
    validate_reconciliation_event_chain,
)


def _obligation(**changes):
    value = {
        "obligation_id": "obligation-1",
        "operation_id": "legacy-1",
        "run_id": "run-1",
        "obligation_kind": "RESOURCE_IDENTITY",
        "resource_type": "WORKSPACE",
        "resource_key": "workspace-1",
        "policy_version": "LEGACY_QUARANTINE_OBLIGATIONS_V1",
        "blocks_lifecycle": 1,
        "resolution_scope": "RESOURCE_IDENTITY",
        "allowed_evidence_classes_json": '["WORKSPACE_IDENTITY"]',
    }
    value.update(changes)
    return value


def _event(decision_id, kind, revision, prior, **changes):
    value = {
        "decision_id": decision_id,
        "obligation_id": "obligation-1",
        "operation_id": "legacy-1",
        "run_id": "run-1",
        "event_kind": kind,
        "revision": revision,
        "prior_decision_id": prior,
        "actor_ref": "operator:1",
        "authorization_decision_ref": "authorization:1",
        "rationale": "reviewed evidence",
        "evidence_ref": "evidence://bundle/1" if kind == "RECONCILED" else None,
        "evidence_sha256": "b" * 64 if kind == "RECONCILED" else None,
        "evidence_class": "WORKSPACE_IDENTITY" if kind == "RECONCILED" else None,
        "created_at_utc": f"2026-12-19T00:00:0{revision}Z",
    }
    value.update(changes)
    value["decision_digest"] = decision_digest(value)
    return value


def test_empty_chain_is_unresolved():
    result = validate_reconciliation_event_chain(_obligation(), [])
    assert result.event_state is ChainEventState.UNRESOLVED
    assert result.revision == 0
    assert result.head_decision_id is None
    assert result.blocks_lifecycle


def test_reconciled_event_is_only_a_candidate_not_verified_resolution():
    result = validate_reconciliation_event_chain(
        _obligation(), [_event("decision-1", "RECONCILED", 1, None)]
    )
    assert result.event_state is ChainEventState.RECONCILED_EVENT_RECORDED
    assert result.evidence_verification_required
    assert result.head_decision_id == "decision-1"


def test_reopened_event_restores_unresolved_event_state():
    events = [
        _event("decision-1", "RECONCILED", 1, None),
        _event("decision-2", "REOPENED", 2, "decision-1"),
    ]
    result = validate_reconciliation_event_chain(_obligation(), events)
    assert result.event_state is ChainEventState.UNRESOLVED
    assert result.revision == 2


@pytest.mark.parametrize(
    "mutator",
    [
        lambda rows: rows[0].update(run_id="run-other"),
        lambda rows: rows[0].update(operation_id="operation-other"),
        lambda rows: rows[0].update(obligation_id="obligation-other"),
        lambda rows: rows[0].update(revision=2),
        lambda rows: rows[0].update(prior_decision_id="missing"),
        lambda rows: rows[0].update(actor_ref=" "),
        lambda rows: rows[0].update(created_at_utc="2026-12-19T00:00:01+00:00"),
        lambda rows: rows[0].update(evidence_class="UNREGISTERED"),
        lambda rows: rows[0].update(decision_digest="0" * 64),
    ],
)
def test_invalid_event_mutations_fail_closed(mutator):
    event = _event("decision-1", "RECONCILED", 1, None)
    mutator([event])
    with pytest.raises(LegacyQuarantineChainError):
        validate_reconciliation_event_chain(_obligation(), [event])


def test_chain_rejects_non_alternating_events():
    events = [
        _event("decision-1", "RECONCILED", 1, None),
        _event("decision-2", "RECONCILED", 2, "decision-1"),
    ]
    with pytest.raises(LegacyQuarantineChainError, match="alternate"):
        validate_reconciliation_event_chain(_obligation(), events)


def test_chain_rejects_cross_obligation_predecessor():
    events = [
        _event("decision-1", "RECONCILED", 1, None),
        _event("decision-2", "REOPENED", 2, "decision-other"),
    ]
    with pytest.raises(LegacyQuarantineChainError):
        validate_reconciliation_event_chain(_obligation(), events)


def test_reopened_event_cannot_carry_evidence():
    event = _event(
        "decision-1", "REOPENED", 1, None,
        evidence_ref="evidence://unexpected",
        evidence_sha256="b" * 64,
        evidence_class="WORKSPACE_IDENTITY",
    )
    with pytest.raises(LegacyQuarantineChainError):
        validate_reconciliation_event_chain(_obligation(), [event])


def test_informational_obligation_remains_non_gating():
    result = validate_reconciliation_event_chain(
        _obligation(blocks_lifecycle=0), []
    )
    assert not result.blocks_lifecycle
    assert result.event_state is ChainEventState.UNRESOLVED
