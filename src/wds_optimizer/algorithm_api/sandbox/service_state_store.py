"""SQLite-backed durable records for the Windows Sandbox Service model.

This module is deliberately transport- and OS-independent. It does not create
protected directories, change ACLs, inspect or manage Windows resources, or
authenticate a Host. The caller must supply an explicit database path.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Sequence

from .service_ipc import (
    ERROR_CODES,
    RunState,
    ServiceProtocolError,
    validate_request,
)


STORE_SCHEMA_VERSION = 2
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_OPAQUE_REF_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SERVICE_INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class ServiceStateStoreError(RuntimeError):
    """The durable Service state store could not safely complete an operation."""


class ServiceStateStoreSchemaError(ServiceStateStoreError):
    """The database schema is unknown, corrupt, or unsupported."""


class IdempotencyConflict(ServiceStateStoreError):
    """An idempotency key was reused with different semantic input or owner."""


class ConcurrentStateChange(ServiceStateStoreError):
    """The run state/version changed since the caller read it."""


class ResourceOperationKind(str, Enum):
    CREATE_WORKSPACE = "CREATE_WORKSPACE"
    CREATE_PROFILE = "CREATE_PROFILE"
    CREATE_IPC = "CREATE_IPC"
    CREATE_WORKER = "CREATE_WORKER"
    ASSIGN_JOB = "ASSIGN_JOB"
    APPLY_STORAGE_POLICY = "APPLY_STORAGE_POLICY"
    RESUME_WORKER = "RESUME_WORKER"
    TERMINATE_WORKER = "TERMINATE_WORKER"
    RELEASE_WORKSPACE = "RELEASE_WORKSPACE"
    DELETE_PROFILE = "DELETE_PROFILE"
    CLOSE_IPC = "CLOSE_IPC"
    RELEASE_IDENTITY = "RELEASE_IDENTITY"


class ResourceOperationPhase(str, Enum):
    INTENT_RECORDED = "INTENT_RECORDED"
    APPLIED_UNCONFIRMED = "APPLIED_UNCONFIRMED"
    CONFIRMED = "CONFIRMED"
    RELEASE_INTENT_RECORDED = "RELEASE_INTENT_RECORDED"
    RELEASED_CONFIRMED = "RELEASED_CONFIRMED"
    AMBIGUOUS = "AMBIGUOUS"


_RESOURCE_TYPE_BY_OPERATION_KIND = {
    ResourceOperationKind.CREATE_WORKSPACE: "WORKSPACE",
    ResourceOperationKind.RELEASE_WORKSPACE: "WORKSPACE",
    ResourceOperationKind.CREATE_PROFILE: "APPCONTAINER_PROFILE",
    ResourceOperationKind.DELETE_PROFILE: "APPCONTAINER_PROFILE",
    ResourceOperationKind.CREATE_IPC: "IPC_ENDPOINT",
    ResourceOperationKind.CLOSE_IPC: "IPC_ENDPOINT",
    ResourceOperationKind.CREATE_WORKER: "WORKER_PROCESS",
    ResourceOperationKind.TERMINATE_WORKER: "WORKER_PROCESS",
    ResourceOperationKind.ASSIGN_JOB: "JOB_OBJECT",
    ResourceOperationKind.APPLY_STORAGE_POLICY: "STORAGE_POLICY",
    ResourceOperationKind.RESUME_WORKER: "WORKER_PROCESS",
    ResourceOperationKind.RELEASE_IDENTITY: "SERVICE_IDENTITY",
}


def resource_type_value_for_kind(kind: ResourceOperationKind | str) -> str:
    try:
        operation_kind = kind if isinstance(kind, ResourceOperationKind) else ResourceOperationKind(kind)
        return _RESOURCE_TYPE_BY_OPERATION_KIND[operation_kind]
    except (KeyError, TypeError, ValueError) as exc:
        raise ServiceStateStoreError("Resource operation kind has no registered recovery resource type.") from exc


class TransitionReason(str, Enum):
    CREATE_RESERVED = "CREATE_RESERVED"
    PROVISIONING_STARTED = "PROVISIONING_STARTED"
    PROVISIONING_CONFIRMED = "PROVISIONING_CONFIRMED"
    START_CONFIRMED = "START_CONFIRMED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    TERMINATION_CONFIRMED = "TERMINATION_CONFIRMED"
    CLEANUP_STARTED = "CLEANUP_STARTED"
    CLEANUP_CONFIRMED = "CLEANUP_CONFIRMED"
    FAILURE_RECORDED = "FAILURE_RECORDED"
    RECOVERY_RECONCILIATION = "RECOVERY_RECONCILIATION"


class NativeObservation(str, Enum):
    OWNED_ACTIVE = "OWNED_ACTIVE"
    OWNED_INACTIVE = "OWNED_INACTIVE"
    ABSENT_CONFIRMED = "ABSENT_CONFIRMED"
    AMBIGUOUS = "AMBIGUOUS"
    STORE_CONFLICT = "STORE_CONFLICT"


class RecoveryDecision(str, Enum):
    NO_PENDING_JOURNAL_WORK = "NO_PENDING_JOURNAL_WORK"
    PRESERVE_ACTIVE = "PRESERVE_ACTIVE"
    PRESERVE_FOR_CLEANUP = "PRESERVE_FOR_CLEANUP"
    REQUIRES_RECONCILIATION = "REQUIRES_RECONCILIATION"
    QUARANTINE = "QUARANTINE"


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    owner_ref: str
    requested_profile: str
    plugin_snapshot_sha256: str
    state: RunState
    failure_code: str | None
    state_version: int
    created_at_utc: str
    updated_at_utc: str
    expires_at_utc: str | None
    recovery_required: bool


@dataclass(frozen=True)
class ResourceOperationRecord:
    operation_id: str
    run_id: str
    kind: ResourceOperationKind
    resource_key: str
    phase: ResourceOperationPhase
    attempt_count: int
    created_at_utc: str
    updated_at_utc: str
    result_code: str | None
    resource_type: str
    correlation_id: str


# Explicit name for rows written by the pre-v3 resource_operations journal.
# This alias preserves source compatibility while making legacy-only consumers clear.
LegacyResourceOperationRecord = ResourceOperationRecord


@dataclass(frozen=True)
class RecoveryPlan:
    decision: RecoveryDecision
    reasons: tuple[str, ...]


_ALLOWED_TRANSITIONS = {
    RunState.REQUESTED: {RunState.PROVISIONING, RunState.FAILED},
    RunState.PROVISIONING: {RunState.PREPARED, RunState.FAILED},
    RunState.PREPARED: {RunState.RUNNING, RunState.TERMINATING, RunState.FAILED},
    RunState.RUNNING: {RunState.TERMINATING, RunState.FAILED},
    RunState.TERMINATING: {RunState.CLEANUP_PENDING, RunState.FAILED},
    RunState.CLEANUP_PENDING: {RunState.RELEASED, RunState.FAILED},
    RunState.RELEASED: set(),
    RunState.FAILED: set(),
}
_ALLOWED_OPERATION_TRANSITIONS = {
    ResourceOperationPhase.INTENT_RECORDED: {
        ResourceOperationPhase.APPLIED_UNCONFIRMED,
        ResourceOperationPhase.AMBIGUOUS,
    },
    ResourceOperationPhase.APPLIED_UNCONFIRMED: {
        ResourceOperationPhase.CONFIRMED,
        ResourceOperationPhase.AMBIGUOUS,
    },
    ResourceOperationPhase.CONFIRMED: {
        ResourceOperationPhase.RELEASE_INTENT_RECORDED,
    },
    ResourceOperationPhase.RELEASE_INTENT_RECORDED: {
        ResourceOperationPhase.RELEASED_CONFIRMED,
        ResourceOperationPhase.AMBIGUOUS,
    },
    ResourceOperationPhase.RELEASED_CONFIRMED: set(),
    ResourceOperationPhase.AMBIGUOUS: set(),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _validate_timestamp(value: str) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ServiceStateStoreError("Timestamp must be an ISO-8601 UTC value ending in Z.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ServiceStateStoreError("Timestamp is invalid.") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ServiceStateStoreError("Timestamp must be UTC.")
    return value


def _validate_opaque_ref(value: str, field: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_REF_RE.fullmatch(value):
        raise ServiceStateStoreError(f"{field} must be a bounded opaque identifier.")
    return value


def _validate_service_instance_id(value: str) -> str:
    if not isinstance(value, str) or not _SERVICE_INSTANCE_RE.fullmatch(value):
        raise ServiceStateStoreError("service_instance_id must be a bounded opaque token.")
    return value


def _request_digest(request: Mapping[str, Any], owner_ref: str) -> str:
    semantic = {
        "operation": request["operation"],
        "owner_ref": owner_ref,
        "payload": dict(request["payload"]),
    }
    encoded = json.dumps(
        semantic, sort_keys=True, ensure_ascii=False, allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _run_from_row(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        run_id=row["run_id"],
        owner_ref=row["owner_ref"],
        requested_profile=row["requested_profile"],
        plugin_snapshot_sha256=row["plugin_snapshot_sha256"],
        state=RunState(row["state"]),
        failure_code=row["failure_code"],
        state_version=row["state_version"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
        expires_at_utc=row["expires_at_utc"],
        recovery_required=bool(row["recovery_required"]),
    )


class SQLiteServiceStateStore:
    """Explicit-path SQLite store; no production path or ACL policy is chosen."""

    def __init__(
        self, database_path: str | Path, *, busy_timeout_ms: int = 5000,
        service_instance_id: str | None = None,
    ):
        if isinstance(database_path, Path):
            path = database_path
        elif isinstance(database_path, str) and database_path.strip():
            path = Path(database_path)
        else:
            raise ValueError("An explicit non-empty database path is required.")
        if str(path) == ":memory:":
            raise ValueError("A file-backed database path is required for restart tests.")
        if type(busy_timeout_ms) is not int or not 1 <= busy_timeout_ms <= 30_000:
            raise ValueError("busy_timeout_ms must be between 1 and 30000.")
        if path.exists() and path.is_dir():
            raise ValueError("database_path must identify a file, not a directory.")
        if not path.parent.exists():
            raise ValueError("database parent directory must already exist.")
        if service_instance_id is not None:
            service_instance_id = _validate_service_instance_id(service_instance_id)
        self._requested_service_instance_id = service_instance_id
        self._service_instance_id: str | None = None
        self._path = path
        self._busy_timeout_ms = busy_timeout_ms
        self._initialize()

    @property
    def database_path(self) -> Path:
        return self._path

    @property
    def service_instance_id(self) -> str:
        """Stable identity persisted in this database across store reopen."""
        assert self._service_instance_id is not None
        return self._service_instance_id

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(
                str(self._path), timeout=self._busy_timeout_ms / 1000,
                isolation_level=None,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
            connection.execute("PRAGMA synchronous = FULL")
            return connection
        except sqlite3.Error as exc:
            raise ServiceStateStoreError("Could not open the Service state database.") from exc

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = DELETE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, STORE_SCHEMA_VERSION):
                raise ServiceStateStoreSchemaError("Unsupported Service state database schema.")
            if version == 0:
                self._create_schema_v2(connection)
            elif version == 1:
                self._migrate_v1_to_v2(connection)
            self._verify_schema(connection)
            row = connection.execute(
                "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
            ).fetchone()
            if row is None:
                raise ServiceStateStoreSchemaError("Service state database has no instance identity.")
            persisted_id = row["service_instance_id"]
            if self._requested_service_instance_id is not None and persisted_id != self._requested_service_instance_id:
                raise ServiceStateStoreSchemaError("Configured Service instance ID does not match the database identity.")
            self._service_instance_id = persisted_id
        except ServiceStateStoreError:
            raise
        except sqlite3.Error as exc:
            raise ServiceStateStoreSchemaError("Could not initialize or validate the Service state schema.") from exc
        finally:
            connection.close()

    def _create_schema_v2(self, connection: sqlite3.Connection) -> None:
        service_instance_id = self._requested_service_instance_id or str(uuid.uuid4())
        timestamp = _utc_now()
        try:
            connection.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE runs (
                    run_id TEXT PRIMARY KEY,
                    owner_ref TEXT NOT NULL,
                    requested_profile TEXT NOT NULL CHECK (requested_profile = 'standard-v1'),
                    plugin_snapshot_sha256 TEXT NOT NULL,
                    state TEXT NOT NULL,
                    failure_code TEXT,
                    state_version INTEGER NOT NULL CHECK (state_version >= 0),
                    created_at_utc TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL,
                    expires_at_utc TEXT,
                    recovery_required INTEGER NOT NULL CHECK (recovery_required IN (0, 1))
                );
                CREATE TABLE idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    request_digest TEXT NOT NULL,
                    owner_ref TEXT NOT NULL,
                    run_id TEXT NOT NULL UNIQUE REFERENCES runs(run_id),
                    created_at_utc TEXT NOT NULL
                );
                CREATE TABLE transition_journal (
                    journal_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    from_state TEXT,
                    to_state TEXT NOT NULL,
                    from_version INTEGER,
                    to_version INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    failure_code TEXT
                );
                CREATE TABLE resource_operations (
                    operation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    kind TEXT NOT NULL,
                    resource_key TEXT NOT NULL,
                    resource_type TEXT NOT NULL CHECK (resource_type IN (
                        'WORKER_PROCESS', 'JOB_OBJECT', 'IPC_ENDPOINT',
                        'APPCONTAINER_PROFILE', 'APPCONTAINER_SID',
                        'WORKSPACE', 'STORAGE_POLICY', 'SERVICE_IDENTITY'
                    )),
                    correlation_id TEXT NOT NULL CHECK (length(correlation_id) BETWEEN 1 AND 128),
                    phase TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL CHECK (attempt_count >= 1),
                    created_at_utc TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL,
                    result_code TEXT
                );
                CREATE TABLE store_metadata (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    service_instance_id TEXT NOT NULL UNIQUE,
                    created_at_utc TEXT NOT NULL
                );
                CREATE INDEX idx_runs_recovery ON runs(state, recovery_required);
                CREATE INDEX idx_resource_ops_run ON resource_operations(run_id, phase);
                PRAGMA user_version = 2;
            """)
            connection.execute(
                "INSERT INTO store_metadata(singleton_id, service_instance_id, created_at_utc) VALUES (1, ?, ?)",
                (service_instance_id, timestamp),
            )
            connection.commit()
        except Exception:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
            raise

    def _migrate_v1_to_v2(self, connection: sqlite3.Connection) -> None:
        """Atomically add durable Service identity and typed operation correlation."""
        service_instance_id = self._requested_service_instance_id or str(uuid.uuid4())
        timestamp = _utc_now()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE store_metadata (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    service_instance_id TEXT NOT NULL UNIQUE,
                    created_at_utc TEXT NOT NULL
                )
            """)
            connection.execute(
                "INSERT INTO store_metadata(singleton_id, service_instance_id, created_at_utc) VALUES (1, ?, ?)",
                (service_instance_id, timestamp),
            )
            connection.execute("""
                CREATE TABLE resource_operations_v2 (
                    operation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    kind TEXT NOT NULL,
                    resource_key TEXT NOT NULL,
                    resource_type TEXT NOT NULL CHECK (resource_type IN (
                        'WORKER_PROCESS', 'JOB_OBJECT', 'IPC_ENDPOINT',
                        'APPCONTAINER_PROFILE', 'APPCONTAINER_SID',
                        'WORKSPACE', 'STORAGE_POLICY', 'SERVICE_IDENTITY'
                    )),
                    correlation_id TEXT NOT NULL CHECK (length(correlation_id) BETWEEN 1 AND 128),
                    phase TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL CHECK (attempt_count >= 1),
                    created_at_utc TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL,
                    result_code TEXT
                )
            """)
            connection.execute("""
                INSERT INTO resource_operations_v2 (
                    operation_id, run_id, kind, resource_key, resource_type,
                    correlation_id, phase, attempt_count, created_at_utc,
                    updated_at_utc, result_code
                )
                SELECT operation_id, run_id, kind, resource_key,
                    CASE kind
                        WHEN 'CREATE_WORKSPACE' THEN 'WORKSPACE'
                        WHEN 'RELEASE_WORKSPACE' THEN 'WORKSPACE'
                        WHEN 'CREATE_PROFILE' THEN 'APPCONTAINER_PROFILE'
                        WHEN 'DELETE_PROFILE' THEN 'APPCONTAINER_PROFILE'
                        WHEN 'CREATE_IPC' THEN 'IPC_ENDPOINT'
                        WHEN 'CLOSE_IPC' THEN 'IPC_ENDPOINT'
                        WHEN 'CREATE_WORKER' THEN 'WORKER_PROCESS'
                        WHEN 'TERMINATE_WORKER' THEN 'WORKER_PROCESS'
                        WHEN 'ASSIGN_JOB' THEN 'JOB_OBJECT'
                        WHEN 'APPLY_STORAGE_POLICY' THEN 'STORAGE_POLICY'
                        WHEN 'RESUME_WORKER' THEN 'WORKER_PROCESS'
                        WHEN 'RELEASE_IDENTITY' THEN 'SERVICE_IDENTITY'
                        ELSE 'UNREGISTERED'
                    END,
                    operation_id, phase, attempt_count, created_at_utc,
                    updated_at_utc, result_code
                FROM resource_operations
            """)
            connection.execute("DROP TABLE resource_operations")
            connection.execute("ALTER TABLE resource_operations_v2 RENAME TO resource_operations")
            connection.execute("CREATE INDEX idx_resource_ops_run ON resource_operations(run_id, phase)")
            connection.execute("PRAGMA user_version = 2")
            connection.commit()
        except Exception:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
            raise

    @staticmethod
    def _verify_schema(connection: sqlite3.Connection) -> None:
        required = {"runs", "idempotency", "transition_journal", "resource_operations", "store_metadata"}
        try:
            present = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not required.issubset(present):
                raise ServiceStateStoreSchemaError("Service state database is missing required tables.")
            metadata_columns = {row["name"] for row in connection.execute("PRAGMA table_info(store_metadata)")}
            operation_columns = {row["name"] for row in connection.execute("PRAGMA table_info(resource_operations)")}
            if not {"singleton_id", "service_instance_id", "created_at_utc"}.issubset(metadata_columns):
                raise ServiceStateStoreSchemaError("Service metadata schema is incomplete.")
            if not {"resource_type", "correlation_id"}.issubset(operation_columns):
                raise ServiceStateStoreSchemaError("Resource operation schema is incomplete.")
            metadata_rows = connection.execute(
                "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
            ).fetchall()
            if len(metadata_rows) != 1:
                raise ServiceStateStoreSchemaError("Service metadata must contain exactly one instance identity.")
            try:
                _validate_service_instance_id(metadata_rows[0]["service_instance_id"])
                for operation in connection.execute(
                    "SELECT kind, resource_type, correlation_id FROM resource_operations"
                ):
                    expected_type = resource_type_value_for_kind(operation["kind"])
                    if operation["resource_type"] != expected_type:
                        raise ServiceStateStoreSchemaError(
                            "Resource operation type conflicts with its registered operation kind."
                        )
                    _validate_opaque_ref(operation["correlation_id"], "correlation_id")
            except ServiceStateStoreError as exc:
                if isinstance(exc, ServiceStateStoreSchemaError):
                    raise
                raise ServiceStateStoreSchemaError("Service state metadata contains invalid identifiers.") from exc
            SQLiteServiceStateStore._verify_journal_consistency(connection)
            violations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise ServiceStateStoreSchemaError("Service state database has foreign-key violations.")
            result = connection.execute("PRAGMA quick_check").fetchone()[0]
            if result != "ok":
                raise ServiceStateStoreSchemaError("Service state database integrity check failed.")
        except sqlite3.Error as exc:
            raise ServiceStateStoreSchemaError("Service state database integrity check failed.") from exc

    @staticmethod
    def _verify_journal_consistency(connection: sqlite3.Connection) -> None:
        """Reject semantically inconsistent run and resource journal records."""
        try:
            runs = connection.execute("SELECT * FROM runs ORDER BY created_at_utc, run_id").fetchall()
            for run in runs:
                try:
                    state = RunState(run["state"])
                    _validate_timestamp(run["created_at_utc"])
                    _validate_timestamp(run["updated_at_utc"])
                except (ValueError, TypeError, ServiceStateStoreError) as exc:
                    raise ServiceStateStoreSchemaError("Run record contains an invalid state or timestamp.") from exc

                recovery_required = run["recovery_required"]
                if recovery_required not in (0, 1):
                    raise ServiceStateStoreSchemaError("Run recovery flag is invalid.")
                if state is RunState.RELEASED and recovery_required:
                    raise ServiceStateStoreSchemaError("RELEASED run cannot retain recovery ownership.")
                if state not in (RunState.RELEASED, RunState.FAILED) and not recovery_required:
                    raise ServiceStateStoreSchemaError("Nonterminal run is missing its recovery ownership flag.")
                if state is RunState.FAILED:
                    if run["failure_code"] not in ERROR_CODES:
                        raise ServiceStateStoreSchemaError("FAILED run has no registered failure code.")
                elif run["failure_code"] is not None:
                    raise ServiceStateStoreSchemaError("Non-FAILED run unexpectedly contains a failure code.")

                entries = connection.execute(
                    "SELECT * FROM transition_journal WHERE run_id=? ORDER BY journal_id",
                    (run["run_id"],),
                ).fetchall()
                if not entries:
                    raise ServiceStateStoreSchemaError("Run has no transition-journal history.")

                first = entries[0]
                if (
                    first["from_state"] is not None
                    or first["from_version"] is not None
                    or first["to_state"] != RunState.REQUESTED.value
                    or first["to_version"] != 0
                    or first["reason"] != TransitionReason.CREATE_RESERVED.value
                    or first["failure_code"] is not None
                ):
                    raise ServiceStateStoreSchemaError("Run transition journal has an invalid creation record.")

                previous_state = RunState.REQUESTED
                previous_version = 0
                previous_failure_code = None
                for entry in entries:
                    try:
                        target = RunState(entry["to_state"])
                        reason = TransitionReason(entry["reason"])
                        _validate_timestamp(entry["timestamp_utc"])
                    except (ValueError, TypeError, ServiceStateStoreError) as exc:
                        raise ServiceStateStoreSchemaError("Transition journal contains an invalid state, reason, or timestamp.") from exc

                    if entry["journal_id"] != first["journal_id"] and (
                        entry["from_state"] != previous_state.value
                        or entry["from_version"] != previous_version
                    ):
                        raise ServiceStateStoreSchemaError("Transition journal contains a broken state/version chain.")
                    if entry["journal_id"] != first["journal_id"]:
                        if target not in _ALLOWED_TRANSITIONS[previous_state]:
                            raise ServiceStateStoreSchemaError("Transition journal contains a forbidden state transition.")
                        if type(entry["to_version"]) is not int or entry["to_version"] != previous_version + 1:
                            raise ServiceStateStoreSchemaError("Transition journal contains a nonsequential version.")
                    elif type(entry["to_version"]) is not int or entry["to_version"] != 0:
                        raise ServiceStateStoreSchemaError("Initial transition journal version must be zero.")

                    failure_code = entry["failure_code"]
                    if target is RunState.FAILED:
                        if not isinstance(failure_code, str) or failure_code not in ERROR_CODES:
                            raise ServiceStateStoreSchemaError("FAILED transition has no registered failure code.")
                    elif failure_code is not None:
                        raise ServiceStateStoreSchemaError("Non-FAILED transition contains a failure code.")

                    previous_state = target
                    previous_version = entry["to_version"]
                    previous_failure_code = failure_code

                if (
                    previous_state is not state
                    or previous_version != run["state_version"]
                    or previous_failure_code != run["failure_code"]
                ):
                    raise ServiceStateStoreSchemaError("Run record does not match its final transition-journal entry.")

            for operation in connection.execute("SELECT * FROM resource_operations"):
                try:
                    ResourceOperationKind(operation["kind"])
                    ResourceOperationPhase(operation["phase"])
                    _validate_opaque_ref(operation["resource_key"], "resource_key")
                    _validate_timestamp(operation["created_at_utc"])
                    _validate_timestamp(operation["updated_at_utc"])
                except (ValueError, TypeError, ServiceStateStoreError) as exc:
                    raise ServiceStateStoreSchemaError("Resource-operation journal contains invalid typed data.") from exc
                if type(operation["attempt_count"]) is not int or operation["attempt_count"] < 1:
                    raise ServiceStateStoreSchemaError("Resource-operation attempt count is invalid.")
                result_code = operation["result_code"]
                if result_code is not None and result_code not in ERROR_CODES:
                    raise ServiceStateStoreSchemaError("Resource-operation result code is not registered.")
        except sqlite3.Error as exc:
            raise ServiceStateStoreSchemaError("Could not validate Service journal consistency.") from exc

    def _transaction(self):
        return _Transaction(self)

    def reserve_create_run(
        self, request: Mapping[str, Any], owner_ref: str, *, now_utc: str | None = None,
    ) -> tuple[bool, RunRecord]:
        try:
            validated = validate_request(dict(request))
        except ServiceProtocolError as exc:
            raise ServiceStateStoreError("CreateRun request failed protocol validation.") from exc
        if validated["operation"] != "CreateRun":
            raise ServiceStateStoreError("Only CreateRun requests can reserve a run.")
        owner_ref = _validate_opaque_ref(owner_ref, "owner_ref")
        timestamp = _validate_timestamp(now_utc or _utc_now())
        key = validated["payload"]["idempotency_key"]
        digest = _request_digest(validated, owner_ref)
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT request_digest, owner_ref, run_id FROM idempotency WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if existing is not None:
                if existing["request_digest"] != digest or existing["owner_ref"] != owner_ref:
                    raise IdempotencyConflict("IDEMPOTENCY_CONFLICT")
                row = connection.execute(
                    "SELECT * FROM runs WHERE run_id = ?", (existing["run_id"],)
                ).fetchone()
                if row is None:
                    raise ServiceStateStoreSchemaError("Idempotency record references a missing run.")
                return False, _run_from_row(row)

            run_id = str(uuid.uuid4())
            connection.execute(
                """INSERT INTO runs (
                    run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
                    state, failure_code, state_version, created_at_utc,
                    updated_at_utc, expires_at_utc, recovery_required
                ) VALUES (?, ?, ?, ?, ?, NULL, 0, ?, ?, NULL, 1)""",
                (
                    run_id, owner_ref, validated["payload"]["requested_profile"],
                    validated["payload"]["plugin_snapshot_sha256"],
                    RunState.REQUESTED.value, timestamp, timestamp,
                ),
            )
            connection.execute(
                """INSERT INTO idempotency
                   (idempotency_key, request_digest, owner_ref, run_id, created_at_utc)
                   VALUES (?, ?, ?, ?, ?)""",
                (key, digest, owner_ref, run_id, timestamp),
            )
            connection.execute(
                """INSERT INTO transition_journal
                   (run_id, from_state, to_state, from_version, to_version,
                    reason, timestamp_utc, failure_code)
                   VALUES (?, NULL, ?, NULL, 0, ?, ?, NULL)""",
                (run_id, RunState.REQUESTED.value, TransitionReason.CREATE_RESERVED.value, timestamp),
            )
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return True, _run_from_row(row)

    def get_run(self, run_id: str) -> RunRecord | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return None if row is None else _run_from_row(row)
        except sqlite3.Error as exc:
            raise ServiceStateStoreError("Could not read the run record.") from exc
        finally:
            connection.close()

    @staticmethod
    def _require_legacy_resource_operations_released(
        connection: sqlite3.Connection,
        run_id: str,
        *,
        purpose: str,
    ) -> None:
        """Enforce the active v2 journal's release invariant at one adapter seam.

        This is deliberately a legacy-only predicate while schema v2 is active.
        Schema-v3 cutover must replace this adapter with independent checks for
        v3 resource/action lifecycle and unresolved legacy quarantine; it must
        not reinterpret archived v2 rows as sequenced v3 attempts.
        """
        pending = connection.execute(
            """SELECT COUNT(*) FROM resource_operations
               WHERE run_id=? AND phase != ?""",
            (run_id, ResourceOperationPhase.RELEASED_CONFIRMED.value),
        ).fetchone()[0]
        if pending:
            if purpose == "run release":
                message = "Cannot mark a run RELEASED while resource operations remain unconfirmed."
            elif purpose == "failed-run cleanup":
                message = "Failed-run cleanup cannot complete while resource operations remain unconfirmed."
            else:
                raise ServiceStateStoreError("Lifecycle predicate purpose is not registered.")
            raise ServiceStateStoreError(message)

    def transition_run(
        self, run_id: str, *, expected_state: RunState | str,
        expected_version: int, target_state: RunState | str,
        reason: TransitionReason | str, failure_code: str | None = None,
        now_utc: str | None = None,
    ) -> RunRecord:
        try:
            expected = expected_state if isinstance(expected_state, RunState) else RunState(expected_state)
            target = target_state if isinstance(target_state, RunState) else RunState(target_state)
            reason_value = reason if isinstance(reason, TransitionReason) else TransitionReason(reason)
        except (ValueError, TypeError) as exc:
            raise ServiceStateStoreError("Run state or transition reason is not registered.") from exc
        if type(expected_version) is not int or expected_version < 0:
            raise ServiceStateStoreError("expected_version must be a non-negative integer.")
        if target not in _ALLOWED_TRANSITIONS[expected]:
            raise ServiceStateStoreError(f"Forbidden run transition: {expected.value} -> {target.value}.")
        if target is RunState.FAILED:
            if not isinstance(failure_code, str) or failure_code not in ERROR_CODES:
                raise ServiceStateStoreError("FAILED transition requires a registered failure code.")
        elif failure_code is not None:
            raise ServiceStateStoreError("failure_code is accepted only for FAILED.")
        timestamp = _validate_timestamp(now_utc or _utc_now())
        with self._transaction() as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                raise ServiceStateStoreError("Run record was not found.")
            if row["state"] != expected.value or row["state_version"] != expected_version:
                raise ConcurrentStateChange("Run state/version changed before transition.")
            if target is RunState.RELEASED:
                self._require_legacy_resource_operations_released(
                    connection,
                    run_id,
                    purpose="run release",
                )
            next_version = expected_version + 1
            recovery_required = 0 if target is RunState.RELEASED else 1
            updated = connection.execute(
                """UPDATE runs SET state=?, failure_code=?, state_version=?,
                   updated_at_utc=?, recovery_required=?
                   WHERE run_id=? AND state=? AND state_version=?""",
                (
                    target.value, failure_code, next_version, timestamp,
                    recovery_required, run_id, expected.value, expected_version,
                ),
            )
            if updated.rowcount != 1:
                raise ConcurrentStateChange("Run state/version compare-and-swap failed.")
            connection.execute(
                """INSERT INTO transition_journal
                   (run_id, from_state, to_state, from_version, to_version,
                    reason, timestamp_utc, failure_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, expected.value, target.value, expected_version,
                    next_version, reason_value.value, timestamp, failure_code,
                ),
            )
            new_row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return _run_from_row(new_row)

    def mark_failed_cleanup_complete(
        self, run_id: str, *, now_utc: str | None = None,
    ) -> RunRecord:
        """Clear recovery ownership for a FAILED run only after every journaled
        resource operation has a confirmed release outcome. FAILED remains the
        terminal execution result; this method does not rewrite it to RELEASED.
        """
        timestamp = _validate_timestamp(now_utc or _utc_now())
        with self._transaction() as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise ServiceStateStoreError("Run record was not found.")
            if row["state"] != RunState.FAILED.value:
                raise ServiceStateStoreError("Only a FAILED run can complete failed-run cleanup.")
            self._require_legacy_resource_operations_released(
                connection,
                run_id,
                purpose="failed-run cleanup",
            )
            changed = connection.execute(
                """UPDATE runs SET recovery_required=0, updated_at_utc=?
                   WHERE run_id=? AND state=? AND recovery_required=1""",
                (timestamp, run_id, RunState.FAILED.value),
            )
            if changed.rowcount != 1:
                raise ConcurrentStateChange("Failed-run cleanup state changed before commit.")
            updated = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            return _run_from_row(updated)

    def begin_resource_operation(
        self, run_id: str, kind: ResourceOperationKind | str, resource_key: str,
        *, now_utc: str | None = None, correlation_id: str | None = None,
    ) -> ResourceOperationRecord:
        try:
            operation_kind = kind if isinstance(kind, ResourceOperationKind) else ResourceOperationKind(kind)
        except (ValueError, TypeError) as exc:
            raise ServiceStateStoreError("Resource operation kind is not registered.") from exc
        resource_key = _validate_opaque_ref(resource_key, "resource_key")
        resource_type = resource_type_value_for_kind(operation_kind)
        correlation_id = _validate_opaque_ref(
            str(uuid.uuid4()) if correlation_id is None else correlation_id,
            "correlation_id",
        )
        timestamp = _validate_timestamp(now_utc or _utc_now())
        operation_id = str(uuid.uuid4())
        with self._transaction() as connection:
            run = connection.execute(
                "SELECT state, recovery_required FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if run is None:
                raise ServiceStateStoreError("Run record was not found.")
            if run["state"] == RunState.RELEASED.value:
                raise ServiceStateStoreError("Cannot add a resource operation to a released run.")
            if run["state"] == RunState.FAILED.value and not run["recovery_required"]:
                raise ServiceStateStoreError("Failed-run cleanup is already complete.")
            connection.execute(
                """INSERT INTO resource_operations
                   (operation_id, run_id, kind, resource_key, resource_type, correlation_id,
                    phase, attempt_count, created_at_utc, updated_at_utc, result_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL)""",
                (
                    operation_id, run_id, operation_kind.value,
                    resource_key, resource_type, correlation_id,
                    ResourceOperationPhase.INTENT_RECORDED.value, timestamp, timestamp,
                ),
            )
            return ResourceOperationRecord(
                operation_id, run_id, operation_kind, resource_key,
                ResourceOperationPhase.INTENT_RECORDED, 1, timestamp, timestamp, None,
                resource_type, correlation_id,
            )

    def advance_resource_operation(
        self, operation_id: str, *, expected_phase: ResourceOperationPhase | str,
        target_phase: ResourceOperationPhase | str, result_code: str | None = None,
        now_utc: str | None = None,
    ) -> ResourceOperationRecord:
        try:
            expected = expected_phase if isinstance(expected_phase, ResourceOperationPhase) else ResourceOperationPhase(expected_phase)
            target = target_phase if isinstance(target_phase, ResourceOperationPhase) else ResourceOperationPhase(target_phase)
        except (ValueError, TypeError) as exc:
            raise ServiceStateStoreError("Resource operation phase is not registered.") from exc
        if target not in _ALLOWED_OPERATION_TRANSITIONS[expected]:
            raise ServiceStateStoreError(f"Forbidden resource operation transition: {expected.value} -> {target.value}.")
        if result_code is not None and (not isinstance(result_code, str) or result_code not in ERROR_CODES):
            raise ServiceStateStoreError("Resource operation result_code is not registered.")
        timestamp = _validate_timestamp(now_utc or _utc_now())
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM resource_operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            if row is None:
                raise ServiceStateStoreError("Resource operation was not found.")
            if row["phase"] != expected.value:
                raise ConcurrentStateChange("Resource operation phase changed before update.")
            connection.execute(
                """UPDATE resource_operations SET phase=?, attempt_count=attempt_count+1,
                   updated_at_utc=?, result_code=?
                   WHERE operation_id=? AND phase=?""",
                (target.value, timestamp, result_code, operation_id, expected.value),
            )
            updated = connection.execute(
                "SELECT * FROM resource_operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            return _operation_from_row(updated)

    def list_legacy_resource_operations(self, run_id: str) -> tuple[LegacyResourceOperationRecord, ...]:
        """Read rows from the legacy v2 resource_operations journal only."""
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM resource_operations WHERE run_id=? ORDER BY created_at_utc, operation_id",
                (run_id,),
            ).fetchall()
            return tuple(_operation_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise ServiceStateStoreError("Could not read legacy resource operation journal.") from exc
        finally:
            connection.close()

    def list_resource_operations(self, run_id: str) -> tuple[ResourceOperationRecord, ...]:
        """Deprecated compatibility wrapper for the legacy v2 journal."""
        return self.list_legacy_resource_operations(run_id)

    def list_legacy_recovery_candidates(self) -> tuple[RunRecord, ...]:
        """Enumerate runs requiring review under the legacy v2 journal model."""
        connection = self._connect()
        try:
            rows = connection.execute(
                """SELECT r.* FROM runs r
                   WHERE r.recovery_required = 1 OR EXISTS (
                       SELECT 1 FROM resource_operations o
                       WHERE o.run_id=r.run_id AND o.phase != ?
                   )
                   ORDER BY r.created_at_utc, r.run_id""",
                (ResourceOperationPhase.RELEASED_CONFIRMED.value,),
            ).fetchall()
            return tuple(_run_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise ServiceStateStoreError("Could not enumerate legacy recovery candidates.") from exc
        finally:
            connection.close()

    def list_recovery_candidates(self) -> tuple[RunRecord, ...]:
        """Deprecated compatibility wrapper for legacy v2 recovery candidates."""
        return self.list_legacy_recovery_candidates()

    def transition_history(self, run_id: str) -> tuple[dict[str, Any], ...]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """SELECT from_state, to_state, from_version, to_version,
                          reason, timestamp_utc, failure_code
                   FROM transition_journal WHERE run_id=? ORDER BY journal_id""",
                (run_id,),
            ).fetchall()
            return tuple(dict(row) for row in rows)
        except sqlite3.Error as exc:
            raise ServiceStateStoreError("Could not read transition journal.") from exc
        finally:
            connection.close()


def _operation_from_row(row: sqlite3.Row) -> ResourceOperationRecord:
    return ResourceOperationRecord(
        operation_id=row["operation_id"],
        run_id=row["run_id"],
        kind=ResourceOperationKind(row["kind"]),
        resource_key=row["resource_key"],
        phase=ResourceOperationPhase(row["phase"]),
        attempt_count=row["attempt_count"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
        result_code=row["result_code"],
        resource_type=row["resource_type"],
        correlation_id=row["correlation_id"],
    )


class _Transaction:
    def __init__(self, store: SQLiteServiceStateStore):
        self._store = store
        self._connection: sqlite3.Connection | None = None

    def __enter__(self) -> sqlite3.Connection:
        self._connection = self._store._connect()
        try:
            self._connection.execute("BEGIN IMMEDIATE")
            return self._connection
        except sqlite3.Error as exc:
            self._connection.close()
            raise ServiceStateStoreError("Could not begin an atomic state-store transaction.") from exc

    def __exit__(self, exc_type, exc, traceback) -> bool:
        assert self._connection is not None
        try:
            if exc_type is None:
                self._connection.commit()
            else:
                self._connection.rollback()
                if isinstance(exc, sqlite3.Error):
                    raise ServiceStateStoreError("SQLite state-store operation failed and was rolled back.") from exc
        except sqlite3.Error as commit_error:
            try:
                self._connection.rollback()
            except sqlite3.Error:
                pass
            raise ServiceStateStoreError("Atomic state-store transaction failed.") from commit_error
        finally:
            self._connection.close()
        return False


def plan_restart_recovery(
    run_state: RunState | str,
    resource_operations: Sequence[ResourceOperationRecord | tuple[str, ResourceOperationPhase | str]],
    observations: Mapping[str, NativeObservation | str],
) -> RecoveryPlan:
    """Classify injected observations keyed by opaque resource key.

    This pure function never authorizes deletion, release, or process control.
    """
    try:
        state = run_state if isinstance(run_state, RunState) else RunState(run_state)
        normalized: list[tuple[str, ResourceOperationPhase]] = []
        for item in resource_operations:
            if isinstance(item, ResourceOperationRecord):
                key, phase = item.resource_key, item.phase
            else:
                key, phase_value = item
                phase = (
                    phase_value if isinstance(phase_value, ResourceOperationPhase)
                    else ResourceOperationPhase(phase_value)
                )
            normalized.append((_validate_opaque_ref(key, "resource_key"), phase))
        observed = {
            _validate_opaque_ref(key, "resource_key"):
            (value if isinstance(value, NativeObservation) else NativeObservation(value))
            for key, value in observations.items()
        }
    except (ValueError, TypeError) as exc:
        raise ServiceStateStoreError("Recovery input contains an unregistered state or observation.") from exc

    pending = [
        (key, phase) for key, phase in normalized
        if phase is not ResourceOperationPhase.RELEASED_CONFIRMED
    ]
    if state in {RunState.RELEASED, RunState.FAILED} and not pending:
        return RecoveryPlan(RecoveryDecision.NO_PENDING_JOURNAL_WORK, ())
    if state is not RunState.RELEASED and not pending:
        return RecoveryPlan(
            RecoveryDecision.QUARANTINE,
            ("run is nonterminal but has no pending resource-operation evidence",),
        )
    reasons: list[str] = []
    decisions: list[RecoveryDecision] = []
    for key, _phase in pending:
        observation = observed.get(key)
        if observation is None:
            decisions.append(RecoveryDecision.QUARANTINE)
            reasons.append(f"{key}: no authoritative observation")
        elif observation in {NativeObservation.AMBIGUOUS, NativeObservation.STORE_CONFLICT}:
            decisions.append(RecoveryDecision.QUARANTINE)
            reasons.append(f"{key}: ownership or store conflict is unresolved")
        elif observation is NativeObservation.OWNED_ACTIVE:
            decisions.append(RecoveryDecision.PRESERVE_ACTIVE)
            reasons.append(f"{key}: owned resource is active")
        elif observation is NativeObservation.OWNED_INACTIVE:
            decisions.append(RecoveryDecision.PRESERVE_FOR_CLEANUP)
            reasons.append(f"{key}: owned resource is inactive but not released")
        elif observation is NativeObservation.ABSENT_CONFIRMED:
            decisions.append(RecoveryDecision.REQUIRES_RECONCILIATION)
            reasons.append(f"{key}: absence requires dependent-resource reconciliation")

    priority = (
        RecoveryDecision.QUARANTINE,
        RecoveryDecision.PRESERVE_ACTIVE,
        RecoveryDecision.PRESERVE_FOR_CLEANUP,
        RecoveryDecision.REQUIRES_RECONCILIATION,
    )
    decision = next(candidate for candidate in priority if candidate in decisions)
    return RecoveryPlan(decision, tuple(reasons))

__all__ = [
    "ConcurrentStateChange", "IdempotencyConflict", "NativeObservation",
    "RecoveryDecision", "RecoveryPlan", "ResourceOperationKind",
    "ResourceOperationPhase", "ResourceOperationRecord", "RunRecord",
    "SQLiteServiceStateStore", "ServiceStateStoreError",
    "ServiceStateStoreSchemaError", "TransitionReason",
    "plan_restart_recovery", "resource_type_value_for_kind",
]
