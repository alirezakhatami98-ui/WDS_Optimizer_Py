from __future__ import annotations

import json
import sqlite3

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_chain import (
    decision_digest,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_policy import (
    build_legacy_quarantine_obligations,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_verification import (
    SQLiteActionV3Verifier,
)


def _expected_obligations():
    return build_legacy_quarantine_obligations(
        operation_id="legacy-1", run_id="run-1",
        operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
        resource_key="workspace-1",
        quarantine_reason_code="UNSEQUENCED_V2_HISTORY", legacy_phase="CONFIRMED",
    )


def _resource_identity_id():
    return next(
        item.obligation_id for item in _expected_obligations()
        if item.obligation_kind == "RESOURCE_IDENTITY"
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
    for item in _expected_obligations():
        connection.execute(
            """INSERT INTO legacy_quarantine_obligations (
                obligation_id, operation_id, run_id, obligation_kind,
                resource_type, resource_key, policy_version, blocks_lifecycle,
                resolution_scope, allowed_evidence_classes_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                item.obligation_id, item.operation_id, item.run_id,
                item.obligation_kind, item.resource_type, item.resource_key,
                item.policy_version, int(item.blocks_lifecycle),
                item.resolution_scope,
                json.dumps(list(item.allowed_evidence_classes), separators=(",", ":")),
            ),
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
        "obligation_id": _resource_identity_id(),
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


def test_verifier_requires_exact_complete_policy_v1_obligation_set(tmp_path):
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
    connection.execute("PRAGMA foreign_keys=OFF")
    _insert_event(connection, _event())
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_delete")
    connection.execute(
        "DELETE FROM legacy_quarantine_obligations WHERE obligation_id=?",
        (_resource_identity_id(),),
    )
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    codes = {issue.code for issue in report.issues}
    assert "LEGACY_QUARANTINE_EVENT_WITHOUT_OBLIGATION" in codes
    assert "LEGACY_QUARANTINE_OBLIGATION_MISSING" in codes


def test_verifier_reports_missing_policy_obligation(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_delete")
    missing = next(
        item for item in _expected_obligations()
        if item.obligation_kind == "CLEANUP_OR_ABSENCE"
    )
    connection.execute(
        "DELETE FROM legacy_quarantine_obligations WHERE obligation_id=?",
        (missing.obligation_id,),
    )
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    assert "LEGACY_QUARANTINE_OBLIGATION_MISSING" in {
        issue.code for issue in report.issues
    }


def test_verifier_reports_unexpected_extra_obligation(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_insert")
    connection.execute(
        """INSERT INTO legacy_quarantine_obligations (
            obligation_id, operation_id, run_id, obligation_kind,
            resource_type, resource_key, policy_version, blocks_lifecycle,
            resolution_scope, allowed_evidence_classes_json
        ) VALUES (
            'extra-obligation', 'legacy-1', 'run-1', 'POLICY_EFFECTIVENESS',
            'WORKSPACE', 'workspace-1', 'LEGACY_QUARANTINE_OBLIGATIONS_V1',
            1, 'POLICY_EFFECTIVENESS', '["WORKSPACE_IDENTITY"]'
        )"""
    )
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    codes = {issue.code for issue in report.issues}
    assert "LEGACY_QUARANTINE_OBLIGATION_UNEXPECTED" in codes


def test_schema_rejects_duplicate_logical_obligation(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_insert")
    duplicate = next(
        item for item in _expected_obligations()
        if item.obligation_kind == "RESOURCE_IDENTITY"
    )
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
        connection.execute(
            """INSERT INTO legacy_quarantine_obligations (
                obligation_id, operation_id, run_id, obligation_kind,
                resource_type, resource_key, policy_version, blocks_lifecycle,
                resolution_scope, allowed_evidence_classes_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "duplicate-logical-obligation", duplicate.operation_id, duplicate.run_id,
                duplicate.obligation_kind, duplicate.resource_type, duplicate.resource_key,
                duplicate.policy_version, int(duplicate.blocks_lifecycle),
                duplicate.resolution_scope,
                json.dumps(list(duplicate.allowed_evidence_classes), separators=(",", ":")),
            ),
        )
    connection.rollback()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    assert report.valid


def test_verifier_reports_policy_field_mismatch(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_update")
    identity_id = _resource_identity_id()
    connection.execute(
        """UPDATE legacy_quarantine_obligations
           SET allowed_evidence_classes_json='["WORKSPACE_ABSENCE"]'
           WHERE obligation_id=?""",
        (identity_id,),
    )
    connection.commit()
    connection.close()

    report = SQLiteActionV3Verifier(path).verify()
    assert "LEGACY_QUARANTINE_OBLIGATION_POLICY_MISMATCH" in {
        issue.code for issue in report.issues
    }
