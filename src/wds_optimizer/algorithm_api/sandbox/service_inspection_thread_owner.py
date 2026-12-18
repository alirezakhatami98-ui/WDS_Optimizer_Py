"""Bounded owner-thread execution seam for Named Pipe caller inspection.

This is a Python thread-ownership primitive, not a native pipe server. It
serializes one fixed inspection callback on a thread created and owned here.
It does not terminate a blocked Python thread or prove Windows handle affinity.
"""
from __future__ import annotations

from concurrent.futures import Future, TimeoutError as FutureTimeout
from dataclasses import dataclass
from enum import Enum
import queue
import threading
import time
from collections.abc import Callable
from typing import Any


class InspectionThreadOwnerError(RuntimeError):
    """Stable error for unavailable, retired, or failed owner execution."""


class InspectionThreadOwnerTimeout(InspectionThreadOwnerError):
    """The owner did not complete within the caller's deadline."""


class InspectionThreadOwnerState(str, Enum):
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    RETIRING = "RETIRING"
    STOPPED = "STOPPED"
    QUARANTINED = "QUARANTINED"


@dataclass(frozen=True, slots=True)
class _InspectionCommand:
    pipe_handle: object
    future: Future[Any]


_STOP = object()


class DedicatedInspectionThreadOwner:
    """Own one thread and serialize a single, fixed inspection operation.

    The callback is selected at construction and is the only operation this
    queue can execute; callers cannot submit method names, commands, or
    arbitrary callables. At most one command may wait behind the active call.

    A timeout or callback exception permanently quarantines this owner. Python
    cannot safely kill a blocked thread: quarantine prevents further work but
    does not claim that the OS thread has exited.
    """

    def __init__(
        self,
        inspection_callback: Callable[[object, int], Any],
        *,
        startup_timeout: float = 2.0,
    ) -> None:
        if not callable(inspection_callback):
            raise TypeError("inspection_callback must be callable.")
        if startup_timeout <= 0:
            raise ValueError("startup_timeout must be positive.")
        self._inspection_callback = inspection_callback
        self._commands: queue.Queue[object] = queue.Queue(maxsize=1)
        self._lock = threading.RLock()
        self._ready = threading.Event()
        self._exited = threading.Event()
        self._state = InspectionThreadOwnerState.STARTING
        self._owner_thread_id: int | None = None
        self._thread = threading.Thread(
            target=self._run,
            name="WDS-NamedPipe-InspectionOwner",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(startup_timeout):
            self.quarantine()
            raise InspectionThreadOwnerError(
                "Inspection owner thread did not initialize."
            )
        with self._lock:
            if self._state is not InspectionThreadOwnerState.ACTIVE:
                raise InspectionThreadOwnerError(
                    "Inspection owner thread is unavailable."
                )

    def _run(self) -> None:
        with self._lock:
            self._owner_thread_id = threading.get_ident()
            may_run = self._state is InspectionThreadOwnerState.STARTING
            if may_run:
                self._state = InspectionThreadOwnerState.ACTIVE
        self._ready.set()
        if not may_run:
            self._exited.set()
            return
        try:
            while True:
                command = self._commands.get()
                if command is _STOP:
                    break
                assert isinstance(command, _InspectionCommand)
                with self._lock:
                    active = self._state is InspectionThreadOwnerState.ACTIVE
                if not active:
                    if not command.future.done():
                        command.future.set_exception(
                            InspectionThreadOwnerError(
                                "Inspection owner is terminal and unavailable."
                            )
                        )
                    break
                try:
                    result = self._inspection_callback(
                        command.pipe_handle,
                        self._owner_thread_id,
                    )
                except BaseException:
                    with self._lock:
                        self._state = InspectionThreadOwnerState.QUARANTINED
                    if not command.future.done():
                        command.future.set_exception(
                            InspectionThreadOwnerError(
                                "Inspection callback failed; owner quarantined."
                            )
                        )
                    break
                with self._lock:
                    still_active = (
                        self._state is InspectionThreadOwnerState.ACTIVE
                    )
                if still_active:
                    if not command.future.done():
                        command.future.set_result(result)
                elif not command.future.done():
                    command.future.set_exception(
                        InspectionThreadOwnerError(
                            "Inspection completed after owner retirement."
                        )
                    )
                if not still_active:
                    break
        finally:
            with self._lock:
                if self._state is InspectionThreadOwnerState.RETIRING:
                    self._state = InspectionThreadOwnerState.STOPPED
                elif self._state is InspectionThreadOwnerState.ACTIVE:
                    self._state = InspectionThreadOwnerState.QUARANTINED
            self._exited.set()

    @property
    def state(self) -> InspectionThreadOwnerState:
        with self._lock:
            return self._state

    @property
    def owner_thread_id(self) -> int | None:
        with self._lock:
            return self._owner_thread_id

    @property
    def thread_exited(self) -> bool:
        return self._exited.is_set()

    @property
    def thread_alive(self) -> bool:
        return self._thread.is_alive()

    def is_owner_thread(self) -> bool:
        return threading.get_ident() == self.owner_thread_id

    def inspect(self, pipe_handle: object, *, timeout: float = 5.0) -> Any:
        if pipe_handle is None:
            raise ValueError("pipe_handle is required.")
        if timeout <= 0:
            raise ValueError("timeout must be positive.")
        if self.is_owner_thread():
            raise InspectionThreadOwnerError(
                "Reentrant inspection submission is not permitted."
            )
        with self._lock:
            if self._state is not InspectionThreadOwnerState.ACTIVE:
                raise InspectionThreadOwnerError(
                    "Inspection owner is terminal and unavailable."
                )
        deadline = time.monotonic() + timeout
        future: Future[Any] = Future()
        command = _InspectionCommand(pipe_handle, future)
        try:
            self._commands.put(
                command,
                timeout=max(0.0, deadline - time.monotonic()),
            )
        except queue.Full as exc:
            self.quarantine()
            raise InspectionThreadOwnerTimeout(
                "Inspection owner command queue remained full."
            ) from exc
        try:
            return future.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout as exc:
            self.quarantine()
            raise InspectionThreadOwnerTimeout(
                "Inspection owner exceeded its execution deadline; "
                "the owner is quarantined."
            ) from exc

    def quarantine(self) -> None:
        with self._lock:
            if self._state in (
                InspectionThreadOwnerState.STOPPED,
                InspectionThreadOwnerState.QUARANTINED,
            ):
                return
            self._state = InspectionThreadOwnerState.QUARANTINED
        try:
            self._commands.put_nowait(_STOP)
        except queue.Full:
            # The active callback will observe terminal state on return; if a
            # queued command exists, the worker rejects it before exiting.
            pass

    def shutdown(self, *, timeout: float = 2.0) -> bool:
        if timeout <= 0:
            raise ValueError("timeout must be positive.")
        if self.is_owner_thread():
            self.quarantine()
            return False
        with self._lock:
            if self._state is InspectionThreadOwnerState.ACTIVE:
                self._state = InspectionThreadOwnerState.RETIRING
            elif self._state is InspectionThreadOwnerState.QUARANTINED:
                pass
            elif self._state is InspectionThreadOwnerState.STOPPED:
                return True
        try:
            self._commands.put_nowait(_STOP)
        except queue.Full:
            pass
        self._thread.join(timeout)
        if self._thread.is_alive():
            self.quarantine()
            return False
        return self._exited.is_set()
