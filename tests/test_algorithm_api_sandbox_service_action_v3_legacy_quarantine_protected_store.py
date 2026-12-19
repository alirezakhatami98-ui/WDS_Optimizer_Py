from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_crypto_profile import (
    SIGNATURE_PROFILE_ID, public_key_thumbprint,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_protected_store import (
    DACL_POLICY_ID, REGISTRY_PATH_ID, REVISION_ANCHOR_ID, SYSTEM_SID,
    ProtectedRegistryAttestation, ProtectedRegistryRead, ProtectedStoreStatus,
    read_protected_registry_candidate,
)

NOW = "2026-12-19T12:00:00Z"
POLICY = "trust-policy-v1"
P256_G = bytes.fromhex(
    "04"
    "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
    "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5"
)


def registry_bytes() -> bytes:
    record = {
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
    root = {
        "schema_version": 1,
        "registry_format": "wds-provider-trust-registry-v1",
        "registry_revision": 7,
        "trust_policy_version": POLICY,
        "generated_at_utc": NOW,
        "records": [record],
    }
    return json.dumps(root, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class FakeReader:
    def __init__(self, observation=None, error=None):
        self.observation = observation
        self.error = error
        self.calls = 0

    def read_snapshot(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.observation


def attestation(raw: bytes) -> ProtectedRegistryAttestation:
    return ProtectedRegistryAttestation(
        registry_path_id=REGISTRY_PATH_ID,
        owner_sid=SYSTEM_SID,
        dacl_policy_id=DACL_POLICY_ID,
        dacl_sha256="a" * 64,
        service_sid="S-1-5-80-1234567890-123456789-123456789-123456789-123456789",
        service_identity_verified=True,
        service_sid_is_restricted=True,
        service_sid_read_allowed=True,
        service_sid_write_denied=True,
        standard_user_write_denied=True,
        registry_file_write_denied=True,
        administrators_system_only_write=True,
        dacl_is_protected=True,
        acl_readback_verified=True,
        parent_chain_verified=True,
        no_unexpected_aces=True,
        no_reparse_points=True,
        hard_link_count=1,
        file_identity_before=(10, b"\x01" * 16),
        file_identity_after=(10, b"\x01" * 16),
        opened_read_only=True,
        revision_anchor_authenticated=True,
        revision_anchor_source_id=REVISION_ANCHOR_ID,
        revision_anchor_revision=7,
        revision_anchor_policy_version=POLICY,
        revision_anchor_registry_sha256=hashlib.sha256(raw).hexdigest(),
        registry_content_sha256=hashlib.sha256(raw).hexdigest(),
    )


def valid_reader():
    raw = registry_bytes()
    return FakeReader(ProtectedRegistryRead(raw, attestation(raw)))


def test_missing_reader_is_unavailable_and_never_trusted():
    result = read_protected_registry_candidate(None, expected_service_sid="S-1-5-80-1", now_utc=NOW)
    assert result.status is ProtectedStoreStatus.UNAVAILABLE
    assert result.registry is None
    assert not result.trusted


def test_reader_exception_is_unavailable():
    reader = FakeReader(error=OSError("test-only read failure"))
    result = read_protected_registry_candidate(reader, expected_service_sid="S-1-5-80-1-2-3-4-5", now_utc=NOW)
    assert result.status is ProtectedStoreStatus.UNAVAILABLE
    assert reader.calls == 1
    assert not result.trusted


def test_valid_attested_snapshot_is_candidate_only_not_trusted():
    reader = valid_reader()
    sid = reader.observation.attestation.service_sid
    result = read_protected_registry_candidate(reader, expected_service_sid=sid, now_utc=NOW)
    assert result.status is ProtectedStoreStatus.CANDIDATE_ONLY
    assert result.registry.registry_revision == 7
    assert result.registry.records[0].key_id == "workspace-key-01"
    assert result.issue_code == "PROTECTED_STORE_ATTESTATION_REQUIRES_NATIVE_PROVENANCE_REVIEW"
    assert not result.trusted
    assert reader.calls == 1


@pytest.mark.parametrize("field", [
    "service_identity_verified", "service_sid_is_restricted",
    "service_sid_read_allowed", "service_sid_write_denied",
    "standard_user_write_denied", "registry_file_write_denied",
    "administrators_system_only_write", "dacl_is_protected",
    "acl_readback_verified", "parent_chain_verified", "no_unexpected_aces",
    "no_reparse_points", "opened_read_only", "revision_anchor_authenticated",
])
def test_each_security_attestation_is_mandatory(field):
    reader = valid_reader()
    raw = reader.observation.raw_registry
    bad = replace(reader.observation.attestation, **{field: False})
    reader.observation = ProtectedRegistryRead(raw, bad)
    result = read_protected_registry_candidate(
        reader, expected_service_sid=bad.service_sid, now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.registry is None
    assert not result.trusted


@pytest.mark.parametrize("field", [
    "service_identity_verified", "service_sid_is_restricted",
    "acl_readback_verified", "revision_anchor_authenticated",
])
def test_security_attestations_require_exact_boolean_type(field):
    reader = valid_reader()
    raw = reader.observation.raw_registry
    bad = replace(reader.observation.attestation, **{field: 1})
    reader.observation = ProtectedRegistryRead(raw, bad)
    result = read_protected_registry_candidate(
        reader, expected_service_sid=bad.service_sid, now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.issue_code == "PROTECTED_STORE_BOOLEAN_ATTESTATION_INVALID"


@pytest.mark.parametrize("changes,code", [
    ({"registry_path_id": "USER_CONFIG"}, "PATH_ID_MISMATCH"),
    ({"owner_sid": "S-1-5-21-1"}, "OWNER_MISMATCH"),
    ({"dacl_policy_id": "PERMISSIVE"}, "DACL_POLICY_MISMATCH"),
    ({"hard_link_count": 2}, "HARD_LINK_COUNT_INVALID"),
    ({"file_identity_after": (10, b"\x02" * 16)}, "FILE_IDENTITY_UNSTABLE"),
    ({"file_identity_before": (True, b"\x01" * 16)}, "FILE_IDENTITY_UNSTABLE"),
    ({"revision_anchor_source_id": "SAME_FILE"}, "ANCHOR_SOURCE_INVALID"),
    ({"revision_anchor_revision": 6}, "CONTENT_INVALID"),
    ({"revision_anchor_policy_version": "other-policy"}, "CONTENT_INVALID"),
    ({"registry_content_sha256": "0" * 64}, "CONTENT_DIGEST_MISMATCH"),
])
def test_invalid_protected_store_claims_reject(changes, code):
    reader = valid_reader()
    raw = reader.observation.raw_registry
    bad = replace(reader.observation.attestation, **changes)
    reader.observation = ProtectedRegistryRead(raw, bad)
    result = read_protected_registry_candidate(
        reader, expected_service_sid=bad.service_sid, now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert code in result.issue_code


def test_registry_bytes_must_match_independent_revision_anchor_digest():
    reader = valid_reader()
    raw = reader.observation.raw_registry
    bad = replace(reader.observation.attestation, revision_anchor_registry_sha256="0" * 64)
    reader.observation = ProtectedRegistryRead(raw, bad)
    result = read_protected_registry_candidate(
        reader, expected_service_sid=bad.service_sid, now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.issue_code == "PROTECTED_REVISION_ANCHOR_CONTENT_MISMATCH"
    assert result.registry is None


@pytest.mark.parametrize("file_identity", [
    (10, b"\x01" * 15),
    (10, b"\x01" * 17),
    (10, bytearray(b"\x01" * 16)),
    (True, b"\x01" * 16),
])
def test_file_identity_requires_volume_serial_and_128_bit_file_id(file_identity):
    reader = valid_reader()
    raw = reader.observation.raw_registry
    bad = replace(reader.observation.attestation, file_identity_before=file_identity)
    reader.observation = ProtectedRegistryRead(raw, bad)
    result = read_protected_registry_candidate(
        reader, expected_service_sid=bad.service_sid, now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.issue_code == "PROTECTED_REGISTRY_FILE_IDENTITY_UNSTABLE"


def test_service_sid_must_match_expected_running_identity():
    reader = valid_reader()
    result = read_protected_registry_candidate(
        reader, expected_service_sid="S-1-5-80-1-2-3-4-5", now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.issue_code == "PROTECTED_SERVICE_IDENTITY_MISMATCH"


@pytest.mark.parametrize("observation", [None, object(), {"raw_registry": b"x"}])
def test_malformed_reader_response_rejected(observation):
    reader = FakeReader(observation)
    result = read_protected_registry_candidate(
        reader, expected_service_sid="S-1-5-80-1-2-3-4-5", now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.registry is None


def test_invalid_expected_service_sid_rejected_before_reader_call():
    reader = valid_reader()
    result = read_protected_registry_candidate(reader, expected_service_sid="*", now_utc=NOW)
    assert result.status is ProtectedStoreStatus.REJECTED
    assert reader.calls == 0


def test_no_registry_snapshot_can_become_trusted_through_this_contract():
    reader = valid_reader()
    result = read_protected_registry_candidate(
        reader, expected_service_sid=reader.observation.attestation.service_sid, now_utc=NOW
    )
    assert result.status is ProtectedStoreStatus.CANDIDATE_ONLY
    assert result.trusted is False


def test_service_sid_requires_canonical_service_sid_shape():
    reader = valid_reader()
    raw = reader.observation.raw_registry
    bad = replace(reader.observation.attestation, service_sid="S-1-5-80-1")
    reader.observation = ProtectedRegistryRead(raw, bad)
    result = read_protected_registry_candidate(
        reader,
        expected_service_sid="S-1-5-80-1234567890-123456789-123456789-123456789-123456789",
        now_utc=NOW,
    )
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.issue_code == "PROTECTED_SERVICE_IDENTITY_INVALID"


@pytest.mark.parametrize("sid", [
    "S-1-5-80-1-2-3-4-4294967296",
    "S-1-5-80-01-2-3-4-5",
    "S-1-5-5-1-2-3-4-5",
])
def test_expected_service_sid_rejects_noncanonical_or_out_of_range_values(sid):
    reader = valid_reader()
    result = read_protected_registry_candidate(reader, expected_service_sid=sid, now_utc=NOW)
    assert result.status is ProtectedStoreStatus.REJECTED
    assert result.issue_code == "EXPECTED_SERVICE_SID_INVALID"
    assert reader.calls == 0
