"""Disposable host-side loopback endpoints for native AppContainer probes.

This module only creates listeners on explicit IPv4/IPv6 loopback addresses.
It never changes firewall, routing, proxy, adapter, or exemption settings.
The listeners provide a host baseline and deterministic endpoints for a
separate fixed-code AppContainer probe worker.
"""
from __future__ import annotations

import socket
import threading
from dataclasses import dataclass
from typing import Final

from .errors import SandboxSetupError, SandboxUnavailableError


_PAYLOAD: Final[bytes] = b"wdsopt-loopback-baseline-v1"
_SOCKET_TIMEOUT: Final[float] = 0.2


@dataclass(frozen=True)
class LoopbackTarget:
    family: str
    transport: str
    address: str
    port: int

    def socket_address(self) -> tuple:
        if self.family == "ipv4":
            return (self.address, self.port)
        return (self.address, self.port, 0, 0)


class LoopbackHostTopology:
    """Owns four bounded echo listeners: TCP/UDP over IPv4/IPv6 loopback."""

    def __init__(self) -> None:
        self._sockets: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._targets: dict[tuple[str, str], LoopbackTarget] = {}
        self._closed = False
        self._counter_lock = threading.Lock()
        self._received = {key: 0 for key in ("ipv4-tcp", "ipv4-udp", "ipv6-tcp", "ipv6-udp")}

    @property
    def targets(self) -> tuple[LoopbackTarget, ...]:
        if self._closed:
            raise SandboxSetupError("Loopback topology is closed.")
        return tuple(self._targets[key] for key in (
            ("ipv4", "tcp"), ("ipv4", "udp"),
            ("ipv6", "tcp"), ("ipv6", "udp"),
        ))

    def received_counts(self) -> dict[str, int]:
        """Return listener accept/datagram counters for the four endpoints."""
        with self._counter_lock:
            return dict(self._received)

    def start(self) -> "LoopbackHostTopology":
        if self._sockets or self._closed:
            raise SandboxSetupError("Loopback topology can only be started once.")
        try:
            self._start_family(socket.AF_INET, "ipv4", "127.0.0.1")
            self._start_family(socket.AF_INET6, "ipv6", "::1")
        except OSError as exc:
            self.close()
            raise SandboxUnavailableError(
                "The host cannot establish both IPv4 and IPv6 loopback baselines."
            ) from exc
        return self

    def _start_family(self, family: int, label: str, address: str) -> None:
        tcp = socket.socket(family, socket.SOCK_STREAM)
        udp = socket.socket(family, socket.SOCK_DGRAM)
        self._sockets.extend((tcp, udp))
        if family == socket.AF_INET6:
            tcp.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            udp.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        tcp.settimeout(_SOCKET_TIMEOUT)
        udp.settimeout(_SOCKET_TIMEOUT)
        bind_address = (address, 0) if family == socket.AF_INET else (address, 0, 0, 0)
        tcp.bind(bind_address)
        tcp.listen(4)
        udp.bind(bind_address)
        self._targets[(label, "tcp")] = LoopbackTarget(label, "tcp", address, tcp.getsockname()[1])
        self._targets[(label, "udp")] = LoopbackTarget(label, "udp", address, udp.getsockname()[1])
        self._threads.extend((
            threading.Thread(target=self._serve_tcp, args=(tcp, label), daemon=True),
            threading.Thread(target=self._serve_udp, args=(udp, label), daemon=True),
        ))
        for thread in self._threads[-2:]:
            thread.start()

    def _serve_tcp(self, listener: socket.socket, family: str) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._counter_lock:
                self._received[f"{family}-tcp"] += 1
            with connection:
                connection.settimeout(_SOCKET_TIMEOUT)
                try:
                    data = connection.recv(256)
                    if data == _PAYLOAD:
                        connection.sendall(data)
                except OSError:
                    pass

    def _serve_udp(self, listener: socket.socket, family: str) -> None:
        while not self._stop.is_set():
            try:
                data, peer = listener.recvfrom(257)
            except socket.timeout:
                continue
            except OSError:
                return
            with self._counter_lock:
                self._received[f"{family}-udp"] += 1
            if data == _PAYLOAD:
                try:
                    listener.sendto(data, peer)
                except OSError:
                    return

    def verify_host_baselines(self, *, timeout: float = 1.0) -> dict[str, bool]:
        """Verify TCP connect/echo and UDP echo for all four explicit targets."""
        if self._closed or len(self._targets) != 4:
            raise SandboxSetupError("Loopback topology is not fully running.")
        results: dict[str, bool] = {}
        for target in self.targets:
            family = socket.AF_INET if target.family == "ipv4" else socket.AF_INET6
            address = target.socket_address()
            key = f"{target.family}-{target.transport}"
            kind = socket.SOCK_STREAM if target.transport == "tcp" else socket.SOCK_DGRAM
            with socket.socket(family, kind) as client:
                client.settimeout(timeout)
                if target.transport == "tcp":
                    client.connect(address)
                    client.sendall(_PAYLOAD)
                    results[key] = client.recv(256) == _PAYLOAD
                else:
                    client.sendto(_PAYLOAD, address)
                    response, _ = client.recvfrom(257)
                    results[key] = response == _PAYLOAD
            if not results[key]:
                raise SandboxSetupError(f"Host loopback baseline failed for {key}.")
        return results

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        for listener in self._sockets:
            try:
                listener.close()
            except OSError:
                pass
        for thread in self._threads:
            thread.join(timeout=1.0)
            if thread.is_alive():
                raise SandboxSetupError("A loopback baseline listener did not stop cleanly.")
        self._sockets.clear()
        self._threads.clear()

    def __enter__(self) -> "LoopbackHostTopology":
        return self.start()

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
