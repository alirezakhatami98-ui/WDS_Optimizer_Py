"""Isolated, non-production evidence-envelope verifier contract.

This module checks canonical bytes, exact obligation scope, digest and
class-specific time bounds. Provider signature, trust, capability, challenge,
revocation and proposition semantics require an explicit Service-owned
backend. No production backend exists; absence always fails closed.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Mapping, Protocol

from .service_action_v3_legacy_quarantine_policy import LegacyQuarantineObligation

EVIDENCE_ENVELOPE_SCHEMA_VERSION = 1
VERIFIER_CONTRACT_VERSION = "LEGACY_QUARANTINE_EVIDENCE_CONTRACT_V1"
_MAX_PAYLOAD = 1_048_576
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class EvidenceContractError(ValueError):
    """Malformed or unsupported evidence contract data."""


class VerificationStatus(str, Enum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    INCOMPLETE = "INCOMPLETE"
    STALE = "STALE"
    UNTRUSTED_PROVIDER = "UNTRUSTED_PROVIDER"
    CONFLICT = "CONFLICT"
    UNAVAILABLE = "UNAVAILABLE"


class ProviderTrust(str, Enum):
    TRUSTED = "TRUSTED"
    UNTRUSTED = "UNTRUSTED"
    UNAVAILABLE = "UNAVAILABLE"


class Capability(str, Enum):
    AUTHORIZED = "AUTHORIZED"
    DENIED = "DENIED"
    UNAVAILABLE = "UNAVAILABLE"


class Challenge(str, Enum):
    VALID = "VALID"
    REPLAYED = "REPLAYED"
    EXPIRED = "EXPIRED"
    WRONG_SCOPE = "WRONG_SCOPE"
    UNAVAILABLE = "UNAVAILABLE"


class Revocation(str, Enum):
    CURRENT = "CURRENT"
    REVOKED = "REVOKED"
    UNAVAILABLE = "UNAVAILABLE"


class Proposition(str, Enum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    INCOMPLETE = "INCOMPLETE"
    CONFLICT = "CONFLICT"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class EvidenceClassPolicy:
    evidence_class: str
    verifier_policy_version: str
    max_observation_age: timedelta
    max_collection_duration: timedelta
    max_clock_skew: timedelta

    def __post_init__(self):
        _token(self.evidence_class, "evidence_class")
        _token(self.verifier_policy_version, "verifier_policy_version")
        for field in ("max_observation_age", "max_collection_duration", "max_clock_skew"):
            value = getattr(self, field)
            if not isinstance(value, timedelta) or value < timedelta(0):
                raise EvidenceContractError(f"{field} must be a non-negative timedelta.")
        if not self.max_observation_age or not self.max_collection_duration:
            raise EvidenceContractError("Age and collection-duration limits must be positive.")


@dataclass(frozen=True, slots=True)
class EvidenceEnvelope:
    schema_version: int
    serialization: str
    verifier_policy_version: str
    service_instance_id: str
    run_id: str
    operation_id: str
    obligation_id: str
    policy_version: str
    resource_type: str
    resource_key: str
    obligation_scope: str
    evidence_class: str
    provider_id: str
    provider_build: str
    capability_id: str
    key_id: str
    trust_policy_version: str
    challenge_id: str
    challenge_nonce: str
    provider_sequence: int
    provider_epoch: str
    collection_started_at_utc: str
    collection_ended_at_utc: str
    expires_at_utc: str
    proposition: str
    payload_sha256: str
    signature_algorithm: str

    def __post_init__(self):
        if type(self.schema_version) is not int or self.schema_version != EVIDENCE_ENVELOPE_SCHEMA_VERSION:
            raise EvidenceContractError("Unsupported evidence envelope schema version.")
        if self.serialization != "canonical-json-v1":
            raise EvidenceContractError("Unsupported evidence serialization.")
        for field in (
            "verifier_policy_version", "service_instance_id", "run_id", "operation_id",
            "obligation_id", "policy_version", "resource_type", "obligation_scope",
            "evidence_class", "provider_id", "provider_build", "capability_id", "key_id",
            "trust_policy_version", "challenge_id", "provider_epoch", "proposition",
            "signature_algorithm",
        ):
            _token(getattr(self, field), field)
        if not isinstance(self.resource_key, str) or not self.resource_key or len(self.resource_key.encode("utf-8")) > 1024 or "\x00" in self.resource_key:
            raise EvidenceContractError("resource_key must be non-empty text of at most 1024 UTF-8 bytes.")
        if not isinstance(self.challenge_nonce, str) or not re.fullmatch(r"[0-9a-f]{64}", self.challenge_nonce):
            raise EvidenceContractError("challenge_nonce must be 32-byte lowercase hexadecimal.")
        if type(self.provider_sequence) is not int or self.provider_sequence < 1:
            raise EvidenceContractError("provider_sequence must be a positive integer.")
        if not isinstance(self.payload_sha256, str) or not _SHA256.fullmatch(self.payload_sha256):
            raise EvidenceContractError("payload_sha256 must be lowercase SHA-256.")
        start, end, expiry = map(_utc, (self.collection_started_at_utc, self.collection_ended_at_utc, self.expires_at_utc))
        if end < start or expiry < end:
            raise EvidenceContractError("Collection interval or expiry is invalid.")


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    object_ref: str
    object_sha256: str
    envelope: EvidenceEnvelope
    payload: bytes
    signature: str

    def __post_init__(self):
        _bounded(self.object_ref, "object_ref", 1024)
        if not isinstance(self.object_sha256, str) or not _SHA256.fullmatch(self.object_sha256):
            raise EvidenceContractError("object_sha256 must be lowercase SHA-256.")
        if not isinstance(self.envelope, EvidenceEnvelope):
            raise EvidenceContractError("A typed EvidenceEnvelope is required.")
        if not isinstance(self.payload, bytes) or len(self.payload) > _MAX_PAYLOAD:
            raise EvidenceContractError("Payload must be bytes no larger than 1 MiB.")
        _bounded(self.signature, "signature", 8192)


@dataclass(frozen=True, slots=True)
class BackendAssessment:
    signature_valid: bool | None
    provider_trust: ProviderTrust
    capability: Capability
    challenge: Challenge
    revocation: Revocation
    proposition: Proposition
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self):
        if self.signature_valid is not None and type(self.signature_valid) is not bool:
            raise EvidenceContractError("signature_valid must be true, false, or unavailable.")
        for field, enum_type in (
            ("provider_trust", ProviderTrust), ("capability", Capability),
            ("challenge", Challenge), ("revocation", Revocation),
            ("proposition", Proposition),
        ):
            if not isinstance(getattr(self, field), enum_type):
                raise EvidenceContractError(f"{field} is not a registered state.")
        if not isinstance(self.issue_codes, tuple) or len(self.issue_codes) > 32:
            raise EvidenceContractError("issue_codes must be a bounded tuple.")
        for code in self.issue_codes:
            _token(code, "issue_code")


class EvidenceBackend(Protocol):
    """Privileged boundary; only a reviewed Service-owned implementation is trusted."""

    def assess(self, *, envelope: EvidenceEnvelope, signed_bytes: bytes, signature: str,
               payload: Mapping[str, object], obligation: LegacyQuarantineObligation,
               now_utc: str) -> BackendAssessment: ...


@dataclass(frozen=True, slots=True)
class VerificationResult:
    status: VerificationStatus
    issue_codes: tuple[str, ...]
    verifier_version: str
    trust_policy_version: str
    provider_id: str
    key_id: str
    evidence_sha256: str
    checked_at_utc: str
    obligation_revision: int

    @property
    def satisfies_obligation(self) -> bool:
        return self.status is VerificationStatus.ACCEPTED


def _token(value: object, field: str) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise EvidenceContractError(f"{field} must be a bounded opaque token.")
    return value


def _bounded(value: object, field: str, maximum: int) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum or "\x00" in value:
        raise EvidenceContractError(f"{field} must be bounded non-empty text.")
    return value


def _utc(value: object) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z") or len(value) > 40:
        raise EvidenceContractError("Timestamp must be explicit UTC ISO-8601.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise EvidenceContractError("Timestamp is malformed.") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed) or parsed.isoformat().replace("+00:00", "Z") != value:
        raise EvidenceContractError("Timestamp is not canonical UTC ISO-8601.")
    return parsed


def _pairs_no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceContractError("Payload contains duplicate JSON keys.")
        result[key] = value
    return result


def _payload_object(raw: bytes) -> Mapping[str, object]:
    if not isinstance(raw, bytes) or not raw or len(raw) > _MAX_PAYLOAD:
        raise EvidenceContractError("Payload is missing or exceeds 1 MiB.")
    try:
        value = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=_pairs_no_duplicates)
        canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except EvidenceContractError:
        raise
    except (UnicodeError, ValueError, TypeError) as exc:
        raise EvidenceContractError("Payload is not valid canonical JSON.") from exc
    if not isinstance(value, dict) or canonical != raw:
        raise EvidenceContractError("Payload must be a canonical UTF-8 JSON object.")
    return value


def canonical_envelope_bytes(envelope: EvidenceEnvelope) -> bytes:
    if not isinstance(envelope, EvidenceEnvelope):
        raise EvidenceContractError("A typed EvidenceEnvelope is required.")
    values = {name: getattr(envelope, name) for name in envelope.__dataclass_fields__}
    return json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def canonical_bundle_bytes(bundle: EvidenceBundle) -> bytes:
    """Unambiguous content bytes covered by the immutable object digest."""
    if not isinstance(bundle, EvidenceBundle):
        raise EvidenceContractError("A typed EvidenceBundle is required.")
    envelope = canonical_envelope_bytes(bundle.envelope)
    signature = bundle.signature.encode("utf-8", errors="strict")
    return (
        len(envelope).to_bytes(8, "big") + envelope
        + len(bundle.payload).to_bytes(8, "big") + bundle.payload
        + len(signature).to_bytes(8, "big") + signature
    )


def _backend_status(value: BackendAssessment) -> tuple[VerificationStatus, tuple[str, ...]]:
    if not isinstance(value, BackendAssessment):
        return VerificationStatus.UNAVAILABLE, ("BACKEND_RESULT_INVALID",)
    codes = value.issue_codes
    if value.signature_valid is False:
        return VerificationStatus.REJECTED, ("SIGNATURE_INVALID", *codes)
    if value.provider_trust is ProviderTrust.UNTRUSTED:
        return VerificationStatus.UNTRUSTED_PROVIDER, ("PROVIDER_UNTRUSTED", *codes)
    if value.capability is Capability.DENIED:
        return VerificationStatus.REJECTED, ("CAPABILITY_DENIED", *codes)
    if value.challenge in (Challenge.REPLAYED, Challenge.WRONG_SCOPE):
        return VerificationStatus.CONFLICT, ("CHALLENGE_REPLAY_OR_SCOPE_CONFLICT", *codes)
    if value.challenge is Challenge.EXPIRED:
        return VerificationStatus.STALE, ("CHALLENGE_EXPIRED", *codes)
    if value.revocation is Revocation.REVOKED:
        return VerificationStatus.UNTRUSTED_PROVIDER, ("PROVIDER_OR_KEY_REVOKED", *codes)
    if value.proposition is Proposition.REJECTED:
        return VerificationStatus.REJECTED, ("PROPOSITION_REJECTED", *codes)
    if value.proposition is Proposition.CONFLICT:
        return VerificationStatus.CONFLICT, ("PROPOSITION_CONFLICT", *codes)
    if value.proposition is Proposition.INCOMPLETE:
        return VerificationStatus.INCOMPLETE, ("PROPOSITION_INCOMPLETE", *codes)
    if (
        value.signature_valid is None or value.provider_trust is ProviderTrust.UNAVAILABLE
        or value.capability is Capability.UNAVAILABLE or value.challenge is Challenge.UNAVAILABLE
        or value.revocation is Revocation.UNAVAILABLE or value.proposition is Proposition.UNAVAILABLE
    ):
        return VerificationStatus.UNAVAILABLE, ("VERIFICATION_DEPENDENCY_UNAVAILABLE", *codes)
    return VerificationStatus.ACCEPTED, codes


def verify_evidence_bundle(
    bundle: EvidenceBundle | None,
    obligation: LegacyQuarantineObligation,
    *,
    service_instance_id: str,
    expected_object_ref: str,
    expected_object_sha256: str,
    obligation_revision: int,
    now_utc: str,
    class_policy: EvidenceClassPolicy,
    backend: EvidenceBackend | None = None,
) -> VerificationResult:
    """Verify one exact bundle; without a trusted backend the result is UNAVAILABLE.

    This pure contract is not connected to Lifecycle or event writes. A test
    backend is not production trust and must never be wired into production.
    """
    now = _utc(now_utc)
    if not isinstance(obligation, LegacyQuarantineObligation) or not isinstance(class_policy, EvidenceClassPolicy):
        raise EvidenceContractError("Typed obligation and evidence-class policy are required.")
    if class_policy.evidence_class not in obligation.allowed_evidence_classes:
        raise EvidenceContractError("Evidence class is not allowed by the exact obligation.")
    if type(obligation_revision) is not int or obligation_revision < 0:
        raise EvidenceContractError("obligation_revision must be a non-negative integer.")
    _token(service_instance_id, "service_instance_id")
    _bounded(expected_object_ref, "expected_object_ref", 1024)
    if not isinstance(expected_object_sha256, str) or not _SHA256.fullmatch(expected_object_sha256):
        raise EvidenceContractError("expected_object_sha256 must be lowercase SHA-256.")
    envelope = bundle.envelope if isinstance(bundle, EvidenceBundle) else None
    base = dict(
        verifier_version=VERIFIER_CONTRACT_VERSION,
        trust_policy_version=class_policy.verifier_policy_version,
        provider_id=envelope.provider_id if envelope else "unavailable",
        key_id=envelope.key_id if envelope else "unavailable",
        evidence_sha256=expected_object_sha256,
        checked_at_utc=now_utc,
        obligation_revision=obligation_revision,
    )

    def result(status, *codes):
        return VerificationResult(status, tuple(codes), **base)

    if bundle is None or backend is None:
        return result(VerificationStatus.UNAVAILABLE, "EVIDENCE_OR_TRUST_BACKEND_UNAVAILABLE")
    if bundle.object_ref != expected_object_ref or bundle.object_sha256 != expected_object_sha256:
        return result(VerificationStatus.REJECTED, "OBJECT_REFERENCE_OR_DIGEST_MISMATCH")
    try:
        payload = _payload_object(bundle.payload)
    except EvidenceContractError:
        return result(VerificationStatus.REJECTED, "PAYLOAD_CANONICALIZATION_INVALID")
    payload_digest = hashlib.sha256(bundle.payload).hexdigest()
    if payload_digest != envelope.payload_sha256:
        return result(VerificationStatus.REJECTED, "PAYLOAD_DIGEST_MISMATCH")
    object_digest = hashlib.sha256(canonical_bundle_bytes(bundle)).hexdigest()
    if object_digest != bundle.object_sha256:
        return result(VerificationStatus.REJECTED, "BUNDLE_OBJECT_DIGEST_MISMATCH")
    expected = (
        service_instance_id, obligation.run_id, obligation.operation_id,
        obligation.obligation_id, obligation.policy_version, obligation.resource_type,
        obligation.resource_key, obligation.resolution_scope, class_policy.evidence_class,
        class_policy.verifier_policy_version,
    )
    actual = (
        envelope.service_instance_id, envelope.run_id, envelope.operation_id,
        envelope.obligation_id, envelope.policy_version, envelope.resource_type,
        envelope.resource_key, envelope.obligation_scope, envelope.evidence_class,
        envelope.verifier_policy_version,
    )
    if actual != expected:
        return result(VerificationStatus.REJECTED, "EXACT_OBLIGATION_SCOPE_MISMATCH")
    start, end, expiry = map(_utc, (
        envelope.collection_started_at_utc, envelope.collection_ended_at_utc,
        envelope.expires_at_utc,
    ))
    if end - start > class_policy.max_collection_duration:
        return result(VerificationStatus.STALE, "COLLECTION_DURATION_EXCEEDED")
    if start > now + class_policy.max_clock_skew or end > now + class_policy.max_clock_skew:
        return result(VerificationStatus.STALE, "OBSERVATION_FROM_FUTURE")
    if now - end > class_policy.max_observation_age or now > expiry + class_policy.max_clock_skew:
        return result(VerificationStatus.STALE, "EVIDENCE_STALE_OR_EXPIRED")
    try:
        assessment = backend.assess(
            envelope=envelope, signed_bytes=canonical_envelope_bytes(envelope),
            signature=bundle.signature, payload=payload,
            obligation=obligation, now_utc=now_utc,
        )
    except Exception:
        return result(VerificationStatus.UNAVAILABLE, "TRUST_BACKEND_FAILURE")
    status, codes = _backend_status(assessment)
    return VerificationResult(status, codes, **base)


__all__ = [
    "BackendAssessment", "Capability", "Challenge", "EvidenceBackend",
    "EvidenceBundle", "EvidenceClassPolicy", "EvidenceContractError",
    "EvidenceEnvelope", "Proposition", "ProviderTrust", "Revocation",
    "VerificationResult", "VerificationStatus", "canonical_bundle_bytes",
    "canonical_envelope_bytes", "verify_evidence_bundle",
]
