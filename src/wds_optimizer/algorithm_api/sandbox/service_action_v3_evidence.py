"""Typed, untrusted evidence binding for schema-v3 action endpoints.

This module validates evidence shape, freshness, and exact durable journal
binding. It does not authenticate a provider or prove native state.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from .service_action_registry import ActionKind, ResourceType
from .service_action_v3_store import PersistedActionEndpoint, PersistedActionIntent
from .service_state_store import NativeObservation


V3_EVIDENCE_SCHEMA_VERSION = 1
_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_UTC_SKEW = timedelta(seconds=30)


class V3EvidenceError(ValueError):
    """V3 recovery evidence is malformed, stale, or incorrectly bound."""


class V3EvidenceStatus(str, Enum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    CONFLICT = "CONFLICT"


class V3EvidenceAuthority(str, Enum):
    UNVERIFIED = "UNVERIFIED"


@dataclass(frozen=True, slots=True)
class V3NativeIdentityEvidence:
    """Allowlisted native identity claim; it is not an authenticated identity."""

    resource_type: ResourceType
    stable_id: str
    generation: str
    attributes: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.resource_type, ResourceType):
            raise V3EvidenceError("native identity resource_type is not registered.")
        _validate_token(self.stable_id, "native stable_id")
        _validate_token(self.generation, "native generation")
        if not isinstance(self.attributes, tuple) or len(self.attributes) > 16:
            raise V3EvidenceError("native identity attributes must be a bounded tuple.")
        seen: set[str] = set()
        for item in self.attributes:
            if not isinstance(item, tuple) or len(item) != 2:
                raise V3EvidenceError("native identity attributes must be key/value pairs.")
            key, value = item
            _validate_token(key, "native identity attribute key")
            if key in seen:
                raise V3EvidenceError("native identity attribute keys must be unique.")
            seen.add(key)
            if not isinstance(value, str) or len(value) > 256 or "\x00" in value:
                raise V3EvidenceError("native identity attribute value is invalid.")


@dataclass(frozen=True, slots=True)
class V3RecoveryEvidence:
    """One untrusted observation bound to one persisted action endpoint."""

    schema_version: int
    service_instance_id: str
    run_id: str
    operation_id: str
    action_kind: ActionKind
    endpoint_role: str
    endpoint_ordinal: int
    resource_key: str
    resource_type: ResourceType
    resource_sequence: int
    observation: NativeObservation
    observed_at_utc: str
    native_identity: V3NativeIdentityEvidence | None
    evidence_status: V3EvidenceStatus

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != V3_EVIDENCE_SCHEMA_VERSION:
            raise V3EvidenceError("Unsupported v3 recovery evidence schema version.")
        for name in ("service_instance_id", "run_id", "operation_id", "endpoint_role", "resource_key"):
            _validate_token(getattr(self, name), name)
        if not isinstance(self.action_kind, ActionKind):
            raise V3EvidenceError("action_kind is not registered.")
        if not isinstance(self.resource_type, ResourceType):
            raise V3EvidenceError("resource_type is not registered.")
        if type(self.endpoint_ordinal) is not int or self.endpoint_ordinal < 0:
            raise V3EvidenceError("endpoint_ordinal must be a non-negative integer.")
        if type(self.resource_sequence) is not int or self.resource_sequence < 1:
            raise V3EvidenceError("resource_sequence must be a positive integer.")
        if not isinstance(self.observation, NativeObservation):
            raise V3EvidenceError("observation is not registered.")
        if not isinstance(self.evidence_status, V3EvidenceStatus):
            raise V3EvidenceError("evidence_status is not registered.")
        _parse_utc(self.observed_at_utc)
        if self.native_identity is not None:
            if not isinstance(self.native_identity, V3NativeIdentityEvidence):
                raise V3EvidenceError("native_identity must use the typed v3 identity model.")
            if self.native_identity.resource_type is not self.resource_type:
                raise V3EvidenceError("Native identity resource type does not match evidence.")
        if self.evidence_status is V3EvidenceStatus.COMPLETE:
            if self.native_identity is None:
                raise V3EvidenceError("Complete evidence requires native identity evidence.")
            if self.observation in (NativeObservation.AMBIGUOUS, NativeObservation.STORE_CONFLICT):
                raise V3EvidenceError("Complete evidence cannot carry an ambiguous/conflict observation.")
        elif self.observation is not NativeObservation.AMBIGUOUS:
            raise V3EvidenceError("Incomplete or conflicting evidence must be AMBIGUOUS.")

    @property
    def authority(self) -> V3EvidenceAuthority:
        """Provider authority is deliberately never promoted by this validator."""
        return V3EvidenceAuthority.UNVERIFIED


def _validate_token(value: str, field: str) -> str:
    if not isinstance(value, str) or not _TOKEN_RE.fullmatch(value):
        raise V3EvidenceError(f"{field} must be a bounded opaque token.")
    return value


def _parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z") or len(value) > 40:
        raise V3EvidenceError("observed_at_utc must be a bounded ISO-8601 UTC timestamp.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise V3EvidenceError("observed_at_utc is invalid.") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise V3EvidenceError("observed_at_utc must be UTC.")
    return parsed


def validate_v3_recovery_evidence_binding(
    evidence: V3RecoveryEvidence,
    attempt: PersistedActionIntent,
    endpoint: PersistedActionEndpoint,
    *,
    service_instance_id: str,
    now_utc: str,
    max_age: timedelta = timedelta(minutes=5),
) -> V3RecoveryEvidence:
    """Validate exact action-endpoint binding and freshness, without authenticating it."""
    if not isinstance(evidence, V3RecoveryEvidence):
        raise V3EvidenceError("Typed V3RecoveryEvidence is required.")
    if not isinstance(attempt, PersistedActionIntent):
        raise V3EvidenceError("A persisted v3 action attempt is required.")
    if not isinstance(endpoint, PersistedActionEndpoint):
        raise V3EvidenceError("A persisted v3 action endpoint is required.")
    _validate_token(service_instance_id, "expected service_instance_id")
    now = _parse_utc(now_utc)
    observed = _parse_utc(evidence.observed_at_utc)
    if not isinstance(max_age, timedelta) or max_age <= timedelta(0):
        raise V3EvidenceError("max_age must be a positive timedelta.")
    if observed > now + _MAX_UTC_SKEW:
        raise V3EvidenceError("V3 recovery evidence timestamp is in the future.")
    if now - observed > max_age:
        raise V3EvidenceError("V3 recovery evidence is stale.")
    if endpoint not in attempt.endpoints:
        raise V3EvidenceError("Endpoint is not a member of the persisted action attempt.")
    if endpoint.endpoint.run_id != attempt.run_id:
        raise V3EvidenceError("Persisted endpoint Run does not match its action attempt.")
    expected = (
        service_instance_id,
        attempt.run_id,
        attempt.operation_id,
        attempt.kind,
        endpoint.role,
        endpoint.ordinal,
        endpoint.endpoint.resource_key,
        endpoint.endpoint.resource_type,
        endpoint.sequence,
    )
    actual = (
        evidence.service_instance_id,
        evidence.run_id,
        evidence.operation_id,
        evidence.action_kind,
        evidence.endpoint_role,
        evidence.endpoint_ordinal,
        evidence.resource_key,
        evidence.resource_type,
        evidence.resource_sequence,
    )
    if actual != expected:
        raise V3EvidenceError("V3 recovery evidence does not match its exact persisted endpoint binding.")
    if evidence.evidence_status is not V3EvidenceStatus.COMPLETE:
        raise V3EvidenceError("V3 recovery evidence is incomplete or conflicting.")
    return evidence


__all__ = [
    "V3_EVIDENCE_SCHEMA_VERSION",
    "V3EvidenceAuthority",
    "V3EvidenceError",
    "V3EvidenceStatus",
    "V3NativeIdentityEvidence",
    "V3RecoveryEvidence",
    "validate_v3_recovery_evidence_binding",
]
