from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.supervisor import (
    RunOutcome,
    RunSupervisorState,
    SupervisorPhase,
)


class FakeClock:
    def __init__(self, value=100.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def running_supervisor(clock=None, timeout=10.0):
    state = RunSupervisorState(timeout, clock=clock or FakeClock())
    state.mark_prepared()
    assert state.mark_running()
    return state


def test_normal_terminal_and_exit_require_ordered_cleanup():
    state = running_supervisor()
    state.record_terminal("complete")
    snap = state.snapshot()
    assert snap.phase is SupervisorPhase.TERMINAL
    assert snap.outcome is RunOutcome.COMPLETED
    assert snap.terminal_message == "complete"

    with pytest.raises(RuntimeError, match="exit is confirmed"):
        state.begin_cleanup()

    state.record_process_exit(0)
    state.begin_cleanup()
    state.mark_resources_released()
    state.mark_resources_released()
    snap = state.snapshot()
    assert snap.phase is SupervisorPhase.CLOSED
    assert snap.resources_released is True
    assert snap.process_exit_confirmed is True


def test_duplicate_cancel_is_idempotent_and_only_first_can_send():
    state = running_supervisor()
    assert state.request_cancel() is True
    assert state.request_cancel() is False
    snap = state.snapshot()
    assert snap.phase is SupervisorPhase.CANCELLING
    assert snap.cancel_requested is True
    assert snap.outcome is RunOutcome.CANCELLED


def test_cancelled_terminal_confirms_cooperative_cancel():
    state = running_supervisor()
    state.request_cancel()
    state.record_terminal("cancelled")
    state.record_process_exit(0)
    assert state.snapshot().outcome is RunOutcome.CANCELLED


def test_deadline_uses_host_monotonic_clock_and_is_idempotent():
    clock = FakeClock()
    state = RunSupervisorState(5, clock=clock)
    state.mark_prepared()
    clock.advance(4.99)
    assert state.mark_running()
    clock.advance(0.01)
    assert state.check_deadline() is True
    assert state.check_deadline() is True
    snap = state.snapshot()
    assert snap.outcome is RunOutcome.TIMED_OUT
    assert snap.phase is SupervisorPhase.CANCELLING
    assert snap.cancel_requested is True


def test_deadline_expiring_before_start_prevents_running():
    clock = FakeClock()
    state = RunSupervisorState(1, clock=clock)
    state.mark_prepared()
    clock.advance(1)
    assert state.mark_running() is False
    assert state.snapshot().outcome is RunOutcome.TIMED_OUT
    assert state.snapshot().phase is SupervisorPhase.CANCELLING


def test_cancel_then_deadline_promotes_outcome_to_timeout():
    clock = FakeClock()
    state = running_supervisor(clock, timeout=2)
    assert state.request_cancel()
    clock.advance(2)
    assert state.check_deadline()
    assert state.snapshot().outcome is RunOutcome.TIMED_OUT


def test_timeout_outcome_survives_later_cooperative_cancel_terminal():
    clock = FakeClock()
    state = running_supervisor(clock, timeout=1)
    clock.advance(1)
    state.check_deadline()
    state.record_terminal("cancelled")
    state.record_process_exit(0)
    assert state.snapshot().outcome is RunOutcome.TIMED_OUT
    assert state.snapshot().terminal_message == "cancelled"


def test_transport_failure_never_fabricates_terminal_message():
    state = running_supervisor()
    state.mark_transport_failed()
    state.record_process_exit(17)
    snap = state.snapshot()
    assert snap.outcome is RunOutcome.TRANSPORT_FAILED
    assert snap.terminal_message is None
    assert snap.transport_usable is False
    state.begin_cleanup()
    state.mark_resources_released()
    assert state.snapshot().phase is SupervisorPhase.CLOSED


def test_process_exit_without_terminal_is_not_success():
    state = running_supervisor()
    state.record_process_exit(0)
    assert state.snapshot().outcome is RunOutcome.TRANSPORT_FAILED
    assert state.snapshot().terminal_message is None


def test_nonzero_process_exit_without_terminal_is_worker_crash():
    state = running_supervisor()
    state.record_process_exit(9)
    assert state.snapshot().outcome is RunOutcome.WORKER_CRASHED


def test_worker_failure_terminal_is_distinct_from_transport_failure():
    state = running_supervisor()
    state.record_terminal("failure")
    state.record_process_exit(0)
    assert state.snapshot().outcome is RunOutcome.WORKER_FAILED


def test_duplicate_or_conflicting_terminal_messages_are_rejected():
    state = running_supervisor()
    state.record_terminal("complete")
    with pytest.raises(RuntimeError, match="already been recorded"):
        state.record_terminal("complete")
    with pytest.raises(ValueError):
        running_supervisor().record_terminal("cancel")


def test_cleanup_failure_retains_resource_ownership_and_prior_outcome():
    state = running_supervisor()
    state.record_terminal("complete")
    state.record_process_exit(0)
    state.begin_cleanup()
    state.record_cleanup_failure("pipe close failed")
    snap = state.snapshot()
    assert snap.phase is SupervisorPhase.FAILED
    assert snap.outcome is RunOutcome.CLEANUP_FAILED
    assert snap.prior_outcome is RunOutcome.COMPLETED
    assert snap.resources_released is False
    assert snap.cleanup_error == "pipe close failed"


def test_resources_cannot_be_released_before_exit_confirmation():
    state = running_supervisor()
    state.record_terminal("complete")
    with pytest.raises(RuntimeError, match="exit is confirmed"):
        state.begin_cleanup()
    with pytest.raises(RuntimeError, match="cleanup"):
        state.mark_resources_released()


def test_setup_failure_is_recorded_without_claiming_worker_start():
    state = RunSupervisorState(5, clock=FakeClock())
    state.record_setup_failure()
    snap = state.snapshot()
    assert snap.phase is SupervisorPhase.FAILED
    assert snap.outcome is RunOutcome.SETUP_FAILED
    assert snap.process_exit_confirmed is True
    state.begin_cleanup()
    state.mark_resources_released()
    assert state.snapshot().phase is SupervisorPhase.CLOSED


def test_setup_failure_with_possible_process_creation_requires_exit_confirmation():
    state = RunSupervisorState(5, clock=FakeClock())
    state.record_setup_failure(process_created=True)
    assert state.snapshot().process_exit_confirmed is False
    with pytest.raises(RuntimeError, match="exit is confirmed"):
        state.begin_cleanup()
    state.record_process_exit(1)
    state.begin_cleanup()
    state.mark_resources_released()


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), True])
def test_timeout_must_be_finite_and_positive(timeout):
    with pytest.raises((TypeError, ValueError)):
        RunSupervisorState(timeout, clock=FakeClock())


def test_nonzero_exit_after_complete_terminal_is_worker_crash():
    state = running_supervisor()
    state.record_terminal("complete")
    state.record_process_exit(23)
    assert state.snapshot().outcome is RunOutcome.WORKER_CRASHED


def test_nonzero_exit_after_worker_failure_preserves_declared_failure():
    state = running_supervisor()
    state.record_terminal("failure")
    state.record_process_exit(23)
    assert state.snapshot().outcome is RunOutcome.WORKER_FAILED
