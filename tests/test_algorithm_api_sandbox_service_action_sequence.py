from dataclasses import FrozenInstanceError

import pytest

from wds_optimizer.algorithm_api.sandbox.service_action_registry import (
    ActionKind,
    ActionPhase,
    ResourceEndpoint,
    ResourceType,
)
from wds_optimizer.algorithm_api.sandbox.service_action_sequence import (
    ActionAttempt,
    ActionSequenceError,
    ResourceSequence,
    validate_action_history,
)


def endpoint(key: str, resource_type: ResourceType = ResourceType.WORKSPACE):
    return ResourceEndpoint("run-1", key, resource_type)


def attempt(
    operation_id: str,
    ep: ResourceEndpoint,
    sequence: int,
    *,
    kind: ActionKind = ActionKind.CREATE_WORKSPACE,
    phases=(ActionPhase.INTENT_RECORDED, ActionPhase.APPLIED_UNCONFIRMED, ActionPhase.CONFIRMED),
    related=(),
    related_sequences=(),
    prerequisites=(),
):
    assignments = (ResourceSequence(ep, sequence),) + tuple(
        ResourceSequence(other, value) for other, value in related_sequences
    )
    return ActionAttempt(
        operation_id, kind, ep, tuple(related), assignments, tuple(phases), tuple(prerequisites)
    )


def test_resource_sequences_are_monotonic_and_independent_per_incarnation():
    first = endpoint("workspace-a")
    second = endpoint("workspace-b")
    history = (
        attempt("op-1", first, 1),
        attempt("op-2", second, 1),
        attempt("op-3", first, 2),
    )
    assert validate_action_history(history) == history


@pytest.mark.parametrize("bad", [0, -1, True, 1.0, "1"])
def test_resource_sequence_requires_positive_exact_integer(bad):
    with pytest.raises(ActionSequenceError, match="positive integer"):
        ResourceSequence(endpoint("w"), bad)


def test_sequence_gap_is_rejected():
    with pytest.raises(ActionSequenceError, match="must be 1"):
        validate_action_history((attempt("op-1", endpoint("w"), 2),))


def test_sequence_duplicate_or_reversal_is_rejected():
    ep = endpoint("w")
    with pytest.raises(ActionSequenceError, match="must be 2"):
        validate_action_history((attempt("op-1", ep, 1), attempt("op-2", ep, 1)))


def test_multi_resource_attempt_consumes_sequence_on_both_exact_endpoints():
    worker = endpoint("worker-1", ResourceType.WORKER_PROCESS)
    job = endpoint("job-1", ResourceType.JOB_OBJECT)
    action = attempt(
        "assign-1", worker, 1,
        kind=ActionKind.ASSIGN_WORKER_TO_JOB,
        related=(job,), related_sequences=((job, 1),),
    )
    assert validate_action_history((action,)) == (action,)


def test_multi_resource_attempt_requires_one_sequence_for_every_endpoint():
    worker = endpoint("worker-1", ResourceType.WORKER_PROCESS)
    job = endpoint("job-1", ResourceType.JOB_OBJECT)
    malformed = ActionAttempt(
        "assign-1", ActionKind.ASSIGN_WORKER_TO_JOB, worker, (job,),
        (ResourceSequence(worker, 1),),
        (ActionPhase.INTENT_RECORDED, ActionPhase.AMBIGUOUS),
    )
    with pytest.raises(ActionSequenceError, match="every affected endpoint"):
        validate_action_history((malformed,))


def test_ambiguous_attempt_blocks_later_action_on_same_resource():
    ep = endpoint("w")
    ambiguous = attempt(
        "op-1", ep, 1,
        phases=(ActionPhase.INTENT_RECORDED, ActionPhase.AMBIGUOUS),
    )
    later = attempt("op-2", ep, 2)
    with pytest.raises(ActionSequenceError, match="unresolved earlier attempt"):
        validate_action_history((ambiguous, later))


def test_applied_unconfirmed_attempt_blocks_later_action():
    ep = endpoint("w")
    pending = attempt(
        "op-1", ep, 1,
        phases=(ActionPhase.INTENT_RECORDED, ActionPhase.APPLIED_UNCONFIRMED),
    )
    with pytest.raises(ActionSequenceError, match="unresolved earlier attempt"):
        validate_action_history((pending, attempt("op-2", ep, 2)))


def test_no_effect_confirmed_allows_a_new_attempt():
    ep = endpoint("w")
    no_effect = attempt(
        "op-1", ep, 1,
        phases=(ActionPhase.INTENT_RECORDED, ActionPhase.NO_EFFECT_CONFIRMED),
    )
    retry = attempt("op-2", ep, 2)
    assert len(validate_action_history((no_effect, retry))) == 2


def test_phase_history_must_follow_closed_transition_table():
    ep = endpoint("w")
    malformed = attempt(
        "op-1", ep, 1,
        phases=(ActionPhase.INTENT_RECORDED, ActionPhase.CONFIRMED),
    )
    with pytest.raises(ActionSequenceError, match="Illegal phase transition"):
        validate_action_history((malformed,))


def test_prerequisite_must_reference_earlier_confirmed_operation():
    ep = endpoint("w")
    prior = attempt("op-1", ep, 1)
    dependent = attempt("op-2", ep, 2, prerequisites=("op-1",))
    assert len(validate_action_history((prior, dependent))) == 2


def test_prerequisite_cannot_reference_future_or_missing_operation():
    ep = endpoint("w")
    dependent = attempt("op-2", ep, 1, prerequisites=("op-1",))
    prior = attempt("op-1", ep, 1)
    with pytest.raises(ActionSequenceError, match="earlier attempt"):
        validate_action_history((dependent, prior))


def test_prerequisite_must_be_confirmed():
    ep = endpoint("w")
    pending = attempt(
        "op-1", ep, 1,
        phases=(ActionPhase.INTENT_RECORDED, ActionPhase.AMBIGUOUS),
    )
    dependent = attempt("op-2", endpoint("other"), 1, prerequisites=("op-1",))
    with pytest.raises(ActionSequenceError, match="must be CONFIRMED"):
        validate_action_history((pending, dependent))


def test_operation_ids_are_unique():
    ep = endpoint("w")
    with pytest.raises(ActionSequenceError, match="globally unique"):
        validate_action_history((attempt("op-1", ep, 1), attempt("op-1", ep, 2)))


def test_all_affected_resources_must_belong_to_same_run():
    worker = endpoint("worker", ResourceType.WORKER_PROCESS)
    other_job = ResourceEndpoint("run-2", "job", ResourceType.JOB_OBJECT)
    malformed = attempt(
        "op-1", worker, 1,
        kind=ActionKind.ASSIGN_WORKER_TO_JOB,
        related=(other_job,), related_sequences=((other_job, 1),),
    )
    with pytest.raises(ActionSequenceError, match="same run"):
        validate_action_history((malformed,))


def test_attempt_models_are_immutable():
    item = attempt("op-1", endpoint("w"), 1)
    with pytest.raises((FrozenInstanceError, AttributeError)):
        item.operation_id = "changed"


def test_prerequisite_ids_are_unique_and_not_self_referential():
    with pytest.raises(ActionSequenceError, match="unique"):
        attempt("op-1", endpoint("w"), 1, prerequisites=("op-0", "op-0"))
    with pytest.raises(ActionSequenceError, match="itself"):
        attempt("op-1", endpoint("w"), 1, prerequisites=("op-1",))


def test_attempt_must_begin_with_intent_recorded():
    with pytest.raises(ActionSequenceError, match="begin at INTENT_RECORDED"):
        attempt(
            "op-1", endpoint("w"), 1,
            phases=(ActionPhase.CONFIRMED,),
        )


def test_intent_recorded_attempt_blocks_later_action():
    ep = endpoint("w")
    pending_intent = attempt(
        "op-1", ep, 1,
        phases=(ActionPhase.INTENT_RECORDED,),
    )
    with pytest.raises(ActionSequenceError, match="unresolved earlier attempt"):
        validate_action_history((pending_intent, attempt("op-2", ep, 2)))


def test_action_endpoints_must_match_closed_registry_types():
    wrong = endpoint("worker", ResourceType.WORKER_PROCESS)
    with pytest.raises(ActionSequenceError, match="primary endpoint type"):
        attempt("op-1", wrong, 1, kind=ActionKind.CREATE_WORKSPACE)


def test_multi_resource_action_must_match_registered_related_endpoint_shape():
    worker = endpoint("worker", ResourceType.WORKER_PROCESS)
    malformed = ActionAttempt(
        "op-1", ActionKind.ASSIGN_WORKER_TO_JOB, worker, (),
        (ResourceSequence(worker, 1),),
        (ActionPhase.INTENT_RECORDED, ActionPhase.AMBIGUOUS),
    )
    with pytest.raises(ActionSequenceError, match="related endpoint types"):
        validate_action_history((malformed,))
