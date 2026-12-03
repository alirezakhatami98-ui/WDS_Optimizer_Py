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
    def __init__(self, sids):
        self.sids = tuple(sids)
        self.calls = 0

    def get_loopback_exempt_sids(self):
        self.calls += 1
        return self.sids


@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setattr(windows_appcontainer.sys, "platform", "win32")
    return windows_appcontainer.create_run_appcontainer_profile(_api=FakeProfileApi())


def test_loopback_exemption_inspection_matches_sid_case_insensitively(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    api = FakeNetworkApi(("S-1-15-2-999", "s-1-15-2-123"))

    state = windows_network.inspect_appcontainer_loopback_exemption(profile, _api=api)

    assert state.appcontainer_sid == "s-1-15-2-123"
    assert state.exempt is True
    assert api.calls == 1


def test_loopback_exemption_inspection_reports_not_exempt(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    api = FakeNetworkApi(("S-1-15-2-999",))

    state = windows_network.inspect_appcontainer_loopback_exemption(profile, _api=api)

    assert state.exempt is False


def test_loopback_exemption_inspection_does_not_mutate_network_policy(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    api = FakeNetworkApi(())

    windows_network.inspect_appcontainer_loopback_exemption(profile, _api=api)

    assert api.calls == 1
    assert not hasattr(api, "set_loopback_exempt_sids")


def test_loopback_exemption_inspection_requires_open_owned_profile(profile, monkeypatch):
    monkeypatch.setattr(windows_probe, "_sid_to_string", lambda sid: "S-1-15-2-123")
    profile.close()

    with pytest.raises(SandboxSetupError, match="open AppContainer"):
        windows_network.inspect_appcontainer_loopback_exemption(
            profile, _api=FakeNetworkApi(())
        )


def test_native_network_inspection_is_windows_only(monkeypatch):
    monkeypatch.setattr(windows_network.sys, "platform", "linux")

    with pytest.raises(SandboxUnavailableError):
        windows_network._CtypesNetworkIsolationApi()
