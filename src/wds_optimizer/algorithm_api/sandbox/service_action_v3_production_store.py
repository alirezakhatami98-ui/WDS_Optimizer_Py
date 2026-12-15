"""Production-schema adapters for the normalized v3 action journal.

These adapters operate only on an already-created full-Service schema-v3
database. They do not migrate schema v2, activate schema v3, or execute native
actions. The isolated v3 harness remains a separate test target.
"""
from __future__ import annotations

from .service_action_v3_production_schema import (
    ProductionActionSchemaV3Error,
    SQLiteProductionActionSchemaV3,
)
from .service_action_v3_store import ActionV3StoreError, SQLiteActionV3Store
from .service_action_v3_verification import (\n    ActionV3VerificationError,\n    SQLiteActionV3Verifier,\n)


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
