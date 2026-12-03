from __future__ import annotations

import os
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.windows_network_loopback_probe import (
    run_native_appcontainer_outbound_loopback_probe,
)


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.environ.get("WDS_RUN_WINDOWS_APPCONTAINER_NETWORK_TESTS") != "1",
    reason=(
        "Opt-in native AppContainer loopback network test; set "
        "WDS_RUN_WINDOWS_APPCONTAINER_NETWORK_TESTS=1"
    ),
)
def test_native_appcontainer_observes_outbound_loopback_isolation(tmp_path):
    result = run_native_appcontainer_outbound_loopback_probe(tmp_path)

    assert result["token_is_appcontainer"] is True
    assert result["token_sid_matches"] is True
    assert result["host_baselines"] == {
        "ipv4-tcp": True,
        "ipv4-udp": True,
        "ipv6-tcp": True,
        "ipv6-udp": True,
    }
    assert result["loopback_exemption_absent_before"] is True
    assert result["loopback_exemption_absent_after"] is True
    assert result["host_baselines_after"] == result["host_baselines"]
    assert result["host_baselines_after_error"] is None
    expected_keys = {"ipv4-tcp", "ipv4-udp", "ipv6-tcp", "ipv6-udp"}
    assert set(result["listener_counts_before_worker"]) == expected_keys
    assert set(result["listener_counts_after_worker"]) == expected_keys
    assert result["listener_worker_deltas"] == {key: 0 for key in expected_keys}
    assert set(result["operations"]) == {
        "ipv4-tcp",
        "ipv4-udp",
        "ipv6-tcp",
        "ipv6-udp",
    }
    unexpected = {
        key: operation
        for key, operation in result["operations"].items()
        if operation["outcome"] not in {"access-denied", "timeout"}
    }
    assert all(
        operation["stage"] in {"socket-create", "tcp-connect", "udp-send", "udp-receive"}
        and isinstance(operation["elapsed_ms"], (int, float))
        and operation["elapsed_ms"] >= 0
        for operation in result["operations"].values()
    )
    assert all(
        operation["outcome"] != "access-denied"
        or operation["error"] in {5, 13, 10013}
        for operation in result["operations"].values()
    )
    assert not unexpected, (
        "Loopback operation unexpectedly reached or failed outside accepted outcomes; "
        f"full worker observations: {result['operations']!r}"
    )
