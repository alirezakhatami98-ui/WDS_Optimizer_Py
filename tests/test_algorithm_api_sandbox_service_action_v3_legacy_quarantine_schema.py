import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)


def _seed_workspace_obligation(connection):
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute(
        """INSERT INTO runs VALUES (
            'run-1', 'owner-1', 'standard-v1', ?, 'RELEASED',
            NULL, 1, 't', 't', NULL, 0
        )""",
        ("a" * 64,),
    )
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2 (
            operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code
        ) VALUES (
            'legacy-1', 'run-1', 'CREATE_WORKSPACE', 'workspace-1',
            'WORKSPACE', 'corr-1', 'CONFIRMED', 1, 't', 't', NULL
        )"""
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-1', 'run-1', 'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', 't')"""
    )
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_insert")
    connection.execute(
        """INSERT INTO legacy_quarantine_obligations (
            obligation_id, operation_id, run_id, obligation_kind,
            resource_type, resource_key, policy_version, blocks_lifecycle,
            resolution_scope, allowed_evidence_classes_json
        ) VALUES (
            'obligation-1', 'legacy-1', 'run-1', 'RESOURCE_IDENTITY',
            'WORKSPACE', 'workspace-1', 'LEGACY_QUARANTINE_OBLIGATIONS_V1',
            1, 'RESOURCE_IDENTITY', '["WORKSPACE_IDENTITY"]'
        )"""
    )
    connection.execute(
        """CREATE TRIGGER legacy_quarantine_obligations_no_insert
           BEFORE INSERT ON legacy_quarantine_obligations
           BEGIN SELECT RAISE(ABORT, 'legacy quarantine obligations are immutable'); END"""
    )


def _insert_event(
    connection, *, decision_id, event_kind, revision, prior_decision_id,
    evidence=True,
):
    connection.execute(
        """INSERT INTO legacy_quarantine_reconciliation_events (
            decision_id, obligation_id, operation_id, run_id, event_kind,
            revision, prior_decision_id, actor_ref, authorization_decision_ref,
            rationale, evidence_ref, evidence_sha256, evidence_class,
            created_at_utc, decision_digest
        ) VALUES (?, 'obligation-1', 'legacy-1', 'run-1', ?, ?, ?,
                  'operator:1', 'authorization:1', 'reviewed evidence',
                  ?, ?, ?, '2026-12-19T00:00:00Z', ?)""",
        (
            decision_id,
            event_kind,
            revision,
            prior_decision_id,
            "evidence://bundle/1" if evidence else None,
            "b" * 64 if evidence else None,
            "WORKSPACE_IDENTITY" if evidence else None,
            "c" * 64,
        ),
    )


def test_schema_v3_contains_obligation_and_event_tables_with_exact_columns(tmp_path):
    store = SQLiteProductionActionSchemaV3(tmp_path / "schema.sqlite3")
    connection = sqlite3.connect(store.database_path)
    try:
        assert tuple(
            row[1] for row in connection.execute(
                "PRAGMA table_info(legacy_quarantine_obligations)"
            )
        ) == (
            "obligation_id", "operation_id", "run_id", "obligation_kind",
            "resource_type", "resource_key", "policy_version", "blocks_lifecycle",
            "resolution_scope", "allowed_evidence_classes_json",
        )
        assert tuple(
            row[1] for row in connection.execute(
                "PRAGMA table_info(legacy_quarantine_reconciliation_events)"
            )
        ) == (
            "decision_id", "obligation_id", "operation_id", "run_id", "event_kind",
            "revision", "prior_decision_id", "actor_ref", "authorization_decision_ref",
            "rationale", "evidence_ref", "evidence_sha256", "evidence_class",
            "created_at_utc", "decision_digest",
        )
        SQLiteProductionActionSchemaV3.verify_connection(connection)
    finally:
        connection.close()


def test_obligation_event_and_quarantine_seed_are_immutable(tmp_path):
    store = SQLiteProductionActionSchemaV3(tmp_path / "immutable.sqlite3")
    connection = sqlite3.connect(store.database_path)
    try:
        _seed_workspace_obligation(connection)
        _insert_event(
            connection, decision_id="decision-1", event_kind="RECONCILED",
            revision=1, prior_decision_id=None,
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="obligations are immutable"):
            connection.execute(
                """INSERT INTO legacy_quarantine_obligations (
                    obligation_id, operation_id, run_id, obligation_kind,
                    resource_type, resource_key, policy_version, blocks_lifecycle,
                    resolution_scope, allowed_evidence_classes_json
                ) VALUES (
                    'obligation-extra', 'legacy-1', 'run-1', 'CURRENT_RESOURCE_STATE',
                    'WORKSPACE', 'workspace-1', 'LEGACY_QUARANTINE_OBLIGATIONS_V1',
                    1, 'CURRENT_RESOURCE_STATE', '["WORKSPACE_FILESYSTEM_STATE"]'
                )"""
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="obligations are immutable"):
            connection.execute(
                "UPDATE legacy_quarantine_obligations SET blocks_lifecycle=0 "
                "WHERE obligation_id='obligation-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="obligations are immutable"):
            connection.execute(
                "DELETE FROM legacy_quarantine_obligations WHERE obligation_id='obligation-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE legacy_quarantine_reconciliation_events SET rationale='changed' "
                "WHERE decision_id='decision-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM legacy_quarantine_reconciliation_events WHERE decision_id='decision-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="seed is immutable"):
            connection.execute(
                "UPDATE legacy_operation_quarantine SET disposition='RECONCILED' "
                "WHERE operation_id='legacy-1'"
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="seed is immutable"):
            connection.execute(
                "DELETE FROM legacy_operation_quarantine WHERE operation_id='legacy-1'"
            )
    finally:
        connection.close()


def test_event_chain_requires_contiguous_revisions_exact_predecessor_and_alternation(tmp_path):
    store = SQLiteProductionActionSchemaV3(tmp_path / "chain.sqlite3")
    connection = sqlite3.connect(store.database_path)
    try:
        _seed_workspace_obligation(connection)
        _insert_event(
            connection, decision_id="decision-1", event_kind="RECONCILED",
            revision=1, prior_decision_id=None,
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="revision is not contiguous"):
            _insert_event(
                connection, decision_id="decision-gap", event_kind="REOPENED",
                revision=3, prior_decision_id="decision-1", evidence=False,
            )
        connection.rollback()

        with pytest.raises(sqlite3.IntegrityError, match="predecessor is not the chain head"):
            _insert_event(
                connection, decision_id="decision-wrong-parent", event_kind="REOPENED",
                revision=2, prior_decision_id="not-the-head", evidence=False,
            )
        connection.rollback()

        _insert_event(
            connection, decision_id="decision-2", event_kind="REOPENED",
            revision=2, prior_decision_id="decision-1", evidence=False,
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="event kinds must alternate"):
            _insert_event(
                connection, decision_id="decision-3", event_kind="REOPENED",
                revision=3, prior_decision_id="decision-2", evidence=False,
            )
        connection.rollback()

        _insert_event(
            connection, decision_id="decision-3", event_kind="RECONCILED",
            revision=3, prior_decision_id="decision-2",
        )
        connection.commit()
        assert connection.execute(
            """SELECT revision, event_kind, prior_decision_id
               FROM legacy_quarantine_reconciliation_events
               ORDER BY revision"""
        ).fetchall() == [
            (1, "RECONCILED", None),
            (2, "REOPENED", "decision-1"),
            (3, "RECONCILED", "decision-2"),
        ]
    finally:
        connection.close()


def test_event_schema_rejects_missing_reconciliation_evidence_and_bad_binding(tmp_path):
    store = SQLiteProductionActionSchemaV3(tmp_path / "binding.sqlite3")
    connection = sqlite3.connect(store.database_path)
    try:
        _seed_workspace_obligation(connection)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO legacy_quarantine_reconciliation_events (
                    decision_id, obligation_id, operation_id, run_id, event_kind,
                    revision, prior_decision_id, actor_ref, authorization_decision_ref,
                    rationale, evidence_ref, evidence_sha256, evidence_class,
                    created_at_utc, decision_digest
                ) VALUES (
                    'decision-1', 'obligation-1', 'legacy-1', 'run-1',
                    'RECONCILED', 1, NULL, 'operator:1', 'authorization:1',
                    'no evidence', NULL, NULL, NULL, 't', ?
                )""",
                ("c" * 64,),
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO legacy_quarantine_reconciliation_events (
                    decision_id, obligation_id, operation_id, run_id, event_kind,
                    revision, prior_decision_id, actor_ref, authorization_decision_ref,
                    rationale, evidence_ref, evidence_sha256, evidence_class,
                    created_at_utc, decision_digest
                ) VALUES (
                    'decision-2', 'obligation-1', 'legacy-1', 'run-wrong',
                    'RECONCILED', 1, NULL, 'operator:1', 'authorization:1',
                    'wrong run', 'evidence://bundle/1', ?, 'WORKSPACE_IDENTITY',
                    't', ?
                )""",
                ("b" * 64, "c" * 64),
            )
    finally:
        connection.close()


def test_event_chain_rejects_insert_or_replace_identity_collision(tmp_path):
    store = SQLiteProductionActionSchemaV3(tmp_path / "replace.sqlite3")
    connection = sqlite3.connect(store.database_path)
    try:
        _seed_workspace_obligation(connection)
        _insert_event(
            connection, decision_id="decision-1", event_kind="RECONCILED",
            revision=1, prior_decision_id=None,
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="event identity already exists"):
            connection.execute(
                """INSERT OR REPLACE INTO legacy_quarantine_reconciliation_events (
                    decision_id, obligation_id, operation_id, run_id, event_kind,
                    revision, prior_decision_id, actor_ref, authorization_decision_ref,
                    rationale, evidence_ref, evidence_sha256, evidence_class,
                    created_at_utc, decision_digest
                ) VALUES (
                    'decision-1', 'obligation-1', 'legacy-1', 'run-1',
                    'RECONCILED', 1, NULL, 'operator:1', 'authorization:1',
                    'replacement attempt', 'evidence://bundle/2', ?, 'WORKSPACE_IDENTITY',
                    '2026-12-19T00:00:00Z', ?
                )""",
                ("d" * 64, "e" * 64),
            )
        connection.rollback()
        assert connection.execute(
            "SELECT rationale FROM legacy_quarantine_reconciliation_events "
            "WHERE decision_id='decision-1'"
        ).fetchone()[0] == "reviewed evidence"
    finally:
        connection.close()
