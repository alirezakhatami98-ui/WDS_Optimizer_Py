from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest

from wds_optimizer.algorithm_api.sandbox.config import SandboxLimits
from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxSetupError,
    SandboxWatchdogError,
)
from wds_optimizer.algorithm_api.sandbox.host_dispatcher import (
    HostDispatchEvent,
    HostMessageDispatcher,
)
from wds_optimizer.algorithm_api.sandbox.run_coordinator import (
    DefaultDispatcherFactory,
    SandboxRunCoordinator,
)
from wds_optimizer.algorithm_api.sandbox.run_supervisor import RunSupervisor
from wds_optimizer.algorithm_api.sandbox.supervisor import RunSupervisorState


LIMITS = SandboxLimits(
    wall_clock_timeout_seconds=10,
    cpu_time_seconds=10,
    cpu_quota_us=100_000,
    cpu_period_us=100_000,
    memory_bytes=64 * 1024 * 1024,
    max_processes=1,
    max_frame_bytes=1024 * 1024,
    max_stderr_bytes=4096,
    workspace_bytes=1024 * 1024,
)


class Validator:
    def __init__(self, events):
        self.events = events

    def validate(self, request):
        self.events.append("validate")
        if request == "invalid":
            raise ValueError("invalid request")
        return SimpleNamespace(limits=LIMITS)


class Resources:
    def __init__(self, events):
        self.events = events
        self.ipc_endpoints = object()

    def __init__(self, events):
        self.events = events
        self.ipc_endpoints = object()
        self.recovery_owners = []

    def retain_recovery_owner(self, owner):
        self.events.append("resources.retain_recovery_owner")
        if all(existing is not owner for existing in self.recovery_owners):
            self.recovery_owners.append(owner)

    def close(self):
        self.events.append("resources.close")
        for owner in tuple(self.recovery_owners):
            owner.close(timeout_ms=5000)
            if getattr(owner, "is_closed", False):
                self.recovery_owners.remove(owner)


class ResourceFactory:
    def __init__(self, events):
        self.events = events

    def prepare(self, spec):
        self.events.append("resources.prepare")
        return Resources(self.events)


class Worker:
    def __init__(
        self, events, *, resume_error=None, handshake_error=None, close_error=None
    ):
        self.events = events
        self.resume_error = resume_error
        self.handshake_error = handshake_error
        self.close_error = close_error
        self.pipe_endpoints = SimpleNamespace(worker_to_host=BytesIO())
        self.closed = False

    def resume(self, authorization):
        self.events.append(("worker.resume", authorization))
        if self.resume_error:
            raise self.resume_error

    def perform_ipc_handshake(self):
        self.events.append("worker.handshake")
        if self.handshake_error:
            raise self.handshake_error
        return Session()

    def wait_for_exit(self, timeout_ms):
        self.events.append("worker.wait")
        if self.resume_error:
            raise RuntimeError("suspended Worker has not been resumed")
        return 0

    def terminate_and_wait(self, timeout_ms):
        self.events.append("worker.terminate")
        return 0

    def close(self, *, timeout_ms=5000):
        self.events.append("worker.close")
        if self.close_error:
            raise self.close_error
        self.closed = True


class WorkerFactory:
    def __init__(
        self, events, *, resume_error=None, handshake_error=None, close_error=None
    ):
        self.events = events
        self.resume_error = resume_error
        self.handshake_error = handshake_error
        self.close_error = close_error
        self.worker = None

    def create_suspended(self, spec, resources, ipc_endpoints):
        self.events.append("worker.create")
        self.worker = Worker(
            self.events,
            resume_error=self.resume_error,
            handshake_error=self.handshake_error,
            close_error=self.close_error,
        )
        return self.worker

    def raise_with_recovery_owner(self, owner):
        error = SandboxSetupError("partial Worker setup failed")
        error.recovery_owner = owner
        raise error


class Rpc:
    def __init__(self, events):
        self.events = events

    def serve_request(self, request):
        self.events.append("rpc.serve")
        return {}

    def request_cancel(self):
        self.events.append("rpc.cancel")
        return True

    def close(self):
        self.events.append("rpc.close")


class RpcFactory:
    def __init__(self, events, *, error=None):
        self.events = events
        self.error = error

    def create(self, spec, resources, ipc_endpoints):
        self.events.append("rpc.create")
        if self.error:
            raise self.error
        return Rpc(self.events)


class Gate:
    def __init__(self, events, *, error=None, authorization=...):
        self.events = events
        self.error = error
        self.authorization = object() if authorization is ... else authorization

    def verify(self, resources, worker, spec):
        self.events.append("gate.verify")
        if self.error:
            raise self.error
        return self.authorization


class Session:
    def read_message(self, reader, direction, *, timeout_seconds=None):
        raise AssertionError("The test dispatcher does not read IPC.")


class InjectedDispatcher(HostMessageDispatcher):
    def run_and_cleanup(self, **kwargs):
        self._supervisor.record_terminal("complete")
        self._supervisor.cleanup()
        return HostDispatchEvent("complete", {"type": "complete"})


class StuckInjectedDispatcher(InjectedDispatcher):
    def run_and_cleanup(self, **kwargs):
        raise SandboxWatchdogError("watchdog action is still active")


class FailingInjectedDispatcher(InjectedDispatcher):
    def run_and_cleanup(self, **kwargs):
        raise RuntimeError("dispatcher failed")


class DispatcherFactory:
    def __init__(self, events, *, stuck=False, fail=False):
        self.events = events
        self.stuck = stuck
        self.fail = fail

    def create(self, worker, rpc, supervisor):
        self.events.append("dispatcher.create")
        if self.stuck:
            dispatcher_type = StuckInjectedDispatcher
        elif self.fail:
            dispatcher_type = FailingInjectedDispatcher
        else:
            dispatcher_type = InjectedDispatcher
        return dispatcher_type(
            Session(),
            reader=worker.pipe_endpoints.worker_to_host,
            rpc_handler=rpc,
            supervisor=supervisor,
        )


def make_coordinator(
    events, *, gate_error=None, gate_authorization=..., rpc_error=None,
    resume_error=None, handshake_error=None, worker_close_error=None,
    dispatcher_stuck=False, dispatcher_fail=False, default_dispatcher=False
):
    worker_factory = WorkerFactory(
        events,
        resume_error=resume_error,
        handshake_error=handshake_error,
        close_error=worker_close_error,
    )
    coordinator = SandboxRunCoordinator(
        validator=Validator(events),
        resource_factory=ResourceFactory(events),
        worker_factory=worker_factory,
        rpc_factory=RpcFactory(events, error=rpc_error),
        security_gate=Gate(events, error=gate_error, authorization=gate_authorization),
        dispatcher_factory=(
            None if default_dispatcher
            else DispatcherFactory(
                events, stuck=dispatcher_stuck, fail=dispatcher_fail
            )
        ),
    )
    return coordinator, worker_factory


def test_successful_run_obeys_prepare_authorize_transfer_resume_dispatch_cleanup_order():
    events = []
    coordinator, worker_factory = make_coordinator(events)

    result = coordinator.run({"algorithm": "trusted-reference"})

    assert result.terminal_event.message_type == "complete"
    assert coordinator.snapshot().phase.value == "closed"
    assert coordinator.snapshot().ownership_transferred is True
    assert events.index("gate.verify") < next(
        i for i, item in enumerate(events)
        if isinstance(item, tuple) and item[0] == "worker.resume"
    )
    assert events.index("dispatcher.create") < events.index("rpc.close")
    assert events.index("rpc.close") < events.index("worker.close")
    assert events.index("worker.close") < events.index("resources.close")
    assert worker_factory.worker.closed is True


def test_invalid_request_has_no_side_effects():
    events = []
    coordinator, _ = make_coordinator(events)

    with pytest.raises(ValueError, match="invalid request"):
        coordinator.run("invalid")

    assert events == ["validate"]
    assert coordinator.snapshot().ownership_transferred is False


def test_gate_denial_never_resumes_and_rolls_back_suspended_worker():
    events = []
    coordinator, worker_factory = make_coordinator(
        events, gate_error=PermissionError("gate denied")
    )

    with pytest.raises(PermissionError, match="gate denied"):
        coordinator.run("request")

    assert not any(
        isinstance(item, tuple) and item[0] == "worker.resume"
        for item in events
    )
    assert "worker.close" in events
    assert "resources.close" in events
    assert coordinator.snapshot().ownership_transferred is False
    assert worker_factory.worker.closed is True


def test_rpc_construction_failure_closes_suspended_worker_and_resources():
    events = []
    coordinator, worker_factory = make_coordinator(
        events, rpc_error=RuntimeError("rpc setup failed")
    )

    with pytest.raises(RuntimeError, match="rpc setup failed"):
        coordinator.run("request")

    assert "worker.close" in events
    assert "resources.close" in events
    assert worker_factory.worker.closed is True
    assert coordinator.snapshot().ownership_transferred is False


def test_resume_failure_after_transfer_uses_supervisor_cleanup():
    events = []
    coordinator, worker_factory = make_coordinator(
        events, resume_error=SandboxSetupError("resume failed")
    )

    with pytest.raises(SandboxSetupError, match="resume failed"):
        coordinator.run("request")

    assert coordinator.snapshot().ownership_transferred is True
    assert "worker.terminate" in events
    assert "rpc.close" in events
    assert "worker.close" in events
    assert "resources.close" in events
    assert worker_factory.worker.closed is True


def test_coordinator_is_one_shot():
    events = []
    coordinator, _ = make_coordinator(events)
    coordinator.run("request")

    with pytest.raises(RuntimeError, match="one-shot"):
        coordinator.run("second")


def test_watchdog_failure_retains_all_transferred_owners_without_closing_them():
    events = []
    coordinator, worker_factory = make_coordinator(events, dispatcher_stuck=True)

    with pytest.raises(SandboxWatchdogError, match="still active"):
        coordinator.run("request")

    snapshot = coordinator.snapshot()
    assert snapshot.ownership_transferred is True
    assert snapshot.retained_for_recovery is True
    assert "rpc.close" not in events
    assert "worker.close" not in events
    assert "resources.close" not in events
    assert worker_factory.worker.closed is False



def test_missing_gate_authorization_never_resumes_worker():
    events = []
    coordinator, worker_factory = make_coordinator(events, gate_authorization=None)

    with pytest.raises(SandboxSetupError, match="no resume authorization"):
        coordinator.run("request")

    assert not any(
        isinstance(item, tuple) and item[0] == "worker.resume"
        for item in events
    )
    assert worker_factory.worker.closed is True
    assert "resources.close" in events



def test_default_dispatcher_performs_handshake_only_after_worker_resume():
    events = []
    coordinator, worker_factory = make_coordinator(
        events,
        handshake_error=RuntimeError("handshake failed"),
        default_dispatcher=True,
    )

    with pytest.raises(RuntimeError, match="handshake failed"):
        coordinator.run("request")

    resume_index = next(
        i for i, item in enumerate(events)
        if isinstance(item, tuple) and item[0] == "worker.resume"
    )
    assert resume_index < events.index("worker.handshake")
    assert "dispatcher.create" not in events
    assert "rpc.close" in events
    assert "worker.close" in events
    assert "resources.close" in events
    assert worker_factory.worker.closed is True
    assert coordinator.snapshot().retained_for_recovery is False


def test_dispatch_failure_triggers_supervisor_cleanup_before_resource_release():
    events = []
    coordinator, worker_factory = make_coordinator(events, dispatcher_fail=True)

    with pytest.raises(RuntimeError, match="dispatcher failed"):
        coordinator.run("request")

    assert "dispatcher.create" in events
    assert events.index("rpc.close") < events.index("worker.close")
    assert events.index("worker.close") < events.index("resources.close")
    assert worker_factory.worker.closed is True
    assert coordinator.snapshot().retained_for_recovery is False


def test_worker_cleanup_failure_retains_provisioning_resources_for_recovery():
    events = []
    coordinator, worker_factory = make_coordinator(
        events, worker_close_error=OSError("worker close failed")
    )

    with pytest.raises(RuntimeError, match="cleanup was incomplete"):
        coordinator.run("request")

    assert coordinator.snapshot().ownership_transferred is True
    assert coordinator.snapshot().retained_for_recovery is True
    assert "rpc.close" in events
    assert "worker.close" in events
    assert "resources.close" not in events
    assert worker_factory.worker.closed is False



class PartialOwner:
    def __init__(self, events, *, fail_close=False):
        self.events = events
        self.fail_close = fail_close
        self.is_closed = False

    def close(self, *, timeout_ms=5000):
        self.events.append(("partial_owner.close", timeout_ms))
        if self.fail_close:
            raise OSError("partial owner still active")
        self.is_closed = True


def test_partial_worker_recovery_owner_is_handed_to_prepared_resources():
    events = []
    coordinator, worker_factory = make_coordinator(events)
    owner = PartialOwner(events)
    worker_factory.create_suspended = lambda spec, resources, ipc: (
        resources.retain_recovery_owner(owner),
        (_ for _ in ()).throw(SandboxSetupError("partial Worker setup failed")),
    )[1]

    with pytest.raises(SandboxSetupError, match="partial Worker setup failed"):
        coordinator.run("request")

    assert events.index("resources.retain_recovery_owner") < events.index("resources.close")
    assert ("partial_owner.close", 5000) in events
    assert owner.is_closed is True
    assert coordinator.snapshot().retained_for_recovery is False


def test_partial_worker_owner_remains_with_resources_when_recovery_fails():
    events = []
    coordinator, worker_factory = make_coordinator(events)
    owner = PartialOwner(events, fail_close=True)
    worker_factory.create_suspended = lambda spec, resources, ipc: (
        resources.retain_recovery_owner(owner),
        (_ for _ in ()).throw(SandboxSetupError("partial Worker setup failed")),
    )[1]

    with pytest.raises(SandboxSetupError, match="partial Worker setup failed") as captured:
        coordinator.run("request")

    assert "resources.close" in events
    assert owner in coordinator._retained[0].recovery_owners
    assert coordinator.snapshot().retained_for_recovery is True
    assert any("Provisioning resources remain retained" in note for note in getattr(captured.value, "__notes__", []))


def test_coordinator_retains_partial_owner_when_resource_bundle_has_no_handoff_api():
    events = []
    coordinator, worker_factory = make_coordinator(events)
    owner = PartialOwner(events)
    resources_factory = coordinator._resources_factory
    original_prepare = resources_factory.prepare

    class LegacyResources:
        ipc_endpoints = object()
        def close(self):
            events.append("legacy_resources.close")

    resources_factory.prepare = lambda spec: LegacyResources()
    worker_factory.create_suspended = lambda spec, resources, ipc: (
        (_ for _ in ()).throw(
            _recovery_error(owner)
        )
    )

    with pytest.raises(SandboxSetupError, match="partial Worker setup failed") as captured:
        coordinator.run("request")

    assert "legacy_resources.close" not in events
    assert coordinator.snapshot().retained_for_recovery is True
    assert coordinator._retained[1] is owner
    assert any("retain_recovery_owner" in note for note in getattr(captured.value, "__notes__", []))


def _recovery_error(owner):
    error = SandboxSetupError("partial Worker setup failed")
    error.recovery_owner = owner
    return error
