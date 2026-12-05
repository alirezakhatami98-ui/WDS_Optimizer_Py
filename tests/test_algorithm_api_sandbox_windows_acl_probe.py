from __future__ import annotations

import json
import os
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_acl_probe import (
    _build_powershell_script,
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
    script = _build_powershell_script(fixture, report)

    assert "folder with '' quote" in script
    assert "report '' name.json" in script
    assert "__FIXTURE__" not in script
    assert "__REPORT__" not in script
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
