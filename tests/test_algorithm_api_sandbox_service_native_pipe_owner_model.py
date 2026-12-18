import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_pipe_owner_model import (
    NativePipeOwnerModel, NativePipeOwnerModelError, NativePipeOwnerState,
    PipeIoDirection,
)


def connected():
    owner = NativePipeOwnerModel()
    owner.pipe_created()
    owner.connect_completed()
    owner.begin_handshake()
    return owner


def handshake_complete():
    owner = connected()
    owner.begin_io("READ", "hello")
    owner.complete_io("hello", bytes_transferred=8, bytes_requested=8)
    owner.mark_hello_received()
    owner.begin_io("WRITE", "ack")
    owner.complete_io("ack", bytes_transferred=8, bytes_requested=8)
    owner.mark_hello_ack_sent()
    return owner


def authenticated():
    owner = handshake_complete()
    owner.begin_authentication()
    owner.authentication_succeeded()
    owner.begin_io("WRITE", "auth-complete")
    owner.complete_io("auth-complete", bytes_transferred=8, bytes_requested=8)
    owner.mark_auth_complete_sent()
    return owner


def test_creation_connect_handshake_order_is_enforced():
    owner = NativePipeOwnerModel()
    with pytest.raises(NativePipeOwnerModelError):
        owner.connect_completed()
    owner.pipe_created()
    owner.connect_completed()
    owner.begin_handshake()
    assert owner.snapshot.state is NativePipeOwnerState.HANDSHAKE


def test_hello_ack_and_authentication_order_prohibits_intervening_read():
    owner = connected()
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_io("WRITE", "early-ack")
    owner.begin_io(PipeIoDirection.READ, "hello")
    owner.complete_io("hello", bytes_transferred=8, bytes_requested=8)
    owner.mark_hello_received()
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_io("READ", "intervening-read")
    owner.begin_io("WRITE", "ack")
    owner.complete_io("ack", bytes_transferred=8, bytes_requested=8)
    owner.mark_hello_ack_sent()
    owner.begin_authentication()
    assert owner.snapshot.state is NativePipeOwnerState.AUTHENTICATING


def test_authentication_and_auth_complete_gate_application_reads():
    owner = handshake_complete()
    owner.begin_authentication()
    owner.authentication_succeeded()
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_io("READ", "too-early")
    owner.begin_io("WRITE", "auth-complete")
    owner.complete_io("auth-complete", bytes_transferred=8, bytes_requested=8)
    owner.mark_auth_complete_sent()
    owner.begin_io("READ", "application")
    owner.complete_io("application", bytes_transferred=8, bytes_requested=8)


def test_one_pending_io_and_matching_unique_operation_id():
    owner = connected()
    owner.begin_io("READ", "op-1")
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_io("READ", "op-2")
    with pytest.raises(NativePipeOwnerModelError):
        owner.complete_io("wrong", bytes_transferred=1, bytes_requested=1)
    owner.complete_io("op-1", bytes_transferred=1, bytes_requested=1)
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_io("READ", "op-1")


def test_cancel_is_not_completion_and_retirement_waits_for_completion():
    owner = connected()
    owner.begin_io("READ", "pending")
    owner.request_cancellation("pending")
    assert owner.snapshot.pending_operation_id == "pending"
    assert owner.snapshot.cancellation_requested
    owner.request_retirement()
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_closing()
    owner.complete_io("pending", bytes_transferred=0, bytes_requested=64, cancelled=True)
    assert owner.snapshot.state is NativePipeOwnerState.RETIRING
    owner.begin_closing()
    owner.close_succeeded()
    assert owner.snapshot.state is NativePipeOwnerState.CLOSED


def test_failed_io_retires_and_byte_counts_are_validated():
    owner = connected()
    owner.begin_io("READ", "failed")
    with pytest.raises(NativePipeOwnerModelError):
        owner.complete_io("failed", bytes_transferred=9, bytes_requested=8)
    owner.complete_io("failed", bytes_transferred=0, bytes_requested=8, failed=True)
    assert owner.snapshot.state is NativePipeOwnerState.RETIRING


def test_authentication_denial_retires_but_revert_failure_requires_supervisor():
    denied = handshake_complete()
    denied.begin_authentication()
    denied.authentication_failed()
    assert denied.snapshot.state is NativePipeOwnerState.RETIRING

    failed = handshake_complete()
    failed.begin_authentication()
    failed.revert_failed()
    assert failed.snapshot.state is NativePipeOwnerState.FAIL_STOP
    with pytest.raises(NativePipeOwnerModelError):
        failed.begin_closing()
    failed.supervisor_termination_observed()
    failed.owner_thread_exited()
    assert failed.snapshot.supervisor_termination_observed
    assert failed.snapshot.thread_exited


def test_cleanup_uncertainty_is_not_thread_exit_or_reusable():
    owner = connected()
    owner.cleanup_uncertain()
    assert owner.snapshot.state is NativePipeOwnerState.QUARANTINED
    assert not owner.snapshot.thread_exited
    with pytest.raises(NativePipeOwnerModelError):
        owner.begin_io("READ", "after-quarantine")
    owner.owner_thread_exited()
    assert owner.snapshot.thread_exited


def test_close_and_owner_thread_exit_are_distinct():
    owner = connected()
    owner.request_retirement()
    owner.begin_closing()
    owner.close_succeeded()
    assert owner.snapshot.state is NativePipeOwnerState.CLOSED
    assert not owner.snapshot.thread_exited
    owner.owner_thread_exited()
    assert owner.snapshot.thread_exited


@pytest.mark.parametrize(("direction", "op_id"), [("EXECUTE", "op"), ("READ", ""), ("READ", "x" * 129)])
def test_invalid_io_contract_is_rejected(direction, op_id):
    with pytest.raises(NativePipeOwnerModelError):
        connected().begin_io(direction, op_id)



def test_handshake_and_auth_complete_markers_require_completed_io():
    owner = connected()
    with pytest.raises(NativePipeOwnerModelError):
        owner.mark_hello_received()
    owner.begin_io("READ", "hello-read")
    owner.complete_io("hello-read", bytes_transferred=8, bytes_requested=8)
    owner.mark_hello_received()
    with pytest.raises(NativePipeOwnerModelError):
        owner.mark_hello_ack_sent()
    owner.begin_io("WRITE", "ack-write")
    owner.complete_io("ack-write", bytes_transferred=8, bytes_requested=8)
    owner.mark_hello_ack_sent()
    owner.begin_authentication()
    owner.authentication_succeeded()
    with pytest.raises(NativePipeOwnerModelError):
        owner.mark_auth_complete_sent()
    owner.begin_io("WRITE", "auth-complete-write")
    owner.complete_io("auth-complete-write", bytes_transferred=8, bytes_requested=8)
    owner.mark_auth_complete_sent()
