from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.supervisor import (
    RunOutcome,
    RunSupervisorState,
    SupervisorPhase,
)
from wds_optimizer.algorithm_api.sandbox.run_supervisor import RunSupervisor


class FakeClock:
    def __init__(self):
        self.value = 10.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeWorker:
    def __init__(self, *, exit_code=0, fail_close=False):
        self.exit_code = exit_code
        self.fail_close = fail_close
        self.terminated = 0
        self.waited = []
        self.closed = 0

    def wait_for_exit(self, timeout_ms):
        self.waited.append(timeout_ms)
        return None

    def terminate_and_wait(self, timeout_ms):
        self.terminated += 1
        self.waited.append(timeout_ms)
        return self.exit_code

    def close(self, *, timeout_ms=5000):
        self.closed += 1
        if self.fail_close:
            raise OSError("pipe close failed")


class FakeRpc:
    def __init__(self, *, cancel_result=True, fail_cancel=False, fail_close=False):
        self.cancel_result = cancel_result
        self.fail_cancel = fail_cancel
        self.fail_close = fail_close
        self.cancel_calls = 0
        self.closed = 0

    def request_cancel(self):
        self.cancel_calls += 1
        if self.fail_cancel:
            raise OSError("broken pipe")
        return self.cancel_result

    def close(self):
        self.closed += 1
        if self.fail_close:
            raise OSError("evaluator close failed")


def make_supervisor(*, timeout=30, worker=None, rpc=None, clock=None):
    state = RunSupervisorState(timeout, clock=clock or FakeClock())
    state.mark_prepared()
    assert state.mark_running()
    return RunSupervisor(
        state, worker=worker or FakeWorker(), rpc=rpc, cleanup_timeout_ms=1234
    )


def test_cancel_is_sent_once_and_does_not_terminate_while_transport_works():
    worker, rpc = FakeWorker(), FakeRpc()
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    assert supervisor.request_cancel() is True
    assert supervisor.request_cancel() is False
    assert rpc.cancel_calls == 1
    assert worker.terminated == 0
    assert supervisor.snapshot().outcome is RunOutcome.CANCELLED


def test_cancel_transport_failure_falls_back_to_confirmed_job_termination():
    worker, rpc = FakeWorker(exit_code=7), FakeRpc(fail_cancel=True)
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    assert supervisor.request_cancel() is False
    snap = supervisor.snapshot()
    assert worker.terminated == 1
    assert worker.waited == [1234]
    assert snap.process_exit_confirmed
    assert snap.process_exit_code == 7
    assert snap.outcome is RunOutcome.CANCELLED
    assert snap.terminal_message is None


def test_cancel_without_rpc_uses_job_termination():
    worker = FakeWorker()
    supervisor = make_supervisor(worker=worker)
    assert supervisor.request_cancel() is False
    assert worker.terminated == 1
    assert supervisor.snapshot().process_exit_confirmed


def test_deadline_requests_cooperative_cancel_when_transport_is_usable():
    clock, worker, rpc = FakeClock(), FakeWorker(), FakeRpc()
    supervisor = make_supervisor(timeout=2, clock=clock, worker=worker, rpc=rpc)
    clock.advance(2)
    assert supervisor.check_deadline()
    assert rpc.cancel_calls == 1
    assert worker.terminated == 0
    assert supervisor.snapshot().outcome is RunOutcome.TIMED_OUT


def test_deadline_uses_job_termination_when_transport_is_unavailable():
    clock, worker = FakeClock(), FakeWorker(exit_code=9)
    supervisor = make_supervisor(timeout=1, clock=clock, worker=worker)
    clock.advance(1)
    assert supervisor.check_deadline()
    assert worker.terminated == 1
    assert supervisor.snapshot().outcome is RunOutcome.TIMED_OUT
    assert supervisor.snapshot().process_exit_confirmed


def test_observed_terminal_and_exit_cleanup_in_order():
    worker, rpc = FakeWorker(), FakeRpc()
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    supervisor.record_terminal("complete")
    with pytest.raises(RuntimeError, match="exit is confirmed"):
        supervisor.state.begin_cleanup()
    supervisor.terminate_and_confirm_exit()
    supervisor.cleanup()
    snap = supervisor.snapshot()
    assert snap.phase is SupervisorPhase.CLOSED
    assert snap.outcome is RunOutcome.COMPLETED
    assert rpc.closed == 1
    assert worker.closed == 1


def test_transport_failure_does_not_invent_terminal_and_cleanup_terminates():
    worker = FakeWorker(exit_code=12)
    supervisor = make_supervisor(worker=worker)
    supervisor.record_transport_failure()
    supervisor.cleanup()
    snap = supervisor.snapshot()
    assert snap.outcome is RunOutcome.TRANSPORT_FAILED
    assert snap.terminal_message is None
    assert snap.process_exit_confirmed
    assert snap.resources_released


def test_cleanup_failure_preserves_ownership_and_prior_outcome():
    worker, rpc = FakeWorker(fail_close=True), FakeRpc()
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    supervisor.record_terminal("complete")
    with pytest.raises(RuntimeError, match="cleanup was incomplete"):
        supervisor.cleanup()
    snap = supervisor.snapshot()
    assert snap.phase is SupervisorPhase.FAILED
    assert snap.outcome is RunOutcome.CLEANUP_FAILED
    assert snap.prior_outcome is RunOutcome.COMPLETED
    assert snap.resources_released is False
    assert worker.closed == 1
    assert rpc.closed == 1


def test_cleanup_is_idempotent_after_success():
    worker, rpc = FakeWorker(), FakeRpc()
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    supervisor.record_terminal("complete")
    supervisor.cleanup()
    supervisor.cleanup()
    assert worker.closed == 1
    assert rpc.closed == 1


def test_wait_for_exit_records_only_confirmed_exit():
    worker = FakeWorker()
    supervisor = make_supervisor(worker=worker)
    assert supervisor.wait_for_exit(50) is None
    assert not supervisor.snapshot().process_exit_confirmed
    worker.wait_for_exit = lambda timeout_ms: 0
    assert supervisor.wait_for_exit(50) == 0
    assert supervisor.snapshot().process_exit_confirmed


def test_cancel_after_process_exit_is_ignored():
    worker = FakeWorker()
    supervisor = make_supervisor(worker=worker)
    supervisor.terminate_and_confirm_exit()
    assert supervisor.request_cancel() is False

def test_cleanup_waits_for_graceful_exit_before_terminating():
    worker, rpc = FakeWorker(), FakeRpc()
    worker.wait_for_exit = lambda timeout_ms: 0
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    supervisor.record_terminal("complete")
    supervisor.cleanup()
    assert worker.terminated == 0
    assert worker.closed == 1
    assert supervisor.snapshot().process_exit_code == 0


def test_cancel_after_terminal_does_not_kill_worker():
    worker, rpc = FakeWorker(), FakeRpc()
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    supervisor.record_terminal("complete")
    assert supervisor.request_cancel() is False
    assert rpc.cancel_calls == 0
    assert worker.terminated == 0


def test_concurrent_duplicate_cancel_does_not_force_termination():
    worker, rpc = FakeWorker(), FakeRpc()
    supervisor = make_supervisor(worker=worker, rpc=rpc)
    assert supervisor.request_cancel() is True
    assert supervisor.request_cancel() is False
    assert worker.terminated == 0
    assert rpc.cancel_calls == 1


def test_deadline_action_is_dispatched_only_once_across_repeated_checks():
    clock, worker, rpc = FakeClock(), FakeWorker(), FakeRpc()
    supervisor = make_supervisor(timeout=1, clock=clock, worker=worker, rpc=rpc)
    clock.advance(1)
    assert supervisor.check_deadline()
    assert supervisor.check_deadline()
    assert supervisor.check_deadline()
    assert rpc.cancel_calls == 1
    assert worker.terminated == 0
