import ctypes

import pytest

from wds_optimizer.algorithm_api.sandbox import windows_appcontainer, windows_network, windows_probe
from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError


class FakeProfileApi:
    def create_profile(self, name, display_name, description):
        return 0, ctypes.c_void_p(0x1234)

    def delete_profile(self, name):
        return 0

    def free_sid(self, sid):
        pass


class FakeNetworkApi:
    def __init__(self, exempt):
        self.exempt = exempt
        self.calls = []

    def is_loopback_exempt(self, sid):
        self.calls.append(sid)
        return self.exempt


@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")
    return windows_appcontainer.create_run_appcontainer_profile(_api=FakeProfileApi())


def test_loopback_exemption_inspection_uses_exact_profile_sid(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    api = FakeNetworkApi(True)

    state = windows_network.inspect_appcontainer_loopback_exemption(profile, _api=api)

    assert state.appcontainer_sid == "s-1-15-2-123"
    assert state.exempt is True
    assert api.calls == [profile.sid]


def test_loopback_exemption_inspection_reports_not_exempt(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    api = FakeNetworkApi(False)

    state = windows_network.inspect_appcontainer_loopback_exemption(profile, _api=api)

    assert state.exempt is False


def test_loopback_exemption_inspection_does_not_mutate_network_policy(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    api = FakeNetworkApi(False)

    windows_network.inspect_appcontainer_loopback_exemption(profile, _api=api)

    assert api.calls == [profile.sid]
    assert not hasattr(api, "set_loopback_exempt_sids")


def test_loopback_exemption_inspection_requires_open_owned_profile(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    profile.close()

    with pytest.raises(SandboxSetupError, match="open AppContainer"):
        windows_network.inspect_appcontainer_loopback_exemption(
            profile, _api=FakeNetworkApi(False)
        )


def test_native_network_inspection_is_windows_only(monkeypatch):
    from wds_optimizer.algorithm_api.sandbox import windows_network_probe

    monkeypatch.setattr(windows_network_probe.sys, "platform", "linux")

    with pytest.raises(SandboxUnavailableError):
        windows_network_probe.inspect_appcontainer_loopback_exemption(
            ctypes.c_void_p(0x1234)
        )
