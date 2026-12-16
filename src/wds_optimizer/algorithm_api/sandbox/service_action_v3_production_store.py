"""Production-schema adapters for the normalized v3 action journal.

These adapters operate only on an already-created full-Service schema-v3
database. They do not migrate schema v2, activate schema v3, or execute native
actions. The isolated v3 harness remains a separate test target.
"""
from __future__ import annotations

import sqlite3

from .service_state_store import (
    LegacyResourceOperationRecord,
    ResourceOperationKind,
    ResourceOperationPhase,
)
from .service_action_v3_production_schema import (
    ProductionActionSchemaV3Error,
    SQLiteProductionActionSchemaV3,
)
from .service_action_v3_store import ActionV3StoreError, SQLiteActionV3Store
from .service_action_v3_verification import (
    ActionV3VerificationError,
    SQLiteActionV3Verifier,
)


class SQLiteProductionActionV3Store(SQLiteActionV3Store):
    """Use the v3 action transaction API only after full-Service schema checks."""

    def _verify_database(self) -> None:
        connection = self._connect()
        try:
            SQLiteProductionActionSchemaV3.verify_connection(connection)
        except ProductionActionSchemaV3Error as exc:
            raise ActionV3StoreError(
                "Production action store requires the complete verified Service schema v3."
            ) from exc
        finally:
            connection.close()

    def list_legacy_resource_operations(
        self, run_id: str
    ) -> tuple[LegacyResourceOperationRecord, ...]:
        """Read archived v2 rows only; never reinterpret them as v3 attempts."""
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            return self.list_legacy_resource_operations_on_connection(connection, run_id)
        except sqlite3.Error as exc:
            raise ActionV3StoreError(
                "Could not read the immutable legacy v2 operation archive."
            ) from exc
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def list_legacy_resource_operations_on_connection(
        self, connection: sqlite3.Connection, run_id: str
    ) -> tuple[LegacyResourceOperationRecord, ...]:
        """Read immutable archived v2 rows from the caller's existing snapshot."""
        self._require_active_read_transaction(connection)
        if (
            not isinstance(run_id, str)
            or not run_id
            or len(run_id) > 128
            or not run_id.isascii()
            or any(character.isspace() for character in run_id)
        ):
            raise ValueError("run_id must be a non-empty bounded ASCII token.")
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT * FROM legacy_resource_operations_v2
                   WHERE run_id=? ORDER BY created_at_utc, operation_id""",
                (run_id,),
            ).fetchall()
            return tuple(
                LegacyResourceOperationRecord(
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
                for row in rows
            )
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise ActionV3StoreError(
                "Could not read the immutable legacy v2 operation archive from the caller's snapshot."
            ) from exc
        finally:
            connection.row_factory = original_row_factory


class SQLiteProductionActionV3Verifier(SQLiteActionV3Verifier):
    """Run semantic verification under the complete production schema contract."""

    @staticmethod
    def _verify_schema(connection) -> None:
        try:
            SQLiteProductionActionSchemaV3.verify_connection(connection)
        except ProductionActionSchemaV3Error as exc:
            raise ActionV3VerificationError(
                "Semantic verification requires the complete production Service schema v3."
            ) from exc


__all__ = [
    "SQLiteProductionActionV3Store",
    "SQLiteProductionActionV3Verifier",
]
