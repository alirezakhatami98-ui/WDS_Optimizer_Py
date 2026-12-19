"""Versioned, deterministic policy for legacy quarantine obligations.

This module is a pure policy layer. It does not read or mutate a database,
authenticate an operator/provider, verify evidence, or resolve quarantine.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Mapping

from .service_state_store import ResourceOperationKind, ResourceOperationPhase


POLICY_VERSION: Final = "LEGACY_QUARANTINE_OBLIGATIONS_V1"
QUARANTINE_REASON_UNSEQUENCED_V2_HISTORY: Final = "UNSEQUENCED_V2_HISTORY"

# A fixed namespace is part of the persisted identity contract. Changing it
# requires a new policy version and an explicit schema/migration revision.
_OBLIGATION_NAMESPACE: Final = uuid.UUID("cb6b9f4e-2f37-5d81-9d8b-9c2c1e0b6a51")


class LegacyQuarantinePolicyError(ValueError):
    """A legacy archive row cannot be mapped by the registered policy."""


@dataclass(frozen=True, slots=True)
class ObligationDefinition:
    kind: str
    blocks_lifecycle: bool
    resolution_scope: str
    evidence_classes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LegacyQuarantineObligation:
    obligation_id: str
    operation_id: str
    run_id: str
    obligation_kind: str
    resource_type: str
    resource_key: str
    policy_version: str
    blocks_lifecycle: bool
    resolution_scope: str
    allowed_evidence_classes: tuple[str, ...]


_LEGACY_KIND_RESOURCE: Final[Mapping[str, str]] = MappingProxyType({
    "CREATE_WORKSPACE": "WORKSPACE",
    "RELEASE_WORKSPACE": "WORKSPACE",
    "CREATE_PROFILE": "APPCONTAINER_PROFILE",
    "DELETE_PROFILE": "APPCONTAINER_PROFILE",
    "CREATE_IPC": "IPC_ENDPOINT",
    "CLOSE_IPC": "IPC_ENDPOINT",
    "CREATE_WORKER": "WORKER_PROCESS",
    "TERMINATE_WORKER": "WORKER_PROCESS",
    "RESUME_WORKER": "WORKER_PROCESS",
    "ASSIGN_JOB": "JOB_OBJECT",
    "APPLY_STORAGE_POLICY": "STORAGE_POLICY",
    "RELEASE_IDENTITY": "SERVICE_IDENTITY",
})

_HISTORICAL: Final = ObligationDefinition(
    "HISTORICAL_INTERPRETATION", False, "HISTORICAL_INTERPRETATION",
    ("LEGACY_HISTORY_CORROBORATION",),
)


def _definition(kind: str, evidence_class: str) -> ObligationDefinition:
    return ObligationDefinition(kind, True, kind, (evidence_class,))


_RESOURCE_OBLIGATIONS: Final[Mapping[str, tuple[ObligationDefinition, ...]]] = MappingProxyType({
    "WORKER_PROCESS": (
        _definition("RESOURCE_IDENTITY", "WORKER_PROCESS_IDENTITY"),
        _definition("CURRENT_RESOURCE_STATE", "WORKER_PROCESS_STATE"),
        _definition("CLEANUP_OR_ABSENCE", "WORKER_PROCESS_EXIT"),
    ),
    "JOB_OBJECT": (
        _definition("RESOURCE_IDENTITY", "JOB_OBJECT_IDENTITY"),
        _definition("CURRENT_RESOURCE_STATE", "JOB_OBJECT_MEMBERSHIP_STATE"),
        _definition("CLEANUP_OR_ABSENCE", "JOB_OBJECT_CLEANUP"),
    ),
    "IPC_ENDPOINT": (
        _definition("RESOURCE_IDENTITY", "IPC_ENDPOINT_IDENTITY"),
        _definition("CURRENT_RESOURCE_STATE", "IPC_ENDPOINT_SECURITY_STATE"),
        _definition("CLEANUP_OR_ABSENCE", "IPC_ENDPOINT_ABSENCE"),
    ),
    "APPCONTAINER_PROFILE": (
        _definition("RESOURCE_IDENTITY", "APPCONTAINER_PROFILE_IDENTITY"),
        _definition("CURRENT_RESOURCE_STATE", "APPCONTAINER_PROFILE_SECURITY_STATE"),
        _definition("CLEANUP_OR_ABSENCE", "APPCONTAINER_PROFILE_ABSENCE"),
    ),
    "WORKSPACE": (
        _definition("RESOURCE_IDENTITY", "WORKSPACE_IDENTITY"),
        _definition("CURRENT_RESOURCE_STATE", "WORKSPACE_FILESYSTEM_STATE"),
        _definition("CLEANUP_OR_ABSENCE", "WORKSPACE_ABSENCE"),
    ),
    "STORAGE_POLICY": (
        _definition("RESOURCE_IDENTITY", "STORAGE_POLICY_TARGET_IDENTITY"),
        _definition("POLICY_EFFECTIVENESS", "STORAGE_POLICY_EFFECTIVE_ENFORCEMENT"),
    ),
    "SERVICE_IDENTITY": (
        _definition("RESOURCE_IDENTITY", "SERVICE_IDENTITY_PRINCIPAL"),
        _definition("AUTHORIZATION_EFFECTIVENESS", "SERVICE_IDENTITY_EFFECTIVE_AUTHORIZATION"),
    ),
})


def legacy_kind_resource_mapping() -> Mapping[str, str]:
    """Return the immutable policy-v1 legacy kind/resource consistency map."""
    return _LEGACY_KIND_RESOURCE


def obligation_definitions_for_resource_type(
    resource_type: str,
) -> tuple[ObligationDefinition, ...]:
    """Return the exact policy-v1 obligation definitions for a resource type."""
    if not isinstance(resource_type, str):
        raise LegacyQuarantinePolicyError("resource_type must be a string.")
    required = _RESOURCE_OBLIGATIONS.get(resource_type)
    if required is None:
        raise LegacyQuarantinePolicyError(
            "The resource type is unsupported by quarantine obligation policy v1."
        )
    return (_HISTORICAL, *required)


def _validate_token(field: str, value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 128
        or not value.isascii()
        or any(character.isspace() or ord(character) < 0x21 for character in value)
    ):
        raise LegacyQuarantinePolicyError(
            f"{field} must be a non-empty bounded ASCII token."
        )
    return value


def _validate_resource_key(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise LegacyQuarantinePolicyError("resource_key must be a non-empty string.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise LegacyQuarantinePolicyError("resource_key is not valid UTF-8 text.") from exc
    if len(encoded) > 1024 or any(ord(character) < 0x20 for character in value):
        raise LegacyQuarantinePolicyError(
            "resource_key must be at most 1024 UTF-8 bytes and contain no control characters."
        )
    # Deliberately do not normalize or reinterpret this opaque legacy value.
    return value


def validate_legacy_operation_binding(
    operation_kind: ResourceOperationKind | str,
    resource_type: str,
) -> tuple[str, str]:
    """Validate exact legacy kind/resource consistency without inferring v3 actions."""
    try:
        kind = (
            operation_kind.value
            if isinstance(operation_kind, ResourceOperationKind)
            else ResourceOperationKind(operation_kind).value
        )
    except (TypeError, ValueError) as exc:
        raise LegacyQuarantinePolicyError(
            "The legacy operation kind is not registered by policy v1."
        ) from exc
    expected = _LEGACY_KIND_RESOURCE.get(kind)
    if expected is None:
        raise LegacyQuarantinePolicyError(
            "The legacy operation kind has no policy-v1 resource mapping."
        )
    if resource_type != expected:
        raise LegacyQuarantinePolicyError(
            "The archived operation kind/resource type pair is inconsistent."
        )
    return kind, expected


def build_legacy_quarantine_obligations(
    *,
    operation_id: str,
    run_id: str,
    operation_kind: ResourceOperationKind | str,
    resource_type: str,
    resource_key: str,
    quarantine_reason_code: str,
    legacy_phase: ResourceOperationPhase | str,
) -> tuple[LegacyQuarantineObligation, ...]:
    """Build the complete deterministic policy-v1 obligation set for one archive row.

    The legacy phase is validated as a registered value but has no influence on
    obligation selection. The same operation/resource binding always produces
    the same obligation identities, regardless of phase or attempt history.
    """
    operation_id = _validate_token("operation_id", operation_id)
    run_id = _validate_token("run_id", run_id)
    resource_key = _validate_resource_key(resource_key)
    if quarantine_reason_code != QUARANTINE_REASON_UNSEQUENCED_V2_HISTORY:
        raise LegacyQuarantinePolicyError(
            "The quarantine reason is not registered by policy v1."
        )
    try:
        phase = (
            legacy_phase
            if isinstance(legacy_phase, ResourceOperationPhase)
            else ResourceOperationPhase(legacy_phase)
        )
    except (TypeError, ValueError) as exc:
        raise LegacyQuarantinePolicyError(
            "The legacy operation phase is not registered."
        ) from exc
    del phase  # Validation only: phase never reduces the required obligation set.

    kind, exact_resource_type = validate_legacy_operation_binding(
        operation_kind, resource_type
    )
    definitions = obligation_definitions_for_resource_type(exact_resource_type)
    result: list[LegacyQuarantineObligation] = []
    for definition in definitions:
        identity = json.dumps(
            [
                POLICY_VERSION,
                operation_id,
                run_id,
                definition.kind,
                exact_resource_type,
                resource_key,
            ],
            ensure_ascii=True,
            separators=(",", ":"),
        )
        obligation_id = str(uuid.uuid5(_OBLIGATION_NAMESPACE, identity))
        result.append(LegacyQuarantineObligation(
            obligation_id=obligation_id,
            operation_id=operation_id,
            run_id=run_id,
            obligation_kind=definition.kind,
            resource_type=exact_resource_type,
            resource_key=resource_key,
            policy_version=POLICY_VERSION,
            blocks_lifecycle=definition.blocks_lifecycle,
            resolution_scope=definition.resolution_scope,
            allowed_evidence_classes=definition.evidence_classes,
        ))
    return tuple(result)


def validate_policy_v1_registry() -> None:
    """Raise if the frozen policy mapping drifts from the source legacy enums."""
    registered_kinds = {item.value for item in ResourceOperationKind}
    if set(_LEGACY_KIND_RESOURCE) != registered_kinds:
        raise LegacyQuarantinePolicyError(
            "Policy-v1 kind coverage differs from the registered legacy operation enum."
        )
    if set(_RESOURCE_OBLIGATIONS) != {
        "WORKER_PROCESS", "JOB_OBJECT", "IPC_ENDPOINT",
        "APPCONTAINER_PROFILE", "WORKSPACE", "STORAGE_POLICY",
        "SERVICE_IDENTITY",
    }:
        raise LegacyQuarantinePolicyError("Policy-v1 resource registry is incomplete or expanded.")
    if len({item.kind for values in _RESOURCE_OBLIGATIONS.values() for item in values}) != 5:
        raise LegacyQuarantinePolicyError("Policy-v1 required obligation-kind registry drifted.")


__all__ = [
    "LegacyQuarantineObligation",
    "LegacyQuarantinePolicyError",
    "ObligationDefinition",
    "POLICY_VERSION",
    "QUARANTINE_REASON_UNSEQUENCED_V2_HISTORY",
    "build_legacy_quarantine_obligations",
    "legacy_kind_resource_mapping",
    "obligation_definitions_for_resource_type",
    "validate_legacy_operation_binding",
    "validate_policy_v1_registry",
]
