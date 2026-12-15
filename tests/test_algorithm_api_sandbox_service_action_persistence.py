import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_persistence import (
    ActionIntentError,
    ActionIntentRequest,
)
from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ResourceEndpoint,
    ResourceType,
)


def endpoint(run_id="run-01", key="resource-01", kind=ResourceType.WORKSPACE):
    return ResourceEndpoint(run_id, key, kind)


def test_create_intent_is_immutable_and_has_canonical_digest():
    request = ActionIntentRequest(
        operation_id="op-01",
        run_id="run-01",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=endpoint(),
        correlation_id="corr-01",
    )

    assert request.canonical_semantic_payload()["kind"] == "CREATE_WORKSPACE"
    assert len(request.semantic_digest) == 64
    assert request.semantic_digest == request.semantic_digest
    with pytest.raises((AttributeError, TypeError)):
        request.operation_id = "op-02"


def test_identical_semantic_requests_have_identical_digest():
    first = ActionIntentRequest(
        "op-02", "run-01", ActionKind.CREATE_WORKSPACE,
        endpoint(key="workspace-a"), correlation_id="corr-a",
    )
    second = ActionIntentRequest(
        "op-02", "run-01", ActionKind.CREATE_WORKSPACE,
        endpoint(key="workspace-a"), correlation_id="corr-a",
    )
    assert first.semantic_digest == second.semantic_digest


def test_changed_semantic_input_changes_digest():
    first = ActionIntentRequest(
        "op-03", "run-01", ActionKind.CREATE_WORKSPACE,
        endpoint(key="workspace-a"), correlation_id="corr-a",
    )
    changed = ActionIntentRequest(
        "op-03", "run-01", ActionKind.CREATE_WORKSPACE,
        endpoint(key="workspace-b"), correlation_id="corr-a",
    )
    assert first.semantic_digest != changed.semantic_digest


@pytest.mark.parametrize(
    "kwargs",
    [
        {"operation_id": ""},
        {"run_id": "run with spaces"},
        {"correlation_id": ""},
    ],
)
def test_invalid_opaque_tokens_are_rejected(kwargs):
    values = {
        "operation_id": "op-04",
        "run_id": "run-01",
        "kind": ActionKind.CREATE_WORKSPACE,
        "primary": endpoint(),
        "correlation_id": "corr-04",
    }
    values.update(kwargs)
    with pytest.raises(ActionIntentError):
        ActionIntentRequest(**values)


def test_primary_endpoint_must_match_run_and_registry_type():
    with pytest.raises(ActionIntentError, match="belong to run_id"):
        ActionIntentRequest(
            "op-05", "run-01", ActionKind.CREATE_WORKSPACE,
            endpoint(run_id="run-02"), correlation_id="corr-05",
        )
    with pytest.raises(ActionIntentError, match="primary endpoint type"):
        ActionIntentRequest(
            "op-06", "run-01", ActionKind.CREATE_WORKSPACE,
            endpoint(kind=ResourceType.JOB_OBJECT), correlation_id="corr-06",
        )


def test_worker_job_action_requires_exact_ordered_related_job_endpoint():
    worker = endpoint(key="worker-01", kind=ResourceType.WORKER_PROCESS)
    job = endpoint(key="job-01", kind=ResourceType.JOB_OBJECT)
    request = ActionIntentRequest(
        "op-07", "run-01", ActionKind.ASSIGN_WORKER_TO_JOB,
        worker, related=(job,), correlation_id="corr-07",
    )
    assert request.canonical_semantic_payload()["related"][0]["resource_key"] == "job-01"

    with pytest.raises(ActionIntentError, match="related endpoint count"):
        ActionIntentRequest(
            "op-08", "run-01", ActionKind.ASSIGN_WORKER_TO_JOB,
            worker, correlation_id="corr-08",
        )
    with pytest.raises(ActionIntentError, match="related endpoint types"):
        ActionIntentRequest(
            "op-09", "run-01", ActionKind.ASSIGN_WORKER_TO_JOB,
            worker,
            related=(endpoint(key="ipc-01", kind=ResourceType.IPC_ENDPOINT),),
            correlation_id="corr-09",
        )


def test_related_endpoint_must_belong_to_same_run():
    worker = endpoint(key="worker-02", kind=ResourceType.WORKER_PROCESS)
    foreign_job = endpoint(
        run_id="run-02", key="job-02", kind=ResourceType.JOB_OBJECT
    )
    with pytest.raises(ActionIntentError, match="same run"):
        ActionIntentRequest(
            "op-10", "run-01", ActionKind.ASSIGN_WORKER_TO_JOB,
            worker, related=(foreign_job,), correlation_id="corr-10",
        )


def test_prerequisite_ids_are_unique_and_cannot_reference_self():
    common = dict(
        run_id="run-01",
        kind=ActionKind.CREATE_WORKSPACE,
        primary=endpoint(),
        correlation_id="corr-11",
    )
    with pytest.raises(ActionIntentError, match="unique"):
        ActionIntentRequest(
            "op-11", prerequisite_operation_ids=("prior-01", "prior-01"),
            **common,
        )
    with pytest.raises(ActionIntentError, match="depend on itself"):
        ActionIntentRequest(
            "op-12", prerequisite_operation_ids=("op-12",),
            **common,
        )


def test_registry_disabled_or_unknown_action_is_rejected():
    with pytest.raises((ActionIntentError, ValueError)):
        ActionIntentRequest(
            "op-13", "run-01", "APPLY_STORAGE_POLICY",
            endpoint(kind=ResourceType.WORKSPACE), correlation_id="corr-13",
        )


def test_create_worker_requires_exact_ordered_dependency_endpoints():
    dependencies = (
        endpoint(key="workspace", kind=ResourceType.WORKSPACE),
        endpoint(key="workspace-acl", kind=ResourceType.WORKSPACE),
        endpoint(key="profile", kind=ResourceType.APPCONTAINER_PROFILE),
        endpoint(key="ipc", kind=ResourceType.IPC_ENDPOINT),
        endpoint(key="job", kind=ResourceType.JOB_OBJECT),
    )
    request = ActionIntentRequest(
        "op-worker", "run-01", ActionKind.CREATE_WORKER,
        endpoint(key="worker", kind=ResourceType.WORKER_PROCESS),
        correlation_id="corr-worker",
        dependency_endpoints=dependencies,
    )
    assert [
        item["resource_key"] for item in request.canonical_semantic_payload()["dependencies"]
    ] == ["workspace", "workspace-acl", "profile", "ipc", "job"]

    with pytest.raises(ActionIntentError, match="dependency endpoint count"):
        ActionIntentRequest(
            "op-worker-2", "run-01", ActionKind.CREATE_WORKER,
            endpoint(key="worker-2", kind=ResourceType.WORKER_PROCESS),
            correlation_id="corr-worker-2",
        )

    with pytest.raises(ActionIntentError, match="dependency endpoint types"):
        ActionIntentRequest(
            "op-worker-3", "run-01", ActionKind.CREATE_WORKER,
            endpoint(key="worker-3", kind=ResourceType.WORKER_PROCESS),
            correlation_id="corr-worker-3",
            dependency_endpoints=(
                endpoint(key="workspace", kind=ResourceType.WORKSPACE),
                endpoint(key="workspace-acl", kind=ResourceType.WORKSPACE),
                endpoint(key="profile", kind=ResourceType.APPCONTAINER_PROFILE),
                endpoint(key="ipc", kind=ResourceType.IPC_ENDPOINT),
                endpoint(key="wrong-job", kind=ResourceType.WORKER_PROCESS),
            ),
        )


def test_dependency_endpoint_changes_canonical_semantic_digest():
    common = dict(
        run_id="run-01",
        kind=ActionKind.CREATE_WORKER,
        primary=endpoint(key="worker", kind=ResourceType.WORKER_PROCESS),
        correlation_id="corr-worker",
    )
    base = (
        endpoint(key="workspace", kind=ResourceType.WORKSPACE),
        endpoint(key="workspace-acl", kind=ResourceType.WORKSPACE),
        endpoint(key="profile", kind=ResourceType.APPCONTAINER_PROFILE),
        endpoint(key="ipc", kind=ResourceType.IPC_ENDPOINT),
        endpoint(key="job", kind=ResourceType.JOB_OBJECT),
    )
    changed = (*base[:-1], endpoint(key="job-other", kind=ResourceType.JOB_OBJECT))
    first = ActionIntentRequest("op-worker", dependency_endpoints=base, **common)
    second = ActionIntentRequest("op-worker", dependency_endpoints=changed, **common)
    assert first.semantic_digest != second.semantic_digest
