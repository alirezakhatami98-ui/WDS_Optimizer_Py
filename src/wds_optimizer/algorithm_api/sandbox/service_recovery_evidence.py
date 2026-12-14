"""Typed, immutable evidence models for read-only Service recovery review.

This module validates evidence shape and durable-record binding only. It does
not authenticate a provider or prove that native observations are truthful.
Provider authority must be established by a separate Service-owned boundary.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from .service_state_store import NativeObservation, ResourceOperationRecord, ServiceStateStoreError


EVIDENCE_SCHEMA_VERSION = 1
_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_UTC_SKEW = timedelta(seconds=30)


class RecoveryResourceType(str, Enum):
    WORKER_PROCESS = "WORKER_PROCESS"
    JOB_OBJECT = "JOB_OBJECT"
    IPC_ENDPOINT = "IPC_ENDPOINT"
    APPCONTAINER_PROFILE = "APPCONTAINER_PROFILE"
    APPCONTAINER_SID = "APPCONTAINER_SID"
    WORKSPACE = "WORKSPACE"
    STORAGE_POLICY = "STORAGE_POLICY"
    SERVICE_IDENTITY = "SERVICE_IDENTITY"


class RecoveryEvidenceStatus(str, Enum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    CONFLICT = "CONFLICT"


@dataclass(frozen=True)
class NativeIdentityEvidence:
    """Allowlisted identity tuple; deliberately excludes paths and raw handles."""

    resource_type: RecoveryResourceType
    stable_id: str
    generation: str
    attributes: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.resource_type, RecoveryResourceType):
            raise ServiceStateStoreError("native identity resource_type is not registered.")
        _validate_token(self.stable_id, "native stable_id")
        _validate_token(self.generation, "native generation")
        if not isinstance(self.attributes, tuple) or len(self.attributes) > 16:
            raise ServiceStateStoreError("native identity attributes must be a bounded tuple.")
        seen: set[str] = set()
        for item in self.attributes:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ServiceStateStoreError("native identity attributes must be key/value pairs.")
            key, value = item
            _validate_token(key, "native identity attribute key")
            if key in seen:
                raise ServiceStateStoreError("native identity attribute keys must be unique.")
            seen.add(key)
            if not isinstance(value, str) or len(value) > 256 or "\x00" in value:
                raise ServiceStateStoreError("native identity attribute value is invalid.")


@dataclass(frozen=True)
class RecoveryEvidence:
    """One immutable observation bound to a specific durable operation."""

    schema_version: int
    service_instance_id: str
    run_id: str
    operation_id: str
    resource_key: str
    resource_type: RecoveryResourceType
    observation: NativeObservation
    observed_at_utc: str
    native_identity: NativeIdentityEvidence | None
    evidence_status: RecoveryEvidenceStatus

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != EVIDENCE_SCHEMA_VERSION:
            raise ServiceStateStoreError("Unsupported recovery evidence schema version.")
        _validate_token(self.service_instance_id, "service_instance_id")
        _validate_token(self.run_id, "run_id")
        _validate_token(self.operation_id, "operation_id")
        _validate_token(self.resource_key, "resource_key")
        if not isinstance(self.resource_type, RecoveryResourceType):
            raise ServiceStateStoreError("Recovery evidence resource_type is not registered.")
        if not isinstance(self.observation, NativeObservation):
            raise ServiceStateStoreError("Recovery evidence observation is not registered.")
        if not isinstance(self.evidence_status, RecoveryEvidenceStatus):
            raise ServiceStateStoreError("Recovery evidence status is not registered.")
        _parse_utc(self.observed_at_utc)
        if self.native_identity is not None:
            if not isinstance(self.native_identity, NativeIdentityEvidence):
                raise ServiceStateStoreError("native_identity must use the typed identity model.")
            if self.native_identity.resource_type is not self.resource_type:
                raise ServiceStateStoreError("Native identity resource type does not match evidence.")
        if self.evidence_status is RecoveryEvidenceStatus.COMPLETE:
            if self.native_identity is None:
                raise ServiceStateStoreError("Complete evidence requires native identity evidence.")
            if self.observation in (NativeObservation.AMBIGUOUS, NativeObservation.STORE_CONFLICT):
                raise ServiceStateStoreError("Complete evidence cannot carry an ambiguous/conflict observation.")
        elif self.observation is not NativeObservation.AMBIGUOUS:
            raise ServiceStateStoreError("Incomplete or conflicting evidence must be AMBIGUOUS.")


def _validate_token(value: str, field: str) -> str:
    if not isinstance(value, str) or not _TOKEN_RE.fullmatch(value):
        raise ServiceStateStoreError(f"{field} must be a bounded opaque token.")
    return value


def _parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z") or len(value) > 40:
        raise ServiceStateStoreError("observed_at_utc must be a bounded ISO-8601 UTC timestamp.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ServiceStateStoreError("observed_at_utc is invalid.") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ServiceStateStoreError("observed_at_utc must be UTC.")
    return parsed


def resource_type_for_operation(operation: ResourceOperationRecord) -> RecoveryResourceType:
    """Map the closed operation registry to a conservative resource category."""
    from .service_state_store import ResourceOperationKind

    mapping = {
        ResourceOperationKind.CREATE_WORKSPACE: RecoveryResourceType.WORKSPACE,
        ResourceOperationKind.RELEASE_WORKSPACE: RecoveryResourceType.WORKSPACE,
        ResourceOperationKind.CREATE_PROFILE: RecoveryResourceType.APPCONTAINER_PROFILE,
        ResourceOperationKind.DELETE_PROFILE: RecoveryResourceType.APPCONTAINER_PROFILE,
        ResourceOperationKind.CREATE_IPC: RecoveryResourceType.IPC_ENDPOINT,
        ResourceOperationKind.CLOSE_IPC: RecoveryResourceType.IPC_ENDPOINT,
        ResourceOperationKind.CREATE_WORKER: RecoveryResourceType.WORKER_PROCESS,
        ResourceOperationKind.TERMINATE_WORKER: RecoveryResourceType.WORKER_PROCESS,
        ResourceOperationKind.ASSIGN_JOB: RecoveryResourceType.JOB_OBJECT,
        ResourceOperationKind.APPLY_STORAGE_POLICY: RecoveryResourceType.STORAGE_POLICY,
        ResourceOperationKind.RESUME_WORKER: RecoveryResourceType.WORKER_PROCESS,
        ResourceOperationKind.RELEASE_IDENTITY: RecoveryResourceType.SERVICE_IDENTITY,
    }
    try:
        return mapping[operation.kind]
    except (KeyError, AttributeError) as exc:
        raise ServiceStateStoreError("Resource operation kind has no registered recovery resource type.") from exc


def validate_recovery_evidence_binding(
    evidence: RecoveryEvidence,
    operation: ResourceOperationRecord,
    *,
    service_instance_id: str,
    now_utc: str,
    max_age: timedelta = timedelta(minutes=5),
) -> RecoveryEvidence:
    """Validate exact journal binding, freshness, and conservative evidence status.

    This validator does not authenticate the source or verify native identity.
    """
    if not isinstance(evidence, RecoveryEvidence):
        raise ServiceStateStoreError("Typed RecoveryEvidence is required.")
    if not isinstance(operation, ResourceOperationRecord):
        raise ServiceStateStoreError("A durable ResourceOperationRecord is required.")
    _validate_token(service_instance_id, "expected service_instance_id")
    now = _parse_utc(now_utc)
    observed = _parse_utc(evidence.observed_at_utc)
    if not isinstance(max_age, timedelta) or max_age <= timedelta(0):
        raise ServiceStateStoreError("max_age must be a positive timedelta.")
    if observed > now + _MAX_UTC_SKEW:
        raise ServiceStateStoreError("Recovery evidence timestamp is in the future.")
    if now - observed > max_age:
        raise ServiceStateStoreError("Recovery evidence is stale.")
    expected = (
        service_instance_id,
        operation.run_id,
        operation.operation_id,
        operation.resource_key,
        resource_type_for_operation(operation),
    )
    actual = (
        evidence.service_instance_id,
        evidence.run_id,
        evidence.operation_id,
        evidence.resource_key,
        evidence.resource_type,
    )
    if actual != expected:
        raise ServiceStateStoreError("Recovery evidence does not match its durable operation binding.")
    if evidence.evidence_status is not RecoveryEvidenceStatus.COMPLETE:
        raise ServiceStateStoreError("Recovery evidence is incomplete or conflicting.")
    return evidence


__all__ = [
    "EVIDENCE_SCHEMA_VERSION",
    "NativeIdentityEvidence",
    "RecoveryEvidence",
    "RecoveryEvidenceStatus",
    "RecoveryResourceType",
    "resource_type_for_operation",
    "validate_recovery_evidence_binding",
]
