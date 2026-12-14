"""Injected orchestration boundary for one sandbox Worker run.

The Coordinator composes trusted factories and lifecycle owners. It never
imports, evaluates, or executes algorithm source in the Host process.
Production activation remains unavailable until a genuine SecurityGate
implementation can verify every mandatory native isolation gate.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from .errors import SandboxSetupError, SandboxTimeoutError, SandboxWatchdogError
from .host_dispatcher import HostDispatchEvent, HostMessageDispatcher
from .run_supervisor import RunSupervisor
from .supervisor import RunSupervisorState, SupervisorPhase


class CoordinatorPhase(str, Enum):
    NEW = "new"
    VALIDATED = "validated"
    RESOURCES_PREPARED = "resources_prepared"
    WORKER_SUSPENDED = "worker_suspended"
    AUTHORIZED = "authorized"
    OWNERSHIP_TRANSFERRED = "ownership_transferred"
    RUNNING = "running"
    TERMINAL = "terminal"
    CLEANING = "cleaning"
    CLOSED = "closed"
    FAILED = "failed"


@dataclass(frozen=True)
class CoordinatorSnapshot:
    phase: CoordinatorPhase
    ownership_transferred: bool
    retained_for_recovery: bool
    failure: str | None


@dataclass(frozen=True)
class SandboxRunResult:
    """Default result when no API-specific ResultTranslator is injected."""

    terminal_event: HostDispatchEvent
    supervisor_snapshot: object


class RunRequestValidator(Protocol):
    def validate(self, request: object) -> object: ...


class RunResourceFactory(Protocol):
    def prepare(self, spec: object) -> object: ...


class WorkerFactory(Protocol):
    def create_suspended(
        self, spec: object, resources: object, ipc_endpoints: object
    ) -> object: ...


class RpcFactory(Protocol):
    def create(self, spec: object, resources: object, ipc_endpoints: object) -> object: ...


class SecurityGate(Protocol):
    def verify(
        self, resources: object, worker: object, spec: object
    ) -> object: ...


class SupervisorFactory(Protocol):
    def create(
        self, state: RunSupervisorState, worker: object, rpc: object
    ) -> RunSupervisor: ...


class DispatcherFactory(Protocol):
    def create(
        self, worker: object, rpc: object, supervisor: RunSupervisor
    ) -> HostMessageDispatcher: ...


class ResultTranslator(Protocol):
    def translate(self, event: HostDispatchEvent, snapshot: object) -> object: ...


class DefaultSupervisorFactory:
    """Construct the existing lifecycle owner; no native policy is added."""

    def create(
        self, state: RunSupervisorState, worker: object, rpc: object
    ) -> RunSupervisor:
        return RunSupervisor(state, worker=worker, rpc=rpc)


class DefaultDispatcherFactory:
    """Perform the post-resume handshake and install the sole IPC reader."""

    def create(
        self, worker: object, rpc: object, supervisor: RunSupervisor
    ) -> HostMessageDispatcher:
        handshake = getattr(worker, "perform_ipc_handshake", None)
        endpoints = getattr(worker, "pipe_endpoints", None)
        if not callable(handshake) or endpoints is None:
            raise SandboxSetupError(
                "Worker does not expose the required post-resume IPC handshake."
            )
        session = handshake()
        reader = getattr(endpoints, "worker_to_host", None)
        if reader is None:
            raise SandboxSetupError("Worker IPC endpoints have no Host reader.")
        return HostMessageDispatcher(
            session, reader=reader, rpc_handler=rpc, supervisor=supervisor
        )


class SandboxRunCoordinator:
    """One-shot injected orchestration for a single sandbox run.

    All collaborators are trusted Host-side objects. The SecurityGate is
    mandatory and has no default implementation. A missing or failing gate
    therefore cannot result in Worker resume.

    The resource factory must return an owner whose close() releases only
    provisioning resources not already transferred to the Worker. A factory
    that can create a process and then fail before returning its owner must
    retain that partial owner itself; it must never discard ambiguous handles.
    """

    def __init__(
        self,
        *,
        validator: RunRequestValidator,
        resource_factory: RunResourceFactory,
        worker_factory: WorkerFactory,
        rpc_factory: RpcFactory,
        security_gate: SecurityGate,
        supervisor_factory: SupervisorFactory | None = None,
        dispatcher_factory: DispatcherFactory | None = None,
        result_translator: ResultTranslator | None = None,
        cleanup_timeout_ms: int = 5000,
    ) -> None:
        required = {
            "validator": (validator, "validate"),
            "resource_factory": (resource_factory, "prepare"),
            "worker_factory": (worker_factory, "create_suspended"),
            "rpc_factory": (rpc_factory, "create"),
            "security_gate": (security_gate, "verify"),
        }
        for name, (value, method) in required.items():
            if value is None or not callable(getattr(value, method, None)):
                raise TypeError(f"{name} must provide {method}().")
        if (
            isinstance(cleanup_timeout_ms, bool)
            or not isinstance(cleanup_timeout_ms, int)
            or not 0 <= cleanup_timeout_ms <= 0xFFFFFFFF
        ):
            raise ValueError("cleanup_timeout_ms must be a Windows DWORD.")
        if supervisor_factory is not None and not callable(
            getattr(supervisor_factory, "create", None)
        ):
            raise TypeError("supervisor_factory must provide create().")
        if dispatcher_factory is not None and not callable(
            getattr(dispatcher_factory, "create", None)
        ):
            raise TypeError("dispatcher_factory must provide create().")
        if result_translator is not None and not callable(
            getattr(result_translator, "translate", None)
        ):
            raise TypeError("result_translator must provide translate().")
        self._validator = validator
        self._resources_factory = resource_factory
        self._worker_factory = worker_factory
        self._rpc_factory = rpc_factory
        self._security_gate = security_gate
        self._supervisor_factory = supervisor_factory or DefaultSupervisorFactory()
        self._dispatcher_factory = dispatcher_factory or DefaultDispatcherFactory()
        self._translator = result_translator
        self._cleanup_timeout_ms = cleanup_timeout_ms
        self._phase = CoordinatorPhase.NEW
        self._ownership_transferred = False
        self._retained_for_recovery = False
        self._failure: str | None = None
        self._retained: tuple[object | None, object | None, object | None] | None = None
        self._used = False

    def snapshot(self) -> CoordinatorSnapshot:
        return CoordinatorSnapshot(
            phase=self._phase,
            ownership_transferred=self._ownership_transferred,
            retained_for_recovery=self._retained_for_recovery,
            failure=self._failure,
        )

    def run(self, request: object) -> object:
        """Validate, prepare, authorize, transfer ownership, dispatch, and clean."""
        if self._used:
            raise RuntimeError("SandboxRunCoordinator is one-shot.")
        self._used = True

        resources = worker = rpc = supervisor = None
        state: RunSupervisorState | None = None
        try:
            spec = self._validator.validate(request)
            limits = getattr(spec, "limits", None)
            timeout = getattr(limits, "wall_clock_timeout_seconds", None)
            if timeout is None:
                raise TypeError("ValidatedRunSpec must expose spec.limits.wall_clock_timeout_seconds.")
            state = RunSupervisorState(timeout)
            self._phase = CoordinatorPhase.VALIDATED

            resources = self._resources_factory.prepare(spec)
            if resources is None or not callable(getattr(resources, "close", None)):
                raise TypeError("Prepared resources must provide close().")
            ipc_endpoints = getattr(resources, "ipc_endpoints", None)
            if ipc_endpoints is None:
                raise SandboxSetupError("Prepared resources must expose ipc_endpoints.")
            self._phase = CoordinatorPhase.RESOURCES_PREPARED

            worker = self._worker_factory.create_suspended(spec, resources, ipc_endpoints)
            if worker is None or not callable(getattr(worker, "resume", None)):
                raise TypeError("WorkerFactory must return a suspended resumable Worker.")
            self._phase = CoordinatorPhase.WORKER_SUSPENDED

            rpc = self._rpc_factory.create(spec, resources, ipc_endpoints)
            if rpc is None or not all(
                callable(getattr(rpc, method, None))
                for method in ("serve_request", "request_cancel", "close")
            ):
                raise TypeError(
                    "RpcFactory must return an owner implementing serve_request(), "
                    "request_cancel(), and close()."
                )

            authorization = self._security_gate.verify(resources, worker, spec)
            if authorization is None:
                raise SandboxSetupError("SecurityGate returned no resume authorization.")
            self._phase = CoordinatorPhase.AUTHORIZED

            supervisor = self._supervisor_factory.create(state, worker, rpc)
            if not isinstance(supervisor, RunSupervisor):
                raise TypeError("SupervisorFactory must return a RunSupervisor.")
            # Ownership transfer is a single explicit point. From here on,
            # only RunSupervisor may close the Worker and RPC owner.
            self._ownership_transferred = True
            self._phase = CoordinatorPhase.OWNERSHIP_TRANSFERRED

            worker.resume(authorization)
            state.mark_prepared()
            if not state.mark_running():
                # Deadline arbitration has already won in the state ledger.
                # Give the RPC owner one cooperative cancellation opportunity;
                # cleanup still requires confirmed process exit.
                supervisor.check_deadline()
                raise SandboxTimeoutError(
                    "The Host wall-clock deadline elapsed before Worker activation."
                )
            self._phase = CoordinatorPhase.RUNNING

            dispatcher = self._dispatcher_factory.create(worker, rpc, supervisor)
            if not isinstance(dispatcher, HostMessageDispatcher):
                raise TypeError("DispatcherFactory must return a HostMessageDispatcher.")
            event = dispatcher.run_and_cleanup()
            self._phase = CoordinatorPhase.TERMINAL

            # Dispatcher.run_and_cleanup() has already confirmed process exit
            # and released the transferred Worker/RPC owners.
            supervisor_snapshot = supervisor.snapshot()
            self._phase = CoordinatorPhase.CLEANING
            resources.close()
            resources = None
            self._phase = CoordinatorPhase.CLOSED
            if self._translator is not None:
                return self._translator.translate(event, supervisor_snapshot)
            return SandboxRunResult(event, supervisor_snapshot)

        except BaseException as exc:
            self._failure = f"{type(exc).__name__}: {exc}"
            self._phase = CoordinatorPhase.FAILED
            if self._ownership_transferred and supervisor is not None:
                if isinstance(exc, SandboxWatchdogError):
                    # Dispatcher explicitly signals that its watchdog action may
                    # still be active. Never close RPC/Worker owners concurrently.
                    self._retain(resources=resources, worker=supervisor, rpc=None)
                    raise
                self._cleanup_transferred(
                    exc, supervisor=supervisor, state=state, resources=resources
                )
                resources = None if not self._retained_for_recovery else resources
            else:
                recovery_owner = getattr(exc, "recovery_owner", None)
                if recovery_owner is not None:
                    retain_owner = getattr(resources, "retain_recovery_owner", None)
                    if callable(retain_owner):
                        try:
                            retain_owner(recovery_owner)
                        except BaseException as handoff_error:
                            exc.add_note(
                                "ResourceFactory rejected partial Worker recovery ownership; "
                                f"owner remains retained by Coordinator: {handoff_error}"
                            )
                            self._retain(
                                resources=resources, worker=recovery_owner, rpc=rpc
                            )
                        else:
                            # The prepared-resource bundle now owns this partial
                            # Worker. Its close() must drain recovery owners before
                            # releasing IPC/workspace/profile dependencies.
                            self._rollback_untransferred(
                                exc, rpc=rpc, worker=worker, resources=resources
                            )
                    else:
                        exc.add_note(
                            "Prepared resources do not implement "
                            "retain_recovery_owner(owner); partial Worker ownership "
                            "is retained by Coordinator and resources are not released."
                        )
                        self._retain(
                            resources=resources, worker=recovery_owner, rpc=rpc
                        )
                else:
                    self._rollback_untransferred(
                        exc, rpc=rpc, worker=worker, resources=resources
                    )
                resources = None if not self._retained_for_recovery else resources
            raise

    def _cleanup_transferred(
        self,
        original_error: BaseException,
        *,
        supervisor: RunSupervisor,
        state: RunSupervisorState,
        resources: object | None,
    ) -> None:
        """Recover transferred ownership without closing resources concurrently."""
        try:
            snapshot = state.snapshot()
            if snapshot.phase not in {
                SupervisorPhase.TERMINAL,
                SupervisorPhase.CLEANUP,
                SupervisorPhase.CLOSED,
                SupervisorPhase.FAILED,
            }:
                state.mark_transport_failed()
            supervisor.cleanup()
        except BaseException as cleanup_error:
            original_error.add_note(
                f"Transferred sandbox ownership remains retained: {cleanup_error}"
            )
            self._retain(resources=resources, worker=supervisor, rpc=None)
            return
        if resources is not None:
            try:
                resources.close()
            except BaseException as resource_error:
                original_error.add_note(
                    f"Provisioning resources remain retained: {resource_error}"
                )
                self._retain(resources=resources, worker=None, rpc=None)

    def _rollback_untransferred(
        self,
        original_error: BaseException,
        *,
        rpc: object | None,
        worker: object | None,
        resources: object | None,
    ) -> None:
        """Close pre-transfer owners in dependency order; retain on any failure."""
        errors: list[BaseException] = []
        if rpc is not None:
            try:
                rpc.close()
            except BaseException as exc:
                errors.append(exc)
        if worker is not None:
            try:
                worker.close(timeout_ms=self._cleanup_timeout_ms)
            except BaseException as exc:
                errors.append(exc)
        if resources is not None:
            if errors:
                self._retain(resources=resources, worker=worker, rpc=rpc)
            else:
                try:
                    resources.close()
                except BaseException as exc:
                    errors.append(exc)
                    self._retain(resources=resources, worker=worker, rpc=rpc)
        if errors:
            original_error.add_note(
                "Pre-transfer rollback was incomplete; ownership is retained: "
                + "; ".join(str(item) for item in errors)
            )

    def _retain(
        self, *, resources: object | None, worker: object | None, rpc: object | None
    ) -> None:
        self._retained = (resources, worker, rpc)
        self._retained_for_recovery = True
