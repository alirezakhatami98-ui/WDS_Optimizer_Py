from __future__ import annotations

import threading

import pytest

from wds_optimizer.algorithm_api.sandbox.host_dispatcher import HostMessageDispatcher
from wds_optimizer.algorithm_api.sandbox.supervisor import RunSupervisorState
from wds_optimizer.algorithm_api.sandbox.run_supervisor import RunSupervisor
from wds_optimizer.algorithm_api.sandbox.errors import SandboxIpcReadTimeout, SandboxWatchdogError


class FakeSession:
    def __init__(self, messages):
        self.messages = list(messages)
        self.read_calls = 0

    def read_message(self, reader, direction, *, timeout_seconds=None):
        assert direction == "worker_to_host"
        self.read_calls += 1
        if not self.messages:
            raise EOFError("pipe closed")
        return self.messages.pop(0)


class FakeReader:
    def read(self, size=-1):
        return b""


class FakeWorker:
    def __init__(self):
        self.closed = 0
        self.terminated = 0

    def wait_for_exit(self, timeout_ms):
        return 0

    def terminate_and_wait(self, timeout_ms):
        self.terminated += 1
        return 0

    def close(self, *, timeout_ms=5000):
        self.closed += 1


class FakeRpc:
    def __init__(self):
        self.requests = []
        self.closed = 0

    def serve_request(self, request):
        self.requests.append(request)
        return {"type": "evaluation_result", "correlation_id": request["message_id"]}

    def request_cancel(self):
        return True

    def close(self):
        self.closed += 1


def make_dispatcher(messages):
    state = RunSupervisorState(30)
    state.mark_prepared()
    state.mark_running()
    worker = FakeWorker()
    rpc = FakeRpc()
    supervisor = RunSupervisor(state, worker=worker, rpc=rpc)
    session = FakeSession(messages)
    dispatcher = HostMessageDispatcher(
        session, reader=FakeReader(), rpc_handler=rpc, supervisor=supervisor
    )
    return dispatcher, session, rpc, supervisor


def test_dispatcher_is_the_single_reader_and_routes_evaluation_request():
    request = {"type": "evaluate_batch", "message_id": "batch-1", "payload": {}}
    dispatcher, session, rpc, _ = make_dispatcher([request])
    event = dispatcher.dispatch_once()
    assert session.read_calls == 1
    assert rpc.requests == [request]
    assert event.message_type == "evaluate_batch"
    assert event.response["correlation_id"] == "batch-1"


def test_dispatcher_returns_progress_without_treating_it_as_terminal():
    progress = {"type": "progress", "message_id": "progress-1", "payload": {}}
    dispatcher, session, rpc, _ = make_dispatcher([progress])
    event = dispatcher.dispatch_once()
    assert event.message_type == "progress"
    assert dispatcher.terminal_seen is False
    assert rpc.requests == []
    assert session.read_calls == 1


@pytest.mark.parametrize("terminal", ["complete", "cancelled", "failure"])
def test_dispatcher_records_one_terminal_message(terminal):
    message = {"type": terminal, "message_id": "terminal-1", "payload": {}}
    dispatcher, _, _, supervisor = make_dispatcher([message])
    event = dispatcher.dispatch_once()
    assert event.message_type == terminal
    assert dispatcher.terminal_seen
    assert supervisor.snapshot().terminal_message == terminal
    with pytest.raises(RuntimeError, match="already been dispatched"):
        dispatcher.dispatch_once()


def test_dispatcher_records_eof_as_transport_failure_without_terminal():
    dispatcher, _, _, supervisor = make_dispatcher([])
    with pytest.raises(EOFError):
        dispatcher.dispatch_once()
    snapshot = supervisor.snapshot()
    assert snapshot.terminal_message is None
    assert snapshot.outcome.value == "transport_failed"


def test_dispatch_until_terminal_dispatches_in_order():
    progress = {"type": "progress", "message_id": "p1", "payload": {}}
    terminal = {"type": "complete", "message_id": "t1", "payload": {}}
    dispatcher, session, _, _ = make_dispatcher([progress, terminal])
    event = dispatcher.dispatch_until_terminal()
    assert event.message_type == "complete"
    assert session.read_calls == 2


def test_watchdog_forces_worker_exit_after_cancellation_grace():
    release_reader = threading.Event()
    terminated = threading.Event()

    class BlockingSession(FakeSession):
        def read_message(self, reader, direction, *, timeout_seconds=None):
            assert direction == "worker_to_host"
            self.read_calls += 1
            if not release_reader.wait(2):
                raise TimeoutError("test reader did not unblock")
            raise EOFError("worker pipe closed after Job termination")

    class TerminatingWorker(FakeWorker):
        def terminate_and_wait(self, timeout_ms):
            terminated.set()
            release_reader.set()
            return 23

    state = RunSupervisorState(30)
    state.mark_prepared()
    state.mark_running()
    supervisor = RunSupervisor(
        state, worker=TerminatingWorker(), rpc=FakeRpc()
    )
    dispatcher = HostMessageDispatcher(
        BlockingSession([]), reader=FakeReader(), rpc_handler=FakeRpc(),
        supervisor=supervisor,
    )
    assert dispatcher.request_cancel() is True

    from wds_optimizer.algorithm_api.sandbox.errors import SandboxProcessError
    with pytest.raises(SandboxProcessError, match="forced termination"):
        dispatcher.dispatch_until_terminal(
            watchdog_interval_seconds=0.01, cancel_grace_seconds=0.03
        )

    assert terminated.is_set()
    snapshot = supervisor.snapshot()
    assert snapshot.process_exit_confirmed
    assert snapshot.process_exit_code == 23
    assert snapshot.outcome.value == "cancelled"
    assert snapshot.terminal_message is None


def test_deadline_watchdog_forces_exit_and_preserves_timeout_outcome():
    release_reader = threading.Event()

    class BlockingSession(FakeSession):
        def read_message(self, reader, direction, *, timeout_seconds=None):
            self.read_calls += 1
            if not release_reader.wait(2):
                raise TimeoutError("test reader did not unblock")
            raise EOFError("pipe closed after deadline termination")

    class TerminatingWorker(FakeWorker):
        def terminate_and_wait(self, timeout_ms):
            release_reader.set()
            return 31

    state = RunSupervisorState(0.5)
    state.mark_prepared()
    assert state.mark_running()
    supervisor = RunSupervisor(
        state, worker=TerminatingWorker(), rpc=FakeRpc()
    )
    dispatcher = HostMessageDispatcher(
        BlockingSession([]), reader=FakeReader(), rpc_handler=FakeRpc(),
        supervisor=supervisor,
    )

    from wds_optimizer.algorithm_api.sandbox.errors import SandboxTimeoutError
    with pytest.raises(SandboxTimeoutError, match="deadline grace"):
        dispatcher.dispatch_until_terminal(
            watchdog_interval_seconds=0.005, cancel_grace_seconds=0.03
        )

    snapshot = supervisor.snapshot()
    assert snapshot.process_exit_confirmed
    assert snapshot.process_exit_code == 31
    assert snapshot.outcome.value == "timed_out"
    assert snapshot.terminal_message is None


def test_run_and_cleanup_closes_rpc_and_worker_after_dispatch_returns():
    terminal = {"type": "complete", "message_id": "done-1", "payload": {}}
    dispatcher, _, rpc, supervisor = make_dispatcher([terminal])

    event = dispatcher.run_and_cleanup()

    assert event.message_type == "complete"
    assert supervisor.snapshot().process_exit_confirmed
    assert supervisor.snapshot().resources_released
    assert rpc.closed == 1


def test_run_and_cleanup_releases_resources_after_transport_failure():
    dispatcher, _, rpc, supervisor = make_dispatcher([])

    with pytest.raises(EOFError, match="pipe closed"):
        dispatcher.run_and_cleanup()

    snapshot = supervisor.snapshot()
    assert snapshot.outcome.value == "transport_failed"
    assert snapshot.process_exit_confirmed
    assert snapshot.resources_released
    assert rpc.closed == 1


def test_dispatch_until_terminal_tolerates_nonfatal_read_poll_timeout():
    terminal = {"type": "complete", "message_id": "done-after-poll", "payload": {}}

    class PollThenTerminalSession(FakeSession):
        def read_message(self, reader, direction, *, timeout_seconds=None):
            self.read_calls += 1
            if self.read_calls == 1:
                raise SandboxIpcReadTimeout("poll expired")
            return terminal

    state = RunSupervisorState(30)
    state.mark_prepared()
    state.mark_running()
    worker = FakeWorker()
    rpc = FakeRpc()
    supervisor = RunSupervisor(state, worker=worker, rpc=rpc)
    dispatcher = HostMessageDispatcher(
        PollThenTerminalSession([]), reader=FakeReader(),
        rpc_handler=rpc, supervisor=supervisor,
    )

    event = dispatcher.dispatch_until_terminal(
        watchdog_interval_seconds=0.01,
        watchdog_join_timeout_seconds=0.2,
    )

    assert event.message_type == "complete"
    assert supervisor.snapshot().terminal_message == "complete"


def test_stuck_watchdog_terminates_worker_and_retains_owners_until_rpc_unwinds():
    release_rpc = threading.Event()

    class StuckCancelRpc(FakeRpc):
        def request_cancel(self):
            release_rpc.wait(2)
            return True

    class PollingSession(FakeSession):
        def read_message(self, reader, direction, *, timeout_seconds=None):
            self.read_calls += 1
            raise SandboxIpcReadTimeout("no worker frame yet")

    state = RunSupervisorState(0.01)
    state.mark_prepared()
    state.mark_running()
    worker = FakeWorker()
    rpc = StuckCancelRpc()
    supervisor = RunSupervisor(state, worker=worker, rpc=rpc)
    dispatcher = HostMessageDispatcher(
        PollingSession([]), reader=FakeReader(), rpc_handler=rpc,
        supervisor=supervisor,
    )

    with pytest.raises(SandboxWatchdogError, match="ownership is retained"):
        dispatcher.run_and_cleanup(
            watchdog_interval_seconds=0.005,
            watchdog_join_timeout_seconds=0.02,
        )

    snapshot = supervisor.snapshot()
    assert snapshot.process_exit_confirmed
    assert worker.terminated == 1
    assert worker.closed == 0
    assert rpc.closed == 0

    release_rpc.set()
    supervisor.cleanup()
    assert worker.closed == 1
    assert rpc.closed == 1
