from __future__ import annotations

import ipaddress

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_network_loopback import (
    LoopbackHostTopology,
)


def test_loopback_topology_uses_only_explicit_loopback_addresses():
    try:
        topology = LoopbackHostTopology().start()
    except SandboxUnavailableError as exc:
        pytest.skip(str(exc))
    try:
        targets = topology.targets
        assert {(item.family, item.transport) for item in targets} == {
            ("ipv4", "tcp"),
            ("ipv4", "udp"),
            ("ipv6", "tcp"),
            ("ipv6", "udp"),
        }
        for target in targets:
            parsed = ipaddress.ip_address(target.address)
            assert parsed.is_loopback
            assert target.port > 0
    finally:
        topology.close()


def test_loopback_topology_requires_successful_host_baselines():
    try:
        topology = LoopbackHostTopology().start()
    except SandboxUnavailableError as exc:
        pytest.skip(str(exc))
    try:
        before = topology.received_counts()
        assert topology.verify_host_baselines() == {
            "ipv4-tcp": True,
            "ipv4-udp": True,
            "ipv6-tcp": True,
            "ipv6-udp": True,
        }
        after = topology.received_counts()
        assert {key: after[key] - before[key] for key in before} == {
            "ipv4-tcp": 1,
            "ipv4-udp": 1,
            "ipv6-tcp": 1,
            "ipv6-udp": 1,
        }
    finally:
        topology.close()


def test_loopback_topology_cannot_be_restarted_after_close():
    try:
        topology = LoopbackHostTopology().start()
    except SandboxUnavailableError as exc:
        pytest.skip(str(exc))
    topology.close()
    with pytest.raises(SandboxSetupError):
        topology.start()
