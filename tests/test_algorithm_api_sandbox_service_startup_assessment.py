from __future__ import annotations

import sqlite3
import uuid

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import (
    CapacityState, RunState, ServiceState,
)
from wds_optimizer.algorithm_api.sandbox.service_startup_assessment import (
    assess_service_startup,
)
from wds_optimizer.algorithm_api.sandbox.service_startup_readiness import (
    StartupGate, StartupGateStatus,
)
from wds_optimizer.algorithm_api.sandbox.service_store_dispatch import (
    open_service_store,
)
from wds_optimizer.algorithm_api.sandbox.service_state_store import (
    ResourceOperationKind,
)


NOW = "2026-12-17T00:00:00Z"


def _v2_selection(tmp_path):
    return open_service_store(
        tmp_path / "service-v2.sqlite3",
        service_instance_id="service-assessment-v2",
    )


def _reserve_v2_run(store):
    request = {
        "protocol_version": 1,
        "connection_id": "2b6f3b4e-2c90-4c7f-9f22-19ec4b8a2d01",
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
    return store.reserve_create_run(
        request, "host-install-test", now_utc=NOW,
    )[1]


def _v3_selection(tmp_path, *, recovery_required=0):
    path = tmp_path / "service-v3.sqlite3"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-assessment-v3', ?)""",
        (NOW,),
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-v3', 'owner', 'standard-v1', ?, ?, NULL,
                   0, ?, ?, NULL, ?)""",
        ("a" * 64, RunState.REQUESTED.value, NOW, NOW, recovery_required),
    )
    connection.commit()
    connection.close()
    return open_service_store(path)


def _gate(report, gate):
    return next(item for item in report.readiness.gate_results if item.gate is gate)


def test_v2_clean_recovery_review_is_verified_but_service_remains_degraded(tmp_path):
    selection = _v2_selection(tmp_path)

    report = assess_service_startup(selection, now_utc=NOW)

    assert report.schema_version == 2
    assert report.service_instance_id == "service-assessment-v2"
    assert report.review_completed
    assert report.unresolved_run_ids == ()
    assert _gate(report, StartupGate.DATABASE_SELECTION).status is StartupGateStatus.VERIFIED
    assert _gate(report, StartupGate.JOURNAL_INTEGRITY).status is StartupGateStatus.VERIFIED
    assert _gate(report, StartupGate.RECOVERY_REVIEW).status is StartupGateStatus.VERIFIED
    assert _gate(report, StartupGate.HOST_AUTHENTICATION).status is StartupGateStatus.UNVERIFIED
    assert report.readiness.service_state is ServiceState.DEGRADED
    assert report.readiness.capacity_state is CapacityState.UNKNOWN


def test_v2_pending_resource_requires_operator_review_and_never_enables_capacity(tmp_path):
    selection = _v2_selection(tmp_path)
    run = _reserve_v2_run(selection.store)
    selection.store.begin_resource_operation(
        run.run_id, ResourceOperationKind.CREATE_WORKSPACE,
        "workspace-pending", now_utc=NOW,
    )

    report = assess_service_startup(selection, now_utc=NOW)

    assert report.review_completed
    assert report.unresolved_run_ids == (run.run_id,)
    assert report.readiness.operator_review_required
    assert _gate(report, StartupGate.RECOVERY_REVIEW).status is StartupGateStatus.UNVERIFIED
    assert report.readiness.service_state is ServiceState.DEGRADED
    assert report.readiness.capacity_state is CapacityState.UNKNOWN


def test_v3_clean_recovery_review_is_verified_but_native_gates_remain_unverified(tmp_path):
    selection = _v3_selection(tmp_path)

    report = assess_service_startup(selection, now_utc=NOW)

    assert report.schema_version == 3
    assert report.service_instance_id == "service-assessment-v3"
    assert report.review_completed
    assert report.unresolved_run_ids == ()
    assert _gate(report, StartupGate.JOURNAL_INTEGRITY).status is StartupGateStatus.VERIFIED
    assert _gate(report, StartupGate.RECOVERY_REVIEW).status is StartupGateStatus.VERIFIED
    assert report.readiness.service_state is ServiceState.DEGRADED
    assert report.readiness.capacity_state is CapacityState.UNKNOWN


def test_v3_recovery_flag_is_preserved_as_operator_review_requirement(tmp_path):
    selection = _v3_selection(tmp_path, recovery_required=1)

    report = assess_service_startup(selection, now_utc=NOW)

    assert report.review_completed
    assert report.unresolved_run_ids == ("run-v3",)
    assert report.readiness.operator_review_required
    assert _gate(report, StartupGate.RECOVERY_REVIEW).status is StartupGateStatus.UNVERIFIED
    assert report.readiness.capacity_state is CapacityState.UNKNOWN


def test_v3_reviewer_failure_fails_closed_without_leaking_exception(
    tmp_path, monkeypatch,
):
    import wds_optimizer.algorithm_api.sandbox.service_startup_assessment as module

    selection = _v3_selection(tmp_path)

    def fail(*_args, **_kwargs):
        raise RuntimeError("private database path must not escape")

    monkeypatch.setattr(module, "review_v3_startup_recovery", fail)

    report = assess_service_startup(selection, now_utc=NOW)

    assert not report.review_completed
    assert report.recovery_issue_code == "V3_STARTUP_REVIEW_FAILED"
    assert _gate(report, StartupGate.JOURNAL_INTEGRITY).status is StartupGateStatus.FAILED
    assert _gate(report, StartupGate.RECOVERY_REVIEW).status is StartupGateStatus.FAILED
    assert report.readiness.service_state is ServiceState.UNAVAILABLE
    assert report.readiness.capacity_state is CapacityState.UNKNOWN
    assert "private" not in repr(report)
