"""Transactional action-intent persistence for the isolated schema-v3 harness.

This store is deliberately separate from SQLiteServiceStateStore (schema v2).
It records intent only; it never performs or authorizes native side effects.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from .service_action_persistence import ActionIntentRequest
from .service_action_registry import (
    ActionKind, ActionPhase, ResourceEndpoint, ResourceType,
    allowed_phase_transitions,
)
from .service_ipc import RunState
from .service_action_v3_schema import ACTION_SCHEMA_VERSION, ActionSchemaV3Error


class ActionV3StoreError(RuntimeError):
    """The isolated v3 action store rejected or could not complete an operation."""


class ActionV3IdempotencyConflict(ActionV3StoreError):
    """An operation ID was reused with different semantic input."""


class ActionV3PrerequisiteError(ActionV3StoreError):
    """An explicit prerequisite is missing, unconfirmed, or not causally earlier."""


class ActionV3ResourceError(ActionV3StoreError):
    """A resource incarnation is missing, conflicting, or unsafe to reuse."""


class ActionV3CommitUncertain(ActionV3StoreError):
    """Commit outcome could not be established; retry only the exact same request."""


class ActionV3PhaseConflict(ActionV3StoreError):
    """The expected action phase/version no longer matches persisted state."""


class ActionV3InvalidPhaseTransition(ActionV3StoreError):
    """The requested phase transition is not permitted by the closed registry."""


@dataclass(frozen=True, slots=True)
class PersistedActionEndpoint:
    role: str
    ordinal: int
    endpoint: ResourceEndpoint
    sequence: int


@dataclass(frozen=True, slots=True)
class PersistedResourceIncarnation:
    """One reserved resource identity; not proof of native materialization."""

    run_id: str
    resource_key: str
    resource_type: ResourceType
    created_by_operation_id: str
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class PersistedActionIntent:
    operation_id: str
    run_id: str
    kind: ActionKind
    phase: ActionPhase
    phase_version: int
    correlation_id: str
    semantic_digest: str
    journal_order: int
    endpoints: tuple[PersistedActionEndpoint, ...]
    prerequisite_operation_ids: tuple[str, ...]
    created_at_utc: str
    updated_at_utc: str
    replayed: bool = False


class LegacyQuarantineDisposition(str, Enum):
    UNRESOLVED = "UNRESOLVED"
    RECONCILED = "RECONCILED"


@dataclass(frozen=True, slots=True)
class LegacyQuarantineRecord:
    operation_id: str
    run_id: str
    reason_code: str
    disposition: LegacyQuarantineDisposition
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class V3RunRecoveryCandidate:
    """A Run selected for read-only v3 recovery review."""

    run_id: str
    state: RunState
    recovery_required: bool


_CREATE_KINDS = frozenset({
    ActionKind.CREATE_WORKSPACE,
    ActionKind.CREATE_PROFILE,
    ActionKind.CREATE_IPC,
    ActionKind.CREATE_JOB_OBJECT,
    ActionKind.CREATE_WORKER,
})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class SQLiteActionV3Store:
    """Atomic intent writer for a standalone schema-v3 database."""

    def __init__(self, database_path: str | Path, *, busy_timeout_ms: int = 5000):
        if isinstance(database_path, Path):
            path = database_path
        elif isinstance(database_path, str) and database_path.strip():
            path = Path(database_path)
        else:
            raise ValueError("An explicit non-empty database path is required.")
        if not path.exists() or not path.is_file():
            raise ValueError("An initialized schema-v3 database file is required.")
        if type(busy_timeout_ms) is not int or not 1 <= busy_timeout_ms <= 30_000:
            raise ValueError("busy_timeout_ms must be between 1 and 30000.")
        self._path = path
        self._busy_timeout_ms = busy_timeout_ms
        self._verify_database()

    @property
    def database_path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self._path),
            timeout=self._busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def _verify_database(self) -> None:
        connection = self._connect()
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != ACTION_SCHEMA_VERSION:
                raise ActionSchemaV3Error("Action store requires isolated schema version 3.")
            required = {
                "runs", "legacy_operation_quarantine", "action_attempts",
                "resource_incarnations", "resource_sequence_counters",
                "action_attempt_endpoints", "action_attempt_transitions",
                "action_attempt_prerequisites",
            }
            actual = {
                row["name"] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not required.issubset(actual):
                raise ActionSchemaV3Error("Action store schema is incomplete.")
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ActionSchemaV3Error("Action store failed SQLite quick_check.")
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ActionSchemaV3Error("Action store has foreign-key violations.")
        finally:
            connection.close()

    def list_action_attempts(self, run_id: str) -> tuple[PersistedActionIntent, ...]:
        """Read v3 action attempts for one Run in durable journal order."""
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            rows = connection.execute(
                """SELECT operation_id FROM action_attempts
                   WHERE run_id=? ORDER BY journal_order""",
                (run_id,),
            ).fetchall()
            return tuple(
                self._load_intent(connection, row["operation_id"], replayed=False)
                for row in rows
            )
        except sqlite3.Error as exc:
            raise ActionV3StoreError("Could not read the v3 action-attempt journal.") from exc
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def list_action_attempts_on_connection(
        self, connection: sqlite3.Connection, run_id: str
    ) -> tuple[PersistedActionIntent, ...]:
        """Read all Run attempts in journal order from the caller's transaction."""
        self._require_active_read_transaction(connection)
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT operation_id FROM action_attempts
                   WHERE run_id=? ORDER BY journal_order""",
                (run_id,),
            ).fetchall()
            return tuple(
                self._load_intent(connection, row["operation_id"], replayed=False)
                for row in rows
            )
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise ActionV3StoreError(
                "Could not read v3 action attempts from the caller's transaction."
            ) from exc
        finally:
            connection.row_factory = original_row_factory

    def list_resource_incarnations(
        self, run_id: str
    ) -> tuple[PersistedResourceIncarnation, ...]:
        """Read reserved resource identities in stable resource-key order.

        A returned incarnation is a journal reservation, not evidence that a
        native resource was successfully materialized.
        """
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            return self.list_resource_incarnations_on_connection(connection, run_id)
        except sqlite3.Error as exc:
            raise ActionV3StoreError(
                "Could not read v3 resource incarnations."
            ) from exc
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def list_resource_incarnations_on_connection(
        self, connection: sqlite3.Connection, run_id: str
    ) -> tuple[PersistedResourceIncarnation, ...]:
        """Read resource reservations from the caller's existing snapshot."""
        self._require_active_read_transaction(connection)
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT run_id, resource_key, resource_type,
                          created_by_operation_id, created_at_utc
                   FROM resource_incarnations
                   WHERE run_id=? ORDER BY resource_key""",
                (run_id,),
            ).fetchall()
            return tuple(
                PersistedResourceIncarnation(
                    run_id=row["run_id"],
                    resource_key=row["resource_key"],
                    resource_type=ResourceType(row["resource_type"]),
                    created_by_operation_id=row["created_by_operation_id"],
                    created_at_utc=row["created_at_utc"],
                )
                for row in rows
            )
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise ActionV3StoreError(
                "Could not read v3 resource incarnations from the recovery snapshot."
            ) from exc
        finally:
            connection.row_factory = original_row_factory

    def list_unresolved_action_attempts(
        self, run_id: str
    ) -> tuple[PersistedActionIntent, ...]:
        """Return attempts whose outcome is not CONFIRMED or NO_EFFECT_CONFIRMED."""
        return tuple(
            item for item in self.list_action_attempts(run_id)
            if item.phase not in {ActionPhase.CONFIRMED, ActionPhase.NO_EFFECT_CONFIRMED}
        )

    def list_recovery_candidates(self) -> tuple[V3RunRecoveryCandidate, ...]:
        """Enumerate Runs requiring review under v3 and legacy-quarantine rules."""
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            return self.list_recovery_candidates_on_connection(connection)
        except sqlite3.Error as exc:
            raise ActionV3StoreError("Could not enumerate v3 recovery candidates.") from exc
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def list_recovery_candidates_on_connection(
        self, connection: sqlite3.Connection
    ) -> tuple[V3RunRecoveryCandidate, ...]:
        """Enumerate recovery candidates from the caller's existing snapshot.

        The independent quarantine predicate deliberately includes terminal
        RELEASED Runs whose recovery_required flag must remain false.
        """
        self._require_active_read_transaction(connection)
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT r.run_id, r.state, r.recovery_required
                   FROM runs AS r
                   WHERE r.recovery_required = 1
                      OR EXISTS (
                          SELECT 1 FROM action_attempts AS a
                          WHERE a.run_id = r.run_id
                            AND a.phase NOT IN (?, ?)
                      )
                      OR EXISTS (
                          SELECT 1 FROM legacy_operation_quarantine AS q
                          WHERE q.run_id = r.run_id AND q.disposition = ?
                      )
                   ORDER BY r.run_id""",
                (
                    ActionPhase.CONFIRMED.value,
                    ActionPhase.NO_EFFECT_CONFIRMED.value,
                    LegacyQuarantineDisposition.UNRESOLVED.value,
                ),
            ).fetchall()
            candidates: list[V3RunRecoveryCandidate] = []
            for row in rows:
                if row["recovery_required"] not in (0, 1):
                    raise ActionV3StoreError(
                        "Run recovery_required value is outside its registered domain."
                    )
                try:
                    state = RunState(row["state"])
                except (TypeError, ValueError) as exc:
                    raise ActionV3StoreError(
                        "Run state is not registered in the v3 recovery candidate query."
                    ) from exc
                candidates.append(V3RunRecoveryCandidate(
                    run_id=row["run_id"],
                    state=state,
                    recovery_required=bool(row["recovery_required"]),
                ))
            return tuple(candidates)
        except (sqlite3.Error, TypeError, ValueError, KeyError) as exc:
            raise ActionV3StoreError(
                "Could not enumerate v3 recovery candidates from the caller's snapshot."
            ) from exc
        finally:
            connection.row_factory = original_row_factory

    def list_legacy_quarantine(
        self, run_id: str, *, unresolved_only: bool = False
    ) -> tuple[LegacyQuarantineRecord, ...]:
        """Read legacy v2 quarantine separately; never reinterpret it as a v3 attempt."""
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            sql = (
                "SELECT operation_id, run_id, reason_code, disposition, created_at_utc "
                "FROM legacy_operation_quarantine WHERE run_id=?"
            )
            if unresolved_only:
                sql += " AND disposition=?"
                rows = connection.execute(
                    sql + " ORDER BY created_at_utc, operation_id",
                    (run_id, LegacyQuarantineDisposition.UNRESOLVED.value),
                ).fetchall()
            else:
                rows = connection.execute(
                    sql + " ORDER BY created_at_utc, operation_id", (run_id,)
                ).fetchall()
            return tuple(
                LegacyQuarantineRecord(
                    operation_id=row["operation_id"],
                    run_id=row["run_id"],
                    reason_code=row["reason_code"],
                    disposition=LegacyQuarantineDisposition(row["disposition"]),
                    created_at_utc=row["created_at_utc"],
                )
                for row in rows
            )
        except (sqlite3.Error, ValueError) as exc:
            raise ActionV3StoreError("Could not read the legacy quarantine ledger.") from exc
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    @staticmethod
    def _require_active_read_transaction(connection: sqlite3.Connection) -> None:
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise ActionV3StoreError(
                "An existing SQLite connection with an active read transaction is required."
            )

    def list_unresolved_action_attempts_on_connection(
        self, connection: sqlite3.Connection, run_id: str
    ) -> tuple[PersistedActionIntent, ...]:
        """Read unresolved v3 attempts from the caller's existing snapshot."""
        self._require_active_read_transaction(connection)
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT operation_id FROM action_attempts
                   WHERE run_id=? ORDER BY journal_order""",
                (run_id,),
            ).fetchall()
            attempts = tuple(
                self._load_intent(connection, row["operation_id"], replayed=False)
                for row in rows
            )
            return tuple(
                item for item in attempts
                if item.phase not in {ActionPhase.CONFIRMED, ActionPhase.NO_EFFECT_CONFIRMED}
            )
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise ActionV3StoreError(
                "Could not read unresolved v3 action attempts from the recovery snapshot."
            ) from exc
        finally:
            connection.row_factory = original_row_factory

    def list_legacy_quarantine_on_connection(
        self, connection: sqlite3.Connection, run_id: str, *, unresolved_only: bool = False
    ) -> tuple[LegacyQuarantineRecord, ...]:
        """Read legacy quarantine from the caller's existing snapshot."""
        self._require_active_read_transaction(connection)
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty bounded token.")
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            sql = (
                "SELECT operation_id, run_id, reason_code, disposition, created_at_utc "
                "FROM legacy_operation_quarantine WHERE run_id=?"
            )
            parameters: tuple[str, ...] = (run_id,)
            if unresolved_only:
                sql += " AND disposition=?"
                parameters += (LegacyQuarantineDisposition.UNRESOLVED.value,)
            rows = connection.execute(
                sql + " ORDER BY created_at_utc, operation_id", parameters
            ).fetchall()
            return tuple(
                LegacyQuarantineRecord(
                    operation_id=row["operation_id"],
                    run_id=row["run_id"],
                    reason_code=row["reason_code"],
                    disposition=LegacyQuarantineDisposition(row["disposition"]),
                    created_at_utc=row["created_at_utc"],
                )
                for row in rows
            )
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise ActionV3StoreError(
                "Could not read legacy quarantine from the recovery snapshot."
            ) from exc
        finally:
            connection.row_factory = original_row_factory

    def create_intent(self, request: ActionIntentRequest) -> PersistedActionIntent:
        """Atomically persist intent, prerequisites, endpoint rows, and sequences."""
        if not isinstance(request, ActionIntentRequest):
            raise TypeError("request must be an ActionIntentRequest.")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """SELECT journal_order, operation_id, run_id, kind, phase, phase_version,
                          correlation_id, semantic_digest, created_at_utc, updated_at_utc
                   FROM action_attempts WHERE operation_id = ?""",
                (request.operation_id,),
            ).fetchone()
            if existing is not None:
                if existing["semantic_digest"] != request.semantic_digest:
                    raise ActionV3IdempotencyConflict(
                        "operation_id already exists with different semantic input."
                    )
                result = self._load_intent(connection, request.operation_id, replayed=True)
                connection.rollback()
                return result

            run = connection.execute(
                "SELECT state FROM runs WHERE run_id = ?", (request.run_id,)
            ).fetchone()
            if run is None:
                raise ActionV3StoreError("run_id does not identify a persisted Run.")
            try:
                run_state = RunState(run["state"])
            except ValueError as exc:
                raise ActionV3StoreError("Run has an unknown persisted state.") from exc
            if run_state in {RunState.RELEASED, RunState.FAILED}:
                raise ActionV3StoreError("terminal Runs cannot accept new action intents.")
            prerequisite_orders: list[int] = []
            for prerequisite_id in request.prerequisite_operation_ids:
                prerequisite = connection.execute(
                    """SELECT journal_order, run_id, phase FROM action_attempts
                       WHERE operation_id = ?""",
                    (prerequisite_id,),
                ).fetchone()
                if prerequisite is None:
                    raise ActionV3PrerequisiteError(
                        f"prerequisite {prerequisite_id!r} does not exist."
                    )
                if prerequisite["run_id"] != request.run_id:
                    raise ActionV3PrerequisiteError(
                        "prerequisite must belong to the same Run."
                    )
                if prerequisite["phase"] != ActionPhase.CONFIRMED.value:
                    raise ActionV3PrerequisiteError(
                        "prerequisite must be in CONFIRMED phase."
                    )
                prerequisite_orders.append(prerequisite["journal_order"])

            self._validate_registry_prerequisites(connection, request)

            # The immutable quarantine row is a migration seed, not a mutable
            # disposition. Until obligation-chain verification is integrated,
            # every seed remains a hard blocker for new v3 intents.
            quarantined = connection.execute(
                """SELECT 1 FROM legacy_operation_quarantine
                   WHERE run_id = ? LIMIT 1""",
                (request.run_id,),
            ).fetchone()
            if quarantined is not None:
                raise ActionV3StoreError(
                    "Run is blocked by unresolved legacy-operation quarantine."
                )

            next_order = connection.execute(
                "SELECT COALESCE(MAX(journal_order), 0) + 1 FROM action_attempts"
            ).fetchone()[0]
            if any(order >= next_order for order in prerequisite_orders):
                raise ActionV3PrerequisiteError("prerequisites must be causally earlier.")

            endpoints = [("PRIMARY", 0, request.primary)]
            endpoints.extend(
                ("RELATED", index, endpoint)
                for index, endpoint in enumerate(request.related)
            )
            if len({endpoint.resource_key for _, _, endpoint in endpoints}) != len(endpoints):
                raise ActionV3ResourceError("one action cannot bind the same resource twice.")

            # One transaction timestamp binds the reservation and its creating
            # action intent; both records describe the same atomic journal event.
            now = _utc_now()

            # Validate or reserve each resource incarnation before allocating sequences.
            for role, ordinal, endpoint in endpoints:
                incarnation = connection.execute(
                    """SELECT run_id, resource_type, created_by_operation_id
                       FROM resource_incarnations WHERE resource_key = ?""",
                    (endpoint.resource_key,),
                ).fetchone()
                is_create_primary = (
                    request.kind in _CREATE_KINDS and role == "PRIMARY"
                )
                if incarnation is None:
                    if not is_create_primary:
                        raise ActionV3ResourceError(
                            "non-Create action requires an existing exact resource incarnation."
                        )
                    connection.execute(
                        """INSERT INTO resource_incarnations
                           (resource_key, run_id, resource_type, created_by_operation_id, created_at_utc)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            endpoint.resource_key, request.run_id,
                            endpoint.resource_type.value, request.operation_id, now,
                        ),
                    )
                else:
                    if (
                        incarnation["run_id"] != request.run_id
                        or incarnation["resource_type"] != endpoint.resource_type.value
                    ):
                        raise ActionV3ResourceError(
                            "resource key is already bound to another Run or resource type."
                        )
                    if is_create_primary:
                        previous = connection.execute(
                            """SELECT phase, operation_id FROM action_attempts
                               WHERE run_id = ? AND kind = ? AND operation_id != ?
                                 AND operation_id IN (
                                     SELECT operation_id FROM action_attempt_endpoints
                                     WHERE run_id = ? AND resource_key = ?
                                 )
                               ORDER BY journal_order DESC LIMIT 1""",
                            (
                                request.run_id, request.kind.value, request.operation_id,
                                request.run_id, endpoint.resource_key,
                            ),
                        ).fetchone()
                        if previous is None or previous["phase"] != ActionPhase.NO_EFFECT_CONFIRMED.value:
                            raise ActionV3ResourceError(
                                "Create retry is allowed only after the prior Create attempt "
                                "for this incarnation is NO_EFFECT_CONFIRMED."
                            )

            # Insert the snapshot first; deferred creator-operation FK permits reservation rows.
            connection.execute(
                """INSERT INTO action_attempts
                   (operation_id, run_id, kind, phase, phase_version, correlation_id,
                    semantic_digest, semantic_payload, created_at_utc, updated_at_utc)
                   VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
                (
                    request.operation_id, request.run_id, request.kind.value,
                    ActionPhase.INTENT_RECORDED.value, request.correlation_id,
                    request.semantic_digest,
                    json.dumps(
                        request.canonical_semantic_payload(), sort_keys=True,
                        ensure_ascii=False, separators=(",", ":"),
                    ),
                    now, now,
                ),
            )

            persisted_endpoints: list[PersistedActionEndpoint] = []
            for role, ordinal, endpoint in endpoints:
                counter = connection.execute(
                    """SELECT last_sequence FROM resource_sequence_counters
                       WHERE run_id = ? AND resource_key = ?""",
                    (request.run_id, endpoint.resource_key),
                ).fetchone()
                sequence = 1 if counter is None else counter["last_sequence"] + 1
                if counter is None:
                    connection.execute(
                        """INSERT INTO resource_sequence_counters
                           (run_id, resource_key, last_sequence) VALUES (?, ?, ?)""",
                        (request.run_id, endpoint.resource_key, sequence),
                    )
                else:
                    connection.execute(
                        """UPDATE resource_sequence_counters SET last_sequence = ?
                           WHERE run_id = ? AND resource_key = ? AND last_sequence = ?""",
                        (sequence, request.run_id, endpoint.resource_key, counter["last_sequence"]),
                    )
                    if connection.execute("SELECT changes()").fetchone()[0] != 1:
                        raise ActionV3StoreError("resource sequence counter changed unexpectedly.")
                connection.execute(
                    """INSERT INTO action_attempt_endpoints
                       (operation_id, endpoint_role, endpoint_ordinal, run_id,
                        resource_key, resource_type, resource_sequence)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        request.operation_id, role, ordinal, request.run_id,
                        endpoint.resource_key, endpoint.resource_type.value, sequence,
                    ),
                )
                persisted_endpoints.append(
                    PersistedActionEndpoint(role, ordinal, endpoint, sequence)
                )

            for prerequisite_id in request.prerequisite_operation_ids:
                connection.execute(
                    """INSERT INTO action_attempt_prerequisites
                       (operation_id, prerequisite_operation_id) VALUES (?, ?)""",
                    (request.operation_id, prerequisite_id),
                )
            connection.execute(
                """INSERT INTO action_attempt_transitions
                   (operation_id, from_phase, to_phase, phase_version, timestamp_utc, result_code)
                   VALUES (?, NULL, ?, 0, ?, NULL)""",
                (request.operation_id, ActionPhase.INTENT_RECORDED.value, now),
            )
            try:
                connection.commit()
            except sqlite3.Error as exc:
                if connection.in_transaction:
                    try:
                        connection.rollback()
                    except sqlite3.Error:
                        pass
                connection.close()
                return self._resolve_uncertain_commit(request, exc)
            try:
                return self._load_intent_after_commit(request.operation_id, replayed=False)
            except sqlite3.Error as exc:
                return self._resolve_uncertain_commit(request, exc)
        except (ActionV3StoreError, ActionSchemaV3Error, TypeError, ValueError):
            if connection.in_transaction:
                connection.rollback()
            raise
        except sqlite3.Error as exc:
            if connection.in_transaction:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
            raise ActionV3StoreError("SQLite rejected the action-intent transaction.") from exc
        finally:
            connection.close()


    def transition_phase(
        self,
        operation_id: str,
        *,
        expected_phase: ActionPhase,
        expected_version: int,
        target_phase: ActionPhase,
        result_code: str | None = None,
    ) -> PersistedActionIntent:
        """CAS an action phase and append its transition event atomically.

        An exact retry after a committed transition is idempotent. This method
        records reported outcomes only; it does not authenticate evidence or
        execute/authorize native side effects.
        """
        if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 128:
            raise ValueError("operation_id must be a non-empty bounded token.")
        if not isinstance(expected_phase, ActionPhase) or not isinstance(target_phase, ActionPhase):
            raise TypeError("expected_phase and target_phase must be ActionPhase values.")
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer.")
        if result_code is not None and (
            not isinstance(result_code, str)
            or not result_code
            or len(result_code) > 64
            or not result_code.isascii()
            or any(ch.isspace() for ch in result_code)
        ):
            raise ValueError("result_code must be null or a bounded ASCII token.")
        if target_phase not in allowed_phase_transitions()[expected_phase]:
            raise ActionV3InvalidPhaseTransition(
                f"transition {expected_phase.value} -> {target_phase.value} is not allowed."
            )

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                """SELECT phase, phase_version FROM action_attempts
                   WHERE operation_id = ?""",
                (operation_id,),
            ).fetchone()
            if current is None:
                raise ActionV3StoreError("operation_id does not identify a persisted action.")
            next_version = expected_version + 1

            # Exact replay is recognized by its immutable event, even if later
            # transitions have already advanced the current snapshot.
            event = connection.execute(
                """SELECT from_phase, to_phase, phase_version, result_code
                   FROM action_attempt_transitions
                   WHERE operation_id = ? AND phase_version = ?""",
                (operation_id, next_version),
            ).fetchone()
            if event is not None:
                if (
                    current["phase_version"] >= next_version
                    and event["from_phase"] == expected_phase.value
                    and event["to_phase"] == target_phase.value
                    and event["phase_version"] == next_version
                    and event["result_code"] == result_code
                ):
                    result = self._load_intent(connection, operation_id, replayed=True)
                    connection.rollback()
                    return result
                raise ActionV3PhaseConflict(
                    "the requested phase/version does not match; it is a different transition."
                )

            if (
                current["phase_version"] != expected_version
                or current["phase"] != expected_phase.value
            ):
                raise ActionV3PhaseConflict(
                    "expected action phase/version does not match persisted state."
                )

            now = _utc_now()
            cursor = connection.execute(
                """UPDATE action_attempts
                   SET phase = ?, phase_version = ?, updated_at_utc = ?, result_code = ?
                   WHERE operation_id = ? AND phase = ? AND phase_version = ?""",
                (
                    target_phase.value, next_version, now, result_code,
                    operation_id, expected_phase.value, expected_version,
                ),
            )
            if cursor.rowcount != 1:
                raise ActionV3PhaseConflict("compare-and-swap update did not match exactly one row.")
            connection.execute(
                """INSERT INTO action_attempt_transitions
                   (operation_id, from_phase, to_phase, phase_version, timestamp_utc, result_code)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    operation_id, expected_phase.value, target_phase.value,
                    next_version, now, result_code,
                ),
            )
            try:
                connection.commit()
            except sqlite3.Error as exc:
                if connection.in_transaction:
                    try:
                        connection.rollback()
                    except sqlite3.Error:
                        pass
                connection.close()
                connection = None
                return self._resolve_uncertain_transition(
                    operation_id, expected_phase, expected_version,
                    target_phase, result_code, exc,
                )
            return self._load_intent_after_commit(operation_id, replayed=False)
        except (ActionV3StoreError, TypeError, ValueError):
            if connection is not None and connection.in_transaction:
                connection.rollback()
            raise
        except sqlite3.Error as exc:
            if connection is not None and connection.in_transaction:
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
            raise ActionV3StoreError("SQLite rejected the action phase transition.") from exc
        finally:
            if connection is not None:
                connection.close()

    def _resolve_uncertain_transition(
        self,
        operation_id: str,
        expected_phase: ActionPhase,
        expected_version: int,
        target_phase: ActionPhase,
        result_code: str | None,
        cause: BaseException,
    ) -> PersistedActionIntent:
        """Resolve an uncertain CAS commit by matching its exact event."""
        connection = None
        try:
            connection = self._connect()
            if connection.execute("PRAGMA user_version").fetchone()[0] != ACTION_SCHEMA_VERSION:
                raise ActionV3CommitUncertain(
                    "Transition commit is unknown and the schema cannot be verified."
                ) from cause
            row = connection.execute(
                """SELECT phase, phase_version FROM action_attempts
                   WHERE operation_id = ?""",
                (operation_id,),
            ).fetchone()
            event = connection.execute(
                """SELECT from_phase, to_phase, phase_version, result_code
                   FROM action_attempt_transitions
                   WHERE operation_id = ? AND phase_version = ?""",
                (operation_id, expected_version + 1),
            ).fetchone()
            if (
                row is not None
                and row["phase"] == target_phase.value
                and row["phase_version"] >= expected_version + 1
                and event is not None
                and event["from_phase"] == expected_phase.value
                and event["to_phase"] == target_phase.value
                and event["phase_version"] == expected_version + 1
                and event["result_code"] == result_code
            ):
                return self._load_intent(connection, operation_id, replayed=True)
            raise ActionV3CommitUncertain(
                "Transition commit outcome remains unknown; retry only the exact same "
                "operation, expected phase/version, target phase, and result code."
            ) from cause
        except ActionV3CommitUncertain:
            raise
        except sqlite3.Error as exc:
            raise ActionV3CommitUncertain(
                "Transition commit outcome remains unknown; do not issue a new transition."
            ) from exc
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _validate_registry_prerequisites(
        connection: sqlite3.Connection, request: ActionIntentRequest
    ) -> None:
        """Require every closed-registry prerequisite to be explicitly journaled."""
        from .service_action_registry import get_action_definition

        definition = get_action_definition(request.kind)
        supplied = []
        for operation_id in request.prerequisite_operation_ids:
            row = connection.execute(
                """SELECT operation_id, kind FROM action_attempts
                   WHERE operation_id = ?""",
                (operation_id,),
            ).fetchone()
            endpoints = connection.execute(
                """SELECT endpoint_role, resource_key, resource_type
                   FROM action_attempt_endpoints WHERE operation_id = ?""",
                (operation_id,),
            ).fetchall()
            supplied.append((row["kind"], endpoints))

        for requirement in definition.requirements:
            if requirement.endpoint_role == "primary":
                targets = (request.primary,)
            elif requirement.endpoint_role == "related":
                targets = tuple(
                    item for item in request.related
                    if item.resource_type is requirement.resource_type
                )
            else:
                targets = tuple(
                    item for item in request.dependency_endpoints
                    if item.resource_type is requirement.resource_type
                )
            matched = False
            for action_kind, prerequisite_endpoints in supplied:
                if action_kind != requirement.kind.value:
                    continue
                for item in prerequisite_endpoints:
                    if item["resource_type"] != requirement.resource_type.value:
                        continue
                    if any(
                        target.resource_key == item["resource_key"]
                        and target.resource_type.value == item["resource_type"]
                        for target in targets
                    ):
                        matched = True
                if matched:
                    break
            if not matched:
                raise ActionV3PrerequisiteError(
                    f"missing confirmed registry prerequisite: {requirement.kind.value} "
                    f"for {requirement.resource_type.value} ({requirement.endpoint_role})."
                )

    def _resolve_uncertain_commit(
        self, request: ActionIntentRequest, cause: BaseException
    ) -> PersistedActionIntent:
        """Resolve an ambiguous commit by reopening and matching operation ID + digest."""
        connection = None
        try:
            connection = self._connect()
            if connection.execute("PRAGMA user_version").fetchone()[0] != ACTION_SCHEMA_VERSION:
                raise ActionV3CommitUncertain(
                    "Commit outcome is unknown and the database schema cannot be verified."
                ) from cause
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ActionV3CommitUncertain(
                    "Commit outcome is unknown and SQLite integrity verification failed."
                ) from cause
            row = connection.execute(
                "SELECT semantic_digest FROM action_attempts WHERE operation_id = ?",
                (request.operation_id,),
            ).fetchone()
            if row is None:
                raise ActionV3CommitUncertain(
                    "No committed row was found after an uncertain commit; retry only "
                    "the exact same operation ID and semantic request."
                ) from cause
            if row["semantic_digest"] != request.semantic_digest:
                raise ActionV3IdempotencyConflict(
                    "operation_id exists with different semantics after commit resolution."
                ) from cause
            return self._load_intent(
                connection, request.operation_id, replayed=True
            )
        except (ActionV3CommitUncertain, ActionV3IdempotencyConflict):
            raise
        except sqlite3.Error as exc:
            raise ActionV3CommitUncertain(
                "Commit outcome remains unknown; do not generate a new operation ID."
            ) from exc
        finally:
            if connection is not None:
                connection.close()

    def _load_intent_after_commit(
        self, operation_id: str, *, replayed: bool
    ) -> PersistedActionIntent:
        connection = self._connect()
        try:
            return self._load_intent(connection, operation_id, replayed=replayed)
        finally:
            connection.close()

    @staticmethod
    def _load_intent(
        connection: sqlite3.Connection, operation_id: str, *, replayed: bool
    ) -> PersistedActionIntent:
        row = connection.execute(
            """SELECT journal_order, operation_id, run_id, kind, phase, phase_version,
                      correlation_id, semantic_digest, created_at_utc, updated_at_utc
               FROM action_attempts WHERE operation_id = ?""",
            (operation_id,),
        ).fetchone()
        if row is None:
            raise ActionV3StoreError("committed action intent could not be read back.")
        endpoint_rows = connection.execute(
            """SELECT endpoint_role, endpoint_ordinal, run_id, resource_key,
                      resource_type, resource_sequence
               FROM action_attempt_endpoints WHERE operation_id = ?
               ORDER BY CASE endpoint_role WHEN 'PRIMARY' THEN 0 ELSE 1 END, endpoint_ordinal""",
            (operation_id,),
        ).fetchall()
        prerequisite_rows = connection.execute(
            """SELECT prerequisite_operation_id FROM action_attempt_prerequisites
               WHERE operation_id = ? ORDER BY rowid""",
            (operation_id,),
        ).fetchall()
        return PersistedActionIntent(
            operation_id=row["operation_id"],
            run_id=row["run_id"],
            kind=ActionKind(row["kind"]),
            phase=ActionPhase(row["phase"]),
            phase_version=row["phase_version"],
            correlation_id=row["correlation_id"],
            semantic_digest=row["semantic_digest"],
            journal_order=row["journal_order"],
            endpoints=tuple(
                PersistedActionEndpoint(
                    role=item["endpoint_role"],
                    ordinal=item["endpoint_ordinal"],
                    endpoint=ResourceEndpoint(
                        item["run_id"], item["resource_key"], ResourceType(item["resource_type"])
                    ),
                    sequence=item["resource_sequence"],
                )
                for item in endpoint_rows
            ),
            prerequisite_operation_ids=tuple(
                item["prerequisite_operation_id"] for item in prerequisite_rows
            ),
            created_at_utc=row["created_at_utc"],
            updated_at_utc=row["updated_at_utc"],
            replayed=replayed,
        )


__all__ = [
    "ActionV3CommitUncertain", "ActionV3IdempotencyConflict",
    "ActionV3PrerequisiteError", "ActionV3ResourceError", "ActionV3StoreError",
    "ActionV3PhaseConflict", "ActionV3InvalidPhaseTransition",
    "PersistedActionEndpoint", "PersistedResourceIncarnation", "PersistedActionIntent",
    "LegacyQuarantineDisposition", "LegacyQuarantineRecord", "V3RunRecoveryCandidate",
    "SQLiteActionV3Store",
]
