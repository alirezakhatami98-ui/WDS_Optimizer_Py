"""Read-only semantic verifier for the isolated schema-v3 action journal.

The verifier audits persisted consistency only. It never repairs rows, changes
schema state, authenticates native evidence, or authorizes/executes actions.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceType,
    allowed_phase_transitions,
    get_action_definition,
)
from .service_action_v3_schema import ACTION_SCHEMA_VERSION
from .service_action_v3_legacy_quarantine_chain import (
    LegacyQuarantineChainError,
    validate_reconciliation_event_chain,
)
from .service_action_v3_legacy_quarantine_policy import (
    LegacyQuarantinePolicyError,
    build_legacy_quarantine_obligations,
    validate_policy_v1_registry,
)


class ActionV3VerificationError(RuntimeError):
    """The verifier could not safely inspect an isolated schema-v3 database."""


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    code: str
    table: str
    record_key: str
    detail: str


@dataclass(frozen=True, slots=True)
class ActionV3VerificationReport:
    schema_version: int
    run_count: int
    action_count: int
    endpoint_count: int
    transition_count: int
    prerequisite_count: int
    resource_count: int
    legacy_operation_count: int
    quarantine_count: int
    issues: tuple[VerificationIssue, ...]

    @property
    def valid(self) -> bool:
        return not self.issues


_REQUIRED_TABLES = frozenset({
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
})


class SQLiteActionV3Verifier:
    """Inspect one existing v3 database using a read-only SQLite connection."""

    def __init__(self, database_path: str | Path):
        if isinstance(database_path, Path):
            path = database_path
        elif isinstance(database_path, str) and database_path.strip():
            path = Path(database_path)
        else:
            raise ValueError("An explicit non-empty database path is required.")
        if not path.exists() or not path.is_file():
            raise ValueError("An existing file-backed database is required.")
        self._path = path.resolve()

    @property
    def database_path(self) -> Path:
        return self._path

    def verify(self) -> ActionV3VerificationReport:
        """Return all detected semantic inconsistencies without modifying data."""
        uri = self._path.as_uri() + "?mode=ro"
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(uri, uri=True, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN")
            return self.verify_connection(connection)
        except ActionV3VerificationError:
            raise
        except sqlite3.Error as exc:
            raise ActionV3VerificationError(
                "Could not complete read-only semantic journal verification."
            ) from exc
        finally:
            if connection is not None:
                if connection.in_transaction:
                    connection.rollback()
                connection.close()

    def verify_connection(
        self, connection: sqlite3.Connection
    ) -> ActionV3VerificationReport:
        """Verify using the caller's active read transaction and SQLite snapshot.

        The caller owns connection creation, read-only policy, transaction
        lifetime, rollback, and close. This method never commits or rolls back.
        """
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise ActionV3VerificationError(
                "An existing SQLite connection with an active read transaction is required."
            )
        original_row_factory = connection.row_factory
        try:
            connection.row_factory = sqlite3.Row
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version != ACTION_SCHEMA_VERSION:
                raise ActionV3VerificationError(
                    "Semantic verification requires an isolated schema-v3 database."
                )
            tables = {
                row["name"] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not _REQUIRED_TABLES.issubset(tables):
                raise ActionV3VerificationError("Schema-v3 database is missing required tables.")
            self._verify_schema(connection)

            issues: list[VerificationIssue] = []
            counts = {
                "run_count": self._count(connection, "runs"),
                "action_count": self._count(connection, "action_attempts"),
                "endpoint_count": self._count(connection, "action_attempt_endpoints"),
                "transition_count": self._count(connection, "action_attempt_transitions"),
                "prerequisite_count": self._count(connection, "action_attempt_prerequisites"),
                "resource_count": self._count(connection, "resource_incarnations"),
                "legacy_operation_count": self._count(connection, "legacy_resource_operations_v2"),
                "quarantine_count": self._count(connection, "legacy_operation_quarantine"),
            }
            self._verify_actions(connection, issues)
            self._verify_resources(connection, issues)
            self._verify_prerequisites(connection, issues)
            self._verify_legacy_archive(connection, issues)
            self._verify_legacy_quarantine_obligation_coverage(connection, issues)
            self._verify_legacy_quarantine_event_chains(connection, issues)

            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                self._issue(issues, "SQLITE_QUICK_CHECK_FAILED", "database", "database",
                            "SQLite quick_check did not return ok.")
            fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
            for row in fk_errors:
                self._issue(
                    issues, "FOREIGN_KEY_VIOLATION", str(row["table"]),
                    f"{row['table']}:{row['rowid']}",
                    f"foreign key {row['fkid']} references {row['parent']}.",
                )
            return ActionV3VerificationReport(
                schema_version=version, issues=tuple(issues), **counts
            )
        except ActionV3VerificationError:
            raise
        except (sqlite3.Error, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ActionV3VerificationError(
                "Could not complete read-only semantic journal verification."
            ) from exc
        finally:
            connection.row_factory = original_row_factory

    @staticmethod
    def _verify_schema(connection: sqlite3.Connection) -> None:
        """Hook for stricter schema contracts; semantic-only verifier adds no DDL checks."""

    @staticmethod
    def _count(connection: sqlite3.Connection, table: str) -> int:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    @staticmethod
    def _issue(
        issues: list[VerificationIssue], code: str, table: str,
        record_key: str, detail: str,
    ) -> None:
        issues.append(VerificationIssue(code, table, record_key, detail))

    def _verify_actions(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue]
    ) -> None:
        attempts = connection.execute(
            "SELECT * FROM action_attempts ORDER BY journal_order"
        ).fetchall()
        allowed = allowed_phase_transitions()
        for attempt in attempts:
            op = attempt["operation_id"]
            try:
                kind = ActionKind(attempt["kind"])
                phase = ActionPhase(attempt["phase"])
            except ValueError:
                self._issue(issues, "UNKNOWN_ACTION_ENUM", "action_attempts", op,
                            "Action kind or snapshot phase is not registered.")
                continue

            payload: dict[str, Any] | None = None
            try:
                payload = json.loads(attempt["semantic_payload"])
                encoded = json.dumps(
                    payload, sort_keys=True, ensure_ascii=False,
                    allow_nan=False, separators=(",", ":"),
                ).encode("utf-8")
                digest = hashlib.sha256(encoded).hexdigest()
                if digest != attempt["semantic_digest"]:
                    self._issue(issues, "SEMANTIC_DIGEST_MISMATCH", "action_attempts", op,
                                "Canonical semantic payload does not match semantic_digest.")
                if (
                    payload.get("operation_id") != op
                    or payload.get("run_id") != attempt["run_id"]
                    or payload.get("kind") != kind.value
                    or payload.get("correlation_id") != attempt["correlation_id"]
                ):
                    self._issue(issues, "SNAPSHOT_PAYLOAD_MISMATCH", "action_attempts", op,
                                "Snapshot identity fields disagree with canonical payload.")
            except (TypeError, ValueError, AttributeError):
                self._issue(issues, "INVALID_SEMANTIC_PAYLOAD", "action_attempts", op,
                            "Semantic payload is not a canonical JSON object.")
            events = connection.execute(
                """SELECT from_phase, to_phase, phase_version, result_code
                   FROM action_attempt_transitions WHERE operation_id=?
                   ORDER BY phase_version""", (op,)
            ).fetchall()
            if not events:
                self._issue(issues, "MISSING_INITIAL_EVENT", "action_attempt_transitions", op,
                            "Action attempt has no transition history.")
                continue
            if len(events) != attempt["phase_version"] + 1:
                self._issue(issues, "PHASE_VERSION_GAP", "action_attempt_transitions", op,
                            "Event count does not equal snapshot phase_version + 1.")
            previous: ActionPhase | None = None
            for index, event in enumerate(events):
                if event["phase_version"] != index:
                    self._issue(issues, "NONCONTIGUOUS_PHASE_VERSION",
                                "action_attempt_transitions", op,
                                f"Expected event version {index}, found {event['phase_version']}.")
                try:
                    target = ActionPhase(event["to_phase"])
                    source = ActionPhase(event["from_phase"]) if event["from_phase"] is not None else None
                except ValueError:
                    self._issue(issues, "UNKNOWN_EVENT_PHASE", "action_attempt_transitions", op,
                                f"Event version {event['phase_version']} has an unknown phase.")
                    previous = None
                    continue
                if index == 0:
                    if source is not None or target is not ActionPhase.INTENT_RECORDED:
                        self._issue(issues, "INVALID_INITIAL_EVENT",
                                    "action_attempt_transitions", op,
                                    "Version zero must be NULL -> INTENT_RECORDED.")
                else:
                    if source is not previous:
                        self._issue(issues, "EVENT_CHAIN_DISCONTINUITY",
                                    "action_attempt_transitions", op,
                                    f"Event version {index} does not start at the prior target phase.")
                    if source is not None and target not in allowed[source]:
                        self._issue(issues, "ILLEGAL_PHASE_EDGE",
                                    "action_attempt_transitions", op,
                                    f"Transition {source.value} -> {target.value} is not allowed.")
                previous = target
            last = events[-1]
            if (
                last["phase_version"] != attempt["phase_version"]
                or last["to_phase"] != phase.value
                or last["result_code"] != attempt["result_code"]
            ):
                self._issue(issues, "SNAPSHOT_EVENT_MISMATCH", "action_attempts", op,
                            "Current phase/version/result_code does not match the final event.")

            self._verify_action_endpoints(connection, issues, attempt, kind, payload)

    def _verify_action_endpoints(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue],
        attempt: sqlite3.Row, kind: ActionKind, payload: dict[str, Any] | None,
    ) -> None:
        op = attempt["operation_id"]
        rows = connection.execute(
            """SELECT endpoint_role, endpoint_ordinal, run_id, resource_key,
                      resource_type, resource_sequence
               FROM action_attempt_endpoints WHERE operation_id=?
               ORDER BY CASE endpoint_role WHEN 'PRIMARY' THEN 0 ELSE 1 END, endpoint_ordinal""",
            (op,),
        ).fetchall()
        try:
            definition = get_action_definition(kind)
            expected = [("PRIMARY", 0, definition.primary_resource_type.value)]
            expected.extend(
                ("RELATED", index, resource_type.value)
                for index, resource_type in enumerate(definition.related_resource_types)
            )
        except (ValueError, KeyError):
            return
        actual = [
            (row["endpoint_role"], row["endpoint_ordinal"], row["resource_type"])
            for row in rows
        ]
        if actual != expected:
            self._issue(issues, "REGISTRY_ENDPOINT_SHAPE_MISMATCH",
                        "action_attempt_endpoints", op,
                        "Persisted primary/related endpoints do not match the closed registry.")
        for row in rows:
            if row["run_id"] != attempt["run_id"]:
                self._issue(issues, "CROSS_RUN_ENDPOINT", "action_attempt_endpoints", op,
                            "Endpoint belongs to a different Run.")
        if payload is not None:
            expected_payload = [payload.get("primary")]
            expected_payload.extend(payload.get("related", []))
            actual_payload = [
                {"run_id": row["run_id"], "resource_key": row["resource_key"],
                 "resource_type": row["resource_type"]}
                for row in rows
            ]
            if actual_payload != expected_payload:
                self._issue(issues, "ENDPOINT_PAYLOAD_MISMATCH",
                            "action_attempt_endpoints", op,
                            "Persisted endpoint identities disagree with canonical payload.")

    def _verify_resources(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue]
    ) -> None:
        resources = connection.execute("SELECT * FROM resource_incarnations").fetchall()
        for resource in resources:
            key = resource["resource_key"]
            try:
                resource_type = ResourceType(resource["resource_type"])
            except ValueError:
                self._issue(issues, "UNKNOWN_RESOURCE_TYPE", "resource_incarnations", key,
                            "Resource type is not registered.")
                continue
            creator = connection.execute(
                "SELECT run_id, kind FROM action_attempts WHERE operation_id=?",
                (resource["created_by_operation_id"],),
            ).fetchone()
            if creator is None:
                self._issue(issues, "MISSING_CREATOR_ACTION", "resource_incarnations", key,
                            "Resource creator operation does not exist.")
            else:
                try:
                    creator_kind = ActionKind(creator["kind"])
                    definition = get_action_definition(creator_kind)
                    primary = connection.execute(
                        """SELECT run_id, resource_key, resource_type
                           FROM action_attempt_endpoints
                           WHERE operation_id=? AND endpoint_role='PRIMARY' AND endpoint_ordinal=0""",
                        (resource["created_by_operation_id"],),
                    ).fetchone()
                    if (
                        creator["run_id"] != resource["run_id"]
                        or creator_kind not in {
                            ActionKind.CREATE_WORKSPACE,
                            ActionKind.CREATE_PROFILE,
                            ActionKind.CREATE_IPC,
                            ActionKind.CREATE_JOB_OBJECT,
                            ActionKind.CREATE_WORKER,
                        }
                        or definition.primary_resource_type is not resource_type
                        or primary is None
                        or primary["resource_key"] != key
                        or primary["resource_type"] != resource_type.value
                        or primary["run_id"] != resource["run_id"]
                    ):
                        self._issue(issues, "CREATOR_BINDING_MISMATCH",
                                    "resource_incarnations", key,
                                    "Creator action is not the matching primary Create incarnation.")
                except (ValueError, KeyError):
                    self._issue(issues, "INVALID_CREATOR_ACTION",
                                "resource_incarnations", key,
                                "Creator action kind is not registered.")

        endpoint_rows = connection.execute(
            """SELECT run_id, resource_key, resource_type, resource_sequence
               FROM action_attempt_endpoints ORDER BY run_id, resource_key, resource_sequence"""
        ).fetchall()
        grouped: dict[tuple[str, str], list[int]] = {}
        for row in endpoint_rows:
            identity = (row["run_id"], row["resource_key"])
            grouped.setdefault(identity, []).append(row["resource_sequence"])
            incarnation = connection.execute(
                """SELECT resource_type FROM resource_incarnations
                   WHERE run_id=? AND resource_key=?""", identity
            ).fetchone()
            if incarnation is None or incarnation["resource_type"] != row["resource_type"]:
                self._issue(issues, "ENDPOINT_INCARNATION_MISMATCH",
                            "action_attempt_endpoints", f"{identity[0]}:{identity[1]}",
                            "Endpoint does not resolve to the exact resource incarnation.")
        counters = {
            (row["run_id"], row["resource_key"]): row["last_sequence"]
            for row in connection.execute("SELECT * FROM resource_sequence_counters")
        }
        for identity, sequences in grouped.items():
            ordered = sorted(sequences)
            if ordered != list(range(1, len(ordered) + 1)):
                self._issue(issues, "RESOURCE_SEQUENCE_GAP", "action_attempt_endpoints",
                            f"{identity[0]}:{identity[1]}",
                            "Resource endpoint sequences are not contiguous from 1.")
            if counters.get(identity) != max(ordered):
                self._issue(issues, "RESOURCE_COUNTER_MISMATCH",
                            "resource_sequence_counters", f"{identity[0]}:{identity[1]}",
                            "Counter does not equal the maximum committed endpoint sequence.")
        for identity, counter in counters.items():
            if identity not in grouped or counter < 1:
                self._issue(issues, "ORPHAN_RESOURCE_COUNTER",
                            "resource_sequence_counters", f"{identity[0]}:{identity[1]}",
                            "Counter has no endpoint history or is below one.")

    def _verify_prerequisites(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue]
    ) -> None:
        edges = connection.execute(
            """SELECT p.operation_id, p.prerequisite_operation_id,
                      a.run_id AS action_run, a.journal_order AS action_order,
                      a.semantic_payload, r.run_id AS prerequisite_run,
                      r.journal_order AS prerequisite_order, r.phase AS prerequisite_phase
               FROM action_attempt_prerequisites p
               JOIN action_attempts a ON a.operation_id=p.operation_id
               LEFT JOIN action_attempts r ON r.operation_id=p.prerequisite_operation_id"""
        ).fetchall()
        actual: dict[str, list[str]] = {}
        for edge in edges:
            op = edge["operation_id"]
            actual.setdefault(op, []).append(edge["prerequisite_operation_id"])
            if edge["prerequisite_run"] is None:
                self._issue(issues, "MISSING_PREREQUISITE", "action_attempt_prerequisites", op,
                            "Prerequisite operation does not exist.")
            elif edge["action_run"] != edge["prerequisite_run"]:
                self._issue(issues, "CROSS_RUN_PREREQUISITE",
                            "action_attempt_prerequisites", op,
                            "Prerequisite belongs to another Run.")
            elif edge["prerequisite_order"] >= edge["action_order"]:
                self._issue(issues, "NONCAUSAL_PREREQUISITE",
                            "action_attempt_prerequisites", op,
                            "Prerequisite is not earlier in journal order.")
            elif edge["prerequisite_phase"] != ActionPhase.CONFIRMED.value:
                self._issue(issues, "UNCONFIRMED_PREREQUISITE",
                            "action_attempt_prerequisites", op,
                            "Persisted prerequisite is not in CONFIRMED phase.")
        for attempt in connection.execute(
            "SELECT operation_id, kind, semantic_payload FROM action_attempts"
        ):
            op = attempt["operation_id"]
            try:
                payload = json.loads(attempt["semantic_payload"])
                expected = payload.get("prerequisite_operation_ids")
                if not isinstance(expected, list) or actual.get(op, []) != expected:
                    self._issue(issues, "PREREQUISITE_PAYLOAD_MISMATCH",
                                "action_attempt_prerequisites", op,
                                "Prerequisite edge set/order disagrees with canonical payload.")
                kind = ActionKind(attempt["kind"])
                definition = get_action_definition(kind)
                prerequisite_rows = connection.execute(
                    """SELECT a.kind, e.resource_key, e.resource_type
                       FROM action_attempt_prerequisites p
                       JOIN action_attempts a ON a.operation_id=p.prerequisite_operation_id
                       JOIN action_attempt_endpoints e ON e.operation_id=a.operation_id
                       WHERE p.operation_id=? ORDER BY p.rowid""", (op,)
                ).fetchall()
                for requirement in definition.requirements:
                    if requirement.endpoint_role == "primary":
                        targets = [payload.get("primary")]
                    elif requirement.endpoint_role == "related":
                        targets = payload.get("related", [])
                    else:
                        targets = payload.get("dependencies", [])
                    matching_targets = [
                        target for target in targets
                        if isinstance(target, dict)
                        and target.get("resource_type") == requirement.resource_type.value
                    ]
                    matched = any(
                        row["kind"] == requirement.kind.value
                        and row["resource_type"] == requirement.resource_type.value
                        and any(row["resource_key"] == target.get("resource_key")
                                for target in matching_targets)
                        for row in prerequisite_rows
                    )
                    if not matched:
                        self._issue(
                            issues, "MISSING_REGISTRY_PREREQUISITE",
                            "action_attempt_prerequisites", op,
                            f"Missing {requirement.kind.value} prerequisite for the exact "
                            f"{requirement.resource_type.value} dependency.",
                        )
            except (TypeError, ValueError, AttributeError, KeyError):
                continue



    def _verify_legacy_quarantine_obligation_coverage(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue]
    ) -> None:
        """Require the exact deterministic policy-v1 obligation set per archive row."""
        try:
            validate_policy_v1_registry()
        except LegacyQuarantinePolicyError as exc:
            self._issue(
                issues, "LEGACY_QUARANTINE_POLICY_REGISTRY_INVALID",
                "legacy_quarantine_obligations", "policy-v1",
                f"The frozen obligation policy registry is invalid: {exc}",
            )
            return

        archives = connection.execute(
            """SELECT operation_id, run_id, kind, resource_key, resource_type, phase
               FROM legacy_resource_operations_v2 ORDER BY operation_id, run_id"""
        ).fetchall()
        quarantines = connection.execute(
            """SELECT operation_id, run_id, reason_code
               FROM legacy_operation_quarantine ORDER BY operation_id, run_id"""
        ).fetchall()
        obligations = connection.execute(
            """SELECT obligation_id, operation_id, run_id, obligation_kind,
                      resource_type, resource_key, policy_version, blocks_lifecycle,
                      resolution_scope, allowed_evidence_classes_json
               FROM legacy_quarantine_obligations
               ORDER BY operation_id, run_id, obligation_kind, obligation_id"""
        ).fetchall()

        quarantine_by_binding = {
            (row["operation_id"], row["run_id"]): row for row in quarantines
        }
        actual_by_binding: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for row in obligations:
            actual_by_binding.setdefault((row["operation_id"], row["run_id"]), []).append(row)

        archive_bindings = {(row["operation_id"], row["run_id"]) for row in archives}
        for row in archives:
            binding = (row["operation_id"], row["run_id"])
            quarantine = quarantine_by_binding.get(binding)
            if quarantine is None:
                continue
            try:
                expected = build_legacy_quarantine_obligations(
                    operation_id=row["operation_id"],
                    run_id=row["run_id"],
                    operation_kind=row["kind"],
                    resource_type=row["resource_type"],
                    resource_key=row["resource_key"],
                    quarantine_reason_code=quarantine["reason_code"],
                    legacy_phase=row["phase"],
                )
            except (LegacyQuarantinePolicyError, TypeError, ValueError) as exc:
                self._issue(
                    issues, "LEGACY_QUARANTINE_POLICY_SOURCE_INVALID",
                    "legacy_resource_operations_v2", row["operation_id"],
                    f"Archived operation cannot be mapped to the frozen obligation policy: {exc}",
                )
                continue

            expected_by_id = {item.obligation_id: item for item in expected}
            actual_rows = actual_by_binding.pop(binding, [])
            actual_by_id: dict[str, sqlite3.Row] = {}
            logical_keys: set[tuple[str, str, str]] = set()
            for actual in actual_rows:
                obligation_id = actual["obligation_id"]
                if obligation_id in actual_by_id:
                    self._issue(
                        issues, "LEGACY_QUARANTINE_OBLIGATION_DUPLICATE_ID",
                        "legacy_quarantine_obligations", obligation_id,
                        "More than one persisted row has the same obligation identity.",
                    )
                actual_by_id[obligation_id] = actual
                logical_key = (
                    actual["obligation_kind"], actual["resource_type"],
                    actual["resource_key"],
                )
                if logical_key in logical_keys:
                    self._issue(
                        issues, "LEGACY_QUARANTINE_OBLIGATION_DUPLICATE_KIND",
                        "legacy_quarantine_obligations", obligation_id,
                        "The operation contains duplicate logical obligation identities.",
                    )
                logical_keys.add(logical_key)

            for obligation_id in sorted(expected_by_id.keys() - actual_by_id.keys()):
                self._issue(
                    issues, "LEGACY_QUARANTINE_OBLIGATION_MISSING",
                    "legacy_quarantine_obligations", obligation_id,
                    "A required policy-v1 obligation is missing for this archived operation.",
                )
            for obligation_id in sorted(actual_by_id.keys() - expected_by_id.keys()):
                self._issue(
                    issues, "LEGACY_QUARANTINE_OBLIGATION_UNEXPECTED",
                    "legacy_quarantine_obligations", obligation_id,
                    "A persisted obligation is not part of the exact policy-v1 set.",
                )

            for obligation_id in sorted(expected_by_id.keys() & actual_by_id.keys()):
                expected_item = expected_by_id[obligation_id]
                actual = actual_by_id[obligation_id]
                try:
                    evidence_classes = json.loads(actual["allowed_evidence_classes_json"])
                    evidence_valid = (
                        isinstance(evidence_classes, list)
                        and all(isinstance(item, str) for item in evidence_classes)
                    )
                except (TypeError, ValueError, json.JSONDecodeError):
                    evidence_classes = None
                    evidence_valid = False
                expected_fields = {
                    "operation_id": expected_item.operation_id,
                    "run_id": expected_item.run_id,
                    "obligation_kind": expected_item.obligation_kind,
                    "resource_type": expected_item.resource_type,
                    "resource_key": expected_item.resource_key,
                    "policy_version": expected_item.policy_version,
                    "blocks_lifecycle": int(expected_item.blocks_lifecycle),
                    "resolution_scope": expected_item.resolution_scope,
                }
                mismatches = [
                    field for field, expected_value in expected_fields.items()
                    if actual[field] != expected_value
                ]
                if not evidence_valid or evidence_classes != list(expected_item.allowed_evidence_classes):
                    mismatches.append("allowed_evidence_classes_json")
                if mismatches:
                    self._issue(
                        issues, "LEGACY_QUARANTINE_OBLIGATION_POLICY_MISMATCH",
                        "legacy_quarantine_obligations", obligation_id,
                        "Persisted obligation fields differ from policy-v1: "
                        + ", ".join(sorted(mismatches)) + ".",
                    )

        for binding, orphan_rows in actual_by_binding.items():
            if binding not in archive_bindings:
                for orphan in orphan_rows:
                    self._issue(
                        issues, "LEGACY_QUARANTINE_OBLIGATION_WITHOUT_ARCHIVE",
                        "legacy_quarantine_obligations", orphan["obligation_id"],
                        "Persisted obligation does not bind to an archived v2 operation.",
                    )

    def _verify_legacy_quarantine_event_chains(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue]
    ) -> None:
        """Validate every persisted obligation chain in this caller-owned snapshot.

        A structurally valid RECONCILED event is not evidence acceptance and
        never clears a quarantine seed. This method checks chain integrity only.
        """
        obligations = connection.execute(
            """SELECT obligation_id, operation_id, run_id, obligation_kind,
                      resource_type, resource_key, policy_version, blocks_lifecycle,
                      resolution_scope, allowed_evidence_classes_json
               FROM legacy_quarantine_obligations ORDER BY obligation_id"""
        ).fetchall()
        event_rows = connection.execute(
            """SELECT decision_id, obligation_id, operation_id, run_id, event_kind,
                      revision, prior_decision_id, actor_ref, authorization_decision_ref,
                      rationale, evidence_ref, evidence_sha256, evidence_class,
                      created_at_utc, decision_digest
               FROM legacy_quarantine_reconciliation_events
               ORDER BY obligation_id, revision, decision_id"""
        ).fetchall()
        events_by_obligation: dict[str, list[dict[str, Any]]] = {}
        for row in event_rows:
            obligation_id = row["obligation_id"]
            events_by_obligation.setdefault(obligation_id, []).append(dict(row))

        known_obligation_ids: set[str] = set()
        for row in obligations:
            obligation = dict(row)
            obligation_id = obligation["obligation_id"]
            known_obligation_ids.add(obligation_id)
            try:
                validate_reconciliation_event_chain(
                    obligation, events_by_obligation.pop(obligation_id, [])
                )
            except (LegacyQuarantineChainError, TypeError, ValueError, KeyError) as exc:
                self._issue(
                    issues, "LEGACY_QUARANTINE_EVENT_CHAIN_INVALID",
                    "legacy_quarantine_reconciliation_events",
                    str(obligation_id),
                    f"Obligation event chain failed structural validation: {exc}",
                )

        for orphan_id, orphan_events in events_by_obligation.items():
            self._issue(
                issues, "LEGACY_QUARANTINE_EVENT_WITHOUT_OBLIGATION",
                "legacy_quarantine_reconciliation_events", str(orphan_id),
                "Reconciliation events do not resolve to a persisted immutable obligation.",
            )

    def _verify_legacy_archive(
        self, connection: sqlite3.Connection, issues: list[VerificationIssue]
    ) -> None:
        archives = connection.execute(
            "SELECT operation_id, run_id FROM legacy_resource_operations_v2"
        ).fetchall()
        quarantines = connection.execute(
            "SELECT operation_id, run_id, reason_code, disposition FROM legacy_operation_quarantine"
        ).fetchall()
        quarantine_by_id = {row["operation_id"]: row for row in quarantines}
        archive_ids = {row["operation_id"] for row in archives}
        for row in archives:
            quarantine = quarantine_by_id.get(row["operation_id"])
            if quarantine is None:
                self._issue(issues, "LEGACY_OPERATION_NOT_QUARANTINED",
                            "legacy_resource_operations_v2", row["operation_id"],
                            "Archived v2 operation has no independent quarantine record.")
            elif (
                quarantine["run_id"] != row["run_id"]
                or quarantine["reason_code"] != "UNSEQUENCED_V2_HISTORY"
            ):
                self._issue(issues, "LEGACY_QUARANTINE_BINDING_MISMATCH",
                            "legacy_operation_quarantine", row["operation_id"],
                            "Quarantine Run/reason does not match its archived operation.")
        for row in quarantines:
            if row["operation_id"] not in archive_ids:
                self._issue(issues, "ORPHAN_LEGACY_QUARANTINE",
                            "legacy_operation_quarantine", row["operation_id"],
                            "Quarantine record has no archived v2 operation.")
            if row["disposition"] != "UNRESOLVED":
                self._issue(issues, "MUTATED_QUARANTINE_SEED",
                            "legacy_operation_quarantine", row["operation_id"],
                            "The immutable quarantine seed disposition must remain UNRESOLVED.")


__all__ = [
    "ActionV3VerificationError",
    "ActionV3VerificationReport",
    "SQLiteActionV3Verifier",
    "VerificationIssue",
]
