from __future__ import annotations

import socket

import pytest

from wds_optimizer.algorithm_api.sandbox.windows_network_probe import (
    NetworkEndpoint,
    NetworkObservation,
    classify_network_observation,
    normalized_socket_outcome,
)


@pytest.mark.parametrize(
    ("observation", "expected"),
    [
        (NetworkObservation("reachable", "access-denied", 10013), "denied-by-appcontainer"),
        (NetworkObservation("reachable", "access-denied", 5), "denied-by-appcontainer"),
        (NetworkObservation("reachable", "access-denied", 9999), "inconclusive-prerequisite-failure"),
        (NetworkObservation("reachable", "access-denied"), "inconclusive-prerequisite-failure"),
        (NetworkObservation("reachable", "success"), "reachable-security-failure"),
        (NetworkObservation("unreachable", "access-denied", 10013), "inconclusive-prerequisite-failure"),
        (NetworkObservation("not-run", "access-denied", 10013), "inconclusive-prerequisite-failure"),
        (NetworkObservation("reachable", "timeout"), "inconclusive-prerequisite-failure"),
        (NetworkObservation("reachable", "dns-error"), "inconclusive-prerequisite-failure"),
        (NetworkObservation("reachable", "not-run"), "inconclusive-prerequisite-failure"),
    ],
)
def test_network_classification_never_promotes_prerequisite_failure(observation, expected):
    assert classify_network_observation(observation) == expected


def test_endpoint_accepts_explicit_numeric_ipv4_and_ipv6():
    assert NetworkEndpoint("lan", "ipv4", "tcp", "192.0.2.10", 443).socket_address() == ("192.0.2.10", 443)
    assert NetworkEndpoint("public", "ipv6", "udp", "2001:4860:4860::8888", 53).socket_address() == ("2001:4860:4860::8888", 53, 0, 0)


@pytest.mark.parametrize(
    "args",
    [
        ("public", "ipv4", "tcp", "example.com", 443),
        ("public", "ipv4", "tcp", "10.0.0.1", 443),
        ("lan", "ipv4", "tcp", "8.8.8.8", 443),
        ("lan", "ipv4", "tcp", "224.0.0.1", 443),
        ("lan", "ipv6", "tcp", "192.0.2.1", 443),
        ("lan", "ipv4", "tcp", "192.0.2.1", 0),
    ],
)
def test_endpoint_rejects_ambiguous_or_mismatched_targets(args):
    with pytest.raises(ValueError):
        NetworkEndpoint(*args)


def test_socket_error_normalization_keeps_timeout_and_refusal_distinct():
    assert normalized_socket_outcome(socket.timeout()) == ("timeout", None)
    assert normalized_socket_outcome(PermissionError(13, "denied"))[0] == "access-denied"
    refused = OSError(10061, "connection refused")
    assert normalized_socket_outcome(refused) == ("refused", 10061)
