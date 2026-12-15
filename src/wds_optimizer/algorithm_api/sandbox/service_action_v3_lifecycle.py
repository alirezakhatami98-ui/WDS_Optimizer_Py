"""Read-only schema-v3 Run lifecycle classification.

This module evaluates journal completion only. CONFIRMED phases are persisted
reported outcomes, not authenticated proof of native operating-system state.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import Enum

from .service_action_registry import ActionKind, ActionPhase, ResourceEndpoint, ResourceType
from .service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from .service_action_v3_store import (
    LegacyQuarantineRecord,
    PersistedActionIntent,
    PersistedResourceIncarnation,
)
from .service_ipc import RunState


class LifecycleAssessmentError(RuntimeError):
    """A lifecycle assessment could not be completed safely."""


class LifecycleAssessmentStatus(str, Enum):
    JOURNAL_INVALID = "JOURNAL_INVALID"
    LEGACY_QUARANTINE_PRESENT = "LEGACY_QUARANTINE_PRESENT"
    ACTION_ATTEMPTS_UNRESOLVED = "ACTION_ATTEMPTS_UNRESOLVED"
    RESOURCE_CLOSURE_REQUIRED = "RESOURCE_CLOSURE_REQUIRED"
    JOURNAL_COMPLETE = "JOURNAL_COMPLETE"


@dataclass(frozen=True, slots=True)
class UnclosedResource:
    resource_key: str
    resource_type: ResourceType
    confirmed_create_operation_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class V3LifecycleAssessment:
    run_id: str
    service_instance_id: str
    run_state: RunState
    status: LifecycleAssessmentStatus
    journal_valid: bool
    unresolved_action_operation_ids: tuple[str, ...]
    unresolved_legacy_operation_ids: tuple[str, ...]
    unclosed_resources: tuple[UnclosedResource, ...]
    verification_issue_codes: tuple[str, ...]

    @property
    def journal_complete(self) -> bool:
        return self.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE

    @property
    def requires_operator_review(self) -> bool:
        return not self.journal_complete


_CREATE_KIND_BY_RESOURCE = {
    ResourceType.WORKSPACE: ActionKind.CREATE_WORKSPACE,
    ResourceType.APPCONTAINER_PROFILE: ActionKind.CREATE_PROFILE,
    ResourceType.IPC_ENDPOINT: ActionKind.CREATE_IPC,
    ResourceType.JOB_OBJECT: ActionKind.CREATE_JOB_OBJECT,
    ResourceType.WORKER_PROCESS: ActionKind.CREATE_WORKER,
}


def _endpoint_for(attempt: PersistedActionIntent, role: str) -> ResourceEndpoint | None:
    matches = tuple(item.endpoint for item in attempt.endpoints if item.role == role)
    if len(matches) > 1:
        raise LifecycleAssessmentError("Action journal contains duplicate endpoint roles.")
    return matches[0] if matches else None


def classify_v3_lifecycle(
    *,
    run_id: str,
    service_instance_id: str,
    run_state: RunState,
    attempts: tuple[PersistedActionIntent, ...],
    resources: tuple[PersistedResourceIncarnation, ...],
    legacy_quarantine: tuple[LegacyQuarantineRecord, ...],
) -> V3LifecycleAssessment:
    """Pure classifier over one already-verified, single-snapshot journal view."""
    if not isinstance(run_state, RunState):
        raise TypeError("run_state must be a registered RunState.")
    if any(item.run_id != run_id for item in attempts):
        raise LifecycleAssessmentError("Action attempt snapshot contains a cross-Run row.")
    if any(item.run_id != run_id for item in resources):
        raise LifecycleAssessmentError("Resource snapshot contains a cross-Run row.")
    if any(item.run_id != run_id for item in legacy_quarantine):
        raise LifecycleAssessmentError("Legacy quarantine snapshot contains a cross-Run row.")

    unresolved = tuple(
        item.operation_id for item in attempts
        if item.phase not in {ActionPhase.CONFIRMED, ActionPhase.NO_EFFECT_CONFIRMED}
    )
    unresolved_legacy = tuple(
        item.operation_id for item in legacy_quarantine
        if item.disposition.value == "UNRESOLVED"
    )

    unclosed: list[UnclosedResource] = []
    for resource in sorted(resources, key=lambda item: item.resource_key):
        expected_create = _CREATE_KIND_BY_RESOURCE[resource.resource_type]
        creator = next(
            (item for item in attempts if item.operation_id == resource.created_by_operation_id),
            None,
        )
        if (
            creator is None
            or creator.kind is not expected_create
            or _endpoint_for(creator, "PRIMARY") != ResourceEndpoint(
                run_id, resource.resource_key, resource.resource_type
            )
        ):
            raise LifecycleAssessmentError(
                "Resource incarnation does not bind to its registered creator action."
            )

        create_attempts = tuple(
            item for item in attempts
            if item.kind is expected_create
            and _endpoint_for(item, "PRIMARY") == ResourceEndpoint(
                run_id, resource.resource_key, resource.resource_type
            )
        )
        confirmed_creates = tuple(
            item.operation_id for item in create_attempts
            if item.phase is ActionPhase.CONFIRMED
        )
        if not confirmed_creates:
            # The reservation is not considered materialized when every Create
            # attempt is NO_EFFECT_CONFIRMED. Unresolved attempts block separately.
            continue

        def is_confirmed_closure(attempt: PersistedActionIntent) -> bool:
            if attempt.phase is not ActionPhase.CONFIRMED:
                return False
            primary = _endpoint_for(attempt, "PRIMARY")
            related = _endpoint_for(attempt, "RELATED")
            exact = ResourceEndpoint(run_id, resource.resource_key, resource.resource_type)
            if resource.resource_type is ResourceType.WORKSPACE:
                return attempt.kind is ActionKind.RELEASE_WORKSPACE and primary == exact
            if resource.resource_type is ResourceType.APPCONTAINER_PROFILE:
                return attempt.kind is ActionKind.DELETE_PROFILE and primary == exact
            if resource.resource_type is ResourceType.IPC_ENDPOINT:
                return attempt.kind is ActionKind.CLOSE_IPC and primary == exact
            if resource.resource_type is ResourceType.JOB_OBJECT:
                return attempt.kind is ActionKind.TERMINATE_JOB and primary == exact
            if resource.resource_type is ResourceType.WORKER_PROCESS:
                return (
                    (attempt.kind is ActionKind.TERMINATE_JOB and related == exact)
                    or (attempt.kind is ActionKind.TERMINATE_PROCESS and primary == exact)
                )
            return False

        if not any(is_confirmed_closure(item) for item in attempts):
            unclosed.append(UnclosedResource(
                resource_key=resource.resource_key,
                resource_type=resource.resource_type,
                confirmed_create_operation_ids=confirmed_creates,
            ))

    if unresolved_legacy:
        status = LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    elif unresolved:
        status = LifecycleAssessmentStatus.ACTION_ATTEMPTS_UNRESOLVED
    elif unclosed:
        status = LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    else:
        status = LifecycleAssessmentStatus.JOURNAL_COMPLETE

    return V3LifecycleAssessment(
        run_id=run_id,
        service_instance_id=service_instance_id,
        run_state=run_state,
        status=status,
        journal_valid=True,
        unresolved_action_operation_ids=unresolved,
        unresolved_legacy_operation_ids=unresolved_legacy,
        unclosed_resources=tuple(unclosed),
        verification_issue_codes=(),
    )


class SQLiteProductionV3LifecycleReviewer:
    """Verify and classify a Run using one read-only SQLite snapshot."""

    def __init__(
        self,
        store: SQLiteProductionActionV3Store,
        verifier: SQLiteProductionActionV3Verifier,
    ) -> None:
        if not isinstance(store, SQLiteProductionActionV3Store):
            raise TypeError("store must be a SQLiteProductionActionV3Store.")
        if not isinstance(verifier, SQLiteProductionActionV3Verifier):
            raise TypeError("verifier must be a SQLiteProductionActionV3Verifier.")
        if store.database_path.resolve() != verifier.database_path.resolve():
            raise ValueError("store and verifier must target the same database file.")
        self._store = store
        self._verifier = verifier

    def assess_run(self, run_id: str) -> V3LifecycleAssessment:
        if (
            not isinstance(run_id, str) or not run_id or len(run_id) > 128
            or not run_id.isascii() or any(character.isspace() for character in run_id)
        ):
            raise ValueError("run_id must be a non-empty bounded ASCII token.")

        uri = self._store.database_path.resolve().as_uri() + "?mode=ro"
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(uri, uri=True, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN")

            # Pin the snapshot before any other data is read.
            run = connection.execute(
                "SELECT run_id, state FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if run is None:
                raise LifecycleAssessmentError("run_id does not identify a persisted Service Run.")
            try:
                run_state = RunState(run["state"])
            except ValueError as exc:
                raise LifecycleAssessmentError("Run state is not registered.") from exc

            metadata = connection.execute(
                "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
            ).fetchone()
            if (
                metadata is None or not isinstance(metadata["service_instance_id"], str)
                or not metadata["service_instance_id"]
            ):
                raise LifecycleAssessmentError("Service instance identity is missing or invalid.")
            service_instance_id = metadata["service_instance_id"]

            verification = self._verifier.verify_connection(connection)
            if not verification.valid:
                return V3LifecycleAssessment(
                    run_id=run_id,
                    service_instance_id=service_instance_id,
                    run_state=run_state,
                    status=LifecycleAssessmentStatus.JOURNAL_INVALID,
                    journal_valid=False,
                    unresolved_action_operation_ids=(),
                    unresolved_legacy_operation_ids=(),
                    unclosed_resources=(),
                    verification_issue_codes=tuple(issue.code for issue in verification.issues),
                )

            attempt_rows = connection.execute(
                "SELECT operation_id FROM action_attempts WHERE run_id=? ORDER BY journal_order",
                (run_id,),
            ).fetchall()
            attempts = tuple(
                self._store._load_intent(connection, row["operation_id"], replayed=False)
                for row in attempt_rows
            )
            resources = self._store.list_resource_incarnations_on_connection(connection, run_id)
            quarantine = self._store.list_legacy_quarantine_on_connection(
                connection, run_id, unresolved_only=False
            )
            return classify_v3_lifecycle(
                run_id=run_id,
                service_instance_id=service_instance_id,
                run_state=run_state,
                attempts=attempts,
                resources=resources,
                legacy_quarantine=quarantine,
            )
        except LifecycleAssessmentError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise LifecycleAssessmentError(
                "Could not complete the read-only lifecycle assessment snapshot."
            ) from exc
        finally:
            if connection is not None:
                if connection.in_transaction:
                    connection.rollback()
                connection.close()


__all__ = [
    "LifecycleAssessmentError",
    "LifecycleAssessmentStatus",
    "UnclosedResource",
    "V3LifecycleAssessment",
    "classify_v3_lifecycle",
    "SQLiteProductionV3LifecycleReviewer",
]
