from __future__ import annotations

import json
import sqlite3

import pytest


from wds_optimizer.algorithm_api.sandbox.service_action_persistence import ActionIntentRequest
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind, ActionPhase, ResourceEndpoint, ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_legacy_quarantine_chain import (
    decision_digest,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
    SQLiteProductionV3LifecycleReviewer,
)
from _legacy_quarantine_test_support import insert_policy_v1_obligations

from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_schema import (
    SQLiteProductionActionSchemaV3,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_production_store import (
    SQLiteProductionActionV3Store, SQLiteProductionActionV3Verifier,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
    ActionV3PrerequisiteError,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


def _database(tmp_path):
    path = tmp_path / "lifecycle-v3.db"
    SQLiteProductionActionSchemaV3(path)
    connection = sqlite3.connect(path)
    connection.execute(
        """INSERT INTO store_metadata
           (singleton_id, service_instance_id, created_at_utc)
           VALUES (1, 'service-lifecycle-test', '2026-12-16T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO runs
           (run_id, owner_ref, requested_profile, plugin_snapshot_sha256,
            state, failure_code, state_version, created_at_utc, updated_at_utc,
            expires_at_utc, recovery_required)
           VALUES ('run-life', 'owner', 'standard-v1', ?, ?, NULL, 0, ?, ?, NULL, 1)""",
        ("a" * 64, RunState.REQUESTED.value,
         "2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.commit()
    connection.close()
    return path


def _reviewer(path):
    store = SQLiteProductionActionV3Store(path)
    verifier = SQLiteProductionActionV3Verifier(path)
    return store, SQLiteProductionV3LifecycleReviewer(store, verifier)


def _create_workspace(store, operation_id="create-ws"):
    return store.create_intent(ActionIntentRequest(
        operation_id=operation_id,
        run_id="run-life",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=ResourceEndpoint("run-life", "workspace-1", ResourceType.WORKSPACE),
        correlation_id=f"corr-{operation_id}",
    ))


def _confirm(store, attempt):
    applied = store.transition_phase(
        attempt.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.APPLIED_UNCONFIRMED,
    )
    return store.transition_phase(
        applied.operation_id,
        expected_phase=ActionPhase.APPLIED_UNCONFIRMED,
        expected_version=1,
        target_phase=ActionPhase.CONFIRMED,
    )


def test_lifecycle_requires_confirmed_closure_for_materialized_workspace(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _confirm(store, _create_workspace(store))

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert result.unresolved_action_operation_ids == ()
    assert result.unclosed_resources[0].resource_key == "workspace-1"
    assert result.unclosed_resources[0].confirmed_create_operation_ids == ("create-ws",)


def test_lifecycle_accepts_exact_confirmed_workspace_closure(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    created = _confirm(store, _create_workspace(store))
    release = store.create_intent(ActionIntentRequest(
        operation_id="release-ws",
        run_id="run-life",
        kind=ActionKind.RELEASE_WORKSPACE,
        primary=ResourceEndpoint("run-life", "workspace-1", ResourceType.WORKSPACE),
        correlation_id="corr-release-ws",
        prerequisite_operation_ids=(created.operation_id,),
    ))
    _confirm(store, release)

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert result.unclosed_resources == ()


def test_lifecycle_does_not_require_closure_when_all_create_attempts_confirm_no_effect(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    attempt = _create_workspace(store)
    store.transition_phase(
        attempt.operation_id,
        expected_phase=ActionPhase.INTENT_RECORDED,
        expected_version=0,
        target_phase=ActionPhase.NO_EFFECT_CONFIRMED,
    )

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert result.unclosed_resources == ()


def test_lifecycle_reports_unresolved_attempt_separately_from_resource_closure(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _create_workspace(store)

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.ACTION_ATTEMPTS_UNRESOLVED
    assert result.unresolved_action_operation_ids == ("create-ws",)
    # It is not classified as materialized until a Create attempt is CONFIRMED.
    assert result.unclosed_resources == ()


def test_lifecycle_keeps_legacy_quarantine_as_an_independent_blocker(tmp_path):
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-life', 'run-life', 'CREATE_WORKSPACE', 'old-ws',
                   'WORKSPACE', 'old-corr', 'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-life', 'run-life', 'UNSEQUENCED_V2_HISTORY',
                   'UNRESOLVED', '2026-12-16T00:00:00Z')"""
    )
    insert_policy_v1_obligations(
        connection, operation_id="legacy-life", run_id="run-life",
        operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
        resource_key="old-ws", legacy_phase="INTENT_RECORDED",
    )
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()
    _, reviewer = _reviewer(path)

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert result.unresolved_legacy_operation_ids == ("legacy-life",)


def _persisted_attempt(operation_id, kind, phase, endpoints, journal_order):
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
        PersistedActionEndpoint, PersistedActionIntent,
    )

    return PersistedActionIntent(
        operation_id=operation_id,
        run_id="run-life",
        kind=kind,
        phase=phase,
        phase_version=2 if phase is ActionPhase.CONFIRMED else 0,
        correlation_id=f"corr-{operation_id}",
        semantic_digest="b" * 64,
        journal_order=journal_order,
        endpoints=tuple(
            PersistedActionEndpoint(role, ordinal, endpoint, ordinal + 1)
            for role, ordinal, endpoint in endpoints
        ),
        prerequisite_operation_ids=(),
        created_at_utc="2026-12-16T00:00:00Z",
        updated_at_utc="2026-12-16T00:00:00Z",
    )


def test_lifecycle_requires_exact_resource_identity_for_every_closure_kind():
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
        classify_v3_lifecycle,
    )
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
        PersistedResourceIncarnation,
    )

    cases = (
        (ResourceType.WORKSPACE, ActionKind.CREATE_WORKSPACE,
         ActionKind.RELEASE_WORKSPACE, "PRIMARY"),
        (ResourceType.APPCONTAINER_PROFILE, ActionKind.CREATE_PROFILE,
         ActionKind.DELETE_PROFILE, "PRIMARY"),
        (ResourceType.IPC_ENDPOINT, ActionKind.CREATE_IPC,
         ActionKind.CLOSE_IPC, "PRIMARY"),
        (ResourceType.JOB_OBJECT, ActionKind.CREATE_JOB_OBJECT,
         ActionKind.TERMINATE_JOB, "PRIMARY"),
        (ResourceType.WORKER_PROCESS, ActionKind.CREATE_WORKER,
         ActionKind.TERMINATE_PROCESS, "PRIMARY"),
    )
    for index, (resource_type, create_kind, close_kind, close_role) in enumerate(cases):
        endpoint = ResourceEndpoint("run-life", f"resource-{index}", resource_type)
        create = _persisted_attempt(
            f"create-{index}", create_kind, ActionPhase.CONFIRMED,
            (("PRIMARY", 0, endpoint),), 1,
        )
        # A closure with a different resource key must never close this incarnation.
        wrong_endpoint = ResourceEndpoint(
            "run-life", f"wrong-{index}", resource_type
        )
        close = _persisted_attempt(
            f"close-{index}", close_kind, ActionPhase.CONFIRMED,
            ((close_role, 0, wrong_endpoint),), 2,
        )
        resource = PersistedResourceIncarnation(
            run_id="run-life",
            resource_key=endpoint.resource_key,
            resource_type=resource_type,
            created_by_operation_id=create.operation_id,
            created_at_utc="2026-12-16T00:00:00Z",
        )

        result = classify_v3_lifecycle(
            run_id="run-life",
            service_instance_id="service-test",
            run_state=RunState.REQUESTED,
            attempts=(create, close),
            resources=(resource,),
            legacy_quarantine=(),
        )

        assert result.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
        assert len(result.unclosed_resources) == 1
        assert result.unclosed_resources[0].resource_key == endpoint.resource_key


def test_lifecycle_accepts_worker_closure_only_when_related_endpoint_is_exact():
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
        classify_v3_lifecycle,
    )
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
        PersistedResourceIncarnation,
    )

    worker = ResourceEndpoint("run-life", "worker-exact", ResourceType.WORKER_PROCESS)
    job = ResourceEndpoint("run-life", "job-exact", ResourceType.JOB_OBJECT)
    wrong_worker = ResourceEndpoint("run-life", "worker-other", ResourceType.WORKER_PROCESS)
    create = _persisted_attempt(
        "create-worker", ActionKind.CREATE_WORKER, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, worker),), 1,
    )
    terminate_wrong_pair = _persisted_attempt(
        "terminate-wrong-pair", ActionKind.TERMINATE_JOB, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, job), ("RELATED", 0, wrong_worker)), 2,
    )
    resource = PersistedResourceIncarnation(
        run_id="run-life",
        resource_key=worker.resource_key,
        resource_type=ResourceType.WORKER_PROCESS,
        created_by_operation_id=create.operation_id,
        created_at_utc="2026-12-16T00:00:00Z",
    )

    result = classify_v3_lifecycle(
        run_id="run-life",
        service_instance_id="service-test",
        run_state=RunState.REQUESTED,
        attempts=(create, terminate_wrong_pair),
        resources=(resource,),
        legacy_quarantine=(),
    )

    assert result.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert result.unclosed_resources[0].resource_key == "worker-exact"



def test_lifecycle_accepts_worker_closure_by_exact_job_worker_pair():
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
        classify_v3_lifecycle,
    )
    from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
        PersistedResourceIncarnation,
    )

    worker = ResourceEndpoint("run-life", "worker-exact", ResourceType.WORKER_PROCESS)
    job = ResourceEndpoint("run-life", "job-exact", ResourceType.JOB_OBJECT)
    create = _persisted_attempt(
        "create-worker", ActionKind.CREATE_WORKER, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, worker),), 1,
    )
    terminate_job = _persisted_attempt(
        "terminate-job", ActionKind.TERMINATE_JOB, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, job), ("RELATED", 0, worker)), 2,
    )
    resource = PersistedResourceIncarnation(
        run_id="run-life",
        resource_key=worker.resource_key,
        resource_type=ResourceType.WORKER_PROCESS,
        created_by_operation_id=create.operation_id,
        created_at_utc="2026-12-16T00:00:00Z",
    )

    result = classify_v3_lifecycle(
        run_id="run-life",
        service_instance_id="service-test",
        run_state=RunState.REQUESTED,
        attempts=(create, terminate_job),
        resources=(resource,),
        legacy_quarantine=(),
    )

    assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert result.unclosed_resources == ()


def _insert_legacy_operation_with_quarantine_seed(
    path, *, operation_id, kind, resource_key, phase,
):
    """Seed an archived-v2 row and its reconciled quarantine without v3 conversion."""
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DROP TRIGGER legacy_archive_no_insert")
        connection.execute(
            """INSERT INTO legacy_resource_operations_v2
               (operation_id, run_id, kind, resource_key, resource_type,
                correlation_id, phase, attempt_count, created_at_utc,
                updated_at_utc, result_code)
               VALUES (?, 'run-life', ?, ?, 'WORKSPACE', ?, ?, 1, ?, ?, NULL)""",
            (
                operation_id, kind, resource_key, f"legacy-corr-{operation_id}",
                phase, "2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z",
            ),
        )
        connection.execute(
            """INSERT INTO legacy_operation_quarantine
               (operation_id, run_id, reason_code, disposition, created_at_utc)
               VALUES (?, 'run-life', 'UNSEQUENCED_V2_HISTORY',
                       'UNRESOLVED', '2026-12-16T00:00:00Z')""",
            (operation_id,),
        )
        insert_policy_v1_obligations(
            connection, operation_id=operation_id, run_id="run-life",
            operation_kind=kind, resource_type="WORKSPACE",
            resource_key=resource_key, legacy_phase=phase,
        )
        connection.execute(
            """CREATE TRIGGER legacy_archive_no_insert
               BEFORE INSERT ON legacy_resource_operations_v2
               BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
        )
        connection.commit()
    finally:
        connection.close()


def test_archived_v2_operation_cannot_satisfy_v3_action_prerequisite(tmp_path):
    path = _database(tmp_path)
    store, _ = _reviewer(path)
    _insert_legacy_operation_with_quarantine_seed(
        path,
        operation_id="legacy-create-ws",
        kind="CREATE_WORKSPACE",
        resource_key="workspace-1",
        phase="CONFIRMED",
    )

    with pytest.raises(ActionV3PrerequisiteError):
        store.create_intent(ActionIntentRequest(
            operation_id="v3-release-ws",
            run_id="run-life",
            kind=ActionKind.RELEASE_WORKSPACE,
            primary=ResourceEndpoint(
                "run-life", "workspace-1", ResourceType.WORKSPACE
            ),
            correlation_id="corr-v3-release-ws",
            prerequisite_operation_ids=("legacy-create-ws",),
        ))

    assert store.list_action_attempts("run-life") == ()
    assert store.list_legacy_resource_operations("run-life")[0].operation_id == (
        "legacy-create-ws"
    )


def test_archived_v2_release_cannot_close_a_v3_materialized_resource(tmp_path):
    path = _database(tmp_path)
    store, reviewer = _reviewer(path)
    _confirm(store, _create_workspace(store))
    _insert_legacy_operation_with_quarantine_seed(
        path,
        operation_id="legacy-release-ws",
        kind="RELEASE_WORKSPACE",
        resource_key="workspace-1",
        phase="RELEASED_CONFIRMED",
    )

    # The archive reader can inspect the historical row, but the v3 lifecycle
    # classifier must consume only v3 attempts and v3 resource incarnations.
    archived = store.list_legacy_resource_operations("run-life")
    assert len(archived) == 1
    assert archived[0].operation_id == "legacy-release-ws"
    assert tuple(item.operation_id for item in store.list_action_attempts("run-life")) == (
        "create-ws",
    )

    result = reviewer.assess_run("run-life")

    assert result.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    # The archived v2 release record does not close the independently
    # materialized v3 resource; the quarantine also remains a blocker.
    assert tuple(item.resource_key for item in result.unclosed_resources) == (
        "workspace-1",
    )


def test_lifecycle_does_not_clear_quarantine_from_structural_events_alone(tmp_path):
    """A well-formed event chain is not actor or native-evidence verification."""
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("DROP TRIGGER legacy_archive_no_insert")
    connection.execute(
        """INSERT INTO legacy_resource_operations_v2
           (operation_id, run_id, kind, resource_key, resource_type,
            correlation_id, phase, attempt_count, created_at_utc,
            updated_at_utc, result_code)
           VALUES ('legacy-structural-only', 'run-life', 'CREATE_WORKSPACE',
                   'old-ws-structural', 'WORKSPACE', 'old-corr-structural',
                   'INTENT_RECORDED', 1, ?, ?, NULL)""",
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
    )
    connection.execute(
        """INSERT INTO legacy_operation_quarantine
           (operation_id, run_id, reason_code, disposition, created_at_utc)
           VALUES ('legacy-structural-only', 'run-life',
                   'UNSEQUENCED_V2_HISTORY', 'UNRESOLVED', '2026-12-16T00:00:00Z')"""
    )
    insert_policy_v1_obligations(
        connection, operation_id="legacy-structural-only", run_id="run-life",
        operation_kind="CREATE_WORKSPACE", resource_type="WORKSPACE",
        resource_key="old-ws-structural", legacy_phase="INTENT_RECORDED",
    )
    obligations = connection.execute(
        """SELECT obligation_id, operation_id, run_id, allowed_evidence_classes_json
           FROM legacy_quarantine_obligations
           WHERE operation_id='legacy-structural-only'
           ORDER BY obligation_kind"""
    ).fetchall()
    for index, obligation in enumerate(obligations, start=1):
        evidence_class = json.loads(obligation[3])[0]
        event = {
            "decision_id": f"structural-only-{index}",
            "obligation_id": obligation[0],
            "operation_id": obligation[1],
            "run_id": obligation[2],
            "event_kind": "RECONCILED",
            "revision": 1,
            "prior_decision_id": None,
            "actor_ref": "operator:unverified",
            "authorization_decision_ref": "authorization:unverified",
            "rationale": "structural-only test event; no trusted authority",
            "evidence_ref": f"evidence://unverified/{obligation[0]}",
            "evidence_sha256": "a" * 64,
            "evidence_class": evidence_class,
            "created_at_utc": "2026-12-19T00:00:00Z",
        }
        event["decision_digest"] = decision_digest(event)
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
    connection.execute(
        """CREATE TRIGGER legacy_archive_no_insert
           BEFORE INSERT ON legacy_resource_operations_v2
           BEGIN SELECT RAISE(ABORT, 'legacy archive is immutable'); END"""
    )
    connection.commit()
    connection.close()

    store, reviewer = _reviewer(path)
    result = reviewer.assess_run("run-life")

    assert result.journal_valid
    assert result.status is LifecycleAssessmentStatus.LEGACY_QUARANTINE_PRESENT
    assert result.unresolved_legacy_operation_ids == ("legacy-structural-only",)
    assert "run-life" in {item.run_id for item in store.list_recovery_candidates()}
