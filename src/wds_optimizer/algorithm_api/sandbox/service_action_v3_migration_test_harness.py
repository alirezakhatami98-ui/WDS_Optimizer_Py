"""Disposable, test-only v2-to-v3 migration harness.

This module is deliberately isolated from SQLiteServiceStateStore and refuses
database paths outside the operating-system temporary directory. It exercises
the full-Service v3 schema contract against disposable v2 fixtures only.
It is not a production migration entry point.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from .service_action_v3_production_schema import (
    ProductionActionSchemaV3Error,
    SQLiteProductionActionSchemaV3,
)
from .service_state_store import (
    STORE_SCHEMA_VERSION,
    SQLiteServiceStateStore,
    ServiceStateStoreError,
)
from .service_action_v3_legacy_quarantine_policy import (
    build_legacy_quarantine_obligations,
)

_ACTION_TABLES: Final = (
    "legacy_operation_quarantine",
    "legacy_quarantine_obligations",
    "legacy_quarantine_reconciliation_events",
    "action_attempts",
    "resource_incarnations",
    "resource_sequence_counters",
    "action_attempt_endpoints",
    "action_attempt_transitions",
    "action_attempt_prerequisites",
)
_INDEXES: Final = (
    "idx_runs_recovery",
    "uq_legacy_operation_run",
    "idx_legacy_resource_ops_run",
    "idx_action_attempts_run_order",
    "idx_action_endpoints_resource",
    "idx_legacy_quarantine_run",
    "idx_legacy_quarantine_obligations_operation",
    "idx_legacy_quarantine_events_chain",
)
_TRIGGERS: Final = (
    "action_transitions_no_update",
    "action_transitions_no_delete",
    "legacy_archive_no_insert",
    "legacy_archive_no_update",
    "legacy_archive_no_delete",
    "legacy_quarantine_obligations_no_insert",
    "legacy_quarantine_obligations_no_update",
    "legacy_quarantine_obligations_no_delete",
    "legacy_quarantine_events_no_update",
    "legacy_quarantine_events_no_delete",
    "legacy_quarantine_no_update",
    "legacy_quarantine_no_delete",
    "legacy_quarantine_event_chain_insert",
)


class MigrationHarnessError(RuntimeError):
    """The disposable migration simulation could not safely complete."""


class MigrationHarnessNotCommitted(MigrationHarnessError):
    """The migration is verified to remain at schema v2."""


class MigrationHarnessIndeterminate(MigrationHarnessError):
    """The database cannot be classified as a complete v2 or v3 schema."""


@dataclass(frozen=True)
class MigrationHarnessResult:
    database_path: Path
    source_schema_version: int
    target_schema_version: int
    archived_operation_count: int
    quarantine_record_count: int
    commit_error_observed: bool = False


def _validate_disposable_path(database_path: str | Path) -> Path:
    path = Path(database_path).resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    try:
        path.relative_to(temp_root)
    except ValueError as exc:
        raise ValueError(
            "The migration test harness accepts disposable database paths "
            "inside the operating-system temporary directory only."
        ) from exc
    if not path.is_file():
        raise ValueError("The disposable v2 database must already exist as a file.")
    if path.suffix.lower() not in {".sqlite", ".sqlite3", ".db"}:
        raise ValueError("The disposable database must use a SQLite file extension.")
    return path


def _validate_timestamp(value: str) -> str:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("migration_timestamp_utc must be an ISO-8601 UTC value ending in Z.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("migration_timestamp_utc is invalid.") from exc
    if parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError("migration_timestamp_utc must be UTC.")
    return value


def _read_template_ddl() -> dict[str, dict[str, str]]:
    """Read only v3 additions' DDL from the authoritative fresh-schema fixture."""
    with tempfile.TemporaryDirectory(prefix="wds-v3-schema-template-") as directory:
        template_path = Path(directory) / "schema-v3-template.sqlite3"
        SQLiteProductionActionSchemaV3(template_path)
        connection = sqlite3.connect(str(template_path))
        try:
            result: dict[str, dict[str, str]] = {
                "table": {},
                "index": {},
                "trigger": {},
            }
            for object_type, names in (
                ("table", _ACTION_TABLES),
                ("index", _INDEXES),
                ("trigger", _TRIGGERS),
            ):
                for name in names:
                    row = connection.execute(
                        "SELECT sql FROM sqlite_master WHERE type=? AND name=?",
                        (object_type, name),
                    ).fetchone()
                    if row is None or not row[0]:
                        raise MigrationHarnessError(
                            f"The full-Service schema fixture is missing {object_type} {name}."
                        )
                    result[object_type][name] = row[0]
            return result
        finally:
            connection.close()


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("PRAGMA synchronous=FULL")
    return connection


def _classify_database(path: Path) -> str:
    """Classify a reopened database using complete schema verifiers."""
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 3:
            SQLiteProductionActionSchemaV3.verify_connection(connection)
            return "v3"
        if version == STORE_SCHEMA_VERSION:
            SQLiteServiceStateStore._verify_schema(connection)
            return "v2"
        return "indeterminate"
    except (sqlite3.Error, ServiceStateStoreError, ProductionActionSchemaV3Error):
        return "indeterminate"
    finally:
        connection.close()


def migrate_disposable_v2_database(
    database_path: str | Path,
    *,
    migration_timestamp_utc: str,
    failpoint: str | None = None,
) -> MigrationHarnessResult:
    """Migrate only a disposable v2 fixture; never use with an active Service DB.

    Supported failpoints include pre-commit rollback, post-commit acknowledgement
    loss, injected exceptions around COMMIT, a real SQLITE_BUSY COMMIT caused by
    a concurrent reader, and BEGIN IMMEDIATE writer-lock contention. These lock
    probes exercise SQLite transaction conflict handling, not disk I/O or fsync failure.
    """
    path = _validate_disposable_path(database_path)
    timestamp = _validate_timestamp(migration_timestamp_utc)
    supported_failpoints = {
        None,
        "after_archive_rename",
        "after_archive_index_replacement",
        "after_v3_tables",
        "after_v3_indexes",
        "after_quarantine",
        "after_obligations",
        "after_v3_triggers",
        "after_schema_marker",
        "after_schema_verification",
        "before_commit",
        "after_commit",
        "commit_error_before_durable", "commit_error_after_durable",
        "commit_error_indeterminate",
        "begin_immediate_busy_writer_lock",
        "commit_busy_reader_lock",
    }
    if failpoint not in supported_failpoints:
        raise ValueError("Unknown migration harness failpoint.")

    template_ddl = _read_template_ddl()
    connection = _connect(path)
    archived_count = 0
    committed = False
    try:
        connection.execute("PRAGMA journal_mode=DELETE")
        if failpoint == "begin_immediate_busy_writer_lock":
            # Hold a competing RESERVED lock before the migration obtains its
            # write reservation. The migration must fail at BEGIN IMMEDIATE,
            # before reading or mutating any schema objects.
            blocker = sqlite3.connect(str(path), timeout=0.0, isolation_level=None)
            busy_error = None
            try:
                blocker.execute("BEGIN IMMEDIATE")
                connection.execute("PRAGMA busy_timeout=0")
                try:
                    connection.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                        raise MigrationHarnessIndeterminate(
                            "The competing writer did not produce SQLITE_BUSY at BEGIN IMMEDIATE."
                        ) from exc
                    busy_error = exc
            finally:
                try:
                    blocker.rollback()
                finally:
                    blocker.close()
            if busy_error is None:
                raise MigrationHarnessIndeterminate(
                    "BEGIN IMMEDIATE unexpectedly succeeded while another writer held the reservation."
                )
            raise busy_error

        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != STORE_SCHEMA_VERSION:
            raise MigrationHarnessError("The disposable source database must be schema v2.")
        SQLiteServiceStateStore._verify_schema(connection)

        source_rows = tuple(
            tuple(row) for row in connection.execute(
                "SELECT * FROM resource_operations ORDER BY rowid"
            )
        )
        archived_count = len(source_rows)

        connection.execute(
            "ALTER TABLE resource_operations RENAME TO legacy_resource_operations_v2"
        )
        if failpoint == "after_archive_rename":
            raise RuntimeError("Injected failure after archive rename.")

        connection.execute("DROP INDEX idx_resource_ops_run")
        connection.execute(template_ddl["index"]["idx_legacy_resource_ops_run"])
        if failpoint == "after_archive_index_replacement":
            raise RuntimeError("Injected failure after archive index replacement.")

        for table_name in _ACTION_TABLES:
            connection.execute(template_ddl["table"][table_name])

        # Index DDL may reference v3 tables (for example action_attempts), so
        # create every required table before installing any missing index.
        if failpoint == "after_v3_tables":
            raise RuntimeError("Injected failure after v3 table creation.")

        existing_indexes = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        for index_name in _INDEXES:
            if index_name not in existing_indexes:
                connection.execute(template_ddl["index"][index_name])
        if failpoint == "after_v3_indexes":
            raise RuntimeError("Injected failure after v3 index creation.")

        archived_rows_after_rename = tuple(
            tuple(row) for row in connection.execute(
                "SELECT * FROM legacy_resource_operations_v2 ORDER BY rowid"
            )
        )
        if archived_rows_after_rename != source_rows:
            raise MigrationHarnessError("Legacy archive rows changed during table rename.")

        connection.execute(
            """INSERT INTO legacy_operation_quarantine
               (operation_id, run_id, reason_code, disposition, created_at_utc)
               SELECT operation_id, run_id, 'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', ?
               FROM legacy_resource_operations_v2""",
            (timestamp,),
        )
        quarantine_count = connection.execute(
            "SELECT COUNT(*) FROM legacy_operation_quarantine"
        ).fetchone()[0]
        if quarantine_count != archived_count:
            raise MigrationHarnessError("Legacy archive/quarantine cardinality mismatch.")
        mismatches = connection.execute(
            """SELECT COUNT(*) FROM legacy_resource_operations_v2 AS archive
               LEFT JOIN legacy_operation_quarantine AS quarantine
                 ON quarantine.operation_id=archive.operation_id
                AND quarantine.run_id=archive.run_id
               WHERE quarantine.operation_id IS NULL
                  OR quarantine.reason_code!='UNSEQUENCED_V2_HISTORY'
                  OR quarantine.disposition!='UNRESOLVED'"""
        ).fetchone()[0]
        if mismatches:
            raise MigrationHarnessError("Legacy quarantine does not bind one-to-one to the archive.")
        if failpoint == "after_quarantine":
            raise RuntimeError("Injected failure after quarantine seed creation.")
        obligation_rows = connection.execute(
            """SELECT operation_id, run_id, kind, resource_type, resource_key, phase
               FROM legacy_resource_operations_v2 ORDER BY operation_id"""
        ).fetchall()
        expected_obligations = 0
        for archive in obligation_rows:
            obligations = build_legacy_quarantine_obligations(
                operation_id=archive["operation_id"],
                run_id=archive["run_id"],
                operation_kind=archive["kind"],
                resource_type=archive["resource_type"],
                resource_key=archive["resource_key"],
                quarantine_reason_code="UNSEQUENCED_V2_HISTORY",
                legacy_phase=archive["phase"],
            )
            expected_obligations += len(obligations)
            for obligation in obligations:
                connection.execute(
                    """INSERT INTO legacy_quarantine_obligations (
                           obligation_id, operation_id, run_id, obligation_kind,
                           resource_type, resource_key, policy_version,
                           blocks_lifecycle, resolution_scope,
                           allowed_evidence_classes_json
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        obligation.obligation_id,
                        obligation.operation_id,
                        obligation.run_id,
                        obligation.obligation_kind,
                        obligation.resource_type,
                        obligation.resource_key,
                        obligation.policy_version,
                        int(obligation.blocks_lifecycle),
                        obligation.resolution_scope,
                        json.dumps(
                            obligation.allowed_evidence_classes,
                            ensure_ascii=True,
                            separators=(",", ":"),
                        ),
                    ),
                )
        actual_obligations = connection.execute(
            "SELECT COUNT(*) FROM legacy_quarantine_obligations"
        ).fetchone()[0]
        if actual_obligations != expected_obligations:
            raise MigrationHarnessError(
                "Legacy quarantine obligation materialization is incomplete."
            )
        if failpoint == "after_obligations":
            raise RuntimeError("Injected failure after obligation materialization.")

        for trigger_name in _TRIGGERS:
            connection.execute(template_ddl["trigger"][trigger_name])
        if failpoint == "after_v3_triggers":
            raise RuntimeError("Injected failure after v3 trigger creation.")

        # The schema marker is the final schema mutation before verification/commit.
        connection.execute("PRAGMA user_version=3")
        if failpoint == "after_schema_marker":
            raise RuntimeError("Injected failure after schema-version marker update.")

        SQLiteProductionActionSchemaV3.verify_connection(connection)
        if failpoint == "after_schema_verification":
            raise RuntimeError("Injected failure after full schema verification.")
        if failpoint == "before_commit":
            raise RuntimeError("Injected failure immediately before commit.")

        try:
            if failpoint == "commit_error_before_durable":
                # Inject an acknowledgement-path exception before SQLite COMMIT.
                # Closing the connection must roll back and reopen as valid v2.
                raise sqlite3.OperationalError(
                    "Injected COMMIT failure before durable commit."
                )
            if failpoint == "commit_busy_reader_lock":
                # Hold a real SHARED read lock in rollback-journal mode. SQLite
                # must reject the writer COMMIT with SQLITE_BUSY while the
                # reader remains open; this is an engine-generated transaction
                # conflict, not an injected exception.
                reader = sqlite3.connect(
                    str(path), timeout=0.0, isolation_level=None
                )
                busy_error = None
                try:
                    reader.execute("BEGIN")
                    reader.execute(
                        "SELECT name FROM sqlite_master ORDER BY name"
                    ).fetchall()
                    connection.execute("PRAGMA busy_timeout=0")
                    try:
                        connection.commit()
                    except sqlite3.OperationalError as exc:
                        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                            raise MigrationHarnessIndeterminate(
                                "The locked COMMIT did not fail with SQLITE_BUSY."
                            ) from exc
                        busy_error = exc
                finally:
                    try:
                        reader.rollback()
                    finally:
                        reader.close()
                if busy_error is None:
                    raise MigrationHarnessIndeterminate(
                        "SQLite COMMIT unexpectedly succeeded while a reader lock was held."
                    )
                raise busy_error
            else:
                connection.commit()
            committed = True
            if failpoint == "commit_error_after_durable":
                # SQLite COMMIT completed; only its acknowledgement is simulated
                # as lost. Reopen classification must identify the complete v3 DB.
                raise sqlite3.OperationalError(
                    "Injected COMMIT acknowledgement loss after durable commit."
                )
            if failpoint == "commit_error_indeterminate":
                # Deliberately damage only this disposable fixture after COMMIT
                # to prove that ambiguous outcomes cannot accept a partial v3 DB.
                damage_connection = sqlite3.connect(str(path))
                try:
                    damage_connection.execute("DROP TABLE action_attempts")
                    damage_connection.commit()
                finally:
                    damage_connection.close()
                raise sqlite3.OperationalError(
                    "Injected ambiguous COMMIT with incomplete schema evidence."
                )
        except Exception as exc:
            connection.close()
            if failpoint == "commit_busy_reader_lock" and not (
                isinstance(exc, sqlite3.OperationalError)
                and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY
            ):
                raise MigrationHarnessIndeterminate(
                    "The COMMIT lock probe did not observe the expected SQLite SQLITE_BUSY result."
                ) from exc
            classification = _classify_database(path)
            if classification == "v3":
                return MigrationHarnessResult(
                    path, 2, 3, archived_count, archived_count,
                    commit_error_observed=True,
                )
            if classification == "v2":
                raise MigrationHarnessNotCommitted(
                    "COMMIT reported an error and read-only reopen verified schema v2."
                ) from exc
            raise MigrationHarnessIndeterminate(
                "COMMIT outcome is indeterminate; database mutation must remain blocked."
            ) from exc

        if failpoint == "after_commit":
            # Simulate a lost/ambiguous commit acknowledgement after durable commit.
            connection.close()
            classification = _classify_database(path)
            if classification == "v3":
                return MigrationHarnessResult(
                    path, 2, 3, archived_count, archived_count,
                    commit_error_observed=True,
                )
            raise MigrationHarnessIndeterminate(
                "Post-commit ambiguity could not be classified as complete schema v3."
            )

        return MigrationHarnessResult(path, 2, 3, archived_count, archived_count)
    except MigrationHarnessError as exc:
        if not committed:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
            # A failed rollback acknowledgement is not proof that the
            # transaction was rolled back. Close first, then classify the
            # durable file through the read-only verifier. Only a complete v2
            # source is safe to report as an ordinary migration rejection.
            try:
                connection.close()
            except sqlite3.Error:
                pass
            classification = _classify_database(path)
            if classification != "v2":
                raise MigrationHarnessIndeterminate(
                    "A migration validation failure could not be proven to leave a valid schema-v2 database."
                ) from exc
        raise
    except Exception as exc:
        if not committed:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
            classification = _classify_database(path)
            if classification != "v2":
                raise MigrationHarnessIndeterminate(
                    "A pre-commit failure did not reopen as a valid schema-v2 database."
                ) from exc
        raise MigrationHarnessError(
            "Disposable migration simulation failed; the source database was rolled back."
        ) from exc
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


__all__ = [
    "MigrationHarnessError",
    "MigrationHarnessIndeterminate",
    "MigrationHarnessNotCommitted",
    "MigrationHarnessResult",
    "migrate_disposable_v2_database",
]
