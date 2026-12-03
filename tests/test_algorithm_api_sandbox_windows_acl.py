from __future__ import annotations

import ntpath

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxSetupError,
    SandboxUnavailableError,
)
from wds_optimizer.algorithm_api.sandbox.windows_acl import (
    WindowsPathSecuritySnapshot,
    inspect_trusted_windows_path,
)


class FakeAclApi:
    def __init__(
        self,
        *,
        target=r"C:\WDS\runtime",
        redirect=None,
        attributes=0x10,
        reparse_path=None,
        filesystem="NTFS",
        filesystem_flags=0x8,
        volume_by_path=None,
        dacl_present=True,
        dacl_nonnull=True,
        ace_count=3,
        acl_bytes=96,
        dacl_protected=False,
        link_count=1,
    ):
        self.target = ntpath.normcase(target)
        self.redirect = redirect
        self.attributes = attributes
        self.reparse_path = (
            ntpath.normcase(reparse_path) if reparse_path is not None else None
        )
        self.filesystem = filesystem
        self.filesystem_flags = filesystem_flags
        self.volume_by_path = volume_by_path or {}
        self.dacl_present = dacl_present
        self.dacl_nonnull = dacl_nonnull
        self.ace_count = ace_count
        self.acl_bytes = acl_bytes
        self.dacl_protected = dacl_protected
        self.link_count = link_count
        self.closed = []

    def open_path(self, path):
        return path

    def inspect_handle(self, handle):
        normalized = ntpath.normcase(handle)
        is_target = normalized == self.target
        attributes = self.attributes if is_target else 0x10
        if normalized == self.reparse_path:
            attributes |= 0x400
        final_path = self.redirect if is_target and self.redirect else handle
        volume = self.volume_by_path.get(normalized, 1234)
        return (
            final_path,
            attributes,
            volume,
            5678 if is_target else 1000,
            self.filesystem,
            self.filesystem_flags,
            self.link_count if is_target else 1,
            self.dacl_present,
            self.dacl_nonnull,
            self.ace_count,
            self.acl_bytes,
            self.dacl_protected,
        )

    def close_handle(self, handle):
        self.closed.append(handle)


def test_inspects_local_ntfs_directory_and_closes_all_component_handles(monkeypatch):
    api = FakeAclApi()
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl.sys.platform", "win32"
    )

    result = inspect_trusted_windows_path(
        r"C:\WDS\runtime", expected_directory=True, _api=api
    )

    assert isinstance(result, WindowsPathSecuritySnapshot)
    assert result.path == r"C:\WDS\runtime"
    assert result.is_directory is True
    assert result.volume_serial_number == 1234
    assert result.file_index == 5678
    assert result.link_count == 1
    assert result.ace_count == 3
    assert result.acl_bytes_in_use == 96
    assert result.dacl_protected is False
    assert api.closed == ["C:\\", r"C:\WDS", r"C:\WDS\runtime"]


@pytest.mark.parametrize(
    "path",
    [
        r"\\server\share\runtime",
        r"\\?\C:\WDS\runtime",
        r"\\.\PhysicalDrive0",
        "C:\\",
        r"C:\WDS\runtime:stream",
        r"relative\runtime",
    ],
)
def test_rejects_non_local_or_root_paths(path):
    with pytest.raises(SandboxSetupError):
        inspect_trusted_windows_path(path, _api=FakeAclApi())


def test_rejects_reparse_point_on_target():
    api = FakeAclApi(reparse_path=r"C:\WDS\runtime")
    with pytest.raises(SandboxSetupError, match="Reparse-point"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)
    assert len(api.closed) == 3


def test_rejects_reparse_point_in_parent_chain():
    api = FakeAclApi(reparse_path=r"C:\WDS")
    with pytest.raises(SandboxSetupError, match="Reparse-point"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)
    assert api.closed == ["C:\\", r"C:\WDS"]


def test_rejects_path_redirection():
    api = FakeAclApi(redirect=r"C:\Other\runtime")
    with pytest.raises(SandboxSetupError, match="resolves differently"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_non_ntfs_filesystem():
    api = FakeAclApi(filesystem="ReFS")
    with pytest.raises(SandboxUnavailableError, match="NTFS"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_volume_boundary_in_parent_chain():
    api = FakeAclApi(volume_by_path={ntpath.normcase(r"C:\WDS"): 9999})
    with pytest.raises(SandboxSetupError, match="volume boundary"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


@pytest.mark.parametrize(
    ("present", "nonnull"),
    [(False, False), (True, False)],
)
def test_rejects_missing_or_null_dacl(present, nonnull):
    api = FakeAclApi(dacl_present=present, dacl_nonnull=nonnull)
    with pytest.raises(SandboxSetupError, match="DACL"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_volume_without_persistent_acl_support():
    api = FakeAclApi(filesystem_flags=0)
    with pytest.raises(SandboxUnavailableError, match="persistent ACL"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_wrong_object_type():
    api = FakeAclApi(attributes=0x80)
    with pytest.raises(SandboxSetupError, match="directory"):
        inspect_trusted_windows_path(
            r"C:\WDS\runtime", expected_directory=True, _api=api
        )


def test_rejects_invalid_acl_metadata():
    api = FakeAclApi(acl_bytes=0)
    with pytest.raises(SandboxSetupError, match="DACL metadata"):
        inspect_trusted_windows_path(r"C:\WDS\runtime", _api=api)


def test_rejects_file_with_multiple_hard_links():
    api = FakeAclApi(attributes=0x80, link_count=2)
    with pytest.raises(SandboxSetupError, match="hard links"):
        inspect_trusted_windows_path(
            r"C:\WDS\runtime", expected_directory=False, _api=api
        )


def test_native_backend_fails_closed_off_windows(monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl.sys.platform", "linux"
    )
    with pytest.raises(SandboxUnavailableError):
        inspect_trusted_windows_path(r"C:\WDS\runtime")
    with pytest.raises(SandboxUnavailableError):
        inspect_trusted_windows_path(r"C:\WDS\runtime")
