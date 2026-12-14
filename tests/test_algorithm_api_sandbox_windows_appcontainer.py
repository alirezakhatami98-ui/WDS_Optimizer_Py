import ctypes

import pytest

from wds_optimizer.algorithm_api.sandbox import windows_appcontainer
from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxSetupError,
    SandboxUnavailableError,
)


class FakeApi:
    def __init__(self, *, result=0, sid=None, delete_results=None):
        self.result = result
        self.sid = sid if sid is not None else ctypes.c_void_p(0x1234)
        self.delete_results = list(delete_results or [0])
        self.created = []
        self.deleted = []
        self.freed = []

    def create_profile(self, name, display_name, description):
        self.created.append((name, display_name, description))
        return self.result, self.sid

    def delete_profile(self, name):
        self.deleted.append(name)
        if self.delete_results:
            return self.delete_results.pop(0)
        return 0

    def free_sid(self, sid):
        self.freed.append(sid)


def test_profile_creation_requires_windows_without_test_api(monkeypatch):
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "linux")

    with pytest.raises(SandboxUnavailableError):
        windows_appcontainer.create_run_appcontainer_profile()


def test_create_profile_uses_fresh_name_and_zero_capabilities_contract(monkeypatch):
    api = FakeApi()
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")
    monkeypatch.setattr(windows_appcontainer, "_new_profile_name", lambda: "wdsopt-run-test")

    profile = windows_appcontainer.create_run_appcontainer_profile(_api=api)

    assert profile.name == "wdsopt-run-test"
    assert profile.sid is api.sid
    assert api.created == [
        (
            "wdsopt-run-test",
            "WDS Optimizer algorithm worker",
            "Temporary isolated worker execution",
        )
    ]
    assert api.deleted == []
    assert api.freed == []

    profile.close()

    assert profile.is_closed
    assert api.deleted == ["wdsopt-run-test"]
    assert api.freed == [api.sid]
    with pytest.raises(SandboxSetupError):
        _ = profile.sid


def test_profile_context_manager_cleans_up_on_exit(monkeypatch):
    api = FakeApi()
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with windows_appcontainer.create_run_appcontainer_profile(_api=api) as profile:
        assert not profile.is_closed

    assert profile.is_closed
    assert len(api.deleted) == 1
    assert len(api.freed) == 1


def test_existing_profile_collision_fails_closed_without_reuse(monkeypatch):
    api = FakeApi(result=ctypes.c_int32(0x800700B7).value)
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="refusing to reuse"):
        windows_appcontainer.create_run_appcontainer_profile(_api=api)

    assert api.deleted == []
    assert api.freed == [api.sid]


def test_failed_creation_releases_unexpected_sid_but_does_not_delete(monkeypatch):
    api = FakeApi(result=0x80070005)
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="CreateAppContainerProfile"):
        windows_appcontainer.create_run_appcontainer_profile(_api=api)

    assert api.deleted == []
    assert api.freed == [api.sid]


def test_success_without_sid_attempts_profile_cleanup(monkeypatch):
    api = FakeApi(sid=None)
    api.sid = ctypes.c_void_p()
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="without returning a SID"):
        windows_appcontainer.create_run_appcontainer_profile(_api=api)

    assert len(api.deleted) == 1
    assert api.freed == []


def test_cleanup_failure_can_be_retried_without_double_free(monkeypatch):
    api = FakeApi(delete_results=[0x80070020, 0])
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")
    profile = windows_appcontainer.create_run_appcontainer_profile(_api=api)

    with pytest.raises(SandboxSetupError, match="cleanup failed"):
        profile.close()

    assert not profile.is_closed
    assert len(api.deleted) == 1
    assert api.freed == [api.sid]

    profile.close()

    assert profile.is_closed
    assert len(api.deleted) == 2
    assert api.freed == [api.sid]


@pytest.mark.parametrize(
    ("display_name", "description"),
    [
        ("", "valid"),
        ("x" * 513, "valid"),
        ("valid", "x" * 2049),
    ],
)
def test_profile_metadata_lengths_are_validated(display_name, description):
    api = FakeApi()
    with pytest.raises(ValueError):
        windows_appcontainer.create_run_appcontainer_profile(
            display_name=display_name,
            description=description,
            _api=api,
        )
    assert api.created == []



def test_creation_failure_reports_sid_release_failure(monkeypatch):
    class BrokenFreeApi(FakeApi):
        def free_sid(self, sid):
            raise OSError("FreeSid unavailable")

    api = BrokenFreeApi(result=0x80070005)
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="cleanup was incomplete"):
        windows_appcontainer.create_run_appcontainer_profile(_api=api)


def test_partial_profile_cleanup_failure_is_reported(monkeypatch):
    api = FakeApi(sid=None, delete_results=[0x80070020])
    api.sid = ctypes.c_void_p()
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="cleanup was incomplete"):
        windows_appcontainer.create_run_appcontainer_profile(_api=api)

    assert len(api.deleted) == 1


def test_creation_cleanup_failure_attaches_retryable_sid_owner(monkeypatch):
    class TransientFreeApi(FakeApi):
        def __init__(self):
            super().__init__(result=0x80070005)
            self.fail_free = True

        def free_sid(self, sid):
            if self.fail_free:
                raise OSError("transient FreeSid failure")
            self.freed.append(sid)

    api = TransientFreeApi()
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="cleanup was incomplete") as caught:
        windows_appcontainer.create_run_appcontainer_profile(_api=api)

    recovery = caught.value.recovery_owner
    assert recovery.name == api.created[0][0]
    assert recovery._profile_deleted
    assert not recovery._sid_freed

    api.fail_free = False
    recovery.close()

    assert recovery.is_closed
    assert api.freed == [api.sid]
    assert api.deleted == []


def test_creation_cleanup_failure_attaches_retryable_profile_owner(monkeypatch):
    api = FakeApi(sid=None, delete_results=[0x80070020, 0])
    api.sid = ctypes.c_void_p()
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")

    with pytest.raises(SandboxSetupError, match="cleanup was incomplete") as caught:
        windows_appcontainer.create_run_appcontainer_profile(_api=api)

    recovery = caught.value.recovery_owner
    assert not recovery._profile_deleted
    assert recovery._sid_freed

    recovery.close()

    assert recovery.is_closed
    assert len(api.deleted) == 2
    assert api.freed == []
