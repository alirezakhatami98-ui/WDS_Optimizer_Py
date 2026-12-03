"""Read-only AppContainer network-isolation diagnostics.

The native loopback-exemption query is shared with the test-only network probe
so that the Windows API's documented allocation/freeing contract has one
implementation. This module never changes Windows network policy.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .errors import SandboxSetupError
from .windows_appcontainer import WindowsAppContainerProfile


class _NetworkIsolationApi(Protocol):
    def is_loopback_exempt(self, sid: object) -> bool:
        ...


class _CtypesNetworkIsolationApi:
    """Adapter over the native query implemented by windows_network_probe."""

    def is_loopback_exempt(self, sid: object) -> bool:
        from .windows_network_probe import inspect_appcontainer_loopback_exemption

        return inspect_appcontainer_loopback_exemption(sid)


@dataclass(frozen=True)
class AppContainerLoopbackState:
    """OS-reported loopback exemption state for one AppContainer identity."""

    appcontainer_sid: str
    exempt: bool


def inspect_appcontainer_loopback_exemption(
    profile: WindowsAppContainerProfile,
    *,
    _api: _NetworkIsolationApi | None = None,
) -> AppContainerLoopbackState:
    """Read the OS loopback exemption list and match the supplied profile SID.

    This is observation only. It never calls a network-policy mutation API.
    Failure to inspect is not interpreted as "not exempt".
    """
    if not isinstance(profile, WindowsAppContainerProfile) or profile.is_closed:
        raise SandboxSetupError("An open AppContainer profile is required.")
    from .windows_probe import _sid_to_string

    sid_text = _sid_to_string(profile.sid)
    api = _api if _api is not None else _CtypesNetworkIsolationApi()
    return AppContainerLoopbackState(
        appcontainer_sid=sid_text.casefold(),
        exempt=bool(api.is_loopback_exempt(profile.sid)),
    )
