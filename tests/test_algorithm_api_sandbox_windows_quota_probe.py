from __future__ import annotations

from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import (
    SandboxSetupError,
    SandboxUnavailableError,
)
from wds_optimizer.algorithm_api.sandbox.windows_quota_probe import (
    WindowsVolumeQuotaCapability,
    inspect_created_file_owner_sid,
    inspect_volume_quota_capability,
)


class FakeQuotaProbeApi:
    def __init__(self, *, owner="S-1-5-21-100-200-300-1001", filesystem="NTFS", flags=0x20):
        self.owner = owner
        self.filesystem = filesystem
        self.flags = flags
        self.owner_paths = []
        self.volume_paths = []

    def get_file_owner_sid(self, path):
        self.owner_paths.append(path)
        return self.owner

    def get_volume_information(self, path):
        self.volume_paths.append(path)
        return str(Path(path).anchor), self.filesystem, self.flags


def test_reads_created_file_owner_sid_without_mutation(tmp_path):
    target = tmp_path / "owner-probe.bin"
    target.write_bytes(b"fixed probe")
    api = FakeQuotaProbeApi()

    result = inspect_created_file_owner_sid(target, _api=api)

    assert result == api.owner
    assert api.owner_paths == [str(target)]


@pytest.mark.parametrize("owner", ["", "not-a-sid", "S-1-" + "x" * 200])
def test_rejects_invalid_owner_sid(tmp_path, owner):
    target = tmp_path / "owner-probe.bin"
    target.write_bytes(b"fixed probe")

    with pytest.raises(SandboxSetupError, match="invalid file owner SID"):
        inspect_created_file_owner_sid(target, _api=FakeQuotaProbeApi(owner=owner))


def test_owner_query_requires_existing_absolute_file(tmp_path):
    with pytest.raises(SandboxSetupError, match="existing absolute file"):
        inspect_created_file_owner_sid(tmp_path / "missing.bin", _api=FakeQuotaProbeApi())


def test_reports_ntfs_quota_capability_bit_read_only(tmp_path):
    api = FakeQuotaProbeApi(filesystem="NTFS", flags=0x20 | 0x8)

    result = inspect_volume_quota_capability(tmp_path, _api=api)

    assert result == WindowsVolumeQuotaCapability(
        volume_root=str(tmp_path.anchor),
        filesystem="NTFS",
        supports_quotas=True,
        filesystem_flags=0x28,
    )
    assert api.volume_paths == [str(tmp_path)]


def test_reports_filesystem_without_quota_capability(tmp_path):
    result = inspect_volume_quota_capability(
        tmp_path, _api=FakeQuotaProbeApi(filesystem="ReFS", flags=0x8)
    )

    assert result.filesystem == "ReFS"
    assert result.supports_quotas is False


def test_rejects_invalid_volume_information(tmp_path):
    with pytest.raises(SandboxSetupError, match="invalid filesystem name"):
        inspect_volume_quota_capability(
            tmp_path, _api=FakeQuotaProbeApi(filesystem="", flags=0x20)
        )


def test_native_apis_fail_closed_off_windows_without_injected_api(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_quota_probe.sys.platform", "linux"
    )

    with pytest.raises(SandboxUnavailableError):
        inspect_created_file_owner_sid(tmp_path / "missing.bin")
    with pytest.raises(SandboxUnavailableError):
        inspect_volume_quota_capability(tmp_path)
