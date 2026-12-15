"""Pure validation of per-resource action-attempt ordering.

This module is independent of SQLite and Windows APIs. It validates immutable
journal snapshots supplied by a caller; it does not allocate durable sequence
numbers, authenticate observations, or execute actions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .service_action_registry import (
    ActionKind,
    ActionPhase,
    ActionRegistryError,
    ResourceEndpoint,
    get_action_definition,
    allowed_phase_transitions,
)


_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class ActionSequenceError(ValueError):
    """An action-attempt history violates sequence or lifecycle invariants."""


@dataclass(frozen=True, slots=True)
class ResourceSequence:
    """One action attempt's monotonic position on an affected resource."""

    endpoint: ResourceEndpoint
    sequence: int

    def __post_init__(self) -> None:
        if not isinstance(self.endpoint, ResourceEndpoint):
            raise ActionSequenceError("endpoint must be a ResourceEndpoint.")
        if type(self.sequence) is not int or self.sequence < 1:
            raise ActionSequenceError("sequence must be a positive integer.")


@dataclass(frozen=True, slots=True)
class ActionAttempt:
    """One durable action attempt and its final journal snapshot."""

    operation_id: str
    kind: ActionKind
    primary: ResourceEndpoint
    related: tuple[ResourceEndpoint, ...]
    resource_sequences: tuple[ResourceSequence, ...]
    phase_history: tuple[ActionPhase, ...]
    prerequisite_operation_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not _TOKEN_RE.fullmatch(self.operation_id):
            raise ActionSequenceError("operation_id must be a bounded opaque token.")
        if not isinstance(self.kind, ActionKind):
            raise ActionSequenceError("kind must be a registered ActionKind.")
        if not isinstance(self.primary, ResourceEndpoint):
            raise ActionSequenceError("primary must be a ResourceEndpoint.")
        if not isinstance(self.related, tuple) or any(
            not isinstance(item, ResourceEndpoint) for item in self.related
        ):
            raise ActionSequenceError("related must be a tuple of ResourceEndpoint values.")
        if not isinstance(self.resource_sequences, tuple) or any(
            not isinstance(item, ResourceSequence) for item in self.resource_sequences
        ):
            raise ActionSequenceError("resource_sequences must be ResourceSequence values.")
        if not isinstance(self.phase_history, tuple) or not self.phase_history or any(
            not isinstance(item, ActionPhase) for item in self.phase_history
        ):
            raise ActionSequenceError("phase_history must be a non-empty tuple of ActionPhase values.")
        if self.phase_history[0] is not ActionPhase.INTENT_RECORDED:
            raise ActionSequenceError("every action attempt must begin at INTENT_RECORDED.")
        try:
            definition = get_action_definition(self.kind)
        except ActionRegistryError as exc:
            raise ActionSequenceError("action kind is not enabled in the closed registry.") from exc
        if self.primary.resource_type is not definition.primary_resource_type:
            raise ActionSequenceError("primary endpoint type does not match the action registry.")
        if len(self.related) != len(definition.related_resource_types) or any(
            endpoint.resource_type is not expected
            for endpoint, expected in zip(self.related, definition.related_resource_types)
        ):
            raise ActionSequenceError("related endpoint types do not match the action registry.")
        if not isinstance(self.prerequisite_operation_ids, tuple) or any(
            not isinstance(item, str) or not _TOKEN_RE.fullmatch(item)
            for item in self.prerequisite_operation_ids
        ):
            raise ActionSequenceError("prerequisite_operation_ids must be bounded opaque tokens.")
        if len(set(self.prerequisite_operation_ids)) != len(self.prerequisite_operation_ids):
            raise ActionSequenceError("prerequisite operation IDs must be unique.")
        if self.operation_id in self.prerequisite_operation_ids:
            raise ActionSequenceError("an action attempt cannot depend on itself.")

    @property
    def run_id(self) -> str:
        return self.primary.run_id

    @property
    def phase(self) -> ActionPhase:
        return self.phase_history[-1]

    @property
    def affected_endpoints(self) -> tuple[ResourceEndpoint, ...]:
        return (self.primary,) + self.related


def _validate_phase_history(attempt: ActionAttempt) -> None:
    transitions = allowed_phase_transitions()
    for previous, current in zip(attempt.phase_history, attempt.phase_history[1:]):
        if current not in transitions[previous]:
            raise ActionSequenceError(
                f"Illegal phase transition for {attempt.operation_id}: "
                f"{previous.value} -> {current.value}."
            )


def validate_action_history(attempts: Iterable[ActionAttempt]) -> tuple[ActionAttempt, ...]:
    """Validate a journal snapshot in append/commit order.

    Sequence numbers are independent per resource incarnation. They must start
    at one and be contiguous. An attempt consumes one sequence on its primary
    and every related endpoint. Ambiguous or applied-unconfirmed attempts block
    later actions on each affected endpoint. Explicit prerequisite operation
    IDs must point backward to confirmed attempts in this same history.
    """
    if isinstance(attempts, (str, bytes)):
        raise ActionSequenceError("attempts must be an iterable of ActionAttempt values.")
    try:
        history = tuple(attempts)
    except TypeError as exc:
        raise ActionSequenceError("attempts must be iterable.") from exc
    if any(not isinstance(item, ActionAttempt) for item in history):
        raise ActionSequenceError("history contains a non-ActionAttempt value.")

    seen_operations: dict[str, ActionAttempt] = {}
    last_sequence: dict[ResourceEndpoint, int] = {}
    blocked_resources: set[ResourceEndpoint] = set()

    for attempt in history:
        if attempt.operation_id in seen_operations:
            raise ActionSequenceError("operation_id must be globally unique within the run history.")
        if any(endpoint.run_id != attempt.run_id for endpoint in attempt.affected_endpoints):
            raise ActionSequenceError("all affected endpoints must belong to the same run.")
        if any(item.endpoint.run_id != attempt.run_id for item in attempt.resource_sequences):
            raise ActionSequenceError("resource sequence endpoint belongs to another run.")

        affected = attempt.affected_endpoints
        if len(set(affected)) != len(affected):
            raise ActionSequenceError("an action cannot affect the same resource endpoint twice.")
        sequence_endpoints = tuple(item.endpoint for item in attempt.resource_sequences)
        if len(set(sequence_endpoints)) != len(sequence_endpoints):
            raise ActionSequenceError("an attempt cannot assign multiple sequences to one endpoint.")
        if set(sequence_endpoints) != set(affected):
            raise ActionSequenceError(
                "every affected endpoint must have exactly one resource sequence assignment."
            )

        _validate_phase_history(attempt)

        for prerequisite_id in attempt.prerequisite_operation_ids:
            prerequisite = seen_operations.get(prerequisite_id)
            if prerequisite is None:
                raise ActionSequenceError(
                    "prerequisite operation must refer to an earlier attempt in this run."
                )
            if prerequisite.run_id != attempt.run_id:
                raise ActionSequenceError("prerequisite operation belongs to another run.")
            if prerequisite.phase is not ActionPhase.CONFIRMED:
                raise ActionSequenceError("prerequisite operation must be CONFIRMED.")

        if any(endpoint in blocked_resources for endpoint in affected):
            raise ActionSequenceError(
                "a later action is blocked by an unresolved earlier attempt on this resource."
            )

        for item in attempt.resource_sequences:
            expected = last_sequence.get(item.endpoint, 0) + 1
            if item.sequence != expected:
                raise ActionSequenceError(
                    f"resource sequence for {item.endpoint.resource_key} must be {expected}, "
                    f"not {item.sequence}."
                )

        for item in attempt.resource_sequences:
            last_sequence[item.endpoint] = item.sequence

        if attempt.phase in (
            ActionPhase.INTENT_RECORDED,
            ActionPhase.APPLIED_UNCONFIRMED,
            ActionPhase.AMBIGUOUS,
        ):
            blocked_resources.update(affected)

        seen_operations[attempt.operation_id] = attempt

    return history


__all__ = [
    "ActionAttempt",
    "ActionSequenceError",
    "ResourceSequence",
    "validate_action_history",
]
