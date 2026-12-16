from __future__ import annotations

from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceEndpoint,
    ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_lifecycle import (
    LifecycleAssessmentStatus,
    classify_v3_lifecycle,
)
from wds_optimizer.algorithm_api.sandbox.service_action_v3_store import (
    PersistedActionEndpoint,
    PersistedActionIntent,
    PersistedResourceIncarnation,
)
from wds_optimizer.algorithm_api.sandbox.service_ipc import RunState


RUN_ID = "run-life"


def _endpoint(key: str, resource_type: ResourceType) -> ResourceEndpoint:
    return ResourceEndpoint(RUN_ID, key, resource_type)


def _attempt(operation_id, kind, phase, endpoints, journal_order):
    phase_version = {
        ActionPhase.INTENT_RECORDED: 0,
        ActionPhase.NO_EFFECT_CONFIRMED: 1,
        ActionPhase.CONFIRMED: 2,
    }[phase]
    return PersistedActionIntent(
        operation_id=operation_id,
        run_id=RUN_ID,
        kind=kind,
        phase=phase,
        phase_version=phase_version,
        correlation_id=f"corr-{operation_id}",
        semantic_digest="d" * 64,
        journal_order=journal_order,
        endpoints=tuple(
            PersistedActionEndpoint(role, ordinal, endpoint, ordinal + 1)
            for role, ordinal, endpoint in endpoints
        ),
        prerequisite_operation_ids=(),
        created_at_utc="2026-12-16T00:00:00Z",
        updated_at_utc="2026-12-16T00:00:00Z",
    )


def _resource(endpoint, creator_operation_id):
    return PersistedResourceIncarnation(
        run_id=RUN_ID,
        resource_key=endpoint.resource_key,
        resource_type=endpoint.resource_type,
        created_by_operation_id=creator_operation_id,
        created_at_utc="2026-12-16T00:00:00Z",
    )


def _classify(attempts, resources):
    return classify_v3_lifecycle(
        run_id=RUN_ID,
        service_instance_id="service-test",
        run_state=RunState.CLEANUP_PENDING,
        attempts=tuple(attempts),
        resources=tuple(resources),
        legacy_quarantine=(),
    )


def test_every_resource_type_accepts_only_its_registered_confirmed_closure():
    cases = (
        (ResourceType.WORKSPACE, ActionKind.CREATE_WORKSPACE,
         ActionKind.RELEASE_WORKSPACE),
        (ResourceType.APPCONTAINER_PROFILE, ActionKind.CREATE_PROFILE,
         ActionKind.DELETE_PROFILE),
        (ResourceType.IPC_ENDPOINT, ActionKind.CREATE_IPC,
         ActionKind.CLOSE_IPC),
        (ResourceType.JOB_OBJECT, ActionKind.CREATE_JOB_OBJECT,
         ActionKind.TERMINATE_JOB),
        (ResourceType.WORKER_PROCESS, ActionKind.CREATE_WORKER,
         ActionKind.TERMINATE_PROCESS),
    )
    for index, (resource_type, create_kind, close_kind) in enumerate(cases):
        endpoint = _endpoint(f"resource-{index}", resource_type)
        create = _attempt(
            f"create-{index}", create_kind, ActionPhase.CONFIRMED,
            (("PRIMARY", 0, endpoint),), 1,
        )
        close = _attempt(
            f"close-{index}", close_kind, ActionPhase.CONFIRMED,
            (("PRIMARY", 0, endpoint),), 2,
        )
        result = _classify(
            (create, close), (_resource(endpoint, create.operation_id),)
        )
        assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
        assert result.unclosed_resources == ()


def test_confirmed_job_termination_closes_only_its_exact_job_and_related_worker():
    job = _endpoint("job-exact", ResourceType.JOB_OBJECT)
    worker = _endpoint("worker-exact", ResourceType.WORKER_PROCESS)
    create_job = _attempt(
        "create-job", ActionKind.CREATE_JOB_OBJECT, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, job),), 1,
    )
    create_worker = _attempt(
        "create-worker", ActionKind.CREATE_WORKER, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, worker),), 2,
    )
    terminate = _attempt(
        "terminate-job", ActionKind.TERMINATE_JOB, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, job), ("RELATED", 0, worker)), 3,
    )

    result = _classify(
        (create_job, create_worker, terminate),
        (
            _resource(job, create_job.operation_id),
            _resource(worker, create_worker.operation_id),
        ),
    )

    assert result.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert result.unclosed_resources == ()


def test_no_effect_closure_and_non_closure_action_do_not_close_resource_but_confirmed_retry_does():
    workspace = _endpoint("workspace-retry", ResourceType.WORKSPACE)
    create = _attempt(
        "create-workspace", ActionKind.CREATE_WORKSPACE, ActionPhase.CONFIRMED,
        (("PRIMARY", 0, workspace),), 1,
    )
    no_effect_release = _attempt(
        "release-no-effect", ActionKind.RELEASE_WORKSPACE,
        ActionPhase.NO_EFFECT_CONFIRMED, (("PRIMARY", 0, workspace),), 2,
    )
    configure = _attempt(
        "configure-acl", ActionKind.CONFIGURE_WORKSPACE_ACL,
        ActionPhase.CONFIRMED, (("PRIMARY", 0, workspace),), 3,
    )
    resource = _resource(workspace, create.operation_id)

    blocked = _classify((create, no_effect_release, configure), (resource,))
    assert blocked.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert tuple(item.resource_key for item in blocked.unclosed_resources) == (
        "workspace-retry",
    )

    confirmed_retry = _attempt(
        "release-confirmed-retry", ActionKind.RELEASE_WORKSPACE,
        ActionPhase.CONFIRMED, (("PRIMARY", 0, workspace),), 4,
    )
    complete = _classify(
        (create, no_effect_release, configure, confirmed_retry), (resource,)
    )
    assert complete.status is LifecycleAssessmentStatus.JOURNAL_COMPLETE
    assert complete.unclosed_resources == ()


def test_confirmed_create_retry_materializes_reservation_after_no_effect_create():
    workspace = _endpoint("workspace-create-retry", ResourceType.WORKSPACE)
    first_create = _attempt(
        "create-no-effect", ActionKind.CREATE_WORKSPACE,
        ActionPhase.NO_EFFECT_CONFIRMED, (("PRIMARY", 0, workspace),), 1,
    )
    retry_create = _attempt(
        "create-confirmed-retry", ActionKind.CREATE_WORKSPACE,
        ActionPhase.CONFIRMED, (("PRIMARY", 0, workspace),), 2,
    )

    result = _classify(
        (first_create, retry_create),
        (_resource(workspace, first_create.operation_id),),
    )

    assert result.status is LifecycleAssessmentStatus.RESOURCE_CLOSURE_REQUIRED
    assert len(result.unclosed_resources) == 1
    assert result.unclosed_resources[0].resource_key == "workspace-create-retry"
    assert result.unclosed_resources[0].confirmed_create_operation_ids == (
        "create-confirmed-retry",
    )
