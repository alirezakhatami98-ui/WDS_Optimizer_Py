"""Pre-connect launch orchestration for a disposable native pipe endpoint.

This module composes injected adapters only. It does not load Win32 DLLs,
install a Service, authenticate a pipe client token, or execute user code.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import threading
from typing import Callable, Any

from .service_win32_process_supervisor_api import WAIT_OBJECT_0, WAIT_TIMEOUT
from .service_win32_security_descriptor_api import (
    CREATOR_PIPE_ACCESS_MASK,
    PIPE_CLIENT_DATA_ACCESS,
    ExpectedAce,
    verify_named_pipe_security_descriptor,
)
from .windows_named_pipe_security import RestrictivePipeDacl
from .service_native_endpoint_lifecycle import quarantine_endpoint


_TERMINATION_EXIT_CODE = 0xE0000001
_CLEANUP_WAIT_MS = 5000


class NativeEndpointLaunchError(RuntimeError):
    """A fail-closed error while preparing the disposable endpoint."""


@dataclass(slots=True)
class PreparedNativeEndpoint:
    """Owned native handles with retry-safe, stateful retirement."""
    job_handle: int
    pipe_handle: int
    process_handle: int
    thread_handle: int
    process_id: int
    thread_id: int
    _process_api: Any
    _pipe_api: Any
    _closed: bool = False
    _quarantined: bool = False
    _quarantine_reason: str | None = None
    _quarantine_resources: list[Any] = field(default_factory=list)
    _retiring: bool = False
    _process_exit_confirmed: bool = False
    _capability_identity: object = field(default_factory=object, repr=False)

    def close(self) -> None:
        """Confirm child exit before releasing handles; successful closes are never repeated."""
        if self._closed:
            return
        if self._quarantined:
            raise NativeEndpointLaunchError(
                "Endpoint is quarantined and cannot be safely retired: "
                f"{self._quarantine_reason or 'uncertain native state'}."
            )
        self._retiring = True
        if not self._process_exit_confirmed:
            try:
                state = self._process_api.wait_for_single_object(self.process_handle, 0)
                if state == WAIT_TIMEOUT:
                    self._process_api.terminate_process(self.process_handle, _TERMINATION_EXIT_CODE)
                    state = self._process_api.wait_for_single_object(self.process_handle, _CLEANUP_WAIT_MS)
                if state != WAIT_OBJECT_0:
                    raise NativeEndpointLaunchError("Child termination was not confirmed during endpoint close.")
                self._process_exit_confirmed = True
            except BaseException as exc:
                quarantine_endpoint(self, "Child exit could not be confirmed; process, pipe and Job handles retained.",
                                    self._process_api, self._pipe_api, exc)
                raise NativeEndpointLaunchError(
                    "Child exit is uncertain; endpoint quarantined without releasing handles."
                ) from exc
        errors: list[BaseException] = []
        for attribute, api in (
            ("pipe_handle", self._pipe_api), ("thread_handle", self._process_api),
            ("process_handle", self._process_api), ("job_handle", self._process_api),
        ):
            handle = getattr(self, attribute)
            if not handle:
                continue
            try:
                api.close_handle(handle)
                setattr(self, attribute, 0)
            except BaseException as exc:
                errors.append(exc)
        if errors:
            raise NativeEndpointLaunchError(
                f"Endpoint retirement is incomplete ({len(errors)} CloseHandle failure(s)); retry is safe."
            ) from errors[0]
        self._closed = True


class NativeEndpointLaunchCoordinator:
    """Prepare the strict pipe, DACL, Job and suspended fixed child.

    The child is resumed only after pipe security read-back and Job membership
    verification. This slice deliberately stops before ConnectNamedPipe.
    """

    def __init__(
        self,
        *,
        process_api: Any,
        pipe_api: Any,
        security_descriptor_api: Any,
        token_identity_api: Any,
        security_descriptor_factory: Callable[[RestrictivePipeDacl], Any],
        pipe_name: str,
        application_name: str,
        command_line: str,
    ) -> None:
        for label, value in (
            ("process_api", process_api), ("pipe_api", pipe_api),
            ("security_descriptor_api", security_descriptor_api),
            ("token_identity_api", token_identity_api),
        ):
            if value is None:
                raise TypeError(f"{label} is required.")
        if not callable(security_descriptor_factory):
            raise TypeError("security_descriptor_factory must be callable.")
        for label, value in (
            ("pipe_name", pipe_name), ("application_name", application_name),
            ("command_line", command_line),
        ):
            if not isinstance(value, str) or not value or "\x00" in value:
                raise ValueError(f"{label} must be a non-empty NUL-free string.")
        self._process_api = process_api
        self._pipe_api = pipe_api
        self._security_api = security_descriptor_api
        self._identity_api = token_identity_api
        self._descriptor_factory = security_descriptor_factory
        self._pipe_name = pipe_name
        self._application_name = application_name
        self._command_line = command_line

    def _assert_owner_thread(self) -> None:
        current = threading.get_native_id()
        for label, api in (("process", self._process_api), ("pipe", self._pipe_api)):
            owner = getattr(api, "owner_thread_id", None)
            if owner != current:
                raise NativeEndpointLaunchError(
                    f"{label} adapter must be used on its constructing owner OS thread."
                )

    def prepare(self) -> PreparedNativeEndpoint:
        """Create and verify a pipe, then create/resume one fixed child in its Job."""
        try:
            self._assert_owner_thread()
        except BaseException as exc:
            try:
                exc.native_endpoint_cleanup_state = "safe"
            except BaseException:
                pass
            raise
        job_handle = pipe_handle = process_handle = thread_handle = 0
        descriptor = None
        primary_error: BaseException | None = None
        try:
            identity = self._identity_api.read_current_process_identity()
            policy = RestrictivePipeDacl(
                service_sid=identity.owner_sid,
                allowed_user_sids=(identity.logon_sid,),
            )
            descriptor = self._descriptor_factory(policy)
            security_attributes = getattr(descriptor, "security_attributes", None)
            if security_attributes is None:
                raise NativeEndpointLaunchError(
                    "Security descriptor factory returned no SECURITY_ATTRIBUTES."
                )
            security_attributes_pointer = ctypes.addressof(security_attributes)
            pipe_handle = self._pipe_api.create_local_duplex_server(
                self._pipe_name,
                security_attributes=security_attributes_pointer,
            )
            # CreateNamedPipeW has returned; the descriptor is no longer needed
            # by the kernel call and must be released deterministically.
            descriptor.close()
            descriptor = None

            snapshot = self._security_api.read_named_pipe_security_descriptor(
                pipe_handle
            )
            verify_named_pipe_security_descriptor(
                snapshot,
                expected_owner_sid=identity.owner_sid,
                expected_aces=(
                    ExpectedAce(identity.owner_sid, CREATOR_PIPE_ACCESS_MASK),
                    ExpectedAce(identity.logon_sid, PIPE_CLIENT_DATA_ACCESS),
                ),
            )

            job_handle = self._process_api.create_job_kill_on_close()
            created = self._process_api.create_suspended_process_in_job_without_inherited_handles(
                self._application_name,
                self._command_line,
                job_handle=job_handle,
            )
            process_handle = created.process_handle
            thread_handle = created.thread_handle
            if type(created.process_id) is not int or created.process_id <= 0:
                raise NativeEndpointLaunchError(
                    "CreateProcessW returned an invalid process identifier."
                )
            if not self._process_api.is_process_in_job(process_handle, job_handle):
                raise NativeEndpointLaunchError(
                    "Created child is not in the expected kill-on-close Job Object."
                )
            self._process_api.resume_thread(thread_handle)
            process_state = self._process_api.wait_for_single_object(process_handle, 0)
            if process_state != WAIT_TIMEOUT:
                raise NativeEndpointLaunchError(
                    "Child exited or its liveness could not be established after resume."
                )

            return PreparedNativeEndpoint(
                job_handle=job_handle,
                pipe_handle=pipe_handle,
                process_handle=process_handle,
                thread_handle=thread_handle,
                process_id=created.process_id,
                thread_id=created.thread_id,
                _process_api=self._process_api,
                _pipe_api=self._pipe_api,
            )
        except BaseException as exc:
            primary_error = exc

        cleanup_errors: list[BaseException] = []
        if descriptor is not None:
            try:
                descriptor.close()
            except BaseException as exc:
                cleanup_errors.append(exc)
        process_exit_confirmed = not bool(process_handle)
        if process_handle:
            try:
                state = self._process_api.wait_for_single_object(process_handle, 0)
                if state == WAIT_TIMEOUT:
                    self._process_api.terminate_process(process_handle, _TERMINATION_EXIT_CODE)
                    state = self._process_api.wait_for_single_object(process_handle, _CLEANUP_WAIT_MS)
                process_exit_confirmed = state == WAIT_OBJECT_0
                if not process_exit_confirmed:
                    raise NativeEndpointLaunchError("Child exit was not confirmed during failed-launch cleanup.")
            except BaseException as exc:
                cleanup_errors.append(exc)
                process_exit_confirmed = False
        if not process_exit_confirmed:
            retained = {"pipe_handle": pipe_handle, "thread_handle": thread_handle,
                        "process_handle": process_handle, "job_handle": job_handle, "descriptor": descriptor}
            quarantine_endpoint(retained,
                "Failed launch could not confirm child exit; all native handles retained.",
                self._process_api, self._pipe_api, descriptor, primary_error, *cleanup_errors)
        else:
            handles = {"pipe_handle": pipe_handle, "thread_handle": thread_handle,
                       "process_handle": process_handle, "job_handle": job_handle}
            for key, api in (("pipe_handle", self._pipe_api), ("thread_handle", self._process_api),
                             ("process_handle", self._process_api), ("job_handle", self._process_api)):
                handle = handles[key]
                if not handle:
                    continue
                try:
                    api.close_handle(handle)
                    handles[key] = 0
                except BaseException as exc:
                    cleanup_errors.append(exc)
            if cleanup_errors:
                quarantine_endpoint({**handles, "descriptor": descriptor},
                    "Failed-launch cleanup left one or more handles open.",
                    self._process_api, self._pipe_api, descriptor, primary_error, *cleanup_errors)

        assert primary_error is not None
        cleanup_state = "quarantined" if (not process_exit_confirmed or cleanup_errors) else "safe"
        try:
            primary_error.native_endpoint_cleanup_state = cleanup_state
        except BaseException:
            # The Orchestrator treats missing disposition as unknown and fails closed.
            pass
        if cleanup_errors:
            raise primary_error from cleanup_errors[0]
        raise primary_error
