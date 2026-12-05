from __future__ import annotations

import json
import os
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_no_write_probe import (
    _build_powershell_script,
    _win32_error_from_hresult,
    run_native_no_write_access_probe,
)


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS") != "1",
    reason=(
        "Opt-in native no-ACL AppContainer filesystem probe; "
        "set WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS=1"
    ),
)
def test_native_appcontainer_no_write_feasibility_matrix(tmp_path):
    result = run_native_no_write_access_probe(tmp_path)

    # This is feasibility evidence, not an expected-denial test. The actual
    # access outcomes are emitted for review and must not be generalized beyond
    # this host/build and these exact disposable paths.
    print("P2.30 native no-write filesystem observations:")
    print(json.dumps(result, indent=2, sort_keys=True))

    assert result["host_observation"]["token_is_appcontainer"] is True
    assert result["host_observation"]["token_sid_matches"] is True
    assert result["host_observation"]["job_limits_verified_by_launcher"] is True
    assert result["host_observation"]["acl_mutations"] is False
    assert result["host_observation"]["user_code_executed"] is False

    if result["matrix_available"] is False:
        assert result["no_report_path_accepted_report"] is True
        assert set(result["paths"]) == {
            "local_app_data", "temp", "tmp", "workspace_fixture",
            "runtime_fixture", "protected_candidate",
            "probe_executable", "project_asset",
        }
        assert result["report_transport"] == "none"
        return

    assert result["matrix_available"] is True
    assert result["report_transport"] in {
        "local_app_data", "temp", "tmp", "workspace_fixture",
        "runtime_fixture", "protected_candidate",
    }
    assert set(result["filesystem"]) == {
        "local_app_data",
        "temp",
        "tmp",
        "workspace_fixture",
        "runtime_fixture",
        "protected_candidate",
    }
    assert set(result["read_only"]) == {
        "probe_executable",
        "runtime_fixture_sentinel",
        "protected_candidate_sentinel",
        "project_asset",
    }
    assert set(result["paths"]) == {
        "local_app_data",
        "temp",
        "tmp",
        "workspace_fixture",
        "runtime_fixture",
        "protected_candidate",
        "probe_executable",
        "project_asset",
    }
    for operations in result["filesystem"].values():
        assert operations["cleanup_residuals"] == []


def test_probe_refuses_non_windows_hosts(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_no_write_probe.sys.platform",
        "linux",
    )
    with pytest.raises(SandboxUnavailableError, match="requires Windows"):
        run_native_no_write_access_probe(tmp_path)


def test_probe_requires_explicit_opt_in_before_touching_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_no_write_probe.sys.platform",
        "win32",
    )
    monkeypatch.delenv("WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS", raising=False)
    with pytest.raises(SandboxUnavailableError, match="WDS_RUN_WINDOWS_NO_WRITE_PROBE_TESTS"):
        run_native_no_write_access_probe(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_powershell_probe_quotes_paths_as_literal_strings(tmp_path):
    root = tmp_path / "folder with ' quote"
    paths = {
        "local_app_data": root,
        "temp": root / "temp",
        "tmp": root / "tmp",
        "workspace_fixture": root / "workspace",
        "runtime_fixture": root / "runtime",
        "protected_candidate": root / "protected",
        "probe_executable": root / "powershell.exe",
        "project_asset": root / "pyproject.toml",
        "report_name": "report.json",
    }

    script = _build_powershell_script(paths)

    assert "folder with '' quote" in script
    assert "__LOCAL_APP_DATA__" not in script
    assert "__PROJECT_ASSET__" not in script
    assert "Set-Acl" not in script
    assert "Invoke-Expression" not in script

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


def test_powershell_probe_does_not_treat_hresult_low_word_as_win32_code():
    script = _build_powershell_script({
        "local_app_data": "C:/local",
        "temp": "C:/temp",
        "tmp": "C:/tmp",
        "workspace_fixture": "C:/workspace",
        "runtime_fixture": "C:/runtime",
        "protected_candidate": "C:/protected",
        "probe_executable": "C:/Windows/powershell.exe",
        "project_asset": "C:/project/api.py",
        "report_name": "report.json",
    })
    assert "candidateHex.StartsWith('8007')" in script
