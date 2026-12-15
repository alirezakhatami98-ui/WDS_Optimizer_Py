"""Closed, OS-independent action registry for the Sandbox Service schema-v3 model.

This module defines action identity and precondition validation only. It does
not execute native actions, persist journal records, authenticate evidence,
or establish that a reported postcondition is true.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping


class ActionRegistryError(ValueError):
    """An action or its resource binding is not in the closed registry."""


class ActionPreconditionError(ActionRegistryError):
    """A registered action's required preconditions are not established."""


class ActionKind(str, Enum):
    CREATE_WORKSPACE = "CREATE_WORKSPACE"
    CONFIGURE_WORKSPACE_ACL = "CONFIGURE_WORKSPACE_ACL"
    RELEASE_WORKSPACE = "RELEASE_WORKSPACE"
    CREATE_PROFILE = "CREATE_PROFILE"
    DELETE_PROFILE = "DELETE_PROFILE"
    CREATE_IPC = "CREATE_IPC"
    CLOSE_IPC = "CLOSE_IPC"
    CREATE_JOB_OBJECT = "CREATE_JOB_OBJECT"
    CONFIGURE_JOB_LIMITS = "CONFIGURE_JOB_LIMITS"
    CREATE_WORKER = "CREATE_WORKER"
    ASSIGN_WORKER_TO_JOB = "ASSIGN_WORKER_TO_JOB"
    RESUME_WORKER = "RESUME_WORKER"
    TERMINATE_JOB = "TERMINATE_JOB"
    TERMINATE_PROCESS = "TERMINATE_PROCESS"


class ResourceType(str, Enum):
    WORKSPACE = "WORKSPACE"
    APPCONTAINER_PROFILE = "APPCONTAINER_PROFILE"
    IPC_ENDPOINT = "IPC_ENDPOINT"
    JOB_OBJECT = "JOB_OBJECT"
    WORKER_PROCESS = "WORKER_PROCESS"


class ActionPhase(str, Enum):
    INTENT_RECORDED = "INTENT_RECORDED"
    APPLIED_UNCONFIRMED = "APPLIED_UNCONFIRMED"
    CONFIRMED = "CONFIRMED"
    NO_EFFECT_CONFIRMED = "NO_EFFECT_CONFIRMED"
    AMBIGUOUS = "AMBIGUOUS"


_ALLOWED_PHASE_TRANSITIONS = MappingProxyType({
    ActionPhase.INTENT_RECORDED: frozenset({
        ActionPhase.APPLIED_UNCONFIRMED,
        ActionPhase.NO_EFFECT_CONFIRMED,
        ActionPhase.AMBIGUOUS,
    }),
    ActionPhase.APPLIED_UNCONFIRMED: frozenset({
        ActionPhase.CONFIRMED,
        ActionPhase.AMBIGUOUS,
    }),
    ActionPhase.CONFIRMED: frozenset(),
    ActionPhase.NO_EFFECT_CONFIRMED: frozenset(),
    ActionPhase.AMBIGUOUS: frozenset(),
})


def allowed_phase_transitions() -> Mapping[ActionPhase, frozenset[ActionPhase]]:
    """Return the immutable action-attempt phase transition table."""
    return _ALLOWED_PHASE_TRANSITIONS


@dataclass(frozen=True, slots=True)
class ResourceEndpoint:
    """One exact resource incarnation owned by one run."""

    run_id: str
    resource_key: str
    resource_type: ResourceType

    def __post_init__(self) -> None:
        for field_name, value in (
            ("run_id", self.run_id),
            ("resource_key", self.resource_key),
        ):
            if (
                not isinstance(value, str)
                or not value
                or len(value) > 128
                or not value.isascii()
                or any(ch.isspace() for ch in value)
            ):
                raise ActionRegistryError(
                    f"{field_name} must be a non-empty bounded ASCII token."
                )
        if not isinstance(self.resource_type, ResourceType):
            raise ActionRegistryError("resource_type must be a registered ResourceType.")


@dataclass(frozen=True, slots=True)
class ConfirmedAction:
    """A previously confirmed action bound to one exact resource endpoint."""

    endpoint: ResourceEndpoint
    kind: ActionKind

    def __post_init__(self) -> None:
        if not isinstance(self.endpoint, ResourceEndpoint):
            raise ActionRegistryError("endpoint must be a ResourceEndpoint.")
        if not isinstance(self.kind, ActionKind):
            raise ActionRegistryError("kind must be a registered ActionKind.")


@dataclass(frozen=True, slots=True)
class ActionRequirement:
    resource_type: ResourceType
    kind: ActionKind
    endpoint_role: str


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    kind: ActionKind
    primary_resource_type: ResourceType
    related_resource_types: tuple[ResourceType, ...] = ()
    requirements: tuple[ActionRequirement, ...] = ()
    requires_security_gate: bool = False
    requires_trusted_runtime: bool = False
    requires_worker_suspended_readback: bool = False
    requires_job_membership_readback: bool = False
    requires_process_tree_exit: bool = False
    requires_worker_known_unassigned: bool = False
    execution_enabled: bool = True


@dataclass(frozen=True, slots=True)
class ActionRequest:
    kind: ActionKind
    primary: ResourceEndpoint
    related: tuple[ResourceEndpoint, ...] = ()
    dependencies: tuple[ResourceEndpoint, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ActionKind):
            raise ActionRegistryError("kind must be a registered ActionKind.")
        if not isinstance(self.primary, ResourceEndpoint):
            raise ActionRegistryError("primary must be a ResourceEndpoint.")
        if not isinstance(self.related, tuple) or any(
            not isinstance(endpoint, ResourceEndpoint) for endpoint in self.related
        ):
            raise ActionRegistryError("related must be a tuple of ResourceEndpoint values.")
        if not isinstance(self.dependencies, tuple) or any(
            not isinstance(endpoint, ResourceEndpoint) for endpoint in self.dependencies
        ):
            raise ActionRegistryError("dependencies must be a tuple of ResourceEndpoint values.")


@dataclass(frozen=True, slots=True)
class WorkerSuspensionReadback:
    """A suspended-state assertion bound to one exact Worker incarnation."""

    worker: ResourceEndpoint
    suspended: bool

    def __post_init__(self) -> None:
        if (
            not isinstance(self.worker, ResourceEndpoint)
            or self.worker.resource_type is not ResourceType.WORKER_PROCESS
        ):
            raise ActionRegistryError("suspension readback Worker endpoint is invalid.")
        if type(self.suspended) is not bool:
            raise ActionRegistryError("suspension readback suspended must be a bool.")


@dataclass(frozen=True, slots=True)
class JobMembershipReadback:
    """A readback assertion bound to the exact Worker and Job incarnations."""

    worker: ResourceEndpoint
    job: ResourceEndpoint
    verified: bool

    def __post_init__(self) -> None:
        if (
            not isinstance(self.worker, ResourceEndpoint)
            or self.worker.resource_type is not ResourceType.WORKER_PROCESS
        ):
            raise ActionRegistryError("membership readback worker endpoint is invalid.")
        if (
            not isinstance(self.job, ResourceEndpoint)
            or self.job.resource_type is not ResourceType.JOB_OBJECT
        ):
            raise ActionRegistryError("membership readback Job endpoint is invalid.")
        if self.worker.run_id != self.job.run_id:
            raise ActionRegistryError("membership readback endpoints must belong to the same run.")
        if type(self.verified) is not bool:
            raise ActionRegistryError("membership readback verified must be a bool.")


@dataclass(frozen=True, slots=True)
class ActionContext:
    """Explicitly supplied facts; assertions are not authenticated native proof."""

    confirmed_actions: tuple[ConfirmedAction, ...] = ()
    security_gate_verified: bool = False
    runtime_integrity_verified: bool = False
    worker_suspension_readbacks: tuple[WorkerSuspensionReadback, ...] = ()
    job_membership_readbacks: tuple[JobMembershipReadback, ...] = ()
    process_tree_exit_verified: bool = False
    dependent_resources_quiescent: bool = False
    worker_known_unassigned: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.confirmed_actions, tuple) or any(
            not isinstance(item, ConfirmedAction) for item in self.confirmed_actions
        ):
            raise ActionRegistryError(
                "confirmed_actions must be a tuple of ConfirmedAction values."
            )
        if not isinstance(self.worker_suspension_readbacks, tuple) or any(
            not isinstance(item, WorkerSuspensionReadback)
            for item in self.worker_suspension_readbacks
        ):
            raise ActionRegistryError(
                "worker_suspension_readbacks must be a tuple of WorkerSuspensionReadback values."
            )
        if not isinstance(self.job_membership_readbacks, tuple) or any(
            not isinstance(item, JobMembershipReadback)
            for item in self.job_membership_readbacks
        ):
            raise ActionRegistryError(
                "job_membership_readbacks must be a tuple of JobMembershipReadback values."
            )
        for field_name in (
            "security_gate_verified",
            "runtime_integrity_verified",
            "process_tree_exit_verified",
            "dependent_resources_quiescent",
            "worker_known_unassigned",
        ):
            if type(getattr(self, field_name)) is not bool:
                raise ActionRegistryError(f"{field_name} must be a bool.")


def _definition(
    kind: ActionKind,
    primary: ResourceType,
    *,
    related: tuple[ResourceType, ...] = (),
    requirements: tuple[ActionRequirement, ...] = (),
    security_gate: bool = False,
    membership: bool = False,
    process_exit: bool = False,
    worker_unassigned: bool = False,
    trusted_runtime: bool = False,
    worker_suspended: bool = False,
) -> ActionDefinition:
    return ActionDefinition(
        kind=kind,
        primary_resource_type=primary,
        related_resource_types=related,
        requirements=requirements,
        requires_security_gate=security_gate,
        requires_trusted_runtime=trusted_runtime,
        requires_worker_suspended_readback=worker_suspended,
        requires_job_membership_readback=membership,
        requires_process_tree_exit=process_exit,
        requires_worker_known_unassigned=worker_unassigned,
    )


def _same(resource_type: ResourceType, kind: ActionKind) -> ActionRequirement:
    return ActionRequirement(resource_type, kind, endpoint_role="primary")


def _related(resource_type: ResourceType, kind: ActionKind) -> ActionRequirement:
    return ActionRequirement(resource_type, kind, endpoint_role="related")


def _dependency(resource_type: ResourceType, kind: ActionKind) -> ActionRequirement:
    return ActionRequirement(resource_type, kind, endpoint_role="dependency")


_DEFINITIONS = {
    ActionKind.CREATE_WORKSPACE: _definition(ActionKind.CREATE_WORKSPACE, ResourceType.WORKSPACE),
    ActionKind.CONFIGURE_WORKSPACE_ACL: _definition(
        ActionKind.CONFIGURE_WORKSPACE_ACL, ResourceType.WORKSPACE,
        requirements=(_same(ResourceType.WORKSPACE, ActionKind.CREATE_WORKSPACE),),
    ),
    ActionKind.RELEASE_WORKSPACE: _definition(
        ActionKind.RELEASE_WORKSPACE, ResourceType.WORKSPACE,
        requirements=(_same(ResourceType.WORKSPACE, ActionKind.CREATE_WORKSPACE),),
        process_exit=True,
    ),
    ActionKind.CREATE_PROFILE: _definition(ActionKind.CREATE_PROFILE, ResourceType.APPCONTAINER_PROFILE),
    ActionKind.DELETE_PROFILE: _definition(
        ActionKind.DELETE_PROFILE, ResourceType.APPCONTAINER_PROFILE,
        requirements=(_same(ResourceType.APPCONTAINER_PROFILE, ActionKind.CREATE_PROFILE),),
        process_exit=True,
    ),
    ActionKind.CREATE_IPC: _definition(ActionKind.CREATE_IPC, ResourceType.IPC_ENDPOINT),
    ActionKind.CLOSE_IPC: _definition(
        ActionKind.CLOSE_IPC, ResourceType.IPC_ENDPOINT,
        requirements=(_same(ResourceType.IPC_ENDPOINT, ActionKind.CREATE_IPC),),
        process_exit=True,
    ),
    ActionKind.CREATE_JOB_OBJECT: _definition(ActionKind.CREATE_JOB_OBJECT, ResourceType.JOB_OBJECT),
    ActionKind.CONFIGURE_JOB_LIMITS: _definition(
        ActionKind.CONFIGURE_JOB_LIMITS, ResourceType.JOB_OBJECT,
        requirements=(_same(ResourceType.JOB_OBJECT, ActionKind.CREATE_JOB_OBJECT),),
    ),
    ActionKind.CREATE_WORKER: _definition(
        ActionKind.CREATE_WORKER, ResourceType.WORKER_PROCESS,
        trusted_runtime=True,
        requirements=(
            _dependency(ResourceType.WORKSPACE, ActionKind.CREATE_WORKSPACE),
            _dependency(ResourceType.WORKSPACE, ActionKind.CONFIGURE_WORKSPACE_ACL),
            _dependency(ResourceType.APPCONTAINER_PROFILE, ActionKind.CREATE_PROFILE),
            _dependency(ResourceType.IPC_ENDPOINT, ActionKind.CREATE_IPC),
            _dependency(ResourceType.JOB_OBJECT, ActionKind.CONFIGURE_JOB_LIMITS),
        ),
    ),
    ActionKind.ASSIGN_WORKER_TO_JOB: _definition(
        ActionKind.ASSIGN_WORKER_TO_JOB, ResourceType.WORKER_PROCESS,
        related=(ResourceType.JOB_OBJECT,),
        requirements=(
            _same(ResourceType.WORKER_PROCESS, ActionKind.CREATE_WORKER),
            _related(ResourceType.JOB_OBJECT, ActionKind.CONFIGURE_JOB_LIMITS),
        ),
        worker_suspended=True,
    ),
    ActionKind.RESUME_WORKER: _definition(
        ActionKind.RESUME_WORKER, ResourceType.WORKER_PROCESS,
        related=(ResourceType.JOB_OBJECT,),
        requirements=(
            _same(ResourceType.WORKER_PROCESS, ActionKind.CREATE_WORKER),
            _same(ResourceType.WORKER_PROCESS, ActionKind.ASSIGN_WORKER_TO_JOB),
            _related(ResourceType.JOB_OBJECT, ActionKind.CONFIGURE_JOB_LIMITS),
        ),
        security_gate=True,
        membership=True,
    ),
    ActionKind.TERMINATE_JOB: _definition(
        ActionKind.TERMINATE_JOB, ResourceType.JOB_OBJECT,
        related=(ResourceType.WORKER_PROCESS,),
        requirements=(
            _same(ResourceType.JOB_OBJECT, ActionKind.CREATE_JOB_OBJECT),
            _related(ResourceType.WORKER_PROCESS, ActionKind.ASSIGN_WORKER_TO_JOB),
        ),
        membership=True,
    ),
    ActionKind.TERMINATE_PROCESS: _definition(
        ActionKind.TERMINATE_PROCESS, ResourceType.WORKER_PROCESS,
        requirements=(_same(ResourceType.WORKER_PROCESS, ActionKind.CREATE_WORKER),),
        worker_unassigned=True,
    ),
}

ACTION_REGISTRY: Mapping[ActionKind, ActionDefinition] = MappingProxyType(_DEFINITIONS)
del _DEFINITIONS

# Known historical/unsafe names are deliberately not aliases for v3 actions.
RETIRED_ACTION_NAMES = frozenset({
    "ASSIGN_JOB",
    "TERMINATE_WORKER",
    "RELEASE_IDENTITY",
    "RELEASE_INTENT_RECORDED",
    "RELEASED_CONFIRMED",
})
DISABLED_ACTION_NAMES = frozenset({"APPLY_STORAGE_POLICY"})


def get_action_definition(kind: ActionKind | str) -> ActionDefinition:
    """Resolve only a registered v3 action; never accept caller extensions."""
    try:
        action_kind = kind if isinstance(kind, ActionKind) else ActionKind(kind)
    except (TypeError, ValueError) as exc:
        name = kind.value if isinstance(kind, Enum) else str(kind)
        if name in DISABLED_ACTION_NAMES:
            raise ActionRegistryError(
                f"Action {name} is known but disabled until hard-storage enforcement exists."
            ) from exc
        if name in RETIRED_ACTION_NAMES:
            raise ActionRegistryError(f"Action {name} is retired and has no v3 alias.") from exc
        raise ActionRegistryError("Action is not registered in the closed v3 registry.") from exc
    return ACTION_REGISTRY[action_kind]


def _has_confirmation(
    context: ActionContext,
    requirement: ActionRequirement,
    request: ActionRequest,
) -> bool:
    if requirement.endpoint_role == "primary":
        candidates = (request.primary,)
    elif requirement.endpoint_role == "related":
        candidates = request.related
    elif requirement.endpoint_role == "dependency":
        candidates = request.dependencies
    else:
        raise ActionRegistryError("Registry contains an invalid endpoint role.")
    for candidate in candidates:
        if candidate.resource_type is not requirement.resource_type:
            continue
        if any(
            confirmed.kind is requirement.kind and confirmed.endpoint == candidate
            for confirmed in context.confirmed_actions
        ):
            return True
    return False


def validate_action_request(
    request: ActionRequest,
    context: ActionContext = ActionContext(),
) -> ActionDefinition:
    """Validate endpoint shape and declared preconditions without executing."""
    if not isinstance(request, ActionRequest):
        raise ActionRegistryError("request must be an ActionRequest.")
    if not isinstance(context, ActionContext):
        raise ActionRegistryError("context must be an ActionContext.")
    definition = get_action_definition(request.kind)
    if not definition.execution_enabled:
        raise ActionRegistryError("Action is disabled.")
    if request.primary.resource_type is not definition.primary_resource_type:
        raise ActionRegistryError("Primary endpoint has the wrong resource type.")
    if len(request.related) != len(definition.related_resource_types):
        raise ActionRegistryError("Action has an incorrect number of related endpoints.")
    for endpoint, expected_type in zip(request.related, definition.related_resource_types):
        if endpoint.resource_type is not expected_type:
            raise ActionRegistryError("Related endpoint has the wrong resource type.")
        if endpoint.run_id != request.primary.run_id:
            raise ActionRegistryError("All action endpoints must belong to the same run.")
    if any(item.endpoint.run_id != request.primary.run_id for item in context.confirmed_actions):
        raise ActionRegistryError("Confirmed action context contains a cross-run endpoint.")
    if any(
        item.worker.run_id != request.primary.run_id
        for item in context.worker_suspension_readbacks
    ):
        raise ActionRegistryError("Suspension readback context contains a cross-run endpoint.")
    if any(
        item.worker.run_id != request.primary.run_id
        for item in context.job_membership_readbacks
    ):
        raise ActionRegistryError("Membership readback context contains a cross-run endpoint.")

    for endpoint in request.dependencies:
        if endpoint.run_id != request.primary.run_id:
            raise ActionRegistryError("All dependency endpoints must belong to the same run.")
    for requirement in definition.requirements:
        if not _has_confirmation(context, requirement, request):
            raise ActionPreconditionError(
                f"Missing confirmed prerequisite: {requirement.kind.value} "
                f"for {requirement.resource_type.value}."
            )
    if definition.requires_trusted_runtime and not context.runtime_integrity_verified:
        raise ActionPreconditionError(
            "Worker creation requires independently verified product-runtime integrity."
        )
    if definition.requires_worker_suspended_readback and not any(
        item.worker == request.primary and item.suspended
        for item in context.worker_suspension_readbacks
    ):
        raise ActionPreconditionError(
            "Worker-to-Job assignment requires readback that this exact Worker is suspended."
        )
    if definition.requires_security_gate and not context.security_gate_verified:
        raise ActionPreconditionError("Resume requires an independently verified SecurityGate.")
    if definition.requires_job_membership_readback:
        if len(request.related) != 1 or not any(
            item.worker == request.primary
            and item.job == request.related[0]
            and item.verified
            for item in context.job_membership_readbacks
        ):
            raise ActionPreconditionError(
                "Action requires independent readback for this exact Worker-to-Job pair."
            )
    if definition.requires_process_tree_exit and not (
        context.process_tree_exit_verified and context.dependent_resources_quiescent
    ):
        raise ActionPreconditionError(
            "Resource release requires confirmed process-tree exit and dependent-resource quiescence."
        )
    if definition.requires_worker_known_unassigned and not context.worker_known_unassigned:
        raise ActionPreconditionError(
            "Direct process termination requires positive proof that the Worker was never assigned to a Job."
        )
    return definition
