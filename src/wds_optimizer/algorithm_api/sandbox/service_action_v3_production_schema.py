"""Full-Service schema-v3 contract fixture.

This module creates a NEW test database with the complete Service v2 table
contract preserved alongside the normalized v3 action journal. It is a schema
contract fixture only: it does not migrate, attach to, or modify an existing
Service database and is not imported by SQLiteServiceStateStore.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path


PRODUCTION_ACTION_SCHEMA_VERSION = 3

_SERVICE_TABLE_COLUMNS = {
    "runs": (
        "run_id", "owner_ref", "requested_profile", "plugin_snapshot_sha256",
        "state", "failure_code", "state_version", "created_at_utc",
        "updated_at_utc", "expires_at_utc", "recovery_required",
    ),
    "idempotency": (
        "idempotency_key", "request_digest", "owner_ref", "run_id",
        "created_at_utc",
    ),
    "transition_journal": (
        "journal_id", "run_id", "from_state", "to_state", "from_version",
        "to_version", "reason", "timestamp_utc", "failure_code",
    ),
    "store_metadata": ("singleton_id", "service_instance_id", "created_at_utc"),
    "legacy_resource_operations_v2": (
        "operation_id", "run_id", "kind", "resource_key", "resource_type",
        "correlation_id", "phase", "attempt_count", "created_at_utc",
        "updated_at_utc", "result_code",
    ),
}
_ACTION_TABLE_COLUMNS = {
    "legacy_operation_quarantine": (
        "operation_id", "run_id", "reason_code", "disposition", "created_at_utc",
    ),
    "legacy_quarantine_obligations": (
        "obligation_id", "operation_id", "run_id", "obligation_kind",
        "resource_type", "resource_key", "policy_version", "blocks_lifecycle",
        "resolution_scope", "allowed_evidence_classes_json",
    ),
    "legacy_quarantine_reconciliation_events": (
        "decision_id", "obligation_id", "operation_id", "run_id", "event_kind",
        "revision", "prior_decision_id", "actor_ref", "authorization_decision_ref",
        "rationale", "evidence_ref", "evidence_sha256", "evidence_class",
        "created_at_utc", "decision_digest",
    ),
    "action_attempts": (
        "journal_order", "operation_id", "run_id", "kind", "phase",
        "phase_version", "correlation_id", "semantic_digest", "semantic_payload",
        "created_at_utc", "updated_at_utc", "result_code",
    ),
    "resource_incarnations": (
        "resource_key", "run_id", "resource_type", "created_by_operation_id",
        "created_at_utc",
    ),
    "resource_sequence_counters": ("run_id", "resource_key", "last_sequence"),
    "action_attempt_endpoints": (
        "operation_id", "endpoint_role", "endpoint_ordinal", "run_id",
        "resource_key", "resource_type", "resource_sequence",
    ),
    "action_attempt_transitions": (
        "event_id", "operation_id", "from_phase", "to_phase", "phase_version",
        "timestamp_utc", "result_code",
    ),
    "action_attempt_prerequisites": ("operation_id", "prerequisite_operation_id"),
}


class ProductionActionSchemaV3Error(RuntimeError):
    """The full-Service schema-v3 contract fixture is invalid or unsupported."""


class SQLiteProductionActionSchemaV3:
    """Create and verify a fresh full-Service v3 schema fixture; never migrate."""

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
            str(self._path), timeout=self._busy_timeout_ms / 1000,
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
            if version == PRODUCTION_ACTION_SCHEMA_VERSION:
                self._verify(connection)
                return
            if version != 0:
                raise ProductionActionSchemaV3Error(
                    "Refusing to initialize a database with another schema version."
                )
            existing = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if existing:
                raise ProductionActionSchemaV3Error(
                    "Refusing to initialize over a non-empty database."
                )
            self._create(connection)
            self._verify(connection)
        except ProductionActionSchemaV3Error:
            raise
        except sqlite3.Error as exc:
            raise ProductionActionSchemaV3Error(
                "Could not initialize or verify the full-Service schema-v3 fixture."
            ) from exc
        finally:
            connection.close()

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ddl = """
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
        CREATE TABLE legacy_resource_operations_v2 (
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
        CREATE TABLE legacy_operation_quarantine (
            operation_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            reason_code TEXT NOT NULL CHECK (reason_code = 'UNSEQUENCED_V2_HISTORY'),
            disposition TEXT NOT NULL CHECK (disposition = 'UNRESOLVED'),
            created_at_utc TEXT NOT NULL,
            FOREIGN KEY (operation_id, run_id)
                REFERENCES legacy_resource_operations_v2(operation_id, run_id),
            UNIQUE (operation_id, run_id)
        );
        CREATE TABLE legacy_quarantine_obligations (
            obligation_id TEXT PRIMARY KEY,
            operation_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            obligation_kind TEXT NOT NULL CHECK (obligation_kind IN (
                'HISTORICAL_INTERPRETATION', 'RESOURCE_IDENTITY',
                'CURRENT_RESOURCE_STATE', 'CLEANUP_OR_ABSENCE',
                'POLICY_EFFECTIVENESS', 'AUTHORIZATION_EFFECTIVENESS'
            )),
            resource_type TEXT NOT NULL CHECK (resource_type IN (
                'WORKER_PROCESS', 'JOB_OBJECT', 'IPC_ENDPOINT',
                'APPCONTAINER_PROFILE', 'WORKSPACE', 'STORAGE_POLICY',
                'SERVICE_IDENTITY'
            )),
            resource_key TEXT NOT NULL CHECK (length(resource_key) BETWEEN 1 AND 1024),
            policy_version TEXT NOT NULL CHECK (
                policy_version = 'LEGACY_QUARANTINE_OBLIGATIONS_V1'
            ),
            blocks_lifecycle INTEGER NOT NULL CHECK (blocks_lifecycle IN (0, 1)),
            resolution_scope TEXT NOT NULL CHECK (length(resolution_scope) BETWEEN 1 AND 64),
            allowed_evidence_classes_json TEXT NOT NULL CHECK (
                length(allowed_evidence_classes_json) BETWEEN 2 AND 1024
            ),
            UNIQUE (operation_id, run_id, obligation_kind),
            UNIQUE (obligation_id, operation_id, run_id),
            FOREIGN KEY (operation_id, run_id)
                REFERENCES legacy_operation_quarantine(operation_id, run_id)
        );
        CREATE TABLE legacy_quarantine_reconciliation_events (
            decision_id TEXT PRIMARY KEY,
            obligation_id TEXT NOT NULL,
            operation_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            event_kind TEXT NOT NULL CHECK (event_kind IN ('RECONCILED', 'REOPENED')),
            revision INTEGER NOT NULL CHECK (revision >= 1),
            prior_decision_id TEXT,
            actor_ref TEXT NOT NULL CHECK (length(trim(actor_ref)) BETWEEN 1 AND 128),
            authorization_decision_ref TEXT NOT NULL CHECK (
                length(trim(authorization_decision_ref)) BETWEEN 1 AND 128
            ),
            rationale TEXT NOT NULL CHECK (length(trim(rationale)) BETWEEN 1 AND 2048),
            evidence_ref TEXT,
            evidence_sha256 TEXT CHECK (
                evidence_sha256 IS NULL OR (
                    length(evidence_sha256) = 64
                    AND evidence_sha256 NOT GLOB '*[^0-9a-f]*'
                )
            ),
            evidence_class TEXT CHECK (
                evidence_class IS NULL OR length(trim(evidence_class)) BETWEEN 1 AND 128
            ),
            created_at_utc TEXT NOT NULL,
            decision_digest TEXT NOT NULL CHECK (
                length(decision_digest) = 64
                AND decision_digest NOT GLOB '*[^0-9a-f]*'
            ),
            CHECK ((evidence_ref IS NULL) = (evidence_sha256 IS NULL)),
            CHECK (
                event_kind != 'RECONCILED'
                OR (evidence_ref IS NOT NULL AND evidence_class IS NOT NULL)
            ),
            CHECK (
                event_kind != 'REOPENED'
                OR (evidence_ref IS NULL AND evidence_class IS NULL)
            ),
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
        CREATE TABLE action_attempts (
            journal_order INTEGER PRIMARY KEY AUTOINCREMENT,
            operation_id TEXT NOT NULL UNIQUE,
            run_id TEXT NOT NULL REFERENCES runs(run_id),
            kind TEXT NOT NULL,
            phase TEXT NOT NULL,
            phase_version INTEGER NOT NULL CHECK (phase_version >= 0),
            correlation_id TEXT NOT NULL,
            semantic_digest TEXT NOT NULL CHECK (length(semantic_digest) = 64),
            semantic_payload TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            result_code TEXT,
            UNIQUE (operation_id, run_id)
        );
        CREATE TABLE resource_incarnations (
            resource_key TEXT PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES runs(run_id),
            resource_type TEXT NOT NULL,
            created_by_operation_id TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            UNIQUE (run_id, resource_key),
            UNIQUE (run_id, resource_key, resource_type),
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
            FOREIGN KEY (operation_id, run_id)
                REFERENCES action_attempts(operation_id, run_id),
            FOREIGN KEY (run_id, resource_key, resource_type)
                REFERENCES resource_incarnations(run_id, resource_key, resource_type)
        );
        CREATE TABLE action_attempt_transitions (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            operation_id TEXT NOT NULL REFERENCES action_attempts(operation_id),
            from_phase TEXT,
            to_phase TEXT NOT NULL,
            phase_version INTEGER NOT NULL CHECK (phase_version >= 0),
            timestamp_utc TEXT NOT NULL,
            result_code TEXT,
            UNIQUE (operation_id, phase_version)
        );
        CREATE TABLE action_attempt_prerequisites (
            operation_id TEXT NOT NULL REFERENCES action_attempts(operation_id),
            prerequisite_operation_id TEXT NOT NULL REFERENCES action_attempts(operation_id),
            PRIMARY KEY (operation_id, prerequisite_operation_id),
            CHECK (operation_id != prerequisite_operation_id)
        );
        CREATE UNIQUE INDEX uq_legacy_operation_run
            ON legacy_resource_operations_v2(operation_id, run_id);
        CREATE INDEX idx_runs_recovery ON runs(state, recovery_required);
        CREATE INDEX idx_legacy_resource_ops_run
            ON legacy_resource_operations_v2(run_id, phase);
        CREATE INDEX idx_action_attempts_run_order
            ON action_attempts(run_id, journal_order);
        CREATE INDEX idx_action_endpoints_resource
            ON action_attempt_endpoints(run_id, resource_key, resource_sequence);
        CREATE INDEX idx_legacy_quarantine_run
            ON legacy_operation_quarantine(run_id, disposition);
        CREATE INDEX idx_legacy_quarantine_obligations_operation
            ON legacy_quarantine_obligations(operation_id, run_id, blocks_lifecycle);
        CREATE INDEX idx_legacy_quarantine_events_chain
            ON legacy_quarantine_reconciliation_events(obligation_id, revision);
        CREATE TRIGGER action_transitions_no_update
            BEFORE UPDATE ON action_attempt_transitions
            BEGIN SELECT RAISE(ABORT, 'action transition journal is append-only'); END;
        CREATE TRIGGER action_transitions_no_delete
            BEFORE DELETE ON action_attempt_transitions
            BEGIN SELECT RAISE(ABORT, 'action transition journal is append-only'); END;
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
        CREATE TRIGGER legacy_quarantine_no_update
            BEFORE UPDATE ON legacy_operation_quarantine
            BEGIN SELECT RAISE(ABORT, 'legacy quarantine seed is immutable'); END;
        CREATE TRIGGER legacy_quarantine_no_delete
            BEFORE DELETE ON legacy_operation_quarantine
            BEGIN SELECT RAISE(ABORT, 'legacy quarantine seed is immutable'); END;
        CREATE TRIGGER legacy_quarantine_event_chain_insert
            BEFORE INSERT ON legacy_quarantine_reconciliation_events
            BEGIN
                SELECT CASE
                    WHEN EXISTS (
                        SELECT 1
                        FROM legacy_quarantine_reconciliation_events
                        WHERE decision_id = NEW.decision_id
                           OR (
                               obligation_id = NEW.obligation_id
                               AND revision = NEW.revision
                           )
                    )
                    THEN RAISE(ABORT, 'legacy reconciliation event identity already exists')
                END;
                SELECT CASE
                    WHEN NEW.revision != COALESCE((
                        SELECT MAX(revision) + 1
                        FROM legacy_quarantine_reconciliation_events
                        WHERE obligation_id = NEW.obligation_id
                    ), 1)
                    THEN RAISE(ABORT, 'legacy reconciliation revision is not contiguous')
                END;
                SELECT CASE
                    WHEN NEW.prior_decision_id IS NOT (
                        SELECT decision_id
                        FROM legacy_quarantine_reconciliation_events
                        WHERE obligation_id = NEW.obligation_id
                        ORDER BY revision DESC LIMIT 1
                    )
                    THEN RAISE(ABORT, 'legacy reconciliation predecessor is not the chain head')
                END;
                SELECT CASE
                    WHEN NEW.revision = 1 AND NEW.event_kind != 'RECONCILED'
                    THEN RAISE(ABORT, 'legacy reconciliation chain must begin with RECONCILED')
                END;
                SELECT CASE
                    WHEN NEW.revision > 1 AND NEW.event_kind = (
                        SELECT event_kind
                        FROM legacy_quarantine_reconciliation_events
                        WHERE obligation_id = NEW.obligation_id
                        ORDER BY revision DESC LIMIT 1
                    )
                    THEN RAISE(ABORT, 'legacy reconciliation event kinds must alternate')
                END;
            END;
        CREATE TRIGGER legacy_archive_no_insert
            BEFORE INSERT ON legacy_resource_operations_v2
            BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END;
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
        if version != PRODUCTION_ACTION_SCHEMA_VERSION:
            raise ProductionActionSchemaV3Error("Production schema-v3 marker is inconsistent.")
        actual_tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ) if not row["name"].startswith("sqlite_")
        }
        expected_tables = set(_SERVICE_TABLE_COLUMNS) | set(_ACTION_TABLE_COLUMNS)
        if actual_tables != expected_tables:
            raise ProductionActionSchemaV3Error(
                "Full-Service schema-v3 table inventory is incomplete or unexpected."
            )
        for table, expected_columns in {**_SERVICE_TABLE_COLUMNS, **_ACTION_TABLE_COLUMNS}.items():
            actual_columns = tuple(
                row["name"] for row in connection.execute(f"PRAGMA table_info({table})")
            )
            if actual_columns != expected_columns:
                raise ProductionActionSchemaV3Error(
                    f"Full-Service schema-v3 columns are incompatible for {table}."
                )
        required_indexes = {
            "idx_runs_recovery", "idx_legacy_resource_ops_run",
            "idx_action_attempts_run_order", "idx_action_endpoints_resource",
            "idx_legacy_quarantine_run", "uq_legacy_operation_run",
            "idx_legacy_quarantine_obligations_operation",
            "idx_legacy_quarantine_events_chain",
        }
        actual_indexes = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ) if not row["name"].startswith("sqlite_autoindex_")
        }
        if actual_indexes != required_indexes:
            raise ProductionActionSchemaV3Error("Full-Service schema-v3 indexes are incomplete.")
        expected_index_columns = {
            "uq_legacy_operation_run": ("legacy_resource_operations_v2", ("operation_id", "run_id"), True),
            "idx_runs_recovery": ("runs", ("state", "recovery_required"), False),
            "idx_legacy_resource_ops_run": ("legacy_resource_operations_v2", ("run_id", "phase"), False),
            "idx_action_attempts_run_order": ("action_attempts", ("run_id", "journal_order"), False),
            "idx_action_endpoints_resource": ("action_attempt_endpoints", ("run_id", "resource_key", "resource_sequence"), False),
            "idx_legacy_quarantine_run": ("legacy_operation_quarantine", ("run_id", "disposition"), False),
            "idx_legacy_quarantine_obligations_operation": (
                "legacy_quarantine_obligations",
                ("operation_id", "run_id", "blocks_lifecycle"), False,
            ),
            "idx_legacy_quarantine_events_chain": (
                "legacy_quarantine_reconciliation_events", ("obligation_id", "revision"), False,
            ),
        }
        for index_name, (table, columns, unique) in expected_index_columns.items():
            index_rows = connection.execute(f"PRAGMA index_list({table})").fetchall()
            index_row = next((row for row in index_rows if row["name"] == index_name), None)
            actual_columns = tuple(
                row["name"] for row in connection.execute(f"PRAGMA index_info({index_name})")
            )
            if index_row is None or bool(index_row["unique"]) is not unique or actual_columns != columns:
                raise ProductionActionSchemaV3Error(
                    f"Full-Service schema-v3 index contract is invalid for {index_name}."
                )
        required_check_fragments = {
            "runs": ("CHECK(REQUESTED_PROFILE='STANDARD-V1')", "CHECK(STATE_VERSION>=0)", "CHECK(RECOVERY_REQUIREDIN(0,1))"),
            "store_metadata": ("CHECK(SINGLETON_ID=1)",),
            "legacy_resource_operations_v2": (
                "CHECK(RESOURCE_TYPEIN(", "CHECK(LENGTH(CORRELATION_ID)BETWEEN1AND128)",
                "CHECK(ATTEMPT_COUNT>=1)",
            ),
            "legacy_operation_quarantine": (
                "CHECK(REASON_CODE='UNSEQUENCED_V2_HISTORY')",
                "CHECK(DISPOSITION='UNRESOLVED')",
            ),
            "legacy_quarantine_obligations": (
                "CHECK(OBLIGATION_KINDIN(",
                "CHECK(BLOCKS_LIFECYCLEIN(0,1))",
                "CHECK(POLICY_VERSION='LEGACY_QUARANTINE_OBLIGATIONS_V1')",
            ),
            "legacy_quarantine_reconciliation_events": (
                "CHECK(EVENT_KINDIN('RECONCILED','REOPENED'))",
                "CHECK(REVISION>=1)",
                "CHECK(LENGTH(TRIM(RATIONALE))BETWEEN1AND2048)",
            ),
            "action_attempts": ("CHECK(PHASE_VERSION>=0)", "CHECK(LENGTH(SEMANTIC_DIGEST)=64)"),
            "resource_sequence_counters": ("CHECK(LAST_SEQUENCE>=1)",),
            "action_attempt_endpoints": (
                "CHECK(ENDPOINT_ROLEIN('PRIMARY','RELATED'))",
                "CHECK(ENDPOINT_ORDINAL>=0)", "CHECK(RESOURCE_SEQUENCE>=1)",
            ),
            "action_attempt_transitions": ("CHECK(PHASE_VERSION>=0)",),
            "action_attempt_prerequisites": ("CHECK(OPERATION_ID!=PREREQUISITE_OPERATION_ID)",),
        }
        for table, fragments in required_check_fragments.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            normalized_sql = "".join(row["sql"].upper().split()) if row else ""
            if any(fragment not in normalized_sql for fragment in fragments):
                raise ProductionActionSchemaV3Error(
                    f"Full-Service schema-v3 constraint contract is invalid for {table}."
                )
        expected_foreign_keys = {
            "idempotency": (("runs", (("run_id", "run_id"),), "NO ACTION", "NO ACTION", "NONE"),),
            "transition_journal": (("runs", (("run_id", "run_id"),), "NO ACTION", "NO ACTION", "NONE"),),
            "legacy_resource_operations_v2": (("runs", (("run_id", "run_id"),), "NO ACTION", "NO ACTION", "NONE"),),
            "legacy_operation_quarantine": (("legacy_resource_operations_v2", (("operation_id", "operation_id"), ("run_id", "run_id")), "NO ACTION", "NO ACTION", "NONE"),),
            "legacy_quarantine_obligations": (
                ("legacy_operation_quarantine", (("operation_id", "operation_id"), ("run_id", "run_id")), "NO ACTION", "NO ACTION", "NONE"),
            ),
            "legacy_quarantine_reconciliation_events": (
                ("legacy_quarantine_obligations", (("obligation_id", "obligation_id"), ("operation_id", "operation_id"), ("run_id", "run_id")), "NO ACTION", "NO ACTION", "NONE"),
                ("legacy_quarantine_reconciliation_events", (("prior_decision_id", "decision_id"), ("obligation_id", "obligation_id")), "NO ACTION", "NO ACTION", "NONE"),
            ),
            "action_attempts": (("runs", (("run_id", "run_id"),), "NO ACTION", "NO ACTION", "NONE"),),
            "resource_incarnations": (
                ("runs", (("run_id", "run_id"),), "NO ACTION", "NO ACTION", "NONE"),
                ("action_attempts", (("created_by_operation_id", "operation_id"),), "NO ACTION", "NO ACTION", "NONE"),
            ),
            "resource_sequence_counters": (("resource_incarnations", (("run_id", "run_id"), ("resource_key", "resource_key")), "NO ACTION", "NO ACTION", "NONE"),),
            "action_attempt_endpoints": (
                ("action_attempts", (("operation_id", "operation_id"), ("run_id", "run_id")), "NO ACTION", "NO ACTION", "NONE"),
                ("resource_incarnations", (("run_id", "run_id"), ("resource_key", "resource_key"), ("resource_type", "resource_type")), "NO ACTION", "NO ACTION", "NONE"),
            ),
            "action_attempt_transitions": (("action_attempts", (("operation_id", "operation_id"),), "NO ACTION", "NO ACTION", "NONE"),),
            "action_attempt_prerequisites": (
                ("action_attempts", (("operation_id", "operation_id"),), "NO ACTION", "NO ACTION", "NONE"),
                ("action_attempts", (("prerequisite_operation_id", "operation_id"),), "NO ACTION", "NO ACTION", "NONE"),
            ),
        }
        for table in set(expected_tables):
            rows = connection.execute(f"PRAGMA foreign_key_list({table})").fetchall()
            grouped = {}
            for row in rows:
                grouped.setdefault(row["id"], []).append(row)
            actual = tuple(sorted((
                (
                    group[0]["table"],
                    tuple((item["from"], item["to"]) for item in sorted(group, key=lambda item: item["seq"])),
                    group[0]["on_update"], group[0]["on_delete"], group[0]["match"],
                )
                for group in grouped.values()
            ), key=repr))
            expected = tuple(sorted(expected_foreign_keys.get(table, ()), key=repr))
            if actual != expected:
                raise ProductionActionSchemaV3Error(
                    f"Full-Service schema-v3 foreign-key contract is invalid for {table}."
                )
        resource_incarnation_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='resource_incarnations'"
        ).fetchone()["sql"]
        if "DEFERRABLE INITIALLY DEFERRED" not in resource_incarnation_sql.upper():
            raise ProductionActionSchemaV3Error(
                "Full-Service schema-v3 resource creator foreign key must be deferred."
            )
        required_triggers = {
            "action_transitions_no_update", "action_transitions_no_delete",
            "legacy_archive_no_insert", "legacy_archive_no_update", "legacy_archive_no_delete",
            "legacy_quarantine_obligations_no_insert",
            "legacy_quarantine_obligations_no_update", "legacy_quarantine_obligations_no_delete",
            "legacy_quarantine_events_no_update", "legacy_quarantine_events_no_delete",
            "legacy_quarantine_no_update", "legacy_quarantine_no_delete",
            "legacy_quarantine_event_chain_insert",
        }
        actual_triggers = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            )
        }
        if actual_triggers != required_triggers:
            raise ProductionActionSchemaV3Error("Full-Service schema-v3 immutability triggers are incomplete.")
        fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise ProductionActionSchemaV3Error("Full-Service schema-v3 has foreign-key violations.")
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ProductionActionSchemaV3Error("Full-Service schema-v3 failed SQLite quick_check.")

    @staticmethod
    def verify_connection(connection: sqlite3.Connection) -> None:
        """Verify an already-open connection without changing transaction state."""
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            SQLiteProductionActionSchemaV3._verify(connection)
        except sqlite3.Error as exc:
            raise ProductionActionSchemaV3Error(
                "Could not verify the full-Service schema-v3 contract."
            ) from exc
        finally:
            connection.row_factory = original_row_factory


__all__ = [
    "PRODUCTION_ACTION_SCHEMA_VERSION",
    "ProductionActionSchemaV3Error",
    "SQLiteProductionActionSchemaV3",
]
