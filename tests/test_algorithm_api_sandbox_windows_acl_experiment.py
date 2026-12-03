from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxSetupError,
    SandboxUnavailableError,
)
from wds_optimizer.algorithm_api.sandbox.windows_acl_experiment import (
    _CONTAINER_INHERIT_ACE,
    _OBJECT_INHERIT_ACE,
    _WORKSPACE_ACCESS_MASK,
    _RUNTIME_READ_EXECUTE_ACCESS_MASK,
    _PROTECTED_DENY_ACCESS_MASK,
    _WORKSPACE_INHERITANCE,
    _apply_experimental_workspace_grant,
    _apply_experimental_runtime_read_execute_grant,
    _apply_experimental_workspace_deny,
)


class FakeAclTransactionApi:
    def __init__(self):
        self.dacls = {
            r"C:\probe\run-a": b"original-a",
            r"C:\probe\run-b": b"original-b",
        }
        self.identities = {
            r"C:\probe\run-a": "volume-a:file-a",
            r"C:\probe\run-b": "volume-a:file-b",
        }
        self.closed = []
        self.released = []
        self.grants = []
        self.locked = set()
        self.external_edit = False
        self.fail_lock = False
        self.fail_add = False
        self.fail_read_after_set = False
        self.fail_next_read = False

    def open_directory(self, path):
        if path not in self.dacls:
            raise SandboxSetupError("unknown fake directory")
        return type("Opened", (), {"handle": path, "identity": self.identities[path]})()

    def acquire_lock(self, identity):
        if self.fail_lock:
            raise SandboxSetupError("simulated mutex failure")
        if identity in self.locked:
            raise SandboxSetupError("simulated lock contention")
        self.locked.add(identity)
        return identity

    def read_dacl(self, handle):
        if self.fail_next_read:
            self.fail_next_read = False
            raise SandboxSetupError("simulated transient DACL read failure")
        return self.dacls[handle]

    def add_workspace_grant(
        self, handle, sid, original_dacl,
        access_mask=_WORKSPACE_ACCESS_MASK, access_mode=1,
    ):
        assert self.dacls[handle] == original_dacl
        if self.fail_add:
            raise SandboxSetupError("simulated SetEntriesInAcl failure")
        grant = f"|grant:{sid}:{access_mask}:{_WORKSPACE_INHERITANCE}:{access_mode}".encode()
        self.grants.append((handle, sid, access_mask, _WORKSPACE_INHERITANCE, access_mode))
        self.dacls[handle] = original_dacl + grant
        return self.dacls[handle]

    def set_dacl(self, handle, dacl):
        self.dacls[handle] = dacl
        if self.fail_read_after_set:
            self.fail_read_after_set = False
            self.fail_next_read = True

    def release_lock(self, lock):
        self.locked.remove(lock)
        self.released.append(lock)

    def close_handle(self, handle):
        self.closed.append(handle)


def test_grant_restores_exact_original_dacl_and_is_idempotent(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    grant = _apply_experimental_workspace_grant(
        r"C:\probe\run-a", "package-sid-a", _api=api
    )

    assert api.dacls[r"C:\probe\run-a"] == grant.installed_dacl
    assert grant.original_dacl == b"original-a"
    assert api.grants == [
        (r"C:\probe\run-a", "package-sid-a", _WORKSPACE_ACCESS_MASK, _WORKSPACE_INHERITANCE, 1)
    ]
    assert _OBJECT_INHERIT_ACE & _WORKSPACE_INHERITANCE
    assert _CONTAINER_INHERIT_ACE & _WORKSPACE_INHERITANCE
    assert not (_WORKSPACE_ACCESS_MASK & 0x00040000)  # WRITE_DAC
    assert not (_WORKSPACE_ACCESS_MASK & 0x00080000)  # WRITE_OWNER

    grant.close()
    grant.close()

    assert api.dacls[r"C:\probe\run-a"] == b"original-a"
    assert grant.is_closed
    assert api.released == ["volume-a:file-a"]
    assert api.closed == [r"C:\probe\run-a"]


def test_acl_grant_must_be_closed_by_the_mutex_owner_thread(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    grant = _apply_experimental_workspace_grant(
        r"C:\\probe\\run-a", "package-sid-a", _api=api
    )
    errors = []

    def close_from_other_thread():
        try:
            grant.close()
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=close_from_other_thread)
    thread.start()
    thread.join()

    assert len(errors) == 1
    assert isinstance(errors[0], SandboxSetupError)
    assert "thread that acquired" in str(errors[0])
    assert not grant.is_closed
    assert not api.released
    grant.close()
    assert grant.is_closed


def test_cleanup_refuses_to_overwrite_an_intervening_acl_change(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    grant = _apply_experimental_workspace_grant(
        r"C:\probe\run-a", "package-sid-a", _api=api
    )
    api.dacls[r"C:\probe\run-a"] += b"|external-change"

    with pytest.raises(SandboxSetupError, match="refusing to overwrite"):
        grant.close()

    assert api.dacls[r"C:\probe\run-a"].endswith(b"|external-change")
    assert not grant.is_closed
    assert not api.released

    # Once the external change is reconciled, exact cleanup can be retried.
    api.dacls[r"C:\probe\run-a"] = grant.installed_dacl
    grant.close()
    assert api.dacls[r"C:\probe\run-a"] == grant.original_dacl


def test_cleanup_can_retry_after_dacl_was_restored_but_readback_failed(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    grant = _apply_experimental_workspace_grant(
        r"C:\probe\run-a", "package-sid-a", _api=api
    )
    api.fail_read_after_set = True

    with pytest.raises(SandboxSetupError, match="transient DACL read failure"):
        grant.close()

    assert api.dacls[r"C:\probe\run-a"] == grant.original_dacl
    assert not grant.is_closed
    grant.close()
    assert grant.is_closed
    assert api.dacls[r"C:\probe\run-a"] == grant.original_dacl


def test_overlapping_run_grants_have_independent_dacls_and_cleanup(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    first = _apply_experimental_workspace_grant(
        r"C:\probe\run-a", "package-sid-a", _api=api
    )
    second = _apply_experimental_workspace_grant(
        r"C:\probe\run-b", "package-sid-b", _api=api
    )

    first.close()
    assert api.dacls[r"C:\probe\run-a"] == b"original-a"
    assert api.dacls[r"C:\probe\run-b"] == second.installed_dacl
    assert not second.is_closed

    second.close()
    assert api.dacls[r"C:\probe\run-b"] == b"original-b"


def test_lock_failure_closes_target_handle_without_changing_dacl(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    api.fail_lock = True

    with pytest.raises(SandboxSetupError, match="mutex failure"):
        _apply_experimental_workspace_grant(
            r"C:\probe\run-a", "package-sid-a", _api=api
        )

    assert api.dacls[r"C:\probe\run-a"] == b"original-a"
    assert api.closed == [r"C:\probe\run-a"]


def test_acl_update_failure_leaves_original_dacl_and_closes_resources(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    api.fail_add = True

    with pytest.raises(SandboxSetupError, match="SetEntriesInAcl failure"):
        _apply_experimental_workspace_grant(
            r"C:\probe\run-a", "package-sid-a", _api=api
        )

    assert api.dacls[r"C:\probe\run-a"] == b"original-a"
    assert api.released == ["volume-a:file-a"]
    assert api.closed == [r"C:\probe\run-a"]


@pytest.mark.parametrize(
    "path",
    [
        r"\\server\share\workspace",
        r"\\?\C:\workspace",
        "C:\\\\",
        r"relative\workspace",
        r"C:\workspace:stream",
    ],
)
def test_rejects_unsafe_workspace_paths_before_open(path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    with pytest.raises(SandboxSetupError):
        _apply_experimental_workspace_grant(path, "package-sid", _api=api)
    assert not api.closed


def test_rejects_missing_sid_before_open(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    with pytest.raises(ValueError, match="SID"):
        _apply_experimental_workspace_grant(r"C:\probe\run-a", None, _api=api)
    assert not api.closed


def test_native_acl_transaction_fails_closed_off_windows(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "linux",
    )
    with pytest.raises(SandboxUnavailableError):
        _apply_experimental_workspace_grant(r"C:\probe\run-a", "package-sid")


@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("WDS_RUN_WINDOWS_ACL_NATIVE_TESTS") != "1",
    reason="Opt-in native NTFS ACL mutation test; set WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1",
)
def test_native_acl_transaction_adds_and_restores_workspace_dacl(tmp_path):
    from wds_optimizer.algorithm_api.sandbox.windows_acl_experiment import (
        _CtypesAclTransactionApi,
    )
    from wds_optimizer.algorithm_api.sandbox.windows_appcontainer import (
        create_run_appcontainer_profile,
    )

    api = _CtypesAclTransactionApi()
    profile = create_run_appcontainer_profile()
    grant = None
    try:
        path = str(tmp_path / "wdsopt-acl-probe")
        Path(path).mkdir()
        opened = api.open_directory(path)
        try:
            original = api.read_dacl(opened.handle)
        finally:
            api.close_handle(opened.handle)

        grant = _apply_experimental_workspace_grant(path, profile.sid)
        assert grant.original_dacl == original
        assert grant.installed_dacl != original
        assert api.read_dacl(grant._opened.handle) == grant.installed_dacl
        grant.close()
        grant = None

        reopened = api.open_directory(path)
        try:
            assert api.read_dacl(reopened.handle) == original
        finally:
            api.close_handle(reopened.handle)
    finally:
        if grant is not None:
            grant.close()
        profile.close()





@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("WDS_RUN_WINDOWS_ACL_NATIVE_TESTS") != "1",
    reason="Opt-in native NTFS AppContainer deny-ACE test; set WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1",
)
def test_native_acl_transaction_adds_and_restores_appcontainer_deny_dacl(tmp_path):
    from wds_optimizer.algorithm_api.sandbox.windows_acl_experiment import (
        _CtypesAclTransactionApi,
    )
    from wds_optimizer.algorithm_api.sandbox.windows_appcontainer import (
        create_run_appcontainer_profile,
    )

    api = _CtypesAclTransactionApi()
    profile = create_run_appcontainer_profile()
    grant = None
    try:
        path = str(tmp_path / "wdsopt-protected-deny-probe")
        Path(path).mkdir()
        opened = api.open_directory(path)
        try:
            original = api.read_dacl(opened.handle)
        finally:
            api.close_handle(opened.handle)

        grant = _apply_experimental_workspace_deny(path, profile.sid)
        assert grant.original_dacl == original
        assert grant.installed_dacl != original
        grant.close()
        grant = None

        reopened = api.open_directory(path)
        try:
            assert api.read_dacl(reopened.handle) == original
        finally:
            api.close_handle(reopened.handle)
    finally:
        if grant is not None:
            grant.close()
        profile.close()

@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("WDS_RUN_WINDOWS_ACL_NATIVE_TESTS") != "1",
    reason="Opt-in native NTFS runtime ACL mutation test; set WDS_RUN_WINDOWS_ACL_NATIVE_TESTS=1",
)
def test_native_acl_transaction_adds_and_restores_runtime_read_execute_dacl(tmp_path):
    from wds_optimizer.algorithm_api.sandbox.windows_acl_experiment import (
        _CtypesAclTransactionApi,
    )
    from wds_optimizer.algorithm_api.sandbox.windows_appcontainer import (
        create_run_appcontainer_profile,
    )

    api = _CtypesAclTransactionApi()
    profile = create_run_appcontainer_profile()
    grant = None
    try:
        path = str(tmp_path / "wdsopt-runtime-acl-probe")
        Path(path).mkdir()
        opened = api.open_directory(path)
        try:
            original = api.read_dacl(opened.handle)
        finally:
            api.close_handle(opened.handle)

        grant = _apply_experimental_runtime_read_execute_grant(path, profile.sid)
        assert grant.original_dacl == original
        assert grant.installed_dacl != original
        grant.close()
        grant = None

        reopened = api.open_directory(path)
        try:
            assert api.read_dacl(reopened.handle) == original
        finally:
            api.close_handle(reopened.handle)
    finally:
        if grant is not None:
            grant.close()
        profile.close()



def test_protected_path_deny_uses_explicit_deny_ace_and_restores_exact_dacl(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    grant = _apply_experimental_workspace_deny(
        r"C:\\probe\\run-a", "package-sid-probe", _api=api
    )

    assert api.grants == [
        (
            r"C:\\probe\\run-a",
            "package-sid-probe",
            _PROTECTED_DENY_ACCESS_MASK,
            _WORKSPACE_INHERITANCE,
            3,
        )
    ]
    grant.close()
    assert api.dacls[r"C:\\probe\\run-a"] == b"original-a"

def test_runtime_grant_is_read_execute_only_and_restores_exact_dacl(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_experiment.sys.platform",
        "win32",
    )
    api = FakeAclTransactionApi()
    grant = _apply_experimental_runtime_read_execute_grant(
        r"C:\probe\run-a", "package-sid-runtime", _api=api
    )

    assert api.grants == [
        (
            r"C:\probe\run-a",
            "package-sid-runtime",
            _RUNTIME_READ_EXECUTE_ACCESS_MASK,
            _WORKSPACE_INHERITANCE,
            1,
        )
    ]
    assert _RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00000001  # FILE_READ_DATA
    assert _RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00000020  # FILE_TRAVERSE
    assert not (_RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00000002)  # FILE_WRITE_DATA
    assert not (_RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00000004)  # FILE_APPEND_DATA
    assert not (_RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00010000)  # DELETE
    assert not (_RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00040000)  # WRITE_DAC
    assert not (_RUNTIME_READ_EXECUTE_ACCESS_MASK & 0x00080000)  # WRITE_OWNER

    grant.close()
    assert api.dacls[r"C:\probe\run-a"] == b"original-a"
    assert grant.is_closed
