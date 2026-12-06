from __future__ import annotations

import os
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_appcontainer_token_probe import (
    _ALL_APPLICATION_PACKAGES,
    _inspect_token_sid_sets,
    run_native_token_sid_probe,
)


def test_all_application_packages_sid_is_explicit_constant():
    assert _ALL_APPLICATION_PACKAGES == "S-1-15-2-1"


def test_token_sid_set_inspector_reports_each_sid_collection():
    class FakeApi:
        @staticmethod
        def sid_to_string(value):
            return value.decode("ascii")

    values = {
        2: [
            {"sid": "S-1-15-2-1", "attributes": 0x4},
            {"sid": "S-1-5-32-545", "attributes": 0x7},
        ],
        11: [{"sid": "S-1-15-2-1", "attributes": 0x4}],
        30: [{"sid": "S-1-15-2-1", "attributes": 0x10}],
    }

    def fake_entries(api, handle, information_class, label):
        return values[information_class]

    import wds_optimizer.algorithm_api.sandbox.windows_appcontainer_token_probe as module
    original = module._token_sid_entries
    module._token_sid_entries = fake_entries
    try:
        result = _inspect_token_sid_sets(FakeApi(), object())
    finally:
        module._token_sid_entries = original

    assert result["all_application_packages"] == {
        "sid": "S-1-15-2-1",
        "token_groups": [{"sid": "S-1-15-2-1", "attributes": 0x4}],
        "restricted_sids": [{"sid": "S-1-15-2-1", "attributes": 0x4}],
        "capabilities": [{"sid": "S-1-15-2-1", "attributes": 0x10}],
    }


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS") != "1",
    reason=(
        "Opt-in native suspended AppContainer token SID inspection; "
        "set WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS=1"
    ),
)
def test_native_suspended_appcontainer_token_sid_probe(tmp_path):
    result = run_native_token_sid_probe(tmp_path)
    print("T1.3-C token SID observations:")
    import json
    print(json.dumps(result, indent=2, sort_keys=True))
    assert result["token_is_appcontainer"] is True
    assert result["worker_user_matches_host"] is True
    assert result["worker_resumed"] is False
    assert result["user_or_plugin_code_executed"] is False
    assert result["acl_mutations"] is False
    assert result["appcontainer_package_sid"]
    assert result["wds_probe_capability_name"] == "WDS.Optimizer.PluginWorker.LocalProbe"
    assert result["wds_probe_capability_sid"].startswith("S-1-15-3-")
    assert result["wds_probe_capability_derivation_stable"] is True
    assert result["wds_probe_capability_attributes"] & 0x00000004
    assert any(
        item["sid"] == result["wds_probe_capability_sid"]
        and item["attributes"] & 0x00000004
        for item in result["capabilities"]
    )
    assert result["all_application_packages"]["sid"] == "S-1-15-2-1"
    assert isinstance(result["token_groups"], list)
    assert isinstance(result["restricted_sids"], list)
    assert isinstance(result["capabilities"], list)


def test_native_probe_refuses_non_windows_hosts(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_appcontainer_token_probe.sys.platform",
        "linux",
    )
    with pytest.raises(SandboxUnavailableError, match="requires Windows"):
        run_native_token_sid_probe(tmp_path)


def test_native_probe_requires_opt_in_before_touching_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "wds_optimizer.algorithm_api.sandbox.windows_appcontainer_token_probe.sys.platform",
        "win32",
    )
    monkeypatch.delenv("WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS", raising=False)
    with pytest.raises(SandboxUnavailableError, match="WDS_RUN_WINDOWS_WDS_CAPABILITY_PROBE_TESTS"):
        run_native_token_sid_probe(tmp_path)
    assert list(tmp_path.iterdir()) == []
