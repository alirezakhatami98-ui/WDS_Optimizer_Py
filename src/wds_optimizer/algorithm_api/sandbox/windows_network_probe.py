"""Test-only Windows AppContainer network-isolation verification primitives.

No production worker is resumed here. Native execution is intentionally kept in
an opt-in test harness; these helpers validate explicit targets, classify
observations conservatively, and inspect OS-reported loopback exemptions.
"""
from __future__ import annotations

import ctypes
import ipaddress
import socket
import sys
from dataclasses import dataclass
from typing import Literal

from .errors import SandboxSetupError, SandboxUnavailableError


NetworkFamily = Literal["ipv4", "ipv6"]
NetworkTransport = Literal["tcp", "udp"]
NetworkDirection = Literal["worker-to-remote", "host-to-worker"]


@dataclass(frozen=True)
class NetworkEndpoint:
    """An explicitly configured numeric-address endpoint; hostnames are rejected."""

    category: Literal["lan", "public"]
    family: NetworkFamily
    transport: NetworkTransport
    address: str
    port: int

    def __post_init__(self) -> None:
        if self.category not in ("lan", "public"):
            raise ValueError("Endpoint category must be 'lan' or 'public'.")
        if self.family not in ("ipv4", "ipv6"):
            raise ValueError("Endpoint family must be 'ipv4' or 'ipv6'.")
        if self.transport not in ("tcp", "udp"):
            raise ValueError("Endpoint transport must be 'tcp' or 'udp'.")
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 1 <= self.port <= 65535:
            raise ValueError("Endpoint port must be an integer in [1, 65535].")
        try:
            parsed = ipaddress.ip_address(self.address)
        except (TypeError, ValueError) as exc:
            raise ValueError("Network endpoints must use an explicit numeric IP address.") from exc
        expected = 4 if self.family == "ipv4" else 6
        if parsed.version != expected:
            raise ValueError("Endpoint address does not match its declared IP family.")
        if parsed.is_unspecified or parsed.is_multicast:
            raise ValueError("Unspecified and multicast endpoints are not allowed.")
        if self.category == "lan" and not (parsed.is_private or parsed.is_link_local):
            raise ValueError("A LAN endpoint must use a private or link-local address.")
        if self.category == "public" and (parsed.is_private or parsed.is_link_local or parsed.is_loopback):
            raise ValueError("A public endpoint must use a non-private, non-loopback address.")

    def socket_address(self) -> tuple:
        if self.family == "ipv4":
            return (self.address, self.port)
        return (self.address, self.port, 0, 0)


@dataclass(frozen=True)
class NetworkObservation:
    host_baseline: Literal["reachable", "unreachable", "not-run"]
    worker_outcome: Literal["success", "access-denied", "timeout", "dns-error", "route-error", "refused", "other-error", "not-run"]
    error_code: int | None = None


def classify_network_observation(observation: NetworkObservation) -> str:
    """Classify without turning prerequisite failures or timeouts into denials."""
    if observation.host_baseline == "not-run":
        return "inconclusive-prerequisite-failure"
    if observation.host_baseline == "unreachable":
        return "inconclusive-prerequisite-failure"
    if observation.worker_outcome == "not-run":
        return "inconclusive-prerequisite-failure"
    if observation.worker_outcome == "success":
        return "reachable-security-failure"
    if observation.worker_outcome == "access-denied":
        if observation.error_code in (5, 13, 10013):
            return "denied-by-appcontainer"
        return "inconclusive-prerequisite-failure"
    return "inconclusive-prerequisite-failure"


def normalized_socket_outcome(exc: BaseException) -> tuple[str, int | None]:
    """Normalize only explicit access-denial errors as denial; keep others distinct."""
    if isinstance(exc, PermissionError):
        return "access-denied", getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    if isinstance(exc, socket.timeout):
        return "timeout", getattr(exc, "errno", None)
    code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
    if code in (10013, 5, 13):  # WSAEACCES / ERROR_ACCESS_DENIED / EACCES
        return "access-denied", int(code)
    if code in (10060,):
        return "timeout", int(code)
    if code in (10061, 10054):
        return "refused", int(code)
    if code in (11001, 11002, 11004):
        return "dns-error", int(code)
    if code in (10051, 10065, 10051, 10065):
        return "route-error", int(code)
    return "other-error", int(code) if code is not None else None


def inspect_appcontainer_loopback_exemption(appcontainer_sid: object) -> bool:
    """Return whether the exact SID is in the OS loopback-exemption list.

    Uses NetworkIsolationGetAppContainerConfig, not source-code inspection.
    Any API/query ambiguity raises and therefore blocks the native test.
    """
    if sys.platform != "win32":
        raise SandboxUnavailableError("Loopback-exemption inspection requires Windows.")
    from ctypes import wintypes

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    try:
        firewall = ctypes.WinDLL("firewallapi", use_last_error=True)
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_config = firewall.NetworkIsolationGetAppContainerConfig
        get_config.argtypes = (ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.POINTER(SID_AND_ATTRIBUTES)))
        get_config.restype = wintypes.DWORD
        free_config = firewall.NetworkIsolationFreeAppContainers
        free_config.argtypes = (wintypes.DWORD, ctypes.POINTER(SID_AND_ATTRIBUTES))
        free_config.restype = None
        equal_sid = advapi.EqualSid
        equal_sid.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        equal_sid.restype = wintypes.BOOL
    except (OSError, AttributeError) as exc:
        raise SandboxUnavailableError(
            "The documented Windows loopback-exemption query APIs are unavailable."
        ) from exc

    count = wintypes.DWORD()
    entries = ctypes.POINTER(SID_AND_ATTRIBUTES)()
    status = int(get_config(ctypes.byref(count), ctypes.byref(entries)))
    if status != 0:
        raise SandboxSetupError(
            f"NetworkIsolationGetAppContainerConfig failed with Win32 error {status}."
        )
    try:
        if count.value and not entries:
            raise SandboxSetupError("Loopback-exemption API returned a null list with nonzero count.")
        for index in range(count.value):
            if equal_sid(entries[index].Sid, appcontainer_sid):
                return True
        return False
    finally:
        if entries:
            free_config(count, entries)


def require_no_appcontainer_loopback_exemption(appcontainer_sid: object) -> None:
    if inspect_appcontainer_loopback_exemption(appcontainer_sid):
        raise SandboxSetupError(
            "The probe AppContainer identity has a loopback exemption; refusing network test."
        )


def host_tcp_baseline(address: str, port: int, *, timeout: float = 2.0) -> bool:
    """Prove a configured TCP endpoint is reachable from the host."""
    parsed = ipaddress.ip_address(address)
    family = socket.AF_INET if parsed.version == 4 else socket.AF_INET6
    with socket.socket(family, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect((address, port) if parsed.version == 4 else (address, port, 0, 0))
        return True


def host_udp_baseline(address: str, port: int, payload: bytes, *, timeout: float = 2.0) -> bool:
    """Require a test-controlled UDP echo endpoint; a send alone is not reachability."""
    if not isinstance(payload, bytes) or not payload or len(payload) > 256:
        raise ValueError("UDP baseline payload must be 1..256 bytes.")
    parsed = ipaddress.ip_address(address)
    family = socket.AF_INET if parsed.version == 4 else socket.AF_INET6
    with socket.socket(family, socket.SOCK_DGRAM) as client:
        client.settimeout(timeout)
        target = (address, port) if parsed.version == 4 else (address, port, 0, 0)
        client.sendto(payload, target)
        response, _ = client.recvfrom(257)
        return response == payload
