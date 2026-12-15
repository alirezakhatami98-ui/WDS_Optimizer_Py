from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind, ActionPhase, ResourceEndpoint, ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
    PersistedActionEndpoint, PersistedActionIntent,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_evidence import (
    V3_EVIDENCE_SCHEMA_VERSION, V3EvidenceAuthority, V3EvidenceError,
    V3EvidenceStatus, V3NativeIdentityEvidence, V3RecoveryEvidence,
    validate_v3_recovery_evidence_binding,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import NativeObservation


NOW = "2026-12-15T20:00:00Z"
SERVICE_ID = "service-instance-01"


def attempt_and_endpoint():
    endpoint = PersistedActionEndpoint(
        role="primary",
        ordinal=0,
        endpoint=ResourceEndpoint("run-01", "workspace-incarnation-01", ResourceType.WORKSPACE),
        sequence=3,
    )
    attempt = PersistedActionIntent(
        operation_id="operation-01",
        run_id="run-01",
        kind=ActionKind.CREATE_WORKSPACE,
        phase=ActionPhase.APPLIED_UNCONFIRMED,
        phase_version=1,
        correlation_id="correlation-01",
        semantic_digest="a" * 64,
        journal_order=7,
        endpoints=(endpoint,),
        prerequisite_operation_ids=(),
        created_at_utc=NOW,
        updated_at_utc=NOW,
    )
    return attempt, endpoint


def evidence(attempt=None, endpoint=None, **overrides):
    if attempt is None or endpoint is None:
        attempt, endpoint = attempt_and_endpoint()
    values = dict(
        schema_version=V3_EVIDENCE_SCHEMA_VERSION,
        service_instance_id=SERVICE_ID,
        run_id=attempt.run_id,
        operation_id=attempt.operation_id,
        action_kind=attempt.kind,
        endpoint_role=endpoint.role,
        endpoint_ordinal=endpoint.ordinal,
        resource_key=endpoint.endpoint.resource_key,
        resource_type=endpoint.endpoint.resource_type,
        resource_sequence=endpoint.sequence,
        observation=NativeObservation.OWNED_ACTIVE,
        observed_at_utc=NOW,
        native_identity=V3NativeIdentityEvidence(
            resource_type=endpoint.endpoint.resource_type,
            stable_id="native-workspace-01",
            generation="generation-01",
            attributes=(("provider", "synthetic-test"),),
        ),
        evidence_status=V3EvidenceStatus.COMPLETE,
    )
    values.update(overrides)
    # Keep the DTO internally well-formed when the test intentionally changes
    # the endpoint resource_type to exercise the later persisted-binding check.
    if "resource_type" in overrides and "native_identity" not in overrides:
        values["native_identity"] = V3NativeIdentityEvidence(
            resource_type=overrides["resource_type"],
            stable_id="native-workspace-01",
            generation="generation-01",
            attributes=(("provider", "synthetic-test"),),
        )
    return V3RecoveryEvidence(**values)


def validate(item, attempt=None, endpoint=None, **kwargs):
    if attempt is None or endpoint is None:
        attempt, endpoint = attempt_and_endpoint()
    return validate_v3_recovery_evidence_binding(
        item, attempt, endpoint,
        service_instance_id=SERVICE_ID, now_utc=NOW, **kwargs,
    )


def test_exact_v3_endpoint_binding_is_accepted_but_authority_stays_unverified():
    attempt, endpoint = attempt_and_endpoint()
    item = evidence(attempt, endpoint)
    assert validate(item, attempt, endpoint) is item
    assert item.authority is V3EvidenceAuthority.UNVERIFIED


@pytest.mark.parametrize(
    "field,value",
    [
        ("service_instance_id", "service-instance-02"),
        ("run_id", "run-02"),
        ("operation_id", "operation-02"),
        ("action_kind", ActionKind.RELEASE_WORKSPACE),
        ("endpoint_role", "related"),
        ("endpoint_ordinal", 1),
        ("resource_key", "another-resource"),
        ("resource_type", ResourceType.JOB_OBJECT),
        ("resource_sequence", 4),
    ],
)
def test_every_durable_endpoint_binding_dimension_is_checked(field, value):
    attempt, endpoint = attempt_and_endpoint()
    item = evidence(attempt, endpoint, **{field: value})
    with pytest.raises(V3EvidenceError, match="exact persisted endpoint binding"):
        validate(item, attempt, endpoint)


def test_endpoint_not_in_attempt_is_rejected_even_if_run_matches():
    attempt, _endpoint = attempt_and_endpoint()
    other = PersistedActionEndpoint(
        role="related", ordinal=0,
        endpoint=ResourceEndpoint("run-01", "workspace-incarnation-02", ResourceType.WORKSPACE),
        sequence=1,
    )
    item = evidence(attempt, other)
    with pytest.raises(V3EvidenceError, match="not a member"):
        validate(item, attempt, other)


def test_same_resource_key_on_another_action_attempt_does_not_match():
    attempt, endpoint = attempt_and_endpoint()
    other_attempt = replace(attempt, operation_id="operation-02")
    item = evidence(attempt, endpoint)
    with pytest.raises(V3EvidenceError, match="exact persisted endpoint binding"):
        validate(item, other_attempt, endpoint)


def test_stale_and_future_evidence_are_rejected():
    attempt, endpoint = attempt_and_endpoint()
    stale = evidence(attempt, endpoint, observed_at_utc="2026-12-15T19:00:00Z")
    with pytest.raises(V3EvidenceError, match="stale"):
        validate(stale, attempt, endpoint, max_age=timedelta(minutes=1))
    future = evidence(attempt, endpoint, observed_at_utc="2026-12-15T20:01:00Z")
    with pytest.raises(V3EvidenceError, match="future"):
        validate(future, attempt, endpoint)


def test_unknown_schema_and_invalid_sequence_are_rejected():
    attempt, endpoint = attempt_and_endpoint()
    with pytest.raises(V3EvidenceError, match="schema version"):
        evidence(attempt, endpoint, schema_version=99)
    with pytest.raises(V3EvidenceError, match="positive integer"):
        evidence(attempt, endpoint, resource_sequence=0)
    with pytest.raises(V3EvidenceError, match="positive integer"):
        evidence(attempt, endpoint, resource_sequence=True)


def test_native_identity_must_match_evidence_resource_type():
    attempt, endpoint = attempt_and_endpoint()
    wrong_identity = V3NativeIdentityEvidence(
        ResourceType.JOB_OBJECT, "native-01", "generation-01"
    )
    with pytest.raises(V3EvidenceError, match="resource type"):
        evidence(attempt, endpoint, native_identity=wrong_identity)


def test_complete_evidence_requires_identity_and_non_ambiguous_observation():
    attempt, endpoint = attempt_and_endpoint()
    with pytest.raises(V3EvidenceError, match="requires native identity"):
        evidence(attempt, endpoint, native_identity=None)
    with pytest.raises(V3EvidenceError, match="ambiguous/conflict"):
        evidence(attempt, endpoint, observation=NativeObservation.AMBIGUOUS)


@pytest.mark.parametrize("status", [V3EvidenceStatus.INCOMPLETE, V3EvidenceStatus.CONFLICT])
def test_incomplete_or_conflicting_evidence_cannot_claim_favorable_observation(status):
    attempt, endpoint = attempt_and_endpoint()
    with pytest.raises(V3EvidenceError, match="must be AMBIGUOUS"):
        evidence(attempt, endpoint, evidence_status=status)


def test_incomplete_evidence_is_not_accepted_by_binding_validator():
    attempt, endpoint = attempt_and_endpoint()
    item = evidence(
        attempt, endpoint,
        observation=NativeObservation.AMBIGUOUS,
        native_identity=None,
        evidence_status=V3EvidenceStatus.INCOMPLETE,
    )
    with pytest.raises(V3EvidenceError, match="incomplete or conflicting"):
        validate(item, attempt, endpoint)


def test_invalid_age_policy_is_rejected():
    attempt, endpoint = attempt_and_endpoint()
    item = evidence(attempt, endpoint)
    with pytest.raises(V3EvidenceError, match="positive timedelta"):
        validate(item, attempt, endpoint, max_age=timedelta(0))
