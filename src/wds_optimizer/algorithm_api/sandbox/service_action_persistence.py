"""Pure, immutable request model for durable v3 action-intent persistence.

This module defines the canonical input boundary for a future SQLite transaction.
It does not open a database, allocate sequences, prove native state, or execute actions.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from .service_action_registry import (
    ActionKind,
    ActionRegistryError,
    ResourceEndpoint,
    get_action_definition,
)


_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class ActionIntentError(ValueError):
    """An action-intent request is not a valid immutable v3 persistence input."""


def _validate_token(value: str, field: str) -> str:
    if not isinstance(value, str) or not _TOKEN_RE.fullmatch(value):
        raise ActionIntentError(f"{field} must be a bounded opaque token.")
    return value


@dataclass(frozen=True, slots=True)
class ActionIntentRequest:
    """Canonical semantic input for one durable v3 action attempt.

    The related endpoint tuple is ordered exactly as declared by the closed
    action registry. The request is a value object; sequence allocation and
    prerequisite-state validation remain responsibilities of the SQLite
    transaction, not this model.
    """

    operation_id: str
    run_id: str
    kind: ActionKind
    primary: ResourceEndpoint
    correlation_id: str
    related: tuple[ResourceEndpoint, ...] = ()
    prerequisite_operation_ids: tuple[str, ...] = ()
    dependency_endpoints: tuple[ResourceEndpoint, ...] = ()

    def __post_init__(self) -> None:
        _validate_token(self.operation_id, "operation_id")
        _validate_token(self.run_id, "run_id")
        _validate_token(self.correlation_id, "correlation_id")

        if not isinstance(self.kind, ActionKind):
            raise ActionIntentError("kind must be a registered ActionKind.")
        if not isinstance(self.primary, ResourceEndpoint):
            raise ActionIntentError("primary must be a ResourceEndpoint.")
        if self.primary.run_id != self.run_id:
            raise ActionIntentError("primary endpoint must belong to run_id.")
        if not isinstance(self.related, tuple) or any(
            not isinstance(endpoint, ResourceEndpoint) for endpoint in self.related
        ):
            raise ActionIntentError("related must be a tuple of ResourceEndpoint values.")
        if not isinstance(self.prerequisite_operation_ids, tuple):
            raise ActionIntentError("prerequisite_operation_ids must be a tuple.")
        if not isinstance(self.dependency_endpoints, tuple) or any(
            not isinstance(endpoint, ResourceEndpoint) for endpoint in self.dependency_endpoints
        ):
            raise ActionIntentError("dependency_endpoints must be a tuple of ResourceEndpoint values.")
        if any(
            not isinstance(item, str) or not _TOKEN_RE.fullmatch(item)
            for item in self.prerequisite_operation_ids
        ):
            raise ActionIntentError(
                "prerequisite operation IDs must be bounded opaque tokens."
            )
        if len(set(self.prerequisite_operation_ids)) != len(
            self.prerequisite_operation_ids
        ):
            raise ActionIntentError("prerequisite operation IDs must be unique.")
        if self.operation_id in self.prerequisite_operation_ids:
            raise ActionIntentError("an action intent cannot depend on itself.")

        try:
            definition = get_action_definition(self.kind)
        except ActionRegistryError as exc:
            raise ActionIntentError(
                "action kind is not enabled in the closed v3 registry."
            ) from exc

        if self.primary.resource_type is not definition.primary_resource_type:
            raise ActionIntentError(
                "primary endpoint type does not match the action registry."
            )
        if len(self.related) != len(definition.related_resource_types):
            raise ActionIntentError(
                "related endpoint count does not match the action registry."
            )
        for endpoint, expected_type in zip(
            self.related, definition.related_resource_types
        ):
            if endpoint.resource_type is not expected_type:
                raise ActionIntentError(
                    "related endpoint types do not match the action registry."
                )
            if endpoint.run_id != self.run_id:
                raise ActionIntentError(
                    "all action endpoints must belong to the same run."
                )

        dependency_resource_types = tuple(dict.fromkeys(
            item.resource_type
            for item in definition.requirements
            if item.endpoint_role == "dependency"
        ))
        if len(self.dependency_endpoints) != len(dependency_resource_types):
            raise ActionIntentError(
                "dependency endpoint count does not match the action registry."
            )
        for endpoint, expected_type in zip(self.dependency_endpoints, dependency_resource_types):
            if endpoint.resource_type is not expected_type:
                raise ActionIntentError(
                    "dependency endpoint types do not match the action registry."
                )
            if endpoint.run_id != self.run_id:
                raise ActionIntentError(
                    "all dependency endpoints must belong to the same run."
                )

    def canonical_semantic_payload(self) -> dict[str, object]:
        """Return JSON-compatible semantic input with stable endpoint ordering."""
        return {
            "schema": "wds-action-intent-v3",
            "operation_id": self.operation_id,
            "run_id": self.run_id,
            "kind": self.kind.value,
            "primary": {
                "run_id": self.primary.run_id,
                "resource_key": self.primary.resource_key,
                "resource_type": self.primary.resource_type.value,
            },
            "related": [
                {
                    "run_id": endpoint.run_id,
                    "resource_key": endpoint.resource_key,
                    "resource_type": endpoint.resource_type.value,
                }
                for endpoint in self.related
            ],
            "dependencies": [
                {
                    "run_id": endpoint.run_id,
                    "resource_key": endpoint.resource_key,
                    "resource_type": endpoint.resource_type.value,
                }
                for endpoint in self.dependency_endpoints
            ],
            "correlation_id": self.correlation_id,
            "prerequisite_operation_ids": list(
                self.prerequisite_operation_ids
            ),
        }

    @property
    def semantic_digest(self) -> str:
        """SHA-256 over canonical semantic input; no timestamps or DB row IDs."""
        encoded = json.dumps(
            self.canonical_semantic_payload(),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


__all__ = ["ActionIntentError", "ActionIntentRequest"]
