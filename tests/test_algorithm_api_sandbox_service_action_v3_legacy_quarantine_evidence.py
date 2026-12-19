from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import timedelta

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_evidence import (
    BackendAssessment, Capability, Challenge, EvidenceBundle, EvidenceClassPolicy,
    EvidenceEnvelope, Proposition, ProviderTrust, Revocation, VerificationStatus,
    canonical_bundle_bytes, verify_evidence_bundle,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_policy import (
    build_legacy_quarantine_obligations,
)

NOW = "2026-12-19T12:00:00Z"
SERVICE = "service-instance-01"
POLICY = EvidenceClassPolicy(
    "WORKSPACE_IDENTITY", "verifier-policy-v1",
    timedelta(minutes=2), timedelta(seconds=30), timedelta(seconds=10),
)


class FakeBackend:
    """Test-only deterministic backend; never a production trust provider."""
    def __init__(self, assessment=None):
        self.assessment = assessment or BackendAssessment(
            True, ProviderTrust.TRUSTED, Capability.AUTHORIZED,
            Challenge.VALID, Revocation.CURRENT, Proposition.ACCEPTED,
        )
        self.calls = 0
        self.last_kwargs = None

    def assess(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        return self.assessment


def obligation():
    return build_legacy_quarantine_obligations(
        operation_id="legacy-op-01", run_id="run-01",
        operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
        resource_key="opaque-workspace-key",
        quarantine_reason_code="UNSEQUENCED_V2_HISTORY",
        legacy_phase="INTENT_RECORDED",
    )[1]


def bundle(ob=None, payload=b'{"complete":true,"file_id":"f-01"}', **changes):
    ob = ob or obligation()
    payload_digest = hashlib.sha256(payload).hexdigest()
    fields = dict(
        schema_version=1, serialization="canonical-json-v1",
        verifier_policy_version=POLICY.verifier_policy_version,
        service_instance_id=SERVICE, run_id=ob.run_id, operation_id=ob.operation_id,
        obligation_id=ob.obligation_id, policy_version=ob.policy_version,
        resource_type=ob.resource_type, resource_key=ob.resource_key,
        obligation_scope=ob.resolution_scope, evidence_class=POLICY.evidence_class,
        provider_id="test-provider", provider_build="test-build-1",
        capability_id="workspace-identity-v1", key_id="test-key-01",
        trust_policy_version="test-trust-policy-v1", challenge_id="challenge-01",
        challenge_nonce="a"*64, provider_sequence=1, provider_epoch="epoch-01",
        collection_started_at_utc="2026-12-19T11:59:30Z",
        collection_ended_at_utc="2026-12-19T11:59:40Z",
        expires_at_utc="2026-12-19T12:01:00Z",
        proposition="WORKSPACE_IDENTITY_MATCH", payload_sha256=payload_digest,
        signature_algorithm="TEST-ONLY-FAKE-SIGNATURE",
    )
    fields.update(changes)
    env = EvidenceEnvelope(**fields)
    provisional = EvidenceBundle(
        "evidence://pending", "0" * 64, env, payload,
        "test-signature-not-cryptographic",
    )
    digest = hashlib.sha256(canonical_bundle_bytes(provisional)).hexdigest()
    return replace(
        provisional,
        object_ref=f"evidence://sha256/{digest}",
        object_sha256=digest,
    )


def verify(item=None, backend=None, ob=None):
    item, ob = item or bundle(ob), ob or obligation()
    return verify_evidence_bundle(
        item, ob, service_instance_id=SERVICE,
        expected_object_ref=item.object_ref, expected_object_sha256=item.object_sha256,
        obligation_revision=1, now_utc=NOW, class_policy=POLICY, backend=backend,
    )


def test_no_backend_is_unavailable_even_for_well_formed_bundle():
    result = verify(bundle())
    assert result.status is VerificationStatus.UNAVAILABLE
    assert not result.satisfies_obligation


def test_all_explicit_test_backend_gates_are_required_for_acceptance():
    backend = FakeBackend()
    result = verify(bundle(), backend)
    assert result.status is VerificationStatus.ACCEPTED
    assert result.satisfies_obligation
    assert backend.calls == 1

def test_backend_receives_exact_bundle_signature_for_cryptographic_verification():
    item = bundle()
    backend = FakeBackend()
    result = verify(item, backend)
    assert result.status is VerificationStatus.ACCEPTED
    assert backend.last_kwargs["signature"] == item.signature
    assert backend.last_kwargs["signed_bytes"]


@pytest.mark.parametrize("field,value", [
    ("service_instance_id","service-instance-02"), ("run_id","run-02"),
    ("operation_id","operation-02"), ("obligation_id","other-obligation"),
    ("policy_version","other-policy"), ("resource_type","JOB_OBJECT"),
    ("resource_key","other-resource"), ("obligation_scope","other-scope"),
    ("evidence_class","WORKSPACE_ABSENCE"), ("verifier_policy_version","old-policy"),
])
def test_exact_scope_mismatch_rejected(field, value):
    item = bundle(**{field:value})
    assert verify(item, FakeBackend()).status is VerificationStatus.REJECTED


def test_digest_or_object_reference_substitution_rejected():
    item = bundle()
    changed = replace(item, payload=b'{"complete":false,"file_id":"f-01"}')
    assert verify(changed, FakeBackend()).status is VerificationStatus.REJECTED


@pytest.mark.parametrize("payload", [
    b'{"a":1,"a":2}', b'{"a":1, "b":2}', b'{"a":NaN}', b'[]', b'',
])
def test_duplicate_noncanonical_or_invalid_payload_rejected(payload):
    assert verify(bundle(payload=payload), FakeBackend()).status is VerificationStatus.REJECTED


def test_oversized_payload_rejected():
    with pytest.raises(ValueError):
        verify(bundle(payload=b'{"x":"' + b'a'*1_048_576 + b'"}'), FakeBackend())


@pytest.mark.parametrize("assessment,expected", [
    (BackendAssessment(False,ProviderTrust.TRUSTED,Capability.AUTHORIZED,Challenge.VALID,Revocation.CURRENT,Proposition.ACCEPTED), VerificationStatus.REJECTED),
    (BackendAssessment(True,ProviderTrust.UNTRUSTED,Capability.AUTHORIZED,Challenge.VALID,Revocation.CURRENT,Proposition.ACCEPTED), VerificationStatus.UNTRUSTED_PROVIDER),
    (BackendAssessment(True,ProviderTrust.TRUSTED,Capability.DENIED,Challenge.VALID,Revocation.CURRENT,Proposition.ACCEPTED), VerificationStatus.REJECTED),
    (BackendAssessment(True,ProviderTrust.TRUSTED,Capability.AUTHORIZED,Challenge.REPLAYED,Revocation.CURRENT,Proposition.ACCEPTED), VerificationStatus.CONFLICT),
    (BackendAssessment(True,ProviderTrust.TRUSTED,Capability.AUTHORIZED,Challenge.EXPIRED,Revocation.CURRENT,Proposition.ACCEPTED), VerificationStatus.STALE),
    (BackendAssessment(True,ProviderTrust.TRUSTED,Capability.AUTHORIZED,Challenge.VALID,Revocation.REVOKED,Proposition.ACCEPTED), VerificationStatus.UNTRUSTED_PROVIDER),
    (BackendAssessment(True,ProviderTrust.TRUSTED,Capability.AUTHORIZED,Challenge.VALID,Revocation.CURRENT,Proposition.INCOMPLETE), VerificationStatus.INCOMPLETE),
    (BackendAssessment(True,ProviderTrust.TRUSTED,Capability.AUTHORIZED,Challenge.VALID,Revocation.CURRENT,Proposition.CONFLICT), VerificationStatus.CONFLICT),
    (BackendAssessment(None,ProviderTrust.UNAVAILABLE,Capability.UNAVAILABLE,Challenge.UNAVAILABLE,Revocation.UNAVAILABLE,Proposition.UNAVAILABLE), VerificationStatus.UNAVAILABLE),
])
def test_backend_gate_results_fail_closed(assessment, expected):
    result = verify(bundle(), FakeBackend(assessment))
    assert result.status is expected
    assert not result.satisfies_obligation


def test_stale_observation_and_long_collection_are_blocked():
    stale = bundle(collection_started_at_utc="2026-12-19T11:50:00Z", collection_ended_at_utc="2026-12-19T11:50:30Z")
    assert verify(stale, FakeBackend()).status is VerificationStatus.STALE
    long = bundle(collection_started_at_utc="2026-12-19T11:58:00Z", collection_ended_at_utc="2026-12-19T11:59:00Z")
    assert verify(long, FakeBackend()).status is VerificationStatus.STALE


def test_backend_exception_is_unavailable_without_leaking_details():
    class Broken:
        def assess(self, **kwargs):
            raise RuntimeError("secret detail")
    result = verify(bundle(), Broken())
    assert result.status is VerificationStatus.UNAVAILABLE
    assert result.issue_codes == ("TRUST_BACKEND_FAILURE",)


def test_invalid_nonce_sequence_and_noncanonical_time_rejected():
    with pytest.raises(ValueError, match="nonce"):
        bundle(challenge_nonce="not-a-nonce")
    with pytest.raises(ValueError, match="positive integer"):
        bundle(provider_sequence=True)
    with pytest.raises(ValueError, match="explicit UTC ISO-8601"):
        bundle(collection_ended_at_utc="2026-12-19T11:59:40+00:00")


def test_evidence_class_policy_requires_positive_age_and_duration():
    with pytest.raises(ValueError):
        EvidenceClassPolicy("WORKSPACE_IDENTITY","policy-v1",timedelta(0),timedelta(seconds=1),timedelta(seconds=1))

@pytest.mark.parametrize("value", [0, 1, "true", "false"])
def test_backend_signature_valid_rejects_non_boolean_values(value):
    with pytest.raises(ValueError, match="signature_valid"):
        BackendAssessment(
            value, ProviderTrust.TRUSTED, Capability.AUTHORIZED,
            Challenge.VALID, Revocation.CURRENT, Proposition.ACCEPTED,
        )
