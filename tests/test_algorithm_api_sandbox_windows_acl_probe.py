from __future__ import annotations

import ctypes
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
    _FILE_FLAG_BACKUP_SEMANTICS,
    _FILE_FLAG_OPEN_REPARSE_POINT,
    _OWNER_RIGHTS_DENY_MASK,
    _WindowsAclNative,
    _acl_aces_equal,
    _build_powershell_script,
    _encode_access_ace,
    _parse_acl_aces,
    _win32_error_from_hresult,
    run_native_runtime_acl_probe,
    run_native_capability_acl_probe,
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





def test_restricted_dacl_omits_package_and_capability_aces_and_allows_only_host_and_system():
    user_sid, package_sid = _sid(1001), _sid(2002)
    capability_sid = bytes.fromhex("010200000000000f0300000001000000")
    inherited_package = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x1F01FF, package_sid
    )
    explicit_unrelated_allow = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0, 0x1F01FF, _sid(3003)
    )
    inherited_system = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x1F01FF, _sid(18)
    )
    native = object.__new__(_WindowsAclNative)
    _prepare_acl_builder(native, user_sid)

    built = native._build_dacl(
        _acl(explicit_unrelated_allow, inherited_package, inherited_system),
        package_sid,
        appcontainer_capability_sid=capability_sid,
    )
    aces = _parse_acl_aces(built)
    assert all(ace[8:] not in {package_sid, capability_sid} for ace in aces)
    allow_sids = {
        ace[8:] for ace in aces
        if native._ace_parts(ace)[0] == _ACCESS_ALLOWED_ACE_TYPE
    }
    assert allow_sids == {user_sid, _sid(18)}
    assert any(
        native._ace_parts(ace) == (
            _ACCESS_DENIED_ACE_TYPE, 0x03, _OWNER_RIGHTS_DENY_MASK
        ) and ace[8:] == _sid(4)
        for ace in aces
    )
    native.verify_root_package_ace(
        built, package_sid, appcontainer_capability_sid=capability_sid
    )


@pytest.mark.parametrize(
    "invalid_sid",
    [
        b"not-a-sid",
        bytes.fromhex("010200000000000f0200000001000000"),
        bytes.fromhex("010200000000000f0300000001000000") + b"extra",
    ],
)
def test_dacl_builder_rejects_invalid_or_non_capability_sid(invalid_sid):
    package_sid = _sid(2002)
    native = object.__new__(_WindowsAclNative)
    _prepare_acl_builder(native, _sid(1001))
    with pytest.raises(SandboxSetupError, match="capability SID"):
        native._build_dacl(
            _acl(), package_sid, appcontainer_capability_sid=invalid_sid
        )


def test_capability_probe_requires_its_own_explicit_opt_in_before_touching_paths(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_acl_probe.sys.platform",
        "win32",
    )
    monkeypatch.delenv("WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS", raising=False)
    with pytest.raises(
        SandboxUnavailableError, match="WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS"
    ):
        run_native_capability_acl_probe(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS") != "1",
    reason=(
        "Opt-in native disposable WDS capability ACL access-check probe; "
        "set WDS_RUN_WINDOWS_CAPABILITY_ACL_PROBE_TESTS=1"
    ),
)
def test_native_host_only_allow_acl_denies_appcontainer_worker_access(tmp_path):
    result = run_native_capability_acl_probe(tmp_path)
    print("T1.3-C Stage 2 native Host-only allow ACL observations:")
    print(json.dumps(result, indent=2, sort_keys=True))

    host = result["host_observation"]
    assert host["token_is_appcontainer"] is True
    assert host["token_package_sid_matches"] is True
    assert host["wds_capability_present_enabled_in_token"] is True
    assert host["appcontainer_package_allow_ace_present"] is False
    assert host["appcontainer_capability_ace_present"] is False
    allow_aces = [
        ace for ace in host["installed_dacl_aces"] if ace["type"] == "allow"
    ]
    assert len(allow_aces) == 2
    assert {ace["sid"] for ace in allow_aces} == {
        host["worker_token_user_sid"], "S-1-5-18"
    }
    assert host["worker_user_matches_supervisor"] is True
    assert host["host_read_write_before_worker"] is True
    assert host["host_read_write_after_worker"] is True
    assert host["shared_or_parent_acl_mutations"] is False
    assert host["host_file_matrix"] == {
        "directory_list": True,
        "create_file": True,
        "read": True,
        "write": True,
        "append": True,
        "rename_replace": True,
        "delete": True,
        "create_remove_directory": True,
        "set_attributes": True,
        "set_timestamp": True,
        "execute_open_only": True,
    }
    ledger = host["host_ledger_probe"]
    assert ledger["implementation"] == "JsonFileConsentLedger"
    assert ledger["accept_and_read_back"] is True
    assert ledger["revoke"] is True
    assert ledger["contains_after_revoke"] is False
    assert ledger["final_record_count"] == 0
    assert ledger["initial_contains"] is False
    assert ledger["lock_file_used"] is True
    assert ledger["atomic_replace_temp_captured_before_replace"] is True
    assert len(ledger["atomic_replace_temp_names"]) >= 2
    assert len(ledger["temp_security_before_replace"]) >= 2
    assert len(ledger["children"]) == 3
    for child in [*ledger["temp_security_before_replace"], *ledger["children"]]:
        assert child["owner_matches_host"] is True
        assert child["dacl_protected"] is False
        assert child["package_or_capability_ace_present"] is False
    assert host["host_ledger_after_worker"] == {
        "ledger_sha256_unchanged": True,
        "ledger_records_empty": True,
        "lock_file_readable": True,
    }
    assert host["python_or_plugin_code_executed"] is False
    assert host["sentinel_sha256_before"] == host["sentinel_sha256_after"]
    assert host["executable_sha256_before"] == host["executable_sha256_after"]

    for operation in (
        "list_directory", "read_attributes", "read", "execute_open", "write", "append",
        "create_file", "create_directory", "remove_directory", "rename", "delete",
        "set_attributes", "set_timestamp", "read_ledger", "read_lock",
        "read_temp_artifact", "write_ledger", "append_lock", "write_temp_artifact",
        "rename_ledger", "replace_ledger", "delete_lock", "delete_temp_artifact",
        "native_set_dacl_root", "native_set_dacl_ledger",
        "native_set_owner_root", "native_set_owner_ledger",
    ):
        assert result[operation]["status"] == "access_denied", operation
    assert result["set_dacl"]["status"] == "access_denied"
    assert result["set_owner"]["status"] == "access_denied"
    for operation in (
        "native_set_dacl_root", "native_set_dacl_ledger",
        "native_set_owner_root", "native_set_owner_ledger",
    ):
        assert result[operation]["status"] == "access_denied", operation
    security = host["host_security_after_worker"]
    assert security["root_owner_matches_original"] is True
    assert security["root_dacl_matches_installed"] is True
    assert security["root_dacl_protected"] is True
    assert len(security["children"]) == 3
    for child in security["children"]:
        assert child["owner_matches_host"] is True
        assert child["dacl_protected"] is False
        assert child["package_or_capability_ace_present"] is False
    cleanup = result["cleanup_observation"]
    assert cleanup == {
        "worker_exit_confirmed": True,
        "fixture_dacl_restored": True,
        "fixture_removed": True,
        "report_removed": True,
        "appcontainer_profile_closed": True,
    }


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
        _parse_acl_aces(b"\x04\x00\x08")
    malformed = struct.pack("<BBHHH", 4, 0, 19, 1, 0) + b"\x00\x00\x14\x00" + b"\x00" * 8
    with pytest.raises(SandboxSetupError, match="ACE size"):
        _parse_acl_aces(malformed)


def test_acl_semantic_comparison_ignores_unused_header_bytes_but_not_aces():
    ace = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 1, _sid(18))
    left = _acl(ace)
    right = bytearray(left)
    right[1] = 0x7F
    assert _acl_aces_equal(left, bytes(right))
    changed = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 2, _sid(18))
    assert not _acl_aces_equal(left, _acl(changed))
    inherited = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0x10, 1, _sid(18))
    assert not _acl_aces_equal(left, _acl(inherited))


def _prepare_acl_builder(native, user_sid):
    native._current_user_sid = lambda: user_sid
    native._sid_from_string = lambda value: {
        "S-1-5-18": _sid(18),
        "S-1-3-4": _sid(4),
        "S-1-15-2-1": bytes.fromhex("010200000000000f0200000001000000"),
        "S-1-15-2-2": bytes.fromhex("010200000000000f0200000002000000"),
    }[value]
    native._sid_bytes = lambda value: value
    native.local_free = lambda value: None

    def initialize_acl(buffer, size, revision):
        ctypes.memset(ctypes.addressof(buffer), 0, size)
        struct.pack_into("<BBHHH", buffer, 0, revision, 0, size, 0, 0)
        return True

    def add_ace(buffer, revision, index, ace_buffer, ace_size):
        used = struct.unpack_from("<H", buffer, 4)[0]
        offset = 8
        for _ in range(used):
            current_size = struct.unpack_from("<H", buffer, offset + 2)[0]
            offset += current_size
        ctypes.memmove(ctypes.addressof(buffer) + offset,
                       ctypes.addressof(ace_buffer), ace_size)
        struct.pack_into("<H", buffer, 4, used + 1)
        return True

    native.initialize_acl = initialize_acl
    native.add_ace = add_ace


def test_dacl_builder_replaces_inherited_package_full_control_with_one_rx_ace():
    user_sid, system_sid, owner_rights_sid, package_sid = (
        _sid(1001), _sid(18), _sid(4), _sid(2002)
    )
    original_deny = _encode_access_ace(_ACCESS_DENIED_ACE_TYPE, 0, 0x2, user_sid)
    original_allow = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 0x1, user_sid)
    inherited_package_full = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x1F01FF, package_sid
    )
    inherited_system_full = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x1F01FF, system_sid
    )
    native = object.__new__(_WindowsAclNative)
    _prepare_acl_builder(native, user_sid)

    built = native._build_dacl(
        _acl(original_deny, original_allow, inherited_package_full, inherited_system_full),
        package_sid,
    )
    aces = _parse_acl_aces(built)
    parts = [native._ace_parts(ace) for ace in aces]
    assert [item[0] for item in parts] == [1, 1, 0, 0, 0, 0]
    assert aces[1][8:] == owner_rights_sid
    assert parts[1][2] == _OWNER_RIGHTS_DENY_MASK
    assert aces[2] == original_allow
    package_aces = [ace for ace in aces if ace[8:] == package_sid]
    assert len(package_aces) == 1
    assert native._ace_parts(package_aces[0]) == (
        _ACCESS_ALLOWED_ACE_TYPE, 0x03, _FILE_GENERIC_READ_EXECUTE
    )
    assert aces[4][8:] == user_sid
    assert aces[5][8:] == system_sid
    assert all(not (native._ace_parts(ace)[1] & 0x10) for ace in aces)




def test_child_acl_verification_opens_directory_with_backup_semantics(tmp_path):
    package_sid = _sid(2002)
    owner_rights_sid = bytes.fromhex("010100000000000304000000")
    acl = _acl(
        _encode_access_ace(
            _ACCESS_ALLOWED_ACE_TYPE, 0x13,
            _FILE_GENERIC_READ_EXECUTE, package_sid,
        ),
        _encode_access_ace(
            _ACCESS_DENIED_ACE_TYPE, 0x13,
            _OWNER_RIGHTS_DENY_MASK, owner_rights_sid,
        ),
    )
    native = object.__new__(_WindowsAclNative)
    calls = {}
    native.create_file = lambda *args: calls.update(args=args) or 123
    native._descriptor = lambda handle: (acl, False, None)
    native.close_handle = lambda handle: None

    child = tmp_path / "locked-dir"
    child.mkdir()
    native.verify_child_package_ace(child, package_sid, owner_rights_sid)

    flags = calls["args"][5]
    assert flags & _FILE_FLAG_OPEN_REPARSE_POINT
    assert flags & _FILE_FLAG_BACKUP_SEMANTICS


def test_restricted_child_verifier_rejects_package_and_capability_aces(tmp_path):
    package_sid = _sid(2002)
    capability_sid = bytes.fromhex("010200000000000f0300000001000000")
    owner_rights_sid = bytes.fromhex("010100000000000304000000")
    acl = _acl(
        _encode_access_ace(
            _ACCESS_DENIED_ACE_TYPE, 0x13,
            _OWNER_RIGHTS_DENY_MASK, owner_rights_sid,
        ),
        _encode_access_ace(
            _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x001F01FF, _sid(1001),
        ),
        _encode_access_ace(
            _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x001F01FF, _sid(18),
        ),
    )
    native = object.__new__(_WindowsAclNative)
    native._current_user_sid = lambda: _sid(1001)
    native.sid_bytes_for_string = lambda value: _sid(18)
    native.create_file = lambda *args: 123
    native._descriptor = lambda handle: (acl, False, None)
    native.close_handle = lambda handle: None
    child = tmp_path / "restricted-child"
    child.mkdir()
    native.verify_child_package_ace(
        child, package_sid, owner_rights_sid,
        appcontainer_capability_sid=capability_sid,
    )

    package_allow = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x13, _FILE_GENERIC_READ_EXECUTE, package_sid
    )
    native._descriptor = lambda handle: (_acl(
        package_allow,
        _encode_access_ace(
            _ACCESS_DENIED_ACE_TYPE, 0x13,
            _OWNER_RIGHTS_DENY_MASK, owner_rights_sid,
        ),
    ), False, None)
    with pytest.raises(SandboxSetupError, match="must not inherit"):
        native.verify_child_package_ace(
            child, package_sid, owner_rights_sid,
            appcontainer_capability_sid=capability_sid,
        )


def test_restricted_root_verifier_rejects_package_or_capability_ace():
    package_sid = _sid(2002)
    capability_sid = bytes.fromhex("010200000000000f0300000001000000")
    native = object.__new__(_WindowsAclNative)
    native._current_user_sid = lambda: _sid(1001)
    native.sid_bytes_for_string = lambda value: _sid(18)
    package_allow = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x03, _FILE_GENERIC_READ_EXECUTE, package_sid
    )
    with pytest.raises(SandboxSetupError, match="must not contain a Package"):
        native.verify_root_package_ace(
            _acl(package_allow), package_sid,
            appcontainer_capability_sid=capability_sid,
        )
    capability_allow = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x03, _FILE_GENERIC_READ_EXECUTE, capability_sid
    )
    with pytest.raises(SandboxSetupError, match="must not contain a capability"):
        native.verify_root_package_ace(
            _acl(capability_allow), package_sid,
            appcontainer_capability_sid=capability_sid,
        )


def test_root_verifier_requires_exactly_one_explicit_package_rx_ace():
    package_sid = _sid(2002)
    native = object.__new__(_WindowsAclNative)
    valid = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x03, _FILE_GENERIC_READ_EXECUTE, package_sid
    )
    native.verify_root_package_ace(_acl(valid), package_sid)

    duplicate_full = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x03, 0x1F01FF, package_sid
    )
    with pytest.raises(SandboxSetupError, match="exactly one"):
        native.verify_root_package_ace(_acl(valid, duplicate_full), package_sid)

    inherited_other = _encode_access_ace(
        _ACCESS_ALLOWED_ACE_TYPE, 0x13, 0x1F01FF, _sid(3003)
    )
    with pytest.raises(SandboxSetupError, match="inherited ACEs"):
        native.verify_root_package_ace(_acl(valid, inherited_other), package_sid)


def test_dacl_builder_rejects_noncanonical_and_unsupported_ace_order():
    user_sid, package_sid = _sid(1001), _sid(2002)
    allow = _encode_access_ace(_ACCESS_ALLOWED_ACE_TYPE, 0, 1, user_sid)
    deny = _encode_access_ace(_ACCESS_DENIED_ACE_TYPE, 0, 2, user_sid)
    native = object.__new__(_WindowsAclNative)
    _prepare_acl_builder(native, user_sid)
    with pytest.raises(SandboxUnavailableError, match="canonical"):
        native._build_dacl(_acl(allow, deny), package_sid)
    package_deny = _encode_access_ace(_ACCESS_DENIED_ACE_TYPE, 0, 2, package_sid)
    with pytest.raises(SandboxUnavailableError, match="canonical"):
        native._build_dacl(_acl(allow, package_deny), package_sid)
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
    assert "Add-Type " not in script
    assert "Invoke-Expression" not in script
    assert "DefinePInvokeMethod" in script
    assert "MoveFileEx" in script
    assert "SetNamedSecurityInfo" in script
    assert "NativeErrorCode" in script
    assert "0x20" in script
    assert "__LEDGER__" not in script
    assert "__LOCK__" not in script
    assert "__TEMP_ARTIFACT__" not in script
    extended = _build_powershell_script(
        fixture, report, "S-1-15-2-123-456",
        ledger_path=fixture / "ledger.json",
        lock_path=fixture / "ledger.lock",
        temp_path=fixture / "temp.bin",
    )
    assert "ledger.json" in extended
    assert "ledger.lock" in extended
    assert "temp.bin" in extended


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
