"""Read-only schema inspection and explicit Service store-version dispatch.

Inspection never creates, migrates, or changes a database. Opening a selected
store may perform only the already-established v1->v2 migration or fresh-v2
initialization. Schema-v3 migration remains a separate future operation.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias

from .service_action_v3_lifecycle_guard import (
    SQLiteProductionV3RunLifecycleController,
)
from .service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from .service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from .service_state_store import (
    STORE_SCHEMA_VERSION,
    SQLiteServiceStateStore,
    ServiceStateStoreError,
    ServiceStateStoreSchemaError,
)


class ServiceStoreDispatchError(RuntimeError):
    """No supported, fully verified Service store can be selected safely."""


@dataclass(frozen=True, slots=True)
class ServiceDatabaseInspection:
    """Read-only observation of the database version and required identity."""

    database_path: Path
    exists: bool
    schema_version: int | None
    user_tables: tuple[str, ...]
    service_instance_id: str | None


@dataclass(frozen=True, slots=True)
class V2ServiceStoreSelection:
    """Schema-v2 selection exposes only the established v2 store API."""

    schema_version: Literal[2]
    database_path: Path
    service_instance_id: str
    store: SQLiteServiceStateStore


@dataclass(frozen=True, slots=True)
class V3ServiceStoreSelection:
    """Schema-v3 selection exposes only the full-Service v3 persistence stack."""

    schema_version: Literal[3]
    database_path: Path
    service_instance_id: str
    store: SQLiteProductionActionV3Store
    verifier: SQLiteProductionActionV3Verifier
    lifecycle_controller: SQLiteProductionV3RunLifecycleController


ServiceStoreSelection: TypeAlias = V2ServiceStoreSelection | V3ServiceStoreSelection


_V1_REQUIRED_TABLES = frozenset({
    "runs", "idempotency", "transition_journal", "resource_operations",
})
_V2_REQUIRED_TABLES = frozenset({
    "runs", "idempotency", "transition_journal", "resource_operations",
    "store_metadata",
})


def _normalize_database_path(database_path: str | Path) -> Path:
    if isinstance(database_path, Path):
        path = database_path
    elif isinstance(database_path, str) and database_path.strip():
        path = Path(database_path)
    else:
        raise ValueError("An explicit non-empty database path is required.")
    if str(path) == ":memory:":
        raise ValueError("A file-backed database path is required.")
    if path.exists() and path.is_dir():
        raise ValueError("database_path must identify a file, not a directory.")
    return path.resolve()


def inspect_service_database(
    database_path: str | Path,
) -> ServiceDatabaseInspection:
    """Inspect an existing database through SQLite read-only mode.

    A missing path and an empty version-0 database are reported without creating
    a file. Version 2 and full-Service version 3 receive their corresponding
    read-only schema/semantic checks before an inspection is returned.
    """
    path = _normalize_database_path(database_path)
    if not path.exists():
        return ServiceDatabaseInspection(
            database_path=path,
            exists=False,
            schema_version=None,
            user_tables=(),
            service_instance_id=None,
        )
    if not path.is_file():
        raise ServiceStoreDispatchError("Database path is not a regular file.")

    connection: sqlite3.Connection | None = None
    try:
        uri = path.as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN")

        version_row = connection.execute("PRAGMA user_version").fetchone()
        version = int(version_row[0])
        tables = tuple(sorted(
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ))
        table_set = frozenset(tables)

        if version == 0:
            if tables:
                raise ServiceStoreDispatchError(
                    "Refusing an unversioned database that already contains user tables."
                )
            return ServiceDatabaseInspection(path, True, 0, tables, None)

        if version == 1:
            if not _V1_REQUIRED_TABLES.issubset(table_set):
                raise ServiceStoreDispatchError(
                    "Version-1 Service database is missing required legacy tables."
                )
            return ServiceDatabaseInspection(path, True, 1, tables, None)

        if version == STORE_SCHEMA_VERSION:
            if not _V2_REQUIRED_TABLES.issubset(table_set):
                raise ServiceStoreDispatchError(
                    "Version-2 Service database is missing required tables."
                )
            SQLiteServiceStateStore._verify_schema(connection)
            identity = connection.execute(
                "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
            ).fetchone()
            if identity is None or not isinstance(identity[0], str) or not identity[0]:
                raise ServiceStoreDispatchError(
                    "Version-2 Service database has no valid instance identity."
                )
            return ServiceDatabaseInspection(path, True, version, tables, identity[0])

        if version == 3:
            try:
                SQLiteProductionActionSchemaV3.verify_connection(connection)
                verifier = SQLiteProductionActionV3Verifier(path)
                report = verifier.verify_connection(connection)
            except RuntimeError as exc:
                raise ServiceStoreDispatchError(
                    "Version-3 database does not satisfy the full-Service schema contract."
                ) from exc
            if not report.valid:
                issue_codes = ", ".join(issue.code for issue in report.issues[:8])
                raise ServiceStoreDispatchError(
                    "Version-3 action journal failed semantic verification"
                    + (f": {issue_codes}" if issue_codes else ".")
                )
            identity = connection.execute(
                "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
            ).fetchone()
            if identity is None or not isinstance(identity[0], str) or not identity[0]:
                raise ServiceStoreDispatchError(
                    "Version-3 Service database has no valid instance identity."
                )
            return ServiceDatabaseInspection(path, True, version, tables, identity[0])

        raise ServiceStoreDispatchError(
            f"Unsupported Service database schema version: {version}."
        )
    except ServiceStoreDispatchError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, ServiceStateStoreError) as exc:
        raise ServiceStoreDispatchError(
            "Could not inspect the Service database without modifying it."
        ) from exc
    finally:
        if connection is not None:
            if connection.in_transaction:
                connection.rollback()
            connection.close()


def open_service_store(
    database_path: str | Path,
    *,
    busy_timeout_ms: int = 5000,
    service_instance_id: str | None = None,
) -> ServiceStoreSelection:
    """Open exactly one schema-specific store after read-only inspection.

    Missing/empty databases use the existing v2 initializer. Version 1 uses
    only the existing v1->v2 migration. Version 2 opens the v2 store. Version 3
    opens only the full-Service production adapters. No cross-version fallback
    or v2->v3 migration is attempted.
    """
    inspection = inspect_service_database(database_path)
    version = inspection.schema_version

    if version in (None, 0, 1, STORE_SCHEMA_VERSION):
        try:
            store = SQLiteServiceStateStore(
                inspection.database_path,
                busy_timeout_ms=busy_timeout_ms,
                service_instance_id=service_instance_id,
            )
        except (ServiceStateStoreError, OSError, ValueError) as exc:
            raise ServiceStoreDispatchError(
                "Could not open the selected schema-v2 Service store."
            ) from exc
        return V2ServiceStoreSelection(
            schema_version=STORE_SCHEMA_VERSION,
            database_path=store.database_path.resolve(),
            service_instance_id=store.service_instance_id,
            store=store,
        )

    if version == 3:
        if (
            service_instance_id is not None
            and service_instance_id != inspection.service_instance_id
        ):
            raise ServiceStoreDispatchError(
                "Configured Service instance ID does not match the v3 database identity."
            )
        try:
            store = SQLiteProductionActionV3Store(
                inspection.database_path,
                busy_timeout_ms=busy_timeout_ms,
            )
            verifier = SQLiteProductionActionV3Verifier(inspection.database_path)
            report = verifier.verify()
            if not report.valid:
                raise ServiceStoreDispatchError(
                    "Version-3 action journal failed semantic verification."
                )
            lifecycle = SQLiteProductionV3RunLifecycleController(store, verifier)
        except ServiceStoreDispatchError:
            raise
        except (RuntimeError, OSError, ValueError, TypeError) as exc:
            raise ServiceStoreDispatchError(
                "Could not open the selected full-Service schema-v3 store."
            ) from exc
        return V3ServiceStoreSelection(
            schema_version=3,
            database_path=store.database_path.resolve(),
            service_instance_id=inspection.service_instance_id or "",
            store=store,
            verifier=verifier,
            lifecycle_controller=lifecycle,
        )

    # The inspector rejects all other versions; this is a defensive invariant.
    raise ServiceStoreDispatchError("No supported Service schema version was selected.")


__all__ = [
    "ServiceStoreDispatchError",
    "ServiceDatabaseInspection",
    "V2ServiceStoreSelection",
    "V3ServiceStoreSelection",
    "ServiceStoreSelection",
    "inspect_service_database",
    "open_service_store",
]
