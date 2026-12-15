from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ACTION_REGISTRY,
    ActionContext,
    ActionKind,
    ActionPhase,
    ActionPreconditionError,
    ActionRegistryError,
    ActionRequest,
    ConfirmedAction,
    JobMembershipReadback,
    WorkerSuspensionReadback,
    ResourceEndpoint,
    ResourceType,
    allowed_phase_transitions,
    get_action_definition,
    validate_action_request,
)


def endpoint(run: str, key: str, kind: ResourceType) -> ResourceEndpoint:
    return ResourceEndpoint(run, key, kind)


def confirmed(ep: ResourceEndpoint, kind: ActionKind) -> ConfirmedAction:
    return ConfirmedAction(ep, kind)


def test_registry_is_closed_and_immutable():
    assert set(ACTION_REGISTRY) == set(ActionKind)
    with pytest.raises(TypeError):
        ACTION_REGISTRY[ActionKind.CREATE_WORKSPACE] = object()
    with pytest.raises(ActionRegistryError, match="closed v3 registry"):
        get_action_definition("CALLER_SUPPLIED_ACTION")


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("APPLY_STORAGE_POLICY", "known but disabled"),
        ("ASSIGN_JOB", "retired"),
        ("TERMINATE_WORKER", "retired"),
        ("RELEASE_IDENTITY", "retired"),
        ("RELEASED_CONFIRMED", "retired"),
    ],
)
def test_legacy_or_disabled_names_are_not_v3_actions(name, message):
    with pytest.raises(ActionRegistryError, match=message):
        get_action_definition(name)


def test_action_definition_is_immutable():
    definition = get_action_definition(ActionKind.CREATE_WORKSPACE)
    with pytest.raises((FrozenInstanceError, AttributeError)):
        definition.primary_resource_type = ResourceType.JOB_OBJECT


def test_phase_vocabulary_and_transitions_are_closed():
    transitions = allowed_phase_transitions()
    assert transitions[ActionPhase.INTENT_RECORDED] == frozenset({
        ActionPhase.APPLIED_UNCONFIRMED,
        ActionPhase.NO_EFFECT_CONFIRMED,
        ActionPhase.AMBIGUOUS,
    })
    assert transitions[ActionPhase.APPLIED_UNCONFIRMED] == frozenset({
        ActionPhase.CONFIRMED,
        ActionPhase.AMBIGUOUS,
    })
    assert transitions[ActionPhase.CONFIRMED] == frozenset()
    assert transitions[ActionPhase.NO_EFFECT_CONFIRMED] == frozenset()
    assert transitions[ActionPhase.AMBIGUOUS] == frozenset()


def test_endpoint_rejects_malformed_identifiers_and_untyped_resource():
    with pytest.raises(ActionRegistryError):
        endpoint("run 1", "workspace-1", ResourceType.WORKSPACE)
    with pytest.raises(ActionRegistryError):
        endpoint("run-1", "", ResourceType.WORKSPACE)
    with pytest.raises(ActionRegistryError):
        ResourceEndpoint("run-1", "workspace-1", "WORKSPACE")


def test_workspace_acl_requires_workspace_creation_on_same_incarnation():
    workspace = endpoint("run-1", "w-1", ResourceType.WORKSPACE)
    request = ActionRequest(ActionKind.CONFIGURE_WORKSPACE_ACL, workspace)
    with pytest.raises(ActionPreconditionError, match="CREATE_WORKSPACE"):
        validate_action_request(request)
    validate_action_request(
        request,
        ActionContext((confirmed(workspace, ActionKind.CREATE_WORKSPACE),)),
    )


def test_create_worker_requires_all_resource_prerequisites_in_same_run():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    workspace = endpoint("run-1", "w-1", ResourceType.WORKSPACE)
    profile = endpoint("run-1", "p-1", ResourceType.APPCONTAINER_PROFILE)
    ipc = endpoint("run-1", "i-1", ResourceType.IPC_ENDPOINT)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    facts = ActionContext((
        confirmed(workspace, ActionKind.CREATE_WORKSPACE),
        confirmed(workspace, ActionKind.CONFIGURE_WORKSPACE_ACL),
        confirmed(profile, ActionKind.CREATE_PROFILE),
        confirmed(ipc, ActionKind.CREATE_IPC),
        confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
    ), runtime_integrity_verified=True)
    dependencies = (workspace, profile, ipc, job)
    request = ActionRequest(ActionKind.CREATE_WORKER, worker, dependencies=dependencies)
    assert validate_action_request(request, facts).kind is ActionKind.CREATE_WORKER


def test_create_worker_rejects_missing_acl_confirmation():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    workspace = endpoint("run-1", "w-1", ResourceType.WORKSPACE)
    profile = endpoint("run-1", "p-1", ResourceType.APPCONTAINER_PROFILE)
    ipc = endpoint("run-1", "i-1", ResourceType.IPC_ENDPOINT)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    facts = ActionContext((
        confirmed(workspace, ActionKind.CREATE_WORKSPACE),
        confirmed(profile, ActionKind.CREATE_PROFILE),
        confirmed(ipc, ActionKind.CREATE_IPC),
        confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
    ), runtime_integrity_verified=True)
    request = ActionRequest(
        ActionKind.CREATE_WORKER, worker, dependencies=(workspace, profile, ipc, job)
    )
    with pytest.raises(ActionPreconditionError, match="CONFIGURE_WORKSPACE_ACL"):
        validate_action_request(request, facts)


def test_create_worker_rejects_cross_run_prerequisite():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    foreign = endpoint("run-2", "w-1", ResourceType.WORKSPACE)
    with pytest.raises(ActionRegistryError, match="cross-run"):
        validate_action_request(
            ActionRequest(ActionKind.CREATE_WORKER, worker, dependencies=(foreign,)),
            ActionContext((confirmed(foreign, ActionKind.CREATE_WORKSPACE),)),
        )


def test_assignment_requires_exact_worker_and_job_endpoints():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    facts = ActionContext(
        confirmed_actions=(
            confirmed(worker, ActionKind.CREATE_WORKER),
            confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
        ),
        worker_suspension_readbacks=(WorkerSuspensionReadback(worker, True),),
    )
    request = ActionRequest(ActionKind.ASSIGN_WORKER_TO_JOB, worker, (job,))
    assert validate_action_request(request, facts).related_resource_types == (ResourceType.JOB_OBJECT,)
    with pytest.raises(ActionRegistryError, match="related endpoint"):
        validate_action_request(ActionRequest(ActionKind.ASSIGN_WORKER_TO_JOB, worker))


def test_assignment_rejects_cross_run_endpoints():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-2", "j-1", ResourceType.JOB_OBJECT)
    with pytest.raises(ActionRegistryError, match="same run"):
        validate_action_request(ActionRequest(ActionKind.ASSIGN_WORKER_TO_JOB, worker, (job,)))


def test_resume_requires_assignment_gate_and_independent_membership_readback():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    request = ActionRequest(ActionKind.RESUME_WORKER, worker, (job,))
    facts = ActionContext((
        confirmed(worker, ActionKind.CREATE_WORKER),
        confirmed(worker, ActionKind.ASSIGN_WORKER_TO_JOB),
        confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
    ), security_gate_verified=True)
    with pytest.raises(ActionPreconditionError, match="exact Worker-to-Job pair"):
        validate_action_request(request, facts)
    facts = ActionContext(
        confirmed_actions=facts.confirmed_actions,
        security_gate_verified=True,
        job_membership_readbacks=(JobMembershipReadback(worker, job, True),),
    )
    assert validate_action_request(request, facts).kind is ActionKind.RESUME_WORKER


def test_resume_rejects_unverified_security_gate():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    facts = ActionContext(
        confirmed_actions=(
            confirmed(worker, ActionKind.CREATE_WORKER),
            confirmed(worker, ActionKind.ASSIGN_WORKER_TO_JOB),
            confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
        ),
        job_membership_readbacks=(JobMembershipReadback(worker, job, True),),
    )
    with pytest.raises(ActionPreconditionError, match="SecurityGate"):
        validate_action_request(ActionRequest(ActionKind.RESUME_WORKER, worker, (job,)), facts)


def test_release_requires_process_tree_exit_and_quiescence():
    workspace = endpoint("run-1", "w-1", ResourceType.WORKSPACE)
    request = ActionRequest(ActionKind.RELEASE_WORKSPACE, workspace)
    facts = ActionContext((confirmed(workspace, ActionKind.CREATE_WORKSPACE),))
    with pytest.raises(ActionPreconditionError, match="process-tree exit"):
        validate_action_request(request, facts)
    facts = ActionContext(
        confirmed_actions=facts.confirmed_actions,
        process_tree_exit_verified=True,
        dependent_resources_quiescent=True,
    )
    assert validate_action_request(request, facts).kind is ActionKind.RELEASE_WORKSPACE


def test_direct_process_termination_requires_positive_unassigned_fact():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    facts = ActionContext((confirmed(worker, ActionKind.CREATE_WORKER),))
    request = ActionRequest(ActionKind.TERMINATE_PROCESS, worker)
    with pytest.raises(ActionPreconditionError, match="never assigned"):
        validate_action_request(request, facts)
    facts = ActionContext(
        confirmed_actions=facts.confirmed_actions,
        worker_known_unassigned=True,
    )
    assert validate_action_request(request, facts).kind is ActionKind.TERMINATE_PROCESS


def test_action_context_is_not_implicit_native_evidence():
    # The model accepts explicit facts for pure validation only; it performs
    # no native query and makes no claim that these booleans are trustworthy.
    assert ActionContext().security_gate_verified is False
    assert ActionContext().job_membership_readbacks == ()
    assert ActionContext().process_tree_exit_verified is False


def test_membership_readback_must_match_exact_worker_and_job_incarnations():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    other_job = endpoint("run-1", "j-2", ResourceType.JOB_OBJECT)
    facts = ActionContext(
        confirmed_actions=(
            confirmed(worker, ActionKind.CREATE_WORKER),
            confirmed(worker, ActionKind.ASSIGN_WORKER_TO_JOB),
            confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
        ),
        security_gate_verified=True,
        job_membership_readbacks=(JobMembershipReadback(worker, other_job, True),),
    )
    with pytest.raises(ActionPreconditionError, match="exact Worker-to-Job pair"):
        validate_action_request(ActionRequest(ActionKind.RESUME_WORKER, worker, (job,)), facts)


def test_membership_readback_context_rejects_another_run():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-2", "j-1", ResourceType.JOB_OBJECT)
    with pytest.raises(ActionRegistryError, match="same run"):
        JobMembershipReadback(worker, job, True)


def test_create_worker_requires_trusted_runtime_integrity():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    workspace = endpoint("run-1", "w-1", ResourceType.WORKSPACE)
    profile = endpoint("run-1", "p-1", ResourceType.APPCONTAINER_PROFILE)
    ipc = endpoint("run-1", "i-1", ResourceType.IPC_ENDPOINT)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    facts = ActionContext((
        confirmed(workspace, ActionKind.CREATE_WORKSPACE),
        confirmed(workspace, ActionKind.CONFIGURE_WORKSPACE_ACL),
        confirmed(profile, ActionKind.CREATE_PROFILE),
        confirmed(ipc, ActionKind.CREATE_IPC),
        confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
    ))
    request = ActionRequest(
        ActionKind.CREATE_WORKER, worker, dependencies=(workspace, profile, ipc, job)
    )
    with pytest.raises(ActionPreconditionError, match="runtime integrity"):
        validate_action_request(request, facts)


def test_assignment_requires_exact_worker_suspended_readback():
    worker = endpoint("run-1", "x-1", ResourceType.WORKER_PROCESS)
    job = endpoint("run-1", "j-1", ResourceType.JOB_OBJECT)
    facts = ActionContext((
        confirmed(worker, ActionKind.CREATE_WORKER),
        confirmed(job, ActionKind.CONFIGURE_JOB_LIMITS),
    ))
    with pytest.raises(ActionPreconditionError, match="exact Worker is suspended"):
        validate_action_request(ActionRequest(ActionKind.ASSIGN_WORKER_TO_JOB, worker, (job,)), facts)
