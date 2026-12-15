from __future__ import annotations

import uuid
import sqlite3

from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    LegacyResourceOperationRecord,
    ResourceOperationKind,
    SQLiteServiceStateStore,
    TransitionReason,
)

NOW = "2026-12-15T18:00:00Z"
CONNECTION_ID = "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01"


def _create_request():
    return {
        "protocol_version": 1,
        "connection_id": CONNECTION_ID,
        "sequence": 1,
        "request_id": str(uuid.uuid4()),
        "operation": "CreateRun",
        "run_id": None,
        "payload": {
            "requested_profile": "standard-v1",
            "plugin_snapshot_sha256": "a" * 64,
            "idempotency_key": str(uuid.uuid4()),
        },
    }


def test_explicit_legacy_read_apis_preserve_v2_behavior(tmp_path):
    database = tmp_path / "state.sqlite3"
    store = SQLiteServiceStateStore(database)
    run = store.reserve_create_run(_create_request(), "host-install-01", now_utc=NOW)[1]
    operation = store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-legacy-01", now_utc=NOW,
    )

    explicit_rows = store.list_legacy_resource_operations(run.run_id)
    compatibility_rows = store.list_resource_operations(run.run_id)

    assert explicit_rows == compatibility_rows == (operation,)
    assert isinstance(explicit_rows[0], LegacyResourceOperationRecord)
    assert store.list_legacy_recovery_candidates() == store.list_recovery_candidates()
    assert run.run_id in {item.run_id for item in store.list_legacy_recovery_candidates()}

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_explicit_legacy_reads_are_read_only(tmp_path):
    database = tmp_path / "state.sqlite3"
    store = SQLiteServiceStateStore(database)
    run = store.reserve_create_run(_create_request(), "host-install-01", now_utc=NOW)
    run = run[1]
    store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-legacy-02", now_utc=NOW,
    )
    before = store.list_legacy_resource_operations(run.run_id)

    store.list_legacy_resource_operations(run.run_id)
    store.list_legacy_recovery_candidates()

    assert store.list_legacy_resource_operations(run.run_id) == before
    assert store.get_run(run.run_id).state is RunState.REQUESTED
