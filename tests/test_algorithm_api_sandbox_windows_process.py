from dataclasses import replace
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.config import SandboxConfig, SandboxLimits
from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox import windows_process
from wds_optimizer.algorithm_api.sandbox.windows_process import (
    _SE_GROUP_ENABLED,
    _SID_AND_ATTRIBUTES,
    _issue_resume_authorization,
)
from wds_optimizer.algorithm_api.sandbox.windows_appcontainer import WindowsAppContainerProfile


@pytest.fixture(autouse=True)
def provide_fake_windows_system_root(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\\Windows")


class FakeProfileApi:
    def create_profile(self, name, display_name, description):
        raise AssertionError("profile creation is not part of this test")

    def delete_profile(self, name):
        return 0

    def free_sid(self, sid):
        return None


def make_profile():
    import ctypes
    return WindowsAppContainerProfile(
        name="wdsopt-run-test", _sid=ctypes.c_void_p(0x1234), _api=FakeProfileApi()
    )


def authorize_test_worker(worker):
    # Synthetic test evidence only; this does not verify native security gates.
    return _issue_resume_authorization(
        worker,
        evidence_references=("test-only://synthetic-gate-evidence",),
        verifier_version="test-only",
    )


class FakeApi:
    def __init__(self, *, suspend_count=1, fail_at=None):
        self.events = []
        self.suspend_count = suspend_count
        self.fail_at = fail_at
        self.wait_completed = True
        self.exit_code = 0
        self.terminate_completes = True

    def _event(self, name):
        self.events.append(name)
        if self.fail_at == name:
            raise OSError(f"{name} failed")

    def create_job(self):
        self._event("create_job")
        return "job"

    def configure_job(self, job, limits):
        assert job == "job"
        self._event("configure_job")

    def verify_job(self, job, limits):
        assert job == "job"
        self._event("verify_job")

    def create_suspended_process(self, executable, command_line, sid, cwd, environment, capability_sids=(), inherited_handles=()):
        assert sid is not None
        assert Path(executable).is_absolute()
        assert Path(cwd).is_absolute()
        if "PYTHONNOUSERSITE" in environment:
            assert " -I -S " in f" {command_line} "
        else:
            assert "-NoProfile" in command_line
        self.capability_sids = tuple(capability_sids)
        self.inherited_handles = tuple(inherited_handles)
        self.command_line = command_line
        self._event("create_suspended_process")
        return "process", "thread", 4321

    def assign_process(self, job, process):
        assert (job, process) == ("job", "process")
        self._event("assign_process")

    def resume_thread(self, thread):
        assert thread == "thread"
        self._event("resume_thread")
        return self.suspend_count

    def wait_process(self, process, timeout_ms):
        assert process == "process"
        self.events.append(f"wait:{timeout_ms}")
        return self.wait_completed

    def get_exit_code(self, process):
        assert process == "process"
        self.events.append("get_exit_code")
        return self.exit_code

    def terminate_job(self, job):
        assert job == "job"
        self._event("terminate_job")
        if self.terminate_completes:
            self.wait_completed = True

    def terminate_process(self, process):
        assert process == "process"
        self._event("terminate_process")

    def close_handle(self, handle):
        self.events.append(f"close:{handle}")


def make_config(tmp_path):
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"test executable placeholder")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    limits = SandboxLimits(
        wall_clock_timeout_seconds=60,
        cpu_time_seconds=30,
        cpu_quota_us=50000,
        cpu_period_us=100000,
        memory_bytes=256 * 1024 * 1024,
        max_processes=1,
        max_frame_bytes=1024 * 1024,
        max_stderr_bytes=64 * 1024,
        workspace_bytes=10 * 1024 * 1024,
    )
    return SandboxConfig(
        limits=limits,
        worker_entrypoint=executable,
        runtime_paths=(tmp_path,),
        workspace_root=workspace,
    )


@pytest.mark.parametrize(
    "handles",
    [
        (1,),
        (1, 2, 3),
        (1, 1),
        (0, 2),
        (-1, 2),
        (True, 2),
        ("1", 2),
    ],
)
def test_inherited_handle_allowlist_rejects_invalid_shapes(handles):
    with pytest.raises(ValueError):
        windows_process._validate_inherited_handle_list(handles)


def test_inherited_handle_allowlist_accepts_exactly_two_distinct_native_handles():
    assert windows_process._validate_inherited_handle_list((0x100, 0x200)) == (
        0x100,
        0x200,
    )


def test_capability_sid_and_attributes_native_layout():
    import ctypes

    assert _SE_GROUP_ENABLED == 0x00000004
    assert _SID_AND_ATTRIBUTES.Sid.offset == 0
    assert _SID_AND_ATTRIBUTES.Attributes.offset == ctypes.sizeof(ctypes.c_void_p)
    expected_size = ctypes.sizeof(ctypes.c_void_p) + ctypes.sizeof(ctypes.c_uint32)
    alignment = ctypes.alignment(_SID_AND_ATTRIBUTES)
    expected_size = (expected_size + alignment - 1) // alignment * alignment
    assert ctypes.sizeof(_SID_AND_ATTRIBUTES) == expected_size


def test_worker_is_created_suspended_and_assigned_before_return(tmp_path):
    api = FakeApi()
    config = make_config(tmp_path)

    worker = windows_process.create_suspended_windows_worker(
        config, make_profile(), arguments=("-I", "worker.py"), _api=api
    )

    assert worker.process_id == 4321
    assert worker.is_resumed is False
    assert api.capability_sids == ()
    assert api.events == [
        "create_job",
        "configure_job",
        "verify_job",
        "create_suspended_process",
        "assign_process",
        "verify_job",
    ]
    assert "resume_thread" not in api.events



class FakePipeEndpoints:
    inherited_handles = (0x101, 0x202)
    run_id = "b9c9b9d1-1b4e-4e50-9a9c-9a9d8e18b7e4"

    def __init__(self):
        self.child_closed = False
        self.closed = False
        self.host_to_worker = object()
        self.worker_to_host = object()

    def close_child_handles(self):
        self.child_closed = True

    def close(self):
        self.closed = True


def test_worker_creation_passes_exact_pipe_allowlist_and_closes_child_copies(tmp_path):
    api = FakeApi()
    pipes = FakePipeEndpoints()
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path),
        make_profile(),
        ipc_endpoints=pipes,
        _api=api,
    )

    assert api.inherited_handles == (0x101, 0x202)
    assert pipes.child_closed is True
    assert pipes.closed is False
    assert worker.pipe_endpoints is pipes
    assert "--ipc-self-check" in api.command_line
    assert "257" in api.command_line and "514" in api.command_line
    assert pipes.run_id in api.command_line


def test_resume_requires_matching_one_time_run_authorization(tmp_path):
    api = FakeApi()
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )

    with pytest.raises(SandboxSetupError, match="authorization is required"):
        worker.resume()
    assert "resume_thread" not in api.events

    authorization = authorize_test_worker(worker)
    worker.resume(authorization)

    assert worker.is_resumed is True
    assert api.events[-1] == "resume_thread"
    with pytest.raises(SandboxSetupError, match="already been resumed"):
        worker.resume(authorization)


def test_resume_authorization_cannot_be_replayed_for_another_worker(tmp_path):
    first_root, second_root = tmp_path / "first", tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first_api, second_api = FakeApi(), FakeApi()
    first = windows_process.create_suspended_windows_worker(
        make_config(first_root), make_profile(), _api=first_api
    )
    second = windows_process.create_suspended_windows_worker(
        make_config(second_root), make_profile(), _api=second_api
    )
    authorization = authorize_test_worker(first)

    with pytest.raises(SandboxSetupError, match="does not match"):
        second.resume(authorization)

    # Copying/tampering with the frozen value cannot preserve issuance identity,
    # even if the copied fields are rewritten to match the second Worker.
    copied = replace(
        authorization,
        run_id=second.run_id,
        process_id=second.process_id,
        appcontainer_name=second.profile.name,
        workspace_root=second.workspace_root,
    )
    with pytest.raises(SandboxSetupError, match="not issued"):
        second.resume(copied)

    assert "resume_thread" not in second_api.events
    assert second.is_resumed is False


def test_resume_authorization_is_consumed_even_if_native_resume_fails(tmp_path):
    api = FakeApi(fail_at="resume_thread")
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    authorization = authorize_test_worker(worker)

    with pytest.raises(OSError, match="resume_thread failed"):
        worker.resume(authorization)

    assert worker.is_resumed is False
    with pytest.raises(SandboxSetupError, match="consumed"):
        worker.resume(authorization)


def test_unexpected_suspend_count_terminates_instead_of_continuing(tmp_path):
    api = FakeApi(suspend_count=0)
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )

    with pytest.raises(SandboxSetupError, match="was terminated"):
        worker.resume(authorize_test_worker(worker))

    assert api.events[-1] == "terminate_job"
    assert worker.is_resumed is False


def test_close_terminates_job_and_closes_all_owned_handles(tmp_path):
    api = FakeApi()
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )

    worker.close()
    worker.close()

    assert worker.is_closed
    assert api.events[-4:] == [
        "get_exit_code", "close:thread", "close:process", "close:job"
    ]


def test_worker_setup_failure_before_process_creation_closes_job(tmp_path):
    api = FakeApi(fail_at="configure_job")

    with pytest.raises(SandboxSetupError, match="Unable to create"):
        windows_process.create_suspended_windows_worker(
            make_config(tmp_path), make_profile(), _api=api
        )

    assert "create_suspended_process" not in api.events
    assert api.events[-1:] == ["close:job"]


def test_assignment_failure_terminates_and_closes_suspended_worker(tmp_path):
    api = FakeApi(fail_at="assign_process")

    with pytest.raises(SandboxSetupError, match="Unable to create"):
        windows_process.create_suspended_windows_worker(
            make_config(tmp_path), make_profile(), _api=api
        )

    assert api.events[-5:] == [
        "wait:0", "get_exit_code", "close:thread", "close:process", "close:job"
    ]


def test_partial_owner_without_process_handle_retains_uncertain_native_handles():
    api = FakeApi()
    owner = windows_process.WindowsPartialProcessOwner(
        api=api, thread_handle='thread', job_handle='job',
        process_creation_uncertain=True,
    )
    with pytest.raises(SandboxSetupError, match='without a process HANDLE'):
        owner.close(timeout_ms=10)
    assert owner.is_closed is False
    assert owner.retained_handles == ('thread', 'job')
    assert not any(event.startswith('close:') for event in api.events)

def test_assignment_failure_retains_handles_when_exit_cannot_be_confirmed(tmp_path):
    api = FakeApi(fail_at="assign_process")
    api.wait_completed = False
    api.terminate_completes = False

    with pytest.raises(SandboxSetupError, match="exit is not confirmed") as captured:
        windows_process.create_suspended_windows_worker(
            make_config(tmp_path), make_profile(), _api=api
        )

    owner = captured.value.recovery_owner
    assert isinstance(owner, windows_process.WindowsPartialProcessOwner)
    assert owner.is_closed is False
    assert owner.retained_handles == ("thread", "process", "job")
    assert not any(event.startswith("close:") for event in api.events)

    api.wait_completed = True
    owner.close(timeout_ms=100)
    owner.close(timeout_ms=100)

    assert owner.is_closed is True
    assert owner.retained_handles == ()
    assert api.events[-5:] == [
        "wait:0", "get_exit_code", "close:thread", "close:process", "close:job"
    ]


def test_worker_requires_existing_workspace_and_executable(tmp_path):
    config = make_config(tmp_path)
    config.worker_entrypoint.unlink()
    api = FakeApi()

    with pytest.raises(SandboxSetupError, match="executable does not exist"):
        windows_process.create_suspended_windows_worker(config, make_profile(), _api=api)

    assert api.events == []


def test_worker_rejects_closed_appcontainer_profile(tmp_path):
    profile = make_profile()
    profile.close()
    api = FakeApi()

    with pytest.raises(SandboxSetupError, match="open, owned"):
        windows_process.create_suspended_windows_worker(make_config(tmp_path), profile, _api=api)

    assert api.events == []


def test_non_windows_backend_fails_closed_without_test_api(tmp_path, monkeypatch):
    monkeypatch.setattr(windows_process.sys, "platform", "linux")

    with pytest.raises(SandboxUnavailableError):
        windows_process.create_suspended_windows_worker(
            make_config(tmp_path), make_profile()
        )


def test_worker_environment_rejects_unapproved_variables_before_launch(tmp_path):
    api = FakeApi()
    with pytest.raises(ValueError, match="outside the explicit allowlist"):
        windows_process.create_suspended_windows_worker(
            make_config(tmp_path),
            make_profile(),
            environment={
                "SystemRoot": "C:\\Windows",
                "WINDIR": "C:\\Windows",
                "PATH": "C:\\Python",
                "TEMP": str(tmp_path / "workspace"),
                "TMP": str(tmp_path / "workspace"),
                "SECRET_TOKEN": "must-not-pass",
            },
            _api=api,
        )
    assert api.events == []


def test_environment_block_rejects_invalid_keys_and_nul_values():
    with pytest.raises(ValueError):
        windows_process._environment_block({"BAD=KEY": "value"})
    with pytest.raises(ValueError):
        windows_process._environment_block({"SAFE": "bad\x00value"})


def test_default_environment_does_not_copy_user_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "must-not-leak")
    workspace = str(tmp_path / "workspace")
    env = windows_process._default_worker_environment(
        make_config(tmp_path), local_app_data=workspace
    )

    assert "SECRET_TOKEN" not in env
    assert env["LOCALAPPDATA"] == workspace
    assert env["PYTHONNOUSERSITE"] == "1"
    assert env["TEMP"] == workspace



def test_wait_for_exit_returns_exit_code_only_after_process_signals(tmp_path):
    api = FakeApi()
    api.exit_code = 23
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    with pytest.raises(SandboxSetupError, match="still suspended"):
        worker.wait_for_exit(100)

    worker.resume(authorize_test_worker(worker))
    assert worker.wait_for_exit(1000) == 23
    assert api.events[-2:] == ["wait:1000", "get_exit_code"]


def test_wait_for_exit_reports_timeout_without_reading_exit_code(tmp_path):
    api = FakeApi()
    api.wait_completed = False
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    worker.resume(authorize_test_worker(worker))

    assert worker.wait_for_exit(25) is None
    assert api.events[-1] == "wait:25"


@pytest.mark.parametrize("timeout", [-1, 0x1_0000_0000, True, 1.5])
def test_wait_for_exit_rejects_invalid_timeout(tmp_path, timeout):
    api = FakeApi()
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    worker.resume(authorize_test_worker(worker))

    with pytest.raises(ValueError, match="timeout_ms"):
        worker.wait_for_exit(timeout)


def test_wait_for_exit_rejects_closed_worker(tmp_path):
    api = FakeApi()
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    worker.close()

    with pytest.raises(SandboxSetupError, match="closed"):
        worker.wait_for_exit(10)


def test_terminate_and_wait_proves_process_exit_before_cleanup(tmp_path):
    api = FakeApi()
    api.wait_completed = False
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    worker.resume(authorize_test_worker(worker))

    assert worker.terminate_and_wait(5000) == 0
    assert api.events[-4:] == [
        "wait:0", "terminate_job", "wait:5000", "get_exit_code"
    ]


def test_terminate_and_wait_fails_if_job_termination_does_not_stop_process(tmp_path):
    api = FakeApi()
    api.wait_completed = False
    api.terminate_completes = False
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    worker.resume(authorize_test_worker(worker))

    with pytest.raises(SandboxSetupError, match="did not exit"):
        worker.terminate_and_wait(25)

def test_fixed_code_probe_is_created_suspended_and_job_verified_before_return(tmp_path):
    executable = tmp_path / "powershell.exe"
    executable.write_bytes(b"fixed probe executable placeholder")
    working_directory = tmp_path / "system-root"
    working_directory.mkdir()
    limits = SandboxLimits(
        wall_clock_timeout_seconds=20,
        cpu_time_seconds=15,
        cpu_quota_us=100_000,
        cpu_period_us=100_000,
        memory_bytes=512 * 1024 * 1024,
        max_processes=1,
        max_frame_bytes=4096,
        max_stderr_bytes=4096,
        workspace_bytes=1024 * 1024,
    )
    environment = {
        "LOCALAPPDATA": str(tmp_path / "local"),
        "SystemRoot": str(working_directory),
        "WINDIR": str(working_directory),
        "PATH": str(tmp_path),
        "TEMP": str(tmp_path / "temp"),
        "TMP": str(tmp_path / "tmp"),
    }
    api = FakeApi()

    worker = windows_process._create_suspended_windows_fixed_code_probe(
        executable,
        ("-NoProfile", "-NonInteractive", "-Command", "fixed trusted script"),
        working_directory,
        make_profile(),
        limits,
        environment,
        capability_sids=("S-1-15-3-1024-1-2-3-4-5-6-7-8",),
        _api=api,
    )

    assert worker.process_id == 4321
    assert worker.is_resumed is False
    assert api.capability_sids == ("S-1-15-3-1024-1-2-3-4-5-6-7-8",)
    assert api.events == [
        "create_job",
        "configure_job",
        "verify_job",
        "create_suspended_process",
        "assign_process",
        "verify_job",
    ]


def test_fixed_code_probe_rejects_non_capability_sid_before_launch(tmp_path):
    executable = tmp_path / "powershell.exe"
    executable.write_bytes(b"fixed probe executable placeholder")
    working_directory = tmp_path / "system-root"
    working_directory.mkdir()
    limits = SandboxLimits(
        wall_clock_timeout_seconds=20,
        cpu_time_seconds=15,
        cpu_quota_us=100_000,
        cpu_period_us=100_000,
        memory_bytes=512 * 1024 * 1024,
        max_processes=1,
        max_frame_bytes=4096,
        max_stderr_bytes=4096,
        workspace_bytes=1024 * 1024,
    )
    environment = {
        "LOCALAPPDATA": str(tmp_path / "local"),
        "SystemRoot": str(working_directory),
        "WINDIR": str(working_directory),
        "PATH": str(tmp_path),
        "TEMP": str(tmp_path / "temp"),
        "TMP": str(tmp_path / "tmp"),
    }
    api = FakeApi()
    with pytest.raises(ValueError, match="Invalid fixed-code probe capability SID"):
        windows_process._create_suspended_windows_fixed_code_probe(
            executable,
            ("-NoProfile", "-Command", "fixed trusted script"),
            working_directory,
            make_profile(),
            limits,
            environment,
            capability_sids=("S-1-5-32-545",),
            _api=api,
        )
    assert api.events == []


def test_fixed_code_probe_rejects_unapproved_environment_before_launch(tmp_path):
    executable = tmp_path / "powershell.exe"
    executable.write_bytes(b"fixed probe executable placeholder")
    working_directory = tmp_path / "system-root"
    working_directory.mkdir()
    limits = SandboxLimits(
        wall_clock_timeout_seconds=20,
        cpu_time_seconds=15,
        cpu_quota_us=100_000,
        cpu_period_us=100_000,
        memory_bytes=512 * 1024 * 1024,
        max_processes=1,
        max_frame_bytes=4096,
        max_stderr_bytes=4096,
        workspace_bytes=1024 * 1024,
    )
    environment = {
        "LOCALAPPDATA": str(tmp_path / "local"),
        "SystemRoot": str(working_directory),
        "WINDIR": str(working_directory),
        "PATH": str(tmp_path),
        "TEMP": str(tmp_path / "temp"),
        "TMP": str(tmp_path / "tmp"),
        "SECRET_TOKEN": "must-not-pass",
    }
    api = FakeApi()

    with pytest.raises(ValueError, match="outside the allowlist"):
        windows_process._create_suspended_windows_fixed_code_probe(
            executable,
            ("-NoProfile", "-Command", "fixed trusted script"),
            working_directory,
            make_profile(),
            limits,
            environment,
            _api=api,
        )
    assert api.events == []



def test_close_retains_handles_when_process_exit_cannot_be_confirmed(tmp_path):
    api = FakeApi()
    api.wait_completed = False
    api.terminate_completes = False
    worker = windows_process.create_suspended_windows_worker(
        make_config(tmp_path), make_profile(), _api=api
    )
    worker.resume(authorize_test_worker(worker))

    with pytest.raises(SandboxSetupError, match="did not exit"):
        worker.close(timeout_ms=25)

    assert worker.is_closed is False
    assert "close:process" not in api.events
    assert "close:job" not in api.events



def test_partial_process_recovery_registry_retains_and_retries_until_owner_closes(tmp_path):
    api = FakeApi(fail_at="assign_process")
    api.wait_completed = False
    api.terminate_completes = False
    with pytest.raises(SandboxSetupError) as captured:
        windows_process.create_suspended_windows_worker(
            make_config(tmp_path), make_profile(), _api=api
        )
    owner = captured.value.recovery_owner
    registry = windows_process.WindowsPartialProcessRecoveryRegistry()

    registry.retain(owner)
    registry.retain(owner)
    assert registry.retained_owners == (owner,)

    with pytest.raises(SandboxSetupError, match="remain retained"):
        registry.close_all(timeout_ms=10)
    assert registry.retained_owners == (owner,)
    assert owner.is_closed is False

    api.wait_completed = True
    registry.close_all(timeout_ms=10)
    registry.close_all(timeout_ms=10)
    assert registry.retained_owners == ()
    assert owner.is_closed is True


def test_partial_process_recovery_registry_rejects_unrelated_owner():
    registry = windows_process.WindowsPartialProcessRecoveryRegistry()
    with pytest.raises(TypeError, match="WindowsPartialProcessOwner"):
        registry.retain(object())
