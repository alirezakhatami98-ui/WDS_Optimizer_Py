"""Mock tests for pre-connect native endpoint launch orchestration."""
from dataclasses import dataclass
import ctypes
import threading

import pytest

from wds_optimizer.algorithm_api.sandbox.service_native_endpoint_launch_coordinator import (
    NativeEndpointLaunchCoordinator, NativeEndpointLaunchError,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_process_supervisor_api import (
    WAIT_OBJECT_0, WAIT_TIMEOUT,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
    AceSnapshot, SecurityDescriptorSnapshot,
)


@dataclass
class _Identity:
    owner_sid: str = "S-1-5-21-100-200-300-1001"
    logon_sid: str = "S-1-5-5-0-12345"


class _IdentityApi:
    def read_current_process_identity(self):
        return _Identity()


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", ctypes.c_uint32),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", ctypes.c_int),
    ]


class _Descriptor:
    def __init__(self):
        self.security_attributes = _SecurityAttributes(
            ctypes.sizeof(_SecurityAttributes), 0x777, 0
        )
        self.closed = False

    def close(self):
        self.closed = True


class _PipeApi:
    def __init__(self, *, inheritable=False, fail_create=False, fail_close=False):
        self.owner_thread_id = threading.get_native_id()
        self.inheritable = inheritable
        self.fail_create = fail_create
        self.fail_close = fail_close
        self.calls = []
        self.closed = []

    def create_local_duplex_server(self, name, *, security_attributes):
        self.calls.append(("create_pipe", name, security_attributes))
        if self.fail_create:
            raise RuntimeError("pipe create failed")
        if self.inheritable:
            raise RuntimeError("pipe handle inheritable")
        return 101

    def close_handle(self, handle):
        self.calls.append(("close_pipe", handle))
        self.closed.append(handle)
        if self.fail_close:
            raise RuntimeError("pipe close failed")


class _SecurityApi:
    def __init__(self, *, mismatch=False):
        self.mismatch = mismatch

    def read_named_pipe_security_descriptor(self, handle):
        owner = "S-1-5-21-100-200-300-9999" if self.mismatch else _Identity.owner_sid
        return SecurityDescriptorSnapshot(
            owner_sid=owner,
            owner_defaulted=False,
            control=0x1004,
            descriptor_revision=1,
            dacl_present=True,
            dacl_defaulted=False,
            acl_revision=2,
            ace_count=2,
            aces=(
                AceSnapshot(0, 0, 20, 0x0012019F, _Identity.owner_sid),
                AceSnapshot(0, 0, 20, 0x00000003, _Identity.logon_sid),
            ),
        )


@dataclass
class _Created:
    process_handle: int = 201
    thread_handle: int = 202
    process_id: int = 303
    thread_id: int = 404


class _ProcessApi:
    def __init__(self, *, in_job=True, wait_results=None, fail_resume=False,
                 fail_terminate=False, fail_close_handles=()):
        self.owner_thread_id = threading.get_native_id()
        self.in_job = in_job
        self.wait_results = list(wait_results or [WAIT_TIMEOUT])
        self.fail_resume = fail_resume
        self.fail_terminate = fail_terminate
        self.fail_close_handles = set(fail_close_handles)
        self.calls = []
        self.closed = []

    def create_job_kill_on_close(self):
        self.calls.append(("create_job",))
        return 301

    def create_suspended_process_in_job_without_inherited_handles(
        self, application_name, command_line, *, job_handle
    ):
        self.calls.append(("create_child", application_name, command_line, job_handle))
        return _Created()

    def is_process_in_job(self, process_handle, job_handle):
        self.calls.append(("is_in_job", process_handle, job_handle))
        return self.in_job

    def resume_thread(self, thread_handle):
        self.calls.append(("resume", thread_handle))
        if self.fail_resume:
            raise RuntimeError("resume failed")
        return 1

    def wait_for_single_object(self, handle, timeout_ms):
        self.calls.append(("wait", handle, timeout_ms))
        return self.wait_results.pop(0) if self.wait_results else WAIT_OBJECT_0

    def terminate_process(self, process_handle, exit_code):
        self.calls.append(("terminate", process_handle, exit_code))
        if self.fail_terminate:
            raise RuntimeError("terminate failed")

    def close_handle(self, handle):
        self.calls.append(("close", handle))
        self.closed.append(handle)
        if handle in self.fail_close_handles:
            raise RuntimeError(f"close failed: {handle}")


def coordinator(*, process=None, pipe=None, security=None, descriptor=None):
    process = process or _ProcessApi()
    pipe = pipe or _PipeApi()
    security = security or _SecurityApi()
    descriptor = descriptor or _Descriptor()
    made = []

    def descriptor_factory(policy):
        made.append(policy)
        return descriptor

    value = NativeEndpointLaunchCoordinator(
        process_api=process,
        pipe_api=pipe,
        security_descriptor_api=security,
        token_identity_api=_IdentityApi(),
        security_descriptor_factory=descriptor_factory,
        pipe_name=r"\\.\pipe\wds-test-endpoint",
        application_name=r"C:\Python312\python.exe",
        command_line='python.exe -I -c "pass"',
    )
    return value, process, pipe, descriptor, made


def test_prepare_builds_runtime_identity_dacl_and_launches_suspended_child_in_job():
    value, process, pipe, descriptor, made = coordinator()
    prepared = value.prepare()

    assert prepared.process_id == 303
    assert prepared.pipe_handle == 101
    assert descriptor.closed
    assert made[0].service_sid == _Identity.owner_sid
    assert made[0].allowed_user_sids == (_Identity.logon_sid,)
    assert [call[0] for call in process.calls] == [
        "create_job", "create_child", "is_in_job", "resume", "wait"
    ]
    assert process.calls[2] == ("is_in_job", 201, 301)
    assert process.calls[3] == ("resume", 202)
    assert process.calls[4] == ("wait", 201, 0)
    assert pipe.calls[0][0] == "create_pipe"
    prepared.close()
    assert prepared._closed
    assert process.closed == [202, 201, 301]
    assert pipe.closed == [101]


def test_effective_dacl_mismatch_fails_before_job_or_child_creation():
    value, process, pipe, descriptor, _ = coordinator(
        security=_SecurityApi(mismatch=True)
    )
    with pytest.raises(Exception, match="owner does not match"):
        value.prepare()
    assert descriptor.closed
    assert [call[0] for call in process.calls] == []
    assert pipe.closed == [101]


def test_job_membership_failure_never_resumes_and_cleans_resources():
    value, process, pipe, descriptor, _ = coordinator(
        process=_ProcessApi(in_job=False)
    )
    with pytest.raises(NativeEndpointLaunchError, match="not in the expected"):
        value.prepare()
    assert descriptor.closed
    assert not any(call[0] == "resume" for call in process.calls)
    assert process.closed == [202, 201, 301]
    assert pipe.closed == [101]


def test_resume_failure_terminates_child_and_closes_job_last():
    value, process, pipe, descriptor, _ = coordinator(
        process=_ProcessApi(fail_resume=True, wait_results=[WAIT_TIMEOUT, WAIT_OBJECT_0])
    )
    with pytest.raises(RuntimeError, match="resume failed"):
        value.prepare()
    assert process.calls.index(("terminate", 201, 0xE0000001)) > process.calls.index(("resume", 202))
    assert process.closed == [202, 201, 301]
    assert pipe.closed == [101]


def test_child_exit_after_resume_fails_and_closes_resources():
    value, process, pipe, descriptor, _ = coordinator(
        process=_ProcessApi(wait_results=[WAIT_OBJECT_0])
    )
    with pytest.raises(NativeEndpointLaunchError, match="exited"):
        value.prepare()
    assert process.closed == [202, 201, 301]
    assert pipe.closed == [101]


def test_failed_cleanup_is_chained_to_primary_failure():
    value, process, pipe, descriptor, _ = coordinator(
        process=_ProcessApi(in_job=False, fail_close_handles=(301,))
    )
    with pytest.raises(NativeEndpointLaunchError) as caught:
        value.prepare()
    assert caught.value.__cause__ is not None
    assert "close failed: 301" in str(caught.value.__cause__)


def test_pipe_creation_failure_closes_descriptor_and_job_is_never_created():
    value, process, pipe, descriptor, _ = coordinator(
        pipe=_PipeApi(fail_create=True)
    )
    with pytest.raises(RuntimeError, match="pipe create failed"):
        value.prepare()
    assert descriptor.closed
    assert process.calls == []


def test_owner_thread_mismatch_fails_before_native_operations():
    value, process, pipe, descriptor, _ = coordinator()
    pipe.owner_thread_id += 1
    with pytest.raises(NativeEndpointLaunchError, match="owner OS thread"):
        value.prepare()
    assert process.calls == []
    assert pipe.calls == []


def test_close_does_not_release_any_handle_when_child_exit_is_uncertain():
    value, process, pipe, descriptor, _ = coordinator(
        process=_ProcessApi(wait_results=[WAIT_TIMEOUT, WAIT_TIMEOUT], fail_terminate=True)
    )
    prepared = value.prepare()
    with pytest.raises(NativeEndpointLaunchError, match="quarantined"):
        prepared.close()
    assert prepared._quarantined
    assert (prepared.pipe_handle, prepared.thread_handle, prepared.process_handle, prepared.job_handle) == (101, 202, 201, 301)
    assert process.closed == []
    assert pipe.closed == []
    with pytest.raises(NativeEndpointLaunchError, match="quarantined"):
        prepared.close()
    assert process.closed == []


def test_close_retries_only_handles_whose_prior_close_failed():
    value, process, pipe, descriptor, _ = coordinator()
    prepared = value.prepare()
    process.fail_close_handles.add(202)
    with pytest.raises(NativeEndpointLaunchError, match="retry is safe"):
        prepared.close()
    assert prepared._process_exit_confirmed and prepared._retiring
    assert (prepared.pipe_handle, prepared.thread_handle, prepared.process_handle, prepared.job_handle) == (0, 202, 0, 0)
    assert pipe.closed == [101]
    assert process.closed == [202, 201, 301]
    process.fail_close_handles.clear()
    before_waits = [call for call in process.calls if call[0] == "wait"]
    prepared.close()
    after_waits = [call for call in process.calls if call[0] == "wait"]
    assert after_waits == before_waits
    assert process.closed == [202, 201, 301, 202]
    assert prepared._closed
