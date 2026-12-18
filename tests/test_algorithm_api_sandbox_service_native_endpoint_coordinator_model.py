"""Tests for the pure disposable endpoint Coordinator lifecycle model."""
import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_coordinator_model import (
    EndpointModelError, EndpointState, NativeEndpointCoordinatorModel,
)


def pipe_ready():
    model = NativeEndpointCoordinatorModel()
    model.pipe_created(handle_noninheritable=True, effective_dacl_verified=True)
    return model


def child_suspended():
    model = pipe_ready()
    model.child_created_suspended(
        4242, process_handle_retained=True, thread_handle_retained=True,
        created_suspended=True, handle_inheritance_disabled=True,
    )
    return model


def job_verified():
    model = child_suspended()
    model.job_membership_verified(True)
    return model


def child_running():
    model = job_verified()
    model.child_resumed(1)
    return model


def connected():
    model = child_running()
    model.client_connected()
    return model


def peer_verified():
    model = connected()
    model.peer_pid_observed(4242)
    return model


def live_peer():
    model = peer_verified()
    model.peer_process_liveness_observed("WAIT_TIMEOUT")
    return model


def test_happy_path_requires_pipe_child_job_resume_connect_pid_and_liveness():
    model = live_peer()
    model.mark_ready()
    snap = model.snapshot
    assert snap.state is EndpointState.READY
    assert snap.child_pid == snap.observed_peer_pid == 4242
    assert snap.process_handle_retained and snap.thread_handle_retained
    assert snap.job_membership_verified and snap.child_resumed
    assert snap.peer_process_alive and not snap.cleanup_completed


def test_pipe_must_be_noninheritable_and_effective_dacl_verified():
    model = NativeEndpointCoordinatorModel()
    with pytest.raises(EndpointModelError):
        model.pipe_created(handle_noninheritable=True, effective_dacl_verified=False)
    assert model.snapshot.state is EndpointState.RETIRING
    assert model.snapshot.failure_code == "PIPE_PREFLIGHT_FAILED"


@pytest.mark.parametrize("kwargs", [
    {"process_handle_retained": False, "thread_handle_retained": True,
     "created_suspended": True, "handle_inheritance_disabled": True},
    {"process_handle_retained": True, "thread_handle_retained": False,
     "created_suspended": True, "handle_inheritance_disabled": True},
    {"process_handle_retained": True, "thread_handle_retained": True,
     "created_suspended": False, "handle_inheritance_disabled": True},
    {"process_handle_retained": True, "thread_handle_retained": True,
     "created_suspended": True, "handle_inheritance_disabled": False},
])
def test_child_creation_requires_all_suspended_no_inheritance_invariants(kwargs):
    model = pipe_ready()
    with pytest.raises(EndpointModelError):
        model.child_created_suspended(4242, **kwargs)
    assert model.snapshot.state is EndpointState.RETIRING


def test_job_membership_must_precede_resume():
    model = child_suspended()
    with pytest.raises(EndpointModelError):
        model.child_resumed(1)
    model.job_membership_verified(True)
    model.child_resumed(1)
    assert model.snapshot.state is EndpointState.CHILD_RUNNING


def test_wrong_job_membership_fails_closed_before_resume():
    model = child_suspended()
    with pytest.raises(EndpointModelError):
        model.job_membership_verified(False)
    assert model.snapshot.state is EndpointState.RETIRING
    assert not model.snapshot.child_resumed


@pytest.mark.parametrize("count", [0, 2, -1, True])
def test_resume_requires_exactly_one_prior_suspend_count(count):
    model = job_verified()
    with pytest.raises(EndpointModelError):
        model.child_resumed(count)
    assert model.snapshot.state is EndpointState.RETIRING


def test_connection_cannot_precede_child_resume():
    model = job_verified()
    with pytest.raises(EndpointModelError):
        model.client_connected()


@pytest.mark.parametrize("pid", [0, -1, True, 2**32])
def test_peer_pid_must_be_valid_dword(pid):
    model = connected()
    with pytest.raises(EndpointModelError):
        model.peer_pid_observed(pid)
    assert model.snapshot.state is EndpointState.RETIRING
    assert model.snapshot.failure_code == "PEER_PID_INVALID"


def test_peer_pid_mismatch_retires_endpoint():
    model = connected()
    with pytest.raises(EndpointModelError, match="does not match"):
        model.peer_pid_observed(4343)
    assert model.snapshot.state is EndpointState.RETIRING
    assert model.snapshot.failure_code == "PEER_PID_MISMATCH"


@pytest.mark.parametrize("wait_result", ["WAIT_OBJECT_0", "WAIT_FAILED", "UNKNOWN"])
def test_peer_must_be_unsignaled_after_pid_match(wait_result):
    model = peer_verified()
    with pytest.raises(EndpointModelError):
        model.peer_process_liveness_observed(wait_result)
    assert model.snapshot.state is EndpointState.RETIRING


def test_ready_is_rejected_until_peer_liveness_is_confirmed():
    model = peer_verified()
    with pytest.raises(EndpointModelError):
        model.mark_ready()


def test_cleanup_success_and_cleanup_uncertainty_are_distinct_terminal_paths():
    model = connected()
    model.request_retirement("TEST_STOP")
    model.cleanup_succeeded()
    assert model.snapshot.state is EndpointState.CLOSED
    assert model.snapshot.cleanup_completed

    uncertain = connected()
    uncertain.cleanup_uncertain()
    assert uncertain.snapshot.state is EndpointState.QUARANTINED
    assert not uncertain.snapshot.cleanup_completed


def test_retirement_reason_is_bounded_and_terminal_state_is_not_reused():
    model = connected()
    with pytest.raises(EndpointModelError):
        model.request_retirement("")
    model.request_retirement("TIMEOUT")
    model.cleanup_succeeded()
    with pytest.raises(EndpointModelError):
        model.request_retirement("AGAIN")


def test_child_pid_must_be_positive_exact_dword():
    model = pipe_ready()
    with pytest.raises(EndpointModelError):
        model.child_created_suspended(
            True, process_handle_retained=True, thread_handle_retained=True,
            created_suspended=True, handle_inheritance_disabled=True,
        )


@pytest.mark.parametrize("pid", [0, -1, True, 2**32])
def test_invalid_child_pid_retires_endpoint(pid):
    model = pipe_ready()
    with pytest.raises(EndpointModelError):
        model.child_created_suspended(
            pid, process_handle_retained=True, thread_handle_retained=True,
            created_suspended=True, handle_inheritance_disabled=True,
        )
    assert model.snapshot.state is EndpointState.RETIRING
    assert model.snapshot.failure_code == "CHILD_PID_INVALID"
