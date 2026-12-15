"""Atomic schema-v3 Run lifecycle terminalization guards.

The controller is isolated from the active schema-v2 Service state store.
It checks the verified v3 action journal and writes the Run transition in the
same BEGIN IMMEDIATE transaction. A complete journal is not native-state proof.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from .service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
    V3LifecycleAssessment,
    classify_v3_lifecycle,
)
from .service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from .service_ipc import RunState
from .service_state_store import TransitionReason


class V3LifecycleGuardError(RuntimeError):
    """A v3 terminal Run transition was rejected or could not be committed."""

    def __init__(
        self,
        message: str,
        *,
        assessment: V3LifecycleAssessment | None = None,
    ) -> None:
        super().__init__(message)
        self.assessment = assessment


class V3LifecycleTransitionConflict(V3LifecycleGuardError):
    """The persisted Run state/version did not match the caller's expectation."""


@dataclass(frozen=True, slots=True)
class V3RunLifecycleRecord:
    run_id: str
    state: RunState
    failure_code: str | None
    state_version: int
    updated_at_utc: str
    recovery_required: bool


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _validate_timestamp(value: str) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("now_utc must be an ISO-8601 UTC timestamp ending in Z.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("now_utc is not a valid ISO-8601 timestamp.") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("now_utc must represent UTC.")
    return value


class SQLiteProductionV3RunLifecycleController:
    """Atomically guard RELEASED and FAILED-cleanup completion on schema v3."""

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

    def _assess_in_transaction(
        self, connection: sqlite3.Connection, run_id: str
    ) -> tuple[V3LifecycleAssessment, sqlite3.Row]:
        run = connection.execute(
            "SELECT * FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()
        if run is None:
            raise V3LifecycleGuardError("Run record was not found.")
        try:
            run_state = RunState(run["state"])
        except (TypeError, ValueError) as exc:
            raise V3LifecycleGuardError("Persisted Run state is not registered.") from exc

        metadata = connection.execute(
            "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
        ).fetchone()
        if (
            metadata is None
            or not isinstance(metadata["service_instance_id"], str)
            or not metadata["service_instance_id"]
        ):
            raise V3LifecycleGuardError("Service instance identity is missing or invalid.")

        verification = self._verifier.verify_connection(connection)
        if not verification.valid:
            raise V3LifecycleGuardError(
                "The v3 action journal failed semantic verification."
            )

        attempts = self._store.list_action_attempts_on_connection(connection, run_id)
        resources = self._store.list_resource_incarnations_on_connection(connection, run_id)
        quarantine = self._store.list_legacy_quarantine_on_connection(
            connection, run_id, unresolved_only=False
        )
        assessment = classify_v3_lifecycle(
            run_id=run_id,
            service_instance_id=metadata["service_instance_id"],
            run_state=run_state,
            attempts=attempts,
            resources=resources,
            legacy_quarantine=quarantine,
        )
        if assessment.status is not LifecycleAssessmentStatus.JOURNAL_COMPLETE:
            raise V3LifecycleGuardError(
                "Run lifecycle journal is incomplete; terminalization is blocked.",
                assessment=assessment,
            )
        return assessment, run

    def release_run(
        self,
        run_id: str,
        *,
        expected_version: int,
        reason: TransitionReason,
        now_utc: str | None = None,
    ) -> V3RunLifecycleRecord:
        """Move CLEANUP_PENDING to RELEASED after same-transaction v3 checks."""
        self._validate_transition_arguments(run_id, expected_version, reason)
        timestamp = _validate_timestamp(now_utc or _utc_now())
        connection = self._store._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            _, run = self._assess_in_transaction(connection, run_id)
            if run["state"] != RunState.CLEANUP_PENDING.value:
                raise V3LifecycleGuardError(
                    "Only a CLEANUP_PENDING Run can transition to RELEASED."
                )
            if run["state_version"] != expected_version:
                raise V3LifecycleTransitionConflict(
                    "Run state/version changed before release."
                )
            next_version = expected_version + 1
            changed = connection.execute(
                """UPDATE runs SET state=?, failure_code=NULL, state_version=?,
                   updated_at_utc=?, recovery_required=0
                   WHERE run_id=? AND state=? AND state_version=?""",
                (
                    RunState.RELEASED.value, next_version, timestamp, run_id,
                    RunState.CLEANUP_PENDING.value, expected_version,
                ),
            )
            if changed.rowcount != 1:
                raise V3LifecycleTransitionConflict(
                    "Run release compare-and-swap failed."
                )
            connection.execute(
                """INSERT INTO transition_journal
                   (run_id, from_state, to_state, from_version, to_version,
                    reason, timestamp_utc, failure_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    run_id, RunState.CLEANUP_PENDING.value, RunState.RELEASED.value,
                    expected_version, next_version, reason.value, timestamp,
                ),
            )
            record = self._record(connection, run_id)
            connection.commit()
            return record
        except V3LifecycleGuardError:
            if connection.in_transaction:
                connection.rollback()
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            if connection.in_transaction:
                connection.rollback()
            raise V3LifecycleGuardError(
                "Could not atomically complete the v3 Run release transaction."
            ) from exc
        finally:
            connection.close()

    def mark_failed_cleanup_complete(
        self, run_id: str, *, now_utc: str | None = None
    ) -> V3RunLifecycleRecord:
        """Clear recovery_required only after v3 lifecycle checks; FAILED stays terminal."""
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        timestamp = _validate_timestamp(now_utc or _utc_now())
        connection = self._store._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            _, run = self._assess_in_transaction(connection, run_id)
            if run["state"] != RunState.FAILED.value:
                raise V3LifecycleGuardError(
                    "Only a FAILED Run can complete failed-run cleanup."
                )
            if run["recovery_required"] != 1:
                raise V3LifecycleTransitionConflict(
                    "Failed-run cleanup is not pending or was already completed."
                )
            changed = connection.execute(
                """UPDATE runs SET recovery_required=0, updated_at_utc=?
                   WHERE run_id=? AND state=? AND recovery_required=1""",
                (timestamp, run_id, RunState.FAILED.value),
            )
            if changed.rowcount != 1:
                raise V3LifecycleTransitionConflict(
                    "Failed-run cleanup compare-and-swap failed."
                )
            record = self._record(connection, run_id)
            connection.commit()
            return record
        except V3LifecycleGuardError:
            if connection.in_transaction:
                connection.rollback()
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            if connection.in_transaction:
                connection.rollback()
            raise V3LifecycleGuardError(
                "Could not atomically complete failed-Run cleanup."
            ) from exc
        finally:
            connection.close()

    @staticmethod
    def _validate_transition_arguments(
        run_id: str, expected_version: int, reason: TransitionReason
    ) -> None:
        if (
            not isinstance(run_id, str) or not run_id or len(run_id) > 128
            or not run_id.isascii() or any(character.isspace() for character in run_id)
        ):
            raise ValueError("run_id must be a non-empty bounded ASCII token.")
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer.")
        if not isinstance(reason, TransitionReason):
            raise TypeError("reason must be a registered TransitionReason.")

    @staticmethod
    def _record(
        connection: sqlite3.Connection, run_id: str
    ) -> V3RunLifecycleRecord:
        row = connection.execute(
            """SELECT run_id, state, failure_code, state_version,
                      updated_at_utc, recovery_required
               FROM runs WHERE run_id=?""",
            (run_id,),
        ).fetchone()
        return V3RunLifecycleRecord(
            run_id=row["run_id"],
            state=RunState(row["state"]),
            failure_code=row["failure_code"],
            state_version=row["state_version"],
            updated_at_utc=row["updated_at_utc"],
            recovery_required=bool(row["recovery_required"]),
        )


__all__ = [
    "V3LifecycleGuardError",
    "V3LifecycleTransitionConflict",
    "V3RunLifecycleRecord",
    "SQLiteProductionV3RunLifecycleController",
]
