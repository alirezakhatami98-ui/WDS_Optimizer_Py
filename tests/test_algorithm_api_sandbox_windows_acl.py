from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_acl import WindowsPathSecuritySnapshot, inspect_trusted_windows_path


class FakeAclApi:
    def __init__(
        self, *, final_path=r"C:\WDS\runtime", attributes=0x10,
        filesystem="NTFS", dacl_present=True, dacl_nonnull=True,
        ace_count=3, acl_bytes=96, dacl_protected=False,
    ):
        self.final_path = final_path
        self.attributes = attributes
        self.filesystem = filesystem
        self.dacl_present = dacl_present
        self.dacl_nonnull = dacl_nonnull
        self.ace_count = ace_count
        self.acl_bytes = acl_bytes
        self.dacl_protected = dacl_protected
        self.closed = []

    def open_path(self, path):
        return ("handle", path)

    def inspect_handle(self, handle):
        return (
            self.final_path, self.attributes, 1234, 5678, self.filesystem,
            self.dacl_present, self.dacl_nonnull, self.ace_count,
            self.acl_bytes, self.dacl_protected,
        )

    def close_handle(self, handle):
        self.closed.append(handle)


def test_inspects_local_ntfs_directory_and_closes_handle(monkeypatch):
    api = FakeAclApi()
    monkeypatch.setattr("wds_optimizer.algorithm_api.sandbox.windows_acl.sys.platform", "win32")
    result = inspect_trusted_windows_path(r"C:\WDS\runtime", expected_directory=True, _api=api)
    assert isinstance(result, WindowsPathSecuritySnapshot)
    assert result.path == r"C:\WDS\runtime"
    assert result.is_directory is True
    assert result.volume_serial_number == 1234
    assert result.file_index == 5678
    assert result.ace_count == 3
    assert result.acl_bytes_in_use == 96
    assert result.dacl_protected is False
    assert len(api.closed) == 1


@pytest.mark.parametrize("path", [
    r"\\server\share\runtime", r"\\?\C:\WDS\runtime",
    r"\\.\PhysicalDrive0", r"C:\", r"relative\runtime",
])
def test_rejects_non_local_or_root_paths(path):
    with pytest.raises(SandboxSetupError):
        inspect_trusted_windows_path(path, _api=FakeAclApi())


def test_rejects_reparse_point():
    api = FakeAclApi(attributes=0x10 | 0x400)
    with pytest.raises(SandboxSetupError, match="Reparse"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)
    assert len(api.closed) == 1


def test_rejects_path_redirection():
    api = FakeAclApi(final_path=r"C:\Other\runtime")
    with pytest.raises(SandboxSetupError, match="resolves differently"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_non_ntfs_filesystem():
    api = FakeAclApi(filesystem="ReFS")
    with pytest.raises(SandboxUnavailableError, match="NTFS"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


@pytest.mark.parametrize(("present", "nonnull"), [(False, False), (True, False)])
def test_rejects_missing_or_null_dacl(present, nonnull):
    api = FakeAclApi(dacl_present=present, dacl_nonnull=nonnull)
    with pytest.raises(SandboxSetupError, match="DACL"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_wrong_object_type():
    api = FakeAclApi(attributes=0x80)
    with pytest.raises(SandboxSetupError, match="directory"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", expected_directory=True, _api=api)


def test_rejects_invalid_acl_metadata():
    api = FakeAclApi(acl_bytes=0)
    with pytest.raises(SandboxSetupError, match="DACL metadata"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_native_backend_fails_closed_off_windows():
    with pytest.raises(SandboxUnavailableError):
        inspect_trusted_windows_path(r"C:\WDS\runtime")
