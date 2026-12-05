from __future__ import annotations

import json
import os
import struct
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_acl_probe import (
    _ACCESS_ALLOWED_ACE_TYPE,
    _ACCESS_DENIED_ACE_TYPE,
    _FILE_GENERIC_READ_EXECUTE,
    _OWNER_RIGHTS_DENY_MASK,
    _WindowsAclNative,
    _build_powershell_script,
    _encode_access_ace,
    _parse_acl_aces,
    _win32_error_from_hresult,
    run_native_runtime_acl_probe,
)


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_ACL_PROBE_TESTS") != "1",
    reason=(
        "Opt-in native disposable-fixture AppContainer ACL probe; "
        "set WDS_RUN_WINDOWS_ACL_PROBE_TESTS=1"
    ),
)
def test_native_appcontainer_runtime_read_execute_acl_probe(tmp_path):
    result = run_native_runtime_acl_probe(tmp_path)
    print("P2.30 Stage A2 native runtime ACL observations:")
    print(json.dumps(result, indent=2, sort_keys=True))

    host = result["host_observation"]
    assert host["token_is_appcontainer"] is True
    assert host["token_package_sid_matches"] is True
    assert host["worker_user_matches_supervisor"] is True
    assert host["job_limits_verified_by_launcher"] is True
    assert host["shared_or_parent_acl_mutations"] is False
    assert host["python_or_plugin_code_executed"] is False
    assert host["workspace_quota_enforced"] is False
    assert host["execute_check"].startswith("CreateFile(FILE_EXECUTE)")
    assert host["sentinel_sha256_before"] == host["sentinel_sha256_after"]
    assert host["executable_sha256_before"] == host["executable_sha256_after"]

    assert result["list_directory"]["status"] == "ok"
    assert result["read_attributes"]["status"] == "ok"
    assert result["read"]["status"] == "ok"
    assert result["execute_open"]["status"] == "ok"
    for operation in (
        "write", "append", "create_file", "create_directory", "remove_directory",
        "rename", "delete", "set_attributes", "set_timestamp", "set_dacl", "set_owner",
    ):
        assert result[operation]["status"] == "access_denied", operation



def _sid(last_rid: int) -> bytes:
    return bytes.fromhex("0101000000000005") + struct.pack("<I", last_rid)


def _acl(*aces: bytes) -> bytes:
    size = 8 + sum(len(ace) for ace in aces)
    return struct.pack("<BBHHH", 4, 0, size, len(aces), 0) + b"".join(aces)


def test_access_ace_encoder_and_acl_parser_round_trip():
    sid = _sid(18)
    ace = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0x03, 0x1200A9, sid)
    assert struct.unpack_from("<BBHI", ace) == (0, 0x03, len(ace), 0x1200A9)
    assert ace[8:] == sid
    assert _parse_acl_aces(_acl(ace)) == [ace]


def test_acl_parser_rejects_truncated_or_inconsistent_ace():
    with pytest.raises(SandboxSetupError, match="truncated"):
        _parse_acl_aces(b"\\x04\\x00\\x08")
    malformed = struct.pack("<BBHHH", 4, 0, 12, 1, 0) + b"\\x00\\x00\\x20\\x00"
    with pytest.raises(SandboxSetupError, match="ACE size"):
        _parse_acl_aces(malformed)


def test_dacl_builder_places_owner_deny_before_package_and_supervisor_allows():
    user_sid, system_sid, owner_rights_sid, package_sid = (
        _sid(1001), _sid(18), _sid(4), _sid(2002)
    )
    original_deny = _encode_access_ace(_ACCESS_DENIED_ACE_TYPE, 0, 0x2, user_sid)
    original_allow = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 0x1, user_sid)
    native = object.__new__(_WindowsAclNative)
    native._current_user_sid = lambda: user_sid
    native._sid_from_string = lambda value: {
        "S-1-5-18": system_sid,
        "S-1-3-4": owner_rights_sid,
        "S-1-15-2-1": bytes.fromhex("010200000000000f0200000001000000"),
        "S-1-15-2-2": bytes.fromhex("010200000000000f0200000002000000"),
    }[value]
    native._sid_bytes = lambda value: value
    native.local_free = lambda value: None

    built = native._build_dacl(_acl(original_deny, original_allow), package_sid)
    aces = _parse_acl_aces(built)
    parts = [native._ace_parts(ace) for ace in aces]
    assert [item[0] for item in parts] == [1, 1, 0, 0, 0, 0]
    assert aces[1][8:] == owner_rights_sid
    assert parts[1][2] == _OWNER_RIGHTS_DENY_MASK
    assert aces[2][8:] == package_sid
    assert parts[2][2] == _FILE_GENERIC_READ_EXECUTE
    assert aces[3][8:] == user_sid
    assert aces[4][8:] == system_sid
    assert aces[-1] == original_allow


def test_dacl_builder_rejects_noncanonical_and_unsupported_ace_order():
    user_sid, package_sid = _sid(1001), _sid(2002)
    allow = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 1, user_sid)
    deny = _encode_access_ace(_ACCESS_DENIED_ACE_TYPE, 0, 2, user_sid)
    native = object.__new__(_WindowsAclNative)
    native._current_user_sid = lambda: user_sid
    native._sid_from_string = lambda value: {
        "S-1-5-18": _sid(18),
        "S-1-3-4": _sid(4),
        "S-1-15-2-1": bytes.fromhex("010200000000000f0200000001000000"),
        "S-1-15-2-2": bytes.fromhex("010200000000000f0200000002000000"),
    }[value]
    native._sid_bytes = lambda value: value
    native.local_free = lambda value: None
    with pytest.raises(SandboxUnavailableError, match="canonical"):
        native._build_dacl(_acl(allow, deny), package_sid)
    unsupported = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 1, user_sid)
    unsupported = bytes([5]) + unsupported[1:]
    with pytest.raises(SandboxUnavailableError, match="unsupported ACE"):
        native._build_dacl(_acl(unsupported), package_sid)



def test_dacl_builder_rejects_broad_appcontainer_package_aces():
    user_sid, package_sid = _sid(1001), _sid(2002)
    all_packages_sid = bytes.fromhex("010200000000000f0200000001000000")
    broad_allow = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0x03, 0x1F01FF, all_packages_sid)
    native = object.__new__(_WindowsAclNative)
    native._current_user_sid = lambda: user_sid
    native._sid_from_string = lambda value: {
        "S-1-5-18": _sid(18), "S-1-3-4": _sid(4),
        "S-1-15-2-1": all_packages_sid,
        "S-1-15-2-2": bytes.fromhex("010200000000000f0200000002000000"),
    }[value]
    native._sid_bytes = lambda value: value
    native.local_free = lambda value: None
    with pytest.raises(SandboxUnavailableError, match="broad AppContainer"):
        native._build_dacl(_acl(broad_allow), package_sid)


def test_probe_refuses_non_windows_hosts(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_probe.sys.platform",
        "linux",
    )
    with pytest.raises(SandboxUnavailableError, match="requires Windows"):
        run_native_runtime_acl_probe(tmp_path)


def test_probe_requires_explicit_opt_in_before_touching_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_probe.sys.platform",
        "win32",
    )
    monkeypatch.delenv("WDS_RUN_WINDOWS_ACL_PROBE_TESTS", raising=False)
    with pytest.raises(SandboxUnavailableError, match="WDS_RUN_WINDOWS_ACL_PROBE_TESTS"):
        run_native_runtime_acl_probe(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_powershell_script_quotes_fixture_and_report_paths(tmp_path):
    fixture = tmp_path / "folder with ' quote"
    report = tmp_path / "report ' name.json"
    script = _build_powershell_script(fixture, report, "S-1-15-2-123-456")

    assert "folder with '' quote" in script
    assert "report '' name.json" in script
    assert "__FIXTURE__" not in script
    assert "__REPORT__" not in script
    assert "__PACKAGE_SID__" not in script
    assert "S-1-15-2-123-456" in script
    assert "Add-Type" not in script
    assert "Invoke-Expression" not in script
    assert "DefinePInvokeMethod" in script
    assert "0x20" in script


@pytest.mark.parametrize(
    ("hresult", "expected"),
    [
        (0x80131501, None),
        (-2146233087, None),
        (0x80070005, 5),
        (-2147024891, 5),
        (0x80070002, 2),
    ],
)
def test_win32_error_is_extracted_only_from_hresult_from_win32(hresult, expected):
    assert _win32_error_from_hresult(hresult) == expected
