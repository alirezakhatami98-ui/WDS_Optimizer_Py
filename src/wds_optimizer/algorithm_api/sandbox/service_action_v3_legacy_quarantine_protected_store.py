"""Fail-closed contract for reading the machine-protected provider registry.

There is deliberately no filesystem or Win32 implementation here. A future
native reader must independently establish every attested property. Even a
fully populated attestation produces only a candidate, never trusted keys.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from .service_action_v3_legacy_quarantine_registry import (
    ProviderRegistrySnapshot,
    RegistryValidationError,
    validate_provider_registry,
)

REGISTRY_PATH_ID = "WDS_PROVIDER_TRUST_REGISTRY_V1"
DACL_POLICY_ID = "WDS_PROVIDER_REGISTRY_READONLY_V1"
REVISION_ANCHOR_ID = "WDS_MACHINE_PROTECTED_REVISION_ANCHOR_V1"
SYSTEM_SID = "S-1-5-18"
MAX_FILE_ID = (1 << 64) - 1  # FILE_ID_INFO.VolumeSerialNumber
FILE_ID_BYTES = 16  # FILE_ID_INFO.FileId is FILE_ID_128
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SERVICE_SID = re.compile(r"^S-1-5-80-(0|[1-9][0-9]{0,9})-(0|[1-9][0-9]{0,9})-(0|[1-9][0-9]{0,9})-(0|[1-9][0-9]{0,9})-(0|[1-9][0-9]{0,9})$")


class ProtectedStoreContractError(ValueError):
    """Malformed or inconsistent protected-store observation."""


class ProtectedStoreStatus(str, Enum):
    CANDIDATE_ONLY = "CANDIDATE_ONLY"
    REJECTED = "REJECTED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class ProtectedRegistryAttestation:
    """Claims made by the future native reader after OS-level readback.

    This is data crossing a trust boundary, not cryptographic proof. The
    current package has no native producer capable of issuing this record.
    """
    registry_path_id: str
    owner_sid: str
    dacl_policy_id: str
    dacl_sha256: str
    service_sid: str
    service_identity_verified: bool
    service_sid_is_restricted: bool
    service_sid_read_allowed: bool
    service_sid_write_denied: bool
    standard_user_write_denied: bool
    registry_file_write_denied: bool
    administrators_system_only_write: bool
    dacl_is_protected: bool
    acl_readback_verified: bool
    parent_chain_verified: bool
    no_unexpected_aces: bool
    no_reparse_points: bool
    hard_link_count: int
    file_identity_before: tuple[int, bytes]
    file_identity_after: tuple[int, bytes]
    opened_read_only: bool
    revision_anchor_authenticated: bool
    revision_anchor_source_id: str
    revision_anchor_revision: int
    revision_anchor_policy_version: str
    revision_anchor_registry_sha256: str
    registry_content_sha256: str


@dataclass(frozen=True, slots=True)
class ProtectedRegistryRead:
    raw_registry: bytes
    attestation: ProtectedRegistryAttestation


class ProtectedRegistryReader(Protocol):
    def read_snapshot(self) -> ProtectedRegistryRead:
        """Read one stable, read-only snapshot and its native attestations."""
        ...


@dataclass(frozen=True, slots=True)
class ProtectedRegistryCandidate:
    status: ProtectedStoreStatus
    registry: ProviderRegistrySnapshot | None
    issue_code: str

    @property
    def trusted(self) -> bool:
        """Always false until a separately reviewed native trust path exists."""
        return False


_REQUIRED_TRUE_FIELDS = (
    "service_identity_verified",
    "service_sid_is_restricted",
    "service_sid_read_allowed",
    "service_sid_write_denied",
    "standard_user_write_denied",
    "registry_file_write_denied",
    "administrators_system_only_write",
    "dacl_is_protected",
    "acl_readback_verified",
    "parent_chain_verified",
    "no_unexpected_aces",
    "no_reparse_points",
    "opened_read_only",
    "revision_anchor_authenticated",
)


def _valid_service_sid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    match = _SERVICE_SID.fullmatch(value)
    return match is not None and all(int(part) <= 0xFFFFFFFF for part in match.groups())


def _valid_file_identity(value: object) -> bool:
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and type(value[0]) is int
        and 0 <= value[0] <= MAX_FILE_ID
        and type(value[1]) is bytes
        and len(value[1]) == FILE_ID_BYTES
    )


def _rejected(code: str) -> ProtectedRegistryCandidate:
    return ProtectedRegistryCandidate(ProtectedStoreStatus.REJECTED, None, code)


def read_protected_registry_candidate(
    reader: ProtectedRegistryReader | None,
    *,
    expected_service_sid: str,
    now_utc: str,
) -> ProtectedRegistryCandidate:
    """Read and validate a protected-registry candidate; never return trust.

    The native reader is responsible for opening the fixed product path with
    safe Win32 semantics, reading owner/DACL and parent-chain state back from
    the OS, checking the actual restricted Service token, and reading the
    revision anchor from a separately protected source. The Python contract
    can validate the returned claims and bind them to exact bytes, but cannot
    authenticate the producer. Consequently the result is always candidate-
    only and must never be used as an evidence-backend trust decision.
    """
    if reader is None:
        return ProtectedRegistryCandidate(
            ProtectedStoreStatus.UNAVAILABLE, None, "PROTECTED_STORE_READER_UNAVAILABLE"
        )
    if not _valid_service_sid(expected_service_sid):
        return _rejected("EXPECTED_SERVICE_SID_INVALID")
    try:
        observation = reader.read_snapshot()
    except Exception:
        return ProtectedRegistryCandidate(
            ProtectedStoreStatus.UNAVAILABLE, None, "PROTECTED_STORE_READ_FAILED"
        )
    if type(observation) is not ProtectedRegistryRead:
        return _rejected("PROTECTED_STORE_READ_SHAPE_INVALID")
    attestation = observation.attestation
    if type(attestation) is not ProtectedRegistryAttestation:
        return _rejected("PROTECTED_STORE_ATTESTATION_SHAPE_INVALID")
    if not isinstance(observation.raw_registry, bytes) or not observation.raw_registry:
        return _rejected("PROTECTED_REGISTRY_BYTES_INVALID")
    if attestation.registry_path_id != REGISTRY_PATH_ID:
        return _rejected("PROTECTED_REGISTRY_PATH_ID_MISMATCH")
    if attestation.owner_sid != SYSTEM_SID:
        return _rejected("PROTECTED_REGISTRY_OWNER_MISMATCH")
    if attestation.dacl_policy_id != DACL_POLICY_ID:
        return _rejected("PROTECTED_REGISTRY_DACL_POLICY_MISMATCH")
    if not _valid_service_sid(attestation.service_sid):
        return _rejected("PROTECTED_SERVICE_IDENTITY_INVALID")
    if attestation.service_sid != expected_service_sid:
        return _rejected("PROTECTED_SERVICE_IDENTITY_MISMATCH")
    for field in _REQUIRED_TRUE_FIELDS:
        if type(getattr(attestation, field)) is not bool:
            return _rejected("PROTECTED_STORE_BOOLEAN_ATTESTATION_INVALID")
        if not getattr(attestation, field):
            return _rejected("PROTECTED_STORE_SECURITY_GATE_FAILED")
    if not isinstance(attestation.dacl_sha256, str) or not _SHA256.fullmatch(attestation.dacl_sha256):
        return _rejected("PROTECTED_REGISTRY_DACL_DIGEST_INVALID")
    if not isinstance(attestation.registry_content_sha256, str) or not _SHA256.fullmatch(attestation.registry_content_sha256):
        return _rejected("PROTECTED_REGISTRY_CONTENT_DIGEST_INVALID")
    if not isinstance(attestation.revision_anchor_registry_sha256, str) or not _SHA256.fullmatch(attestation.revision_anchor_registry_sha256):
        return _rejected("PROTECTED_REVISION_ANCHOR_CONTENT_DIGEST_INVALID")
    actual_registry_sha256 = hashlib.sha256(observation.raw_registry).hexdigest()
    if actual_registry_sha256 != attestation.registry_content_sha256:
        return _rejected("PROTECTED_REGISTRY_CONTENT_DIGEST_MISMATCH")
    if actual_registry_sha256 != attestation.revision_anchor_registry_sha256:
        return _rejected("PROTECTED_REVISION_ANCHOR_CONTENT_MISMATCH")
    if type(attestation.hard_link_count) is not int or attestation.hard_link_count != 1:
        return _rejected("PROTECTED_REGISTRY_HARD_LINK_COUNT_INVALID")
    if (
        not _valid_file_identity(attestation.file_identity_before)
        or not _valid_file_identity(attestation.file_identity_after)
        or attestation.file_identity_before != attestation.file_identity_after
    ):
        return _rejected("PROTECTED_REGISTRY_FILE_IDENTITY_UNSTABLE")
    if attestation.revision_anchor_source_id != REVISION_ANCHOR_ID:
        return _rejected("PROTECTED_REVISION_ANCHOR_SOURCE_INVALID")
    if type(attestation.revision_anchor_revision) is not int or attestation.revision_anchor_revision < 1:
        return _rejected("PROTECTED_REVISION_ANCHOR_REVISION_INVALID")
    if not isinstance(attestation.revision_anchor_policy_version, str) or not _TOKEN.fullmatch(attestation.revision_anchor_policy_version):
        return _rejected("PROTECTED_REVISION_ANCHOR_POLICY_INVALID")
    try:
        registry = validate_provider_registry(
            observation.raw_registry,
            expected_revision=attestation.revision_anchor_revision,
            expected_trust_policy_version=attestation.revision_anchor_policy_version,
            now_utc=now_utc,
        )
    except (RegistryValidationError, TypeError, ValueError):
        return _rejected("PROTECTED_REGISTRY_CONTENT_INVALID")
    return ProtectedRegistryCandidate(
        ProtectedStoreStatus.CANDIDATE_ONLY,
        registry,
        "PROTECTED_STORE_ATTESTATION_REQUIRES_NATIVE_PROVENANCE_REVIEW",
    )


__all__ = [
    "DACL_POLICY_ID", "MAX_FILE_ID", "ProtectedRegistryAttestation",
    "ProtectedRegistryCandidate", "ProtectedRegistryRead",
    "ProtectedRegistryReader", "ProtectedStoreContractError",
    "ProtectedStoreStatus", "REGISTRY_PATH_ID", "REVISION_ANCHOR_ID",
    "SYSTEM_SID", "read_protected_registry_candidate",
]
