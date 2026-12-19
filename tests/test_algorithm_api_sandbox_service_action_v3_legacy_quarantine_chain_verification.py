from __future__ import annotations

import sqlite3

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_chain import (
    decision_digest,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_verification import (
    SQLiteActionV3Verifier,
)


def _database(tmp_path):
    path = tmp_path / "chain-verification.sqlite3"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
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
    connection.commit()
    connection.close()
    return path


def _event(*, digest_override=None):
    value = {
        "decision_id": "decision-1",
        "obligation_id": "obligation-1",
        "operation_id": "legacy-1",
        "run_id": "run-1",
        "event_kind": "RECONCILED",
        "revision": 1,
        "prior_decision_id": None,
        "actor_ref": "operator:1",
        "authorization_decision_ref": "authorization:1",
        "rationale": "reviewed evidence",
        "evidence_ref": "evidence://bundle/1",
        "evidence_sha256": "b" * 64,
        "evidence_class": "WORKSPACE_IDENTITY",
        "created_at_utc": "2026-12-19T00:00:00Z",
    }
    value["decision_digest"] = digest_override or decision_digest(value)
    return value


def _insert_event(connection, event):
    connection.execute(
        """INSERT INTO legacy_quarantine_reconciliation_events (
            decision_id, obligation_id, operation_id, run_id, event_kind,
            revision, prior_decision_id, actor_ref, authorization_decision_ref,
            rationale, evidence_ref, evidence_sha256, evidence_class,
            created_at_utc, decision_digest
        ) VALUES (
            :decision_id, :obligation_id, :operation_id, :run_id, :event_kind,
            :revision, :prior_decision_id, :actor_ref, :authorization_decision_ref,
            :rationale, :evidence_ref, :evidence_sha256, :evidence_class,
            :created_at_utc, :decision_digest
        )""",
        event,
    )


def test_verifier_reads_empty_obligation_chain_in_its_existing_snapshot(tmp_path):
    path = _database(tmp_path)
    report = SQLiteActionV3Verifier(path).verify()
    assert report.valid
    assert report.quarantine_count == 1


def test_verifier_accepts_structurally_valid_chain_without_clearing_quarantine(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    _insert_event(connection, _event())
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    assert report.valid
    # The verifier does not mutate the immutable quarantine seed.
    check = sqlite3.connect(path)
    try:
        assert check.execute(
            "SELECT disposition FROM legacy_operation_quarantine WHERE operation_id='legacy-1'"
        ).fetchone()[0] == "UNRESOLVED"
    finally:
        check.close()


def test_verifier_reports_semantically_invalid_decision_digest(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    _insert_event(connection, _event(digest_override="c" * 64))
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    assert not report.valid
    assert "LEGACY_QUARANTINE_EVENT_CHAIN_INVALID" in {
        issue.code for issue in report.issues
    }


def test_verifier_reports_event_without_obligation(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    # Construct deliberate on-disk corruption with FK enforcement disabled
    # before the transaction begins; normal application connections keep it on.
    connection.execute("PRAGMA foreign_keys=OFF")
    _insert_event(connection, _event())
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_delete")
    connection.execute(
        "DELETE FROM legacy_quarantine_obligations WHERE obligation_id='obligation-1'"
    )
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    assert not report.valid
    assert "LEGACY_QUARANTINE_EVENT_WITHOUT_OBLIGATION" in {
        issue.code for issue in report.issues
    }
