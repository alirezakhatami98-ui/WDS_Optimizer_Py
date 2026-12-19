"""Pure parser and semantic validator for provider trust-registry candidates.

This module performs no filesystem access and contains no default trust anchors.
A structurally valid record is only a candidate: this module cannot attest that
its bytes came from the protected Service registry or that its key is trusted.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Final

from .service_action_v3_legacy_quarantine_crypto_profile import (
    SIGNATURE_PROFILE_ID,
    public_key_thumbprint,
    sec1_uncompressed_to_cng_public_blob,
)

REGISTRY_SCHEMA_VERSION: Final = 1
REGISTRY_FORMAT: Final = "wds-provider-trust-registry-v1"
DEFAULT_MAX_REGISTRY_AGE: Final = timedelta(hours=24)
MAX_REGISTRY_BYTES: Final = 1_048_576
MAX_RECORDS: Final = 256
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PUBLIC_KEY_HEX = re.compile(r"^[0-9a-f]{130}$")


class RegistryValidationError(ValueError):
    """Malformed, stale, unsupported, or semantically inconsistent registry."""


class RegistryRecordState(str, Enum):
    ACTIVE = "ACTIVE"
    RETIRED = "RETIRED"
    REVOKED = "REVOKED"


class CandidateStatus(str, Enum):
    CANDIDATE_ONLY = "CANDIDATE_ONLY"
    NOT_FOUND = "NOT_FOUND"
    REVOKED = "REVOKED"
    OUTSIDE_VALIDITY = "OUTSIDE_VALIDITY"
    SCOPE_MISMATCH = "SCOPE_MISMATCH"


@dataclass(frozen=True, slots=True)
class ProviderKeyRecord:
    provider_id: str
    key_id: str
    trust_policy_version: str
    signature_profile_id: str
    public_key_sec1: bytes
    public_key_sha256: str
    provider_build: str
    evidence_classes: tuple[str, ...]
    resource_types: tuple[str, ...]
    service_instance_ids: tuple[str, ...]
    capability_ids: tuple[str, ...]
    not_before_utc: str
    not_after_utc: str
    state: RegistryRecordState
    historical_verification_allowed: bool
    revoked_at_utc: str | None


@dataclass(frozen=True, slots=True)
class ProviderRegistrySnapshot:
    schema_version: int
    registry_format: str
    registry_revision: int
    trust_policy_version: str
    generated_at_utc: str
    content_sha256: str
    records: tuple[ProviderKeyRecord, ...]


@dataclass(frozen=True, slots=True)
class ProviderKeyCandidate:
    status: CandidateStatus
    record: ProviderKeyRecord | None
    registry_revision: int
    issue_code: str

    @property
    def trusted(self) -> bool:
        """Always false: protected-store provenance is outside this module."""
        return False


def _token(value: object, field: str) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise RegistryValidationError(f"{field} must be a bounded ASCII token.")
    return value


def _utc(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z") or len(value) > 40:
        raise RegistryValidationError(f"{field} must be explicit UTC ISO-8601.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise RegistryValidationError(f"{field} is malformed.") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise RegistryValidationError(f"{field} must use UTC.")
    if parsed.isoformat().replace("+00:00", "Z") != value:
        raise RegistryValidationError(f"{field} is not canonical UTC ISO-8601.")
    return parsed


def _pairs_no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RegistryValidationError("Registry JSON contains duplicate object keys.")
        result[key] = value
    return result


def _canonical_json_bytes(value: object) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=True, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise RegistryValidationError("Registry contains non-canonical JSON values.") from exc


def _string_set(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or len(value) > 64:
        raise RegistryValidationError(f"{field} must be a non-empty bounded array.")
    result = tuple(_token(item, field) for item in value)
    if result != tuple(sorted(set(result))):
        raise RegistryValidationError(f"{field} must be sorted and duplicate-free.")
    return result


def _exact_keys(value: object, expected: set[str], field: str) -> dict:
    if not isinstance(value, dict) or set(value) != expected:
        raise RegistryValidationError(f"{field} has missing or unknown fields.")
    return value


_RECORD_FIELDS = {
    "provider_id", "key_id", "trust_policy_version", "signature_profile_id",
    "public_key_sec1_hex", "public_key_sha256", "provider_build",
    "evidence_classes", "resource_types", "service_instance_ids",
    "capability_ids", "not_before_utc", "not_after_utc", "state",
    "historical_verification_allowed", "revoked_at_utc",
}
_ROOT_FIELDS = {
    "schema_version", "registry_format", "registry_revision",
    "trust_policy_version", "generated_at_utc", "records",
}


def _parse_record(raw: object, root_policy: str) -> ProviderKeyRecord:
    item = _exact_keys(raw, _RECORD_FIELDS, "record")
    provider_id = _token(item["provider_id"], "provider_id")
    key_id = _token(item["key_id"], "key_id")
    policy = _token(item["trust_policy_version"], "trust_policy_version")
    if policy != root_policy:
        raise RegistryValidationError("Record trust policy differs from registry policy.")
    profile = _token(item["signature_profile_id"], "signature_profile_id")
    if profile != SIGNATURE_PROFILE_ID:
        raise RegistryValidationError("Unsupported signature profile.")
    build = _token(item["provider_build"], "provider_build")
    encoded_key = item["public_key_sec1_hex"]
    if not isinstance(encoded_key, str) or not _PUBLIC_KEY_HEX.fullmatch(encoded_key):
        raise RegistryValidationError("Public key must be 65-byte lowercase SEC1 hex.")
    public_key = bytes.fromhex(encoded_key)
    try:
        sec1_uncompressed_to_cng_public_blob(public_key)
    except ValueError as exc:
        raise RegistryValidationError("Public key is not a valid P-256 point.") from exc
    thumbprint = item["public_key_sha256"]
    if not isinstance(thumbprint, str) or not _SHA256.fullmatch(thumbprint):
        raise RegistryValidationError("public_key_sha256 must be lowercase SHA-256.")
    if public_key_thumbprint(public_key) != thumbprint:
        raise RegistryValidationError("Public-key thumbprint mismatch.")
    state_raw = item["state"]
    try:
        state = RegistryRecordState(state_raw)
    except (TypeError, ValueError) as exc:
        raise RegistryValidationError("Unknown provider-key state.") from exc
    historical = item["historical_verification_allowed"]
    if type(historical) is not bool:
        raise RegistryValidationError("historical_verification_allowed must be boolean.")
    revoked_raw = item["revoked_at_utc"]
    revoked_at = None if revoked_raw is None else _utc(revoked_raw, "revoked_at_utc")
    if state is RegistryRecordState.REVOKED:
        if revoked_at is None or historical:
            raise RegistryValidationError("Revoked keys require revocation time and cannot allow history.")
    elif revoked_at is not None:
        raise RegistryValidationError("Only revoked keys may have revoked_at_utc.")
    if state is RegistryRecordState.RETIRED and not historical:
        raise RegistryValidationError("Retired key must explicitly declare historical policy.")
    if state is RegistryRecordState.ACTIVE and historical:
        raise RegistryValidationError("Active key cannot declare retired historical mode.")
    not_before = _utc(item["not_before_utc"], "not_before_utc")
    not_after = _utc(item["not_after_utc"], "not_after_utc")
    if not_after <= not_before:
        raise RegistryValidationError("Key validity interval must be non-empty.")
    if revoked_at is not None and revoked_at < not_before:
        raise RegistryValidationError("Revocation time precedes key activation.")
    return ProviderKeyRecord(
        provider_id, key_id, policy, profile, public_key, thumbprint, build,
        _string_set(item["evidence_classes"], "evidence_classes"),
        _string_set(item["resource_types"], "resource_types"),
        _string_set(item["service_instance_ids"], "service_instance_ids"),
        _string_set(item["capability_ids"], "capability_ids"),
        item["not_before_utc"], item["not_after_utc"], state, historical,
        item["revoked_at_utc"],
    )


def validate_provider_registry(
    raw: bytes,
    *,
    expected_revision: int,
    expected_trust_policy_version: str,
    now_utc: str,
    max_registry_age: timedelta = DEFAULT_MAX_REGISTRY_AGE,
) -> ProviderRegistrySnapshot:
    """Parse and validate a canonical registry document without trusting its origin.

    expected_revision must come from a separately protected monotonic anchor.
    Supplying a value from the same untrusted file defeats rollback protection.
    """
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_REGISTRY_BYTES:
        raise RegistryValidationError("Registry must be non-empty bounded bytes.")
    if type(expected_revision) is not int or expected_revision < 1:
        raise RegistryValidationError("expected_revision must be a positive integer.")
    expected_policy = _token(expected_trust_policy_version, "expected_trust_policy_version")
    if not isinstance(max_registry_age, timedelta) or max_registry_age <= timedelta(0):
        raise RegistryValidationError("max_registry_age must be a positive timedelta.")
    now = _utc(now_utc, "now_utc")
    try:
        document = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=_pairs_no_duplicates)
    except RegistryValidationError:
        raise
    except (UnicodeError, ValueError) as exc:
        raise RegistryValidationError("Registry is not valid UTF-8 JSON.") from exc
    if _canonical_json_bytes(document) != raw:
        raise RegistryValidationError("Registry JSON is not canonical.")
    root = _exact_keys(document, _ROOT_FIELDS, "registry")
    if type(root["schema_version"]) is not int or root["schema_version"] != REGISTRY_SCHEMA_VERSION:
        raise RegistryValidationError("Unsupported registry schema version.")
    if root["registry_format"] != REGISTRY_FORMAT:
        raise RegistryValidationError("Unsupported registry format.")
    revision = root["registry_revision"]
    if type(revision) is not int or revision != expected_revision:
        raise RegistryValidationError("Registry revision does not match protected expected revision.")
    policy = _token(root["trust_policy_version"], "trust_policy_version")
    if policy != expected_policy:
        raise RegistryValidationError("Registry trust-policy version mismatch.")
    generated_text = root["generated_at_utc"]
    generated = _utc(generated_text, "generated_at_utc")
    if generated > now + timedelta(seconds=30) or now - generated > max_registry_age:
        raise RegistryValidationError("Registry snapshot is future-dated or stale.")
    raw_records = root["records"]
    if not isinstance(raw_records, list) or not raw_records or len(raw_records) > MAX_RECORDS:
        raise RegistryValidationError("Registry records must be a non-empty bounded array.")
    records = tuple(_parse_record(item, policy) for item in raw_records)
    identity_keys = [(r.provider_id, r.key_id, r.trust_policy_version) for r in records]
    if len(identity_keys) != len(set(identity_keys)):
        raise RegistryValidationError("Duplicate provider/key/policy identity.")
    thumbprints = [r.public_key_sha256 for r in records]
    if len(thumbprints) != len(set(thumbprints)):
        raise RegistryValidationError("Public key material must not be reused across records.")
    if identity_keys != sorted(identity_keys):
        raise RegistryValidationError("Registry records must be sorted by provider/key/policy.")
    return ProviderRegistrySnapshot(
        REGISTRY_SCHEMA_VERSION, REGISTRY_FORMAT, revision, policy,
        generated_text, hashlib.sha256(raw).hexdigest(), records,
    )


def select_key_candidate(
    registry: ProviderRegistrySnapshot,
    *,
    provider_id: str,
    key_id: str,
    trust_policy_version: str,
    signature_profile_id: str,
    provider_build: str,
    service_instance_id: str,
    evidence_class: str,
    resource_type: str,
    capability_id: str,
    collection_started_at_utc: str,
    collection_ended_at_utc: str,
    now_utc: str,
) -> ProviderKeyCandidate:
    """Match exact record scope; result is a candidate only, never trusted."""
    if not isinstance(registry, ProviderRegistrySnapshot):
        raise TypeError("A validated ProviderRegistrySnapshot is required.")
    selectors = {
        "provider_id": provider_id, "key_id": key_id,
        "trust_policy_version": trust_policy_version,
        "signature_profile_id": signature_profile_id,
        "provider_build": provider_build,
        "service_instance_id": service_instance_id,
        "evidence_class": evidence_class, "resource_type": resource_type,
        "capability_id": capability_id,
    }
    for field, value in selectors.items():
        _token(value, field)
    start = _utc(collection_started_at_utc, "collection_started_at_utc")
    end = _utc(collection_ended_at_utc, "collection_ended_at_utc")
    now = _utc(now_utc, "now_utc")
    if end < start or end > now + timedelta(seconds=30):
        raise RegistryValidationError("Evidence collection interval is invalid.")
    matches = [
        item for item in registry.records
        if (item.provider_id, item.key_id, item.trust_policy_version)
        == (provider_id, key_id, trust_policy_version)
    ]
    if not matches:
        return ProviderKeyCandidate(CandidateStatus.NOT_FOUND, None, registry.registry_revision, "PROVIDER_KEY_NOT_FOUND")
    record = matches[0]
    if record.state is RegistryRecordState.REVOKED:
        return ProviderKeyCandidate(CandidateStatus.REVOKED, None, registry.registry_revision, "PROVIDER_KEY_REVOKED")
    if (
        record.signature_profile_id != signature_profile_id
        or record.provider_build != provider_build
        or evidence_class not in record.evidence_classes
        or resource_type not in record.resource_types
        or service_instance_id not in record.service_instance_ids
        or capability_id not in record.capability_ids
    ):
        return ProviderKeyCandidate(CandidateStatus.SCOPE_MISMATCH, None, registry.registry_revision, "PROVIDER_KEY_SCOPE_MISMATCH")
    lower = _utc(record.not_before_utc, "not_before_utc")
    upper = _utc(record.not_after_utc, "not_after_utc")
    if not (lower <= start <= end <= upper):
        return ProviderKeyCandidate(CandidateStatus.OUTSIDE_VALIDITY, None, registry.registry_revision, "EVIDENCE_OUTSIDE_KEY_VALIDITY")
    if record.state is RegistryRecordState.ACTIVE:
        if not (lower <= now <= upper):
            return ProviderKeyCandidate(CandidateStatus.OUTSIDE_VALIDITY, None, registry.registry_revision, "ACTIVE_KEY_NOT_CURRENT")
    elif not record.historical_verification_allowed:
        return ProviderKeyCandidate(CandidateStatus.OUTSIDE_VALIDITY, None, registry.registry_revision, "HISTORICAL_VERIFICATION_NOT_ALLOWED")
    return ProviderKeyCandidate(CandidateStatus.CANDIDATE_ONLY, record, registry.registry_revision, "CANDIDATE_REQUIRES_PROTECTED_STORE_ATTESTATION")


__all__ = [
    "CandidateStatus", "ProviderKeyCandidate", "ProviderKeyRecord",
    "ProviderRegistrySnapshot", "RegistryRecordState", "RegistryValidationError",
    "REGISTRY_FORMAT", "REGISTRY_SCHEMA_VERSION", "validate_provider_registry",
    "select_key_candidate",
]
