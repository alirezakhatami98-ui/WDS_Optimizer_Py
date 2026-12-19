"""Pure validation of obligation-scoped legacy quarantine event chains.

This module validates persisted event structure and canonical decision digests.
It does not authenticate actors, authorize decisions, verify evidence providers,
or establish native resource truth. A valid RECONCILED chain is not by itself
permission to clear a lifecycle blocker.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Mapping, Sequence


_EVENT_FIELDS = (
    "decision_id", "obligation_id", "operation_id", "run_id", "event_kind",
    "revision", "prior_decision_id", "actor_ref", "authorization_decision_ref",
    "rationale", "evidence_ref", "evidence_sha256", "evidence_class",
    "created_at_utc",
)
_OBLIGATION_FIELDS = (
    "obligation_id", "operation_id", "run_id", "obligation_kind",
    "resource_type", "resource_key", "policy_version", "blocks_lifecycle",
    "resolution_scope", "allowed_evidence_classes_json",
)
_OBLIGATION_KINDS = frozenset({
    "HISTORICAL_INTERPRETATION", "RESOURCE_IDENTITY",
    "CURRENT_RESOURCE_STATE", "CLEANUP_OR_ABSENCE",
    "POLICY_EFFECTIVENESS", "AUTHORIZATION_EFFECTIVENESS",
})
_EVENT_KINDS = frozenset({"RECONCILED", "REOPENED"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class LegacyQuarantineChainError(ValueError):
    """A persisted obligation or event chain violates its semantic contract."""


class ChainEventState(str, Enum):
    UNRESOLVED = "UNRESOLVED"
    RECONCILED_EVENT_RECORDED = "RECONCILED_EVENT_RECORDED"


@dataclass(frozen=True, slots=True)
class LegacyQuarantineChainAssessment:
    obligation_id: str
    revision: int
    head_decision_id: str | None
    event_state: ChainEventState
    blocks_lifecycle: bool
    # Deliberately never called "resolved": evidence/actor trust is separate.
    evidence_verification_required: bool = True


def _canonical_json(value: object) -> bytes:
    try:
        encoded = json.dumps(
            value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise LegacyQuarantineChainError("Decision content is not canonical JSON data.") from exc
    return encoded


def decision_digest(event: Mapping[str, object]) -> str:
    """Return SHA-256 over the exact semantic event fields, excluding its digest."""
    if not isinstance(event, Mapping):
        raise TypeError("event must be a mapping.")
    missing = [field for field in _EVENT_FIELDS if field not in event]
    extra = set(event) - set(_EVENT_FIELDS) - {"decision_digest"}
    if missing or extra:
        raise LegacyQuarantineChainError("Decision fields are incomplete or unexpected.")
    semantic = {field: event[field] for field in _EVENT_FIELDS}
    return hashlib.sha256(_canonical_json(semantic)).hexdigest()


def _required_text(value: object, field: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise LegacyQuarantineChainError(f"{field} must be bounded non-empty text.")
    return value


def _validate_utc(value: object) -> None:
    if not isinstance(value, str) or not value.endswith("Z") or len(value) > 40:
        raise LegacyQuarantineChainError("created_at_utc must be an explicit UTC timestamp.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise LegacyQuarantineChainError("created_at_utc is malformed.") from exc
    if parsed.utcoffset() is None or parsed.isoformat().replace("+00:00", "Z") != value:
        raise LegacyQuarantineChainError("created_at_utc is not canonical UTC ISO-8601.")


def validate_reconciliation_event_chain(
    obligation: Mapping[str, object],
    events: Sequence[Mapping[str, object]],
) -> LegacyQuarantineChainAssessment:
    """Validate one complete chain against its immutable obligation identity.

    Empty chains and chains ending in REOPENED remain unresolved. A chain ending
    in RECONCILED only records an event-state candidate; external actor,
    authorization, evidence, freshness and revocation verification are still
    mandatory before lifecycle may consider the obligation satisfied.
    """
    if not isinstance(obligation, Mapping):
        raise TypeError("obligation must be a mapping.")
    missing_obligation = [field for field in _OBLIGATION_FIELDS if field not in obligation]
    if missing_obligation:
        raise LegacyQuarantineChainError("Obligation identity is incomplete.")
    identity = {
        field: _required_text(obligation[field], field, 1024)
        for field in ("obligation_id", "operation_id", "run_id", "resource_type",
                      "resource_key", "policy_version", "resolution_scope")
    }
    if obligation["obligation_kind"] not in _OBLIGATION_KINDS:
        raise LegacyQuarantineChainError("Obligation kind is not registered.")
    if type(obligation["blocks_lifecycle"]) is not int or obligation["blocks_lifecycle"] not in (0, 1):
        raise LegacyQuarantineChainError("blocks_lifecycle must be integer 0 or 1.")
    if not isinstance(obligation["allowed_evidence_classes_json"], str):
        raise LegacyQuarantineChainError("Evidence-class allowlist must be serialized text.")
    try:
        allowed_classes = json.loads(obligation["allowed_evidence_classes_json"])
    except (TypeError, ValueError) as exc:
        raise LegacyQuarantineChainError("Evidence-class allowlist is malformed.") from exc
    if (
        not isinstance(allowed_classes, list) or not allowed_classes
        or any(not isinstance(item, str) or not item.strip() for item in allowed_classes)
        or len(set(allowed_classes)) != len(allowed_classes)
    ):
        raise LegacyQuarantineChainError("Evidence-class allowlist is not a unique non-empty string list.")

    if not isinstance(events, Sequence) or isinstance(events, (str, bytes, bytearray)):
        raise TypeError("events must be a sequence of mappings.")
    prior_id: str | None = None
    prior_kind: str | None = None
    seen_ids: set[str] = set()
    for expected_revision, event in enumerate(events, start=1):
        if not isinstance(event, Mapping):
            raise TypeError("each event must be a mapping.")
        missing = [field for field in (*_EVENT_FIELDS, "decision_digest") if field not in event]
        extra = set(event) - set(_EVENT_FIELDS) - {"decision_digest"}
        if missing or extra:
            raise LegacyQuarantineChainError("Event fields are incomplete or unexpected.")
        for field in ("obligation_id", "operation_id", "run_id"):
            if event[field] != identity[field]:
                raise LegacyQuarantineChainError("Event is bound to a different obligation, operation, or Run.")
        decision_id = _required_text(event["decision_id"], "decision_id", 128)
        if decision_id in seen_ids:
            raise LegacyQuarantineChainError("Decision IDs must be unique within the chain.")
        seen_ids.add(decision_id)
        if event["event_kind"] not in _EVENT_KINDS:
            raise LegacyQuarantineChainError("Event kind is not registered.")
        if type(event["revision"]) is not int or event["revision"] != expected_revision:
            raise LegacyQuarantineChainError("Event revisions must be contiguous from one.")
        if event["prior_decision_id"] != prior_id:
            raise LegacyQuarantineChainError("Event predecessor does not match the exact chain head.")
        if expected_revision == 1 and event["event_kind"] != "RECONCILED":
            raise LegacyQuarantineChainError("A chain must begin with RECONCILED.")
        if prior_kind == event["event_kind"]:
            raise LegacyQuarantineChainError("Event kinds must alternate.")
        _required_text(event["actor_ref"], "actor_ref", 128)
        _required_text(event["authorization_decision_ref"], "authorization_decision_ref", 128)
        _required_text(event["rationale"], "rationale", 2048)
        _validate_utc(event["created_at_utc"])
        evidence_ref = event["evidence_ref"]
        evidence_hash = event["evidence_sha256"]
        evidence_class = event["evidence_class"]
        if event["event_kind"] == "RECONCILED":
            _required_text(evidence_ref, "evidence_ref", 1024)
            if not isinstance(evidence_hash, str) or not _SHA256_RE.fullmatch(evidence_hash):
                raise LegacyQuarantineChainError("RECONCILED requires a canonical evidence SHA-256.")
            if not isinstance(evidence_class, str) or evidence_class not in allowed_classes:
                raise LegacyQuarantineChainError("Evidence class is not allowed for this obligation.")
        elif any(value is not None for value in (evidence_ref, evidence_hash, evidence_class)):
            raise LegacyQuarantineChainError("REOPENED events must not carry reconciliation evidence.")
        digest = event["decision_digest"]
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise LegacyQuarantineChainError("decision_digest must be lowercase SHA-256.")
        if decision_digest(event) != digest:
            raise LegacyQuarantineChainError("Decision digest does not match canonical event content.")
        prior_id, prior_kind = decision_id, event["event_kind"]

    state = (
        ChainEventState.RECONCILED_EVENT_RECORDED
        if prior_kind == "RECONCILED" else ChainEventState.UNRESOLVED
    )
    return LegacyQuarantineChainAssessment(
        obligation_id=identity["obligation_id"],
        revision=len(events),
        head_decision_id=prior_id,
        event_state=state,
        blocks_lifecycle=bool(obligation["blocks_lifecycle"]),
    )


__all__ = [
    "ChainEventState",
    "LegacyQuarantineChainAssessment",
    "LegacyQuarantineChainError",
    "decision_digest",
    "validate_reconciliation_event_chain",
]
