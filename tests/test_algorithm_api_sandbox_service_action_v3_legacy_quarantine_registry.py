from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_crypto_profile import (
    SIGNATURE_PROFILE_ID, public_key_thumbprint,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_registry import (
    CandidateStatus, RegistryRecordState, RegistryValidationError,
    select_key_candidate, validate_provider_registry,
)

NOW = "2026-12-19T12:00:00Z"
POLICY = "trust-policy-v1"
# P-256 generator point; public test vector only.
P256_G = bytes.fromhex(
    "04"
    "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
    "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5"
)


def record(**changes):
    item = {
        "provider_id": "workspace-provider",
        "key_id": "workspace-key-01",
        "trust_policy_version": POLICY,
        "signature_profile_id": SIGNATURE_PROFILE_ID,
        "public_key_sec1_hex": P256_G.hex(),
        "public_key_sha256": public_key_thumbprint(P256_G),
        "provider_build": "provider-build-01",
        "evidence_classes": ["WORKSPACE_IDENTITY"],
        "resource_types": ["WORKSPACE"],
        "service_instance_ids": ["service-instance-01"],
        "capability_ids": ["workspace-identity-v1"],
        "not_before_utc": "2026-12-01T00:00:00Z",
        "not_after_utc": "2027-01-01T00:00:00Z",
        "state": "ACTIVE",
        "historical_verification_allowed": False,
        "revoked_at_utc": None,
    }
    item.update(changes)
    return item


def document(records=None, **changes):
    root = {
        "schema_version": 1,
        "registry_format": "wds-provider-trust-registry-v1",
        "registry_revision": 7,
        "trust_policy_version": POLICY,
        "generated_at_utc": NOW,
        "records": [record()] if records is None else records,
    }
    root.update(changes)
    return root


def encoded(root):
    return json.dumps(root, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def validate(root=None, **kwargs):
    return validate_provider_registry(
        encoded(document() if root is None else root),
        expected_revision=7,
        expected_trust_policy_version=POLICY,
        now_utc=NOW,
        **kwargs,
    )


def candidate(snapshot, **changes):
    values = dict(
        provider_id="workspace-provider", key_id="workspace-key-01",
        trust_policy_version=POLICY, signature_profile_id=SIGNATURE_PROFILE_ID,
        provider_build="provider-build-01", service_instance_id="service-instance-01",
        evidence_class="WORKSPACE_IDENTITY", resource_type="WORKSPACE",
        capability_id="workspace-identity-v1",
        collection_started_at_utc="2026-12-19T11:59:30Z",
        collection_ended_at_utc="2026-12-19T11:59:40Z", now_utc=NOW,
    )
    values.update(changes)
    return select_key_candidate(snapshot, **values)


def test_valid_registry_parses_but_candidate_is_never_trusted():
    snapshot = validate()
    assert snapshot.registry_revision == 7
    assert len(snapshot.records) == 1
    result = candidate(snapshot)
    assert result.status is CandidateStatus.CANDIDATE_ONLY
    assert result.record is not None
    assert result.trusted is False
    assert result.issue_code == "CANDIDATE_REQUIRES_PROTECTED_STORE_ATTESTATION"


@pytest.mark.parametrize("changes", [
    {"schema_version": True},
    {"schema_version": 2},
    {"registry_format": "other"},
    {"registry_revision": 8},
    {"trust_policy_version": "old-policy"},
    {"generated_at_utc": "2026-12-18T00:00:00Z"},
    {"generated_at_utc": "2026-12-19T12:01:00Z"},
])
def test_root_version_revision_policy_and_freshness_fail_closed(changes):
    with pytest.raises(RegistryValidationError):
        validate(document(**changes))


def test_external_revision_and_policy_are_mandatory_inputs():
    raw = encoded(document())
    with pytest.raises(RegistryValidationError, match="revision"):
        validate_provider_registry(raw, expected_revision=6, expected_trust_policy_version=POLICY, now_utc=NOW)
    with pytest.raises(RegistryValidationError, match="policy"):
        validate_provider_registry(raw, expected_revision=7, expected_trust_policy_version="other-policy", now_utc=NOW)


def test_noncanonical_json_duplicate_keys_and_unknown_fields_rejected():
    raw = b'{"schema_version":1,"schema_version":1}'
    with pytest.raises(RegistryValidationError, match="duplicate"):
        validate_provider_registry(raw, expected_revision=7, expected_trust_policy_version=POLICY, now_utc=NOW)
    with pytest.raises(RegistryValidationError, match="canonical"):
        validate_provider_registry(b'{ "x": 1 }', expected_revision=7, expected_trust_policy_version=POLICY, now_utc=NOW)
    root = document()
    root["unexpected"] = True
    with pytest.raises(RegistryValidationError, match="unknown fields"):
        validate(root)


@pytest.mark.parametrize("changes", [
    {"signature_profile_id": "RSA"},
    {"public_key_sec1_hex": "00" * 65},
    {"public_key_sec1_hex": P256_G.hex().upper()},
    {"public_key_sha256": "0" * 64},
    {"provider_build": ""},
    {"evidence_classes": ["WORKSPACE_IDENTITY", "WORKSPACE_IDENTITY"]},
    {"resource_types": ["WORKSPACE", "JOB_OBJECT"]},
    {"service_instance_ids": ["*"]},
    {"capability_ids": []},
    {"historical_verification_allowed": 1},
    {"state": "UNKNOWN"},
    {"state": "REVOKED"},
    {"state": "RETIRED", "historical_verification_allowed": False},
    {"state": "ACTIVE", "historical_verification_allowed": True},
    {"not_after_utc": "2026-12-01T00:00:00Z"},
])
def test_invalid_record_fields_and_key_material_rejected(changes):
    with pytest.raises(RegistryValidationError):
        validate(document(records=[record(**changes)]))


def test_revoked_key_requires_time_and_cannot_allow_historical_acceptance():
    item = record(state="REVOKED", revoked_at_utc="2026-12-10T00:00:00Z")
    snapshot = validate(document(records=[item]))
    result = candidate(snapshot)
    assert result.status is CandidateStatus.REVOKED
    assert result.record is None


def test_duplicate_identity_and_public_key_reuse_rejected():
    first = record()
    second = record(key_id="workspace-key-02")
    with pytest.raises(RegistryValidationError, match="Public key material"):
        validate(document(records=[first, second]))
    with pytest.raises(RegistryValidationError, match="Duplicate provider"):
        validate(document(records=[first, record()]))


def test_registry_record_order_must_be_canonical():
    first = record(provider_id="provider-b", key_id="key-b")
    second = record(provider_id="provider-a", key_id="key-a")
    with pytest.raises(RegistryValidationError, match="sorted"):
        validate(document(records=[first, second]))


@pytest.mark.parametrize("changes", [
    {"provider_build": "other-build"},
    {"service_instance_id": "other-service"},
    {"evidence_class": "OTHER_EVIDENCE"},
    {"resource_type": "JOB_OBJECT"},
    {"capability_id": "other-capability"},
    {"signature_profile_id": "other-profile"},
])
def test_exact_provider_scope_mismatch_is_not_a_candidate(changes):
    result = candidate(validate(), **changes)
    assert result.status is CandidateStatus.SCOPE_MISMATCH
    assert not result.trusted


def test_unknown_key_is_not_found():
    result = candidate(validate(), key_id="unknown-key")
    assert result.status is CandidateStatus.NOT_FOUND


def test_active_key_must_be_current_and_cover_entire_collection_interval():
    snapshot = validate()
    assert candidate(snapshot, now_utc="2027-01-02T00:00:00Z").status is CandidateStatus.OUTSIDE_VALIDITY
    assert candidate(snapshot, collection_started_at_utc="2026-11-30T23:59:59Z").status is CandidateStatus.OUTSIDE_VALIDITY
    assert candidate(
        snapshot,
        collection_ended_at_utc="2027-01-01T00:00:01Z",
        now_utc="2027-01-02T00:00:00Z",
    ).status is CandidateStatus.OUTSIDE_VALIDITY


def test_retired_key_is_candidate_only_for_explicitly_allowed_historical_interval():
    item = record(
        state="RETIRED", historical_verification_allowed=True,
        not_after_utc="2026-12-18T00:00:00Z",
    )
    snapshot = validate(document(records=[item]))
    result = candidate(
        snapshot,
        collection_started_at_utc="2026-12-17T11:59:30Z",
        collection_ended_at_utc="2026-12-17T11:59:40Z",
        now_utc=NOW,
    )
    assert result.status is CandidateStatus.CANDIDATE_ONLY
    assert result.record.state is RegistryRecordState.RETIRED
    assert not result.trusted


def test_retired_key_cannot_verify_evidence_collected_outside_its_window():
    item = record(
        state="RETIRED", historical_verification_allowed=True,
        not_after_utc="2026-12-18T00:00:00Z",
    )
    result = candidate(validate(document(records=[item])))
    assert result.status is CandidateStatus.OUTSIDE_VALIDITY


def test_registry_size_and_record_count_are_bounded():
    with pytest.raises(RegistryValidationError):
        validate_provider_registry(b"x" * (1_048_576 + 1), expected_revision=7, expected_trust_policy_version=POLICY, now_utc=NOW)
    too_many = [record(provider_id=f"provider-{i:03d}", key_id=f"key-{i:03d}", public_key_sec1_hex=P256_G.hex(), public_key_sha256=public_key_thumbprint(P256_G)) for i in range(257)]
    with pytest.raises(RegistryValidationError):
        validate(document(records=too_many))


def test_registry_requires_positive_maximum_age():
    with pytest.raises(RegistryValidationError):
        validate_provider_registry(encoded(document()), expected_revision=7, expected_trust_policy_version=POLICY, now_utc=NOW, max_registry_age=timedelta(0))
