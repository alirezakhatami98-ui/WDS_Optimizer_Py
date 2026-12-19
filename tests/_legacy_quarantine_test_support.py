from __future__ import annotations

import json
import sqlite3

from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_policy import (
    build_legacy_quarantine_obligations,
)


def insert_policy_v1_obligations(
    connection: sqlite3.Connection,
    *,
    operation_id: str,
    run_id: str,
    operation_kind: str,
    resource_type: str,
    resource_key: str,
    legacy_phase: str,
    quarantine_reason_code: str = "UNSEQUENCED_V2_HISTORY",
) -> None:
    """Seed exact immutable policy-v1 obligations in a disposable test fixture."""
    obligations = build_legacy_quarantine_obligations(
        operation_id=operation_id,
        run_id=run_id,
        operation_kind=operation_kind,
        resource_type=resource_type,
        resource_key=resource_key,
        quarantine_reason_code=quarantine_reason_code,
        legacy_phase=legacy_phase,
    )
    connection.execute("DROP TRIGGER legacy_quarantine_obligations_no_insert")
    try:
        for item in obligations:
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
    finally:
        connection.execute(
            """CREATE TRIGGER legacy_quarantine_obligations_no_insert
               BEFORE INSERT ON legacy_quarantine_obligations
               BEGIN SELECT RAISE(ABORT, 'legacy quarantine obligations are immutable'); END"""
        )
