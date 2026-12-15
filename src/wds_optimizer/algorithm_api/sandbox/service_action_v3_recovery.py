"""Read-only v3 recovery assessment; never performs cleanup or authorizes actions.

This is a reporting layer over the production v3 action store and verifier.
Legacy v2 quarantine and v3 action attempts remain distinct record families.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import Enum

from .service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
    SQLiteProductionActionV3Verifier,
)
from .service_action_v3_store import (
    LegacyQuarantineRecord,
    PersistedActionIntent,
)


class RecoveryAssessmentError(RuntimeError):
    """A recovery assessment could not be completed safely."""


class RecoveryAssessmentStatus(str, Enum):
    JOURNAL_INVALID = "JOURNAL_INVALID"
    LEGACY_QUARANTINE_PRESENT = "LEGACY_QUARANTINE_PRESENT"
    ACTION_ATTEMPTS_REQUIRE_REVIEW = "ACTION_ATTEMPTS_REQUIRE_REVIEW"
    NO_UNRESOLVED_RECORDS = "NO_UNRESOLVED_RECORDS"


@dataclass(frozen=True, slots=True)
class V3RecoveryAssessment:
    run_id: str
    service_instance_id: str
    status: RecoveryAssessmentStatus
    journal_valid: bool
    unresolved_action_attempts: tuple[PersistedActionIntent, ...]
    unresolved_legacy_quarantine: tuple[LegacyQuarantineRecord, ...]
    verification_issue_codes: tuple[str, ...]

    @property
    def requires_operator_review(self) -> bool:
        return self.status is not RecoveryAssessmentStatus.NO_UNRESOLVED_RECORDS


class SQLiteProductionV3RecoveryReviewer:
    """Build a conservative, read-only assessment from one SQLite snapshot.

    Run existence, Service identity, full journal verification, v3 action reads,
    and legacy quarantine reads all share one connection and one transaction.
    This reviewer does not infer native state from journal phases.
    """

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

    def assess_run(self, run_id: str) -> V3RecoveryAssessment:
        if (
            not isinstance(run_id, str)
            or not run_id
            or len(run_id) > 128
            or not run_id.isascii()
            or any(character.isspace() for character in run_id)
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

            # The first read pins the SQLite snapshot used by every later read.
            run = connection.execute(
                "SELECT run_id FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run is None:
                raise RecoveryAssessmentError(
                    "run_id does not identify a persisted Service Run."
                )
            metadata = connection.execute(
                "SELECT service_instance_id FROM store_metadata WHERE singleton_id=1"
            ).fetchone()
            if (
                metadata is None
                or not isinstance(metadata["service_instance_id"], str)
                or not metadata["service_instance_id"]
            ):
                raise RecoveryAssessmentError(
                    "The Service instance identity is missing or invalid."
                )
            service_instance_id = metadata["service_instance_id"]

            verification = self._verifier.verify_connection(connection)
            if not verification.valid:
                return V3RecoveryAssessment(
                    run_id=run_id,
                    service_instance_id=service_instance_id,
                    status=RecoveryAssessmentStatus.JOURNAL_INVALID,
                    journal_valid=False,
                    unresolved_action_attempts=(),
                    unresolved_legacy_quarantine=(),
                    verification_issue_codes=tuple(
                        issue.code for issue in verification.issues
                    ),
                )

            unresolved_actions = self._store.list_unresolved_action_attempts_on_connection(
                connection, run_id
            )
            unresolved_legacy = self._store.list_legacy_quarantine_on_connection(
                connection, run_id, unresolved_only=True
            )
            if unresolved_legacy:
                status = RecoveryAssessmentStatus.LEGACY_QUARANTINE_PRESENT
            elif unresolved_actions:
                status = RecoveryAssessmentStatus.ACTION_ATTEMPTS_REQUIRE_REVIEW
            else:
                status = RecoveryAssessmentStatus.NO_UNRESOLVED_RECORDS

            return V3RecoveryAssessment(
                run_id=run_id,
                service_instance_id=service_instance_id,
                status=status,
                journal_valid=True,
                unresolved_action_attempts=unresolved_actions,
                unresolved_legacy_quarantine=unresolved_legacy,
                verification_issue_codes=(),
            )
        except RecoveryAssessmentError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise RecoveryAssessmentError(
                "Could not complete the read-only recovery assessment snapshot."
            ) from exc
        finally:
            if connection is not None:
                if connection.in_transaction:
                    connection.rollback()
                connection.close()


__all__ = [
    "RecoveryAssessmentError",
    "RecoveryAssessmentStatus",
    "V3RecoveryAssessment",
    "SQLiteProductionV3RecoveryReviewer",
]
