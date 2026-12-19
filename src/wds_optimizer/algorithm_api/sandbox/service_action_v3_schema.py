"""Isolated SQLite schema-v3 harness for action-journal development.

This module creates a NEW, explicitly supplied database for schema-v3 tests.
It is intentionally not imported by SQLiteServiceStateStore and does not
migrate, attach to, or modify the active schema-v2 Service database.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path


ACTION_SCHEMA_VERSION = 3


class ActionSchemaV3Error(RuntimeError):
    """The isolated schema-v3 database could not be safely initialized."""


class SQLiteActionSchemaV3:
    """Create and verify an isolated schema-v3 database; no action APIs yet."""

    def __init__(self, database_path: str | Path, *, busy_timeout_ms: int = 5000):
        if isinstance(database_path, Path):
            path = database_path
        elif isinstance(database_path, str) and database_path.strip():
            path = Path(database_path)
        else:
            raise ValueError("An explicit non-empty database path is required.")
        if str(path) == ":memory:":
            raise ValueError("A file-backed database path is required.")
        if type(busy_timeout_ms) is not int or not 1 <= busy_timeout_ms <= 30_000:
            raise ValueError("busy_timeout_ms must be between 1 and 30000.")
        if path.exists() and path.is_dir():
            raise ValueError("database_path must identify a file, not a directory.")
        if not path.parent.exists():
            raise ValueError("database parent directory must already exist.")
        self._path = path
        self._busy_timeout_ms = busy_timeout_ms
        self._initialize()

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

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = DELETE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == ACTION_SCHEMA_VERSION:
                self._verify(connection)
                return
            if version != 0:
                raise ActionSchemaV3Error(
                    "Refusing to initialize or migrate a database with another schema version."
                )
            existing = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if existing:
                raise ActionSchemaV3Error(
                    "Refusing to initialize schema v3 over a non-empty database."
                )
            self._create_schema(connection)
            self._verify(connection)
        except ActionSchemaV3Error:
            raise
        except sqlite3.Error as exc:
            raise ActionSchemaV3Error("Could not initialize or verify isolated schema v3.") from exc
        finally:
            connection.close()

    @staticmethod
    def _create_schema(connection: sqlite3.Connection) -> None:
        ddl = """
        BEGIN IMMEDIATE;
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            recovery_required INTEGER NOT NULL CHECK (recovery_required IN (0, 1))
        );
        CREATE TABLE legacy_resource_operations_v2 (
            operation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            resource_key TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            correlation_id TEXT NOT NULL,
            phase TEXT NOT NULL,
            attempt_count INTEGER NOT NULL,
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            result_code TEXT,
            FOREIGN KEY (run_id) REFERENCES runs(run_id)
        );
        CREATE TABLE legacy_operation_quarantine (
            operation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            reason_code TEXT NOT NULL CHECK (reason_code = 'UNSEQUENCED_V2_HISTORY'),
            disposition TEXT NOT NULL CHECK (disposition IN ('UNRESOLVED', 'RECONCILED')),
            created_at_utc TEXT NOT NULL,
            FOREIGN KEY (operation_id) REFERENCES legacy_resource_operations_v2(operation_id),
            FOREIGN KEY (run_id) REFERENCES runs(run_id)
        );
        CREATE TABLE legacy_quarantine_obligations (
            obligation_id TEXT PRIMARY KEY,
            operation_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            obligation_kind TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_key TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            blocks_lifecycle INTEGER NOT NULL CHECK (blocks_lifecycle IN (0, 1)),
            resolution_scope TEXT NOT NULL,
            allowed_evidence_classes_json TEXT NOT NULL,
            UNIQUE (operation_id, run_id, obligation_kind),
            UNIQUE (obligation_id, operation_id, run_id),
            FOREIGN KEY (operation_id)
                REFERENCES legacy_operation_quarantine(operation_id)
        );
        CREATE TABLE legacy_quarantine_reconciliation_events (
            decision_id TEXT PRIMARY KEY,
            obligation_id TEXT NOT NULL,
            operation_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            event_kind TEXT NOT NULL CHECK (event_kind IN ('RECONCILED', 'REOPENED')),
            revision INTEGER NOT NULL CHECK (revision >= 1),
            prior_decision_id TEXT,
            actor_ref TEXT NOT NULL,
            authorization_decision_ref TEXT NOT NULL,
            rationale TEXT NOT NULL,
            evidence_ref TEXT,
            evidence_sha256 TEXT,
            evidence_class TEXT,
            created_at_utc TEXT NOT NULL,
            decision_digest TEXT NOT NULL,
            UNIQUE (decision_id, obligation_id),
            UNIQUE (obligation_id, revision),
            FOREIGN KEY (obligation_id, operation_id, run_id)
                REFERENCES legacy_quarantine_obligations(
                    obligation_id, operation_id, run_id
                ),
            FOREIGN KEY (prior_decision_id, obligation_id)
                REFERENCES legacy_quarantine_reconciliation_events(
                    decision_id, obligation_id
                )
        );
        CREATE INDEX idx_legacy_quarantine_obligations_operation
            ON legacy_quarantine_obligations(operation_id, run_id, blocks_lifecycle);
        CREATE INDEX idx_legacy_quarantine_events_chain
            ON legacy_quarantine_reconciliation_events(obligation_id, revision);
        CREATE TRIGGER legacy_quarantine_obligations_no_insert
            BEFORE INSERT ON legacy_quarantine_obligations
            BEGIN SELECT RAISE(ABORT, 'legacy quarantine obligations are immutable'); END;
        CREATE TRIGGER legacy_quarantine_obligations_no_update
            BEFORE UPDATE ON legacy_quarantine_obligations
            BEGIN SELECT RAISE(ABORT, 'legacy quarantine obligations are immutable'); END;
        CREATE TRIGGER legacy_quarantine_obligations_no_delete
            BEFORE DELETE ON legacy_quarantine_obligations
            BEGIN SELECT RAISE(ABORT, 'legacy quarantine obligations are immutable'); END;
        CREATE TRIGGER legacy_quarantine_events_no_update
            BEFORE UPDATE ON legacy_quarantine_reconciliation_events
            BEGIN SELECT RAISE(ABORT, 'legacy reconciliation events are append-only'); END;
        CREATE TRIGGER legacy_quarantine_events_no_delete
            BEFORE DELETE ON legacy_quarantine_reconciliation_events
            BEGIN SELECT RAISE(ABORT, 'legacy reconciliation events are append-only'); END;
        CREATE TABLE action_attempts (
            journal_order INTEGER PRIMARY KEY AUTOINCREMENT,
            operation_id TEXT NOT NULL UNIQUE,
            run_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            phase TEXT NOT NULL,
            phase_version INTEGER NOT NULL CHECK (phase_version >= 0),
            correlation_id TEXT NOT NULL,
            semantic_digest TEXT NOT NULL CHECK (length(semantic_digest) = 64),
            semantic_payload TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            result_code TEXT,
            FOREIGN KEY (run_id) REFERENCES runs(run_id)
        );
        CREATE TABLE resource_incarnations (
            resource_key TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            created_by_operation_id TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            UNIQUE (run_id, resource_key),
            UNIQUE (run_id, resource_key, resource_type),
            FOREIGN KEY (run_id) REFERENCES runs(run_id),
            FOREIGN KEY (created_by_operation_id)
                REFERENCES action_attempts(operation_id)
                DEFERRABLE INITIALLY DEFERRED
        );
        CREATE TABLE resource_sequence_counters (
            run_id TEXT NOT NULL,
            resource_key TEXT NOT NULL,
            last_sequence INTEGER NOT NULL CHECK (last_sequence >= 1),
            PRIMARY KEY (run_id, resource_key),
            FOREIGN KEY (run_id, resource_key)
                REFERENCES resource_incarnations(run_id, resource_key)
        );
        CREATE TABLE action_attempt_endpoints (
            operation_id TEXT NOT NULL,
            endpoint_role TEXT NOT NULL CHECK (endpoint_role IN ('PRIMARY', 'RELATED')),
            endpoint_ordinal INTEGER NOT NULL CHECK (endpoint_ordinal >= 0),
            run_id TEXT NOT NULL,
            resource_key TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_sequence INTEGER NOT NULL CHECK (resource_sequence >= 1),
            PRIMARY KEY (operation_id, endpoint_role, endpoint_ordinal),
            UNIQUE (run_id, resource_key, resource_sequence),
            FOREIGN KEY (operation_id) REFERENCES action_attempts(operation_id),
            FOREIGN KEY (run_id, resource_key, resource_type)
                REFERENCES resource_incarnations(run_id, resource_key, resource_type)
        );
        CREATE TABLE action_attempt_transitions (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            operation_id TEXT NOT NULL,
            from_phase TEXT,
            to_phase TEXT NOT NULL,
            phase_version INTEGER NOT NULL CHECK (phase_version >= 0),
            timestamp_utc TEXT NOT NULL,
            result_code TEXT,
            UNIQUE (operation_id, phase_version),
            FOREIGN KEY (operation_id) REFERENCES action_attempts(operation_id)
        );
        CREATE TABLE action_attempt_prerequisites (
            operation_id TEXT NOT NULL,
            prerequisite_operation_id TEXT NOT NULL,
            PRIMARY KEY (operation_id, prerequisite_operation_id),
            CHECK (operation_id != prerequisite_operation_id),
            FOREIGN KEY (operation_id) REFERENCES action_attempts(operation_id),
            FOREIGN KEY (prerequisite_operation_id) REFERENCES action_attempts(operation_id)
        );
        CREATE INDEX idx_action_attempts_run_order
            ON action_attempts(run_id, journal_order);
        CREATE INDEX idx_action_endpoints_resource
            ON action_attempt_endpoints(run_id, resource_key, resource_sequence);
        CREATE INDEX idx_legacy_quarantine_run
            ON legacy_operation_quarantine(run_id, disposition);
        CREATE TRIGGER action_transitions_no_update
            BEFORE UPDATE ON action_attempt_transitions
            BEGIN SELECT RAISE(ABORT, 'action transition journal is append-only'); END;
        CREATE TRIGGER action_transitions_no_delete
            BEFORE DELETE ON action_attempt_transitions
            BEGIN SELECT RAISE(ABORT, 'action transition journal is append-only'); END;
        CREATE TRIGGER legacy_archive_no_update
            BEFORE UPDATE ON legacy_resource_operations_v2
            BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END;
        CREATE TRIGGER legacy_archive_no_delete
            BEFORE DELETE ON legacy_resource_operations_v2
            BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END;
        PRAGMA user_version = 3;
        COMMIT;
        """
        try:
            connection.executescript(ddl)
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise

    @staticmethod
    def _verify(connection: sqlite3.Connection) -> None:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != ACTION_SCHEMA_VERSION:
            raise ActionSchemaV3Error("Isolated action schema version is inconsistent.")
        required = {
            "runs",
            "legacy_resource_operations_v2",
            "legacy_operation_quarantine",
            "legacy_quarantine_obligations",
            "legacy_quarantine_reconciliation_events",
            "action_attempts",
            "resource_incarnations",
            "resource_sequence_counters",
            "action_attempt_endpoints",
            "action_attempt_transitions",
            "action_attempt_prerequisites",
        }
        actual = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            if not row["name"].startswith("sqlite_")
        }
        if not required.issubset(actual):
            raise ActionSchemaV3Error("Isolated action schema is missing required tables.")
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ActionSchemaV3Error("Isolated action schema failed SQLite quick_check.")
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise ActionSchemaV3Error("Isolated action schema has foreign-key violations.")


__all__ = ["ACTION_SCHEMA_VERSION", "ActionSchemaV3Error", "SQLiteActionSchemaV3"]
