import ctypes
import platform
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox import windows


class FakeLibrary:
    def __init__(self, names):
        for name in names:
            setattr(self, name, object())


def test_non_windows_host_fails_diagnostic_closed(monkeypatch):
    monkeypatch.setattr(windows.sys, "platform", "linux")
    result = windows.inspect_windows_host()

    assert result.is_windows is False
    assert result.has_required_apis is False
    assert result.available_apis == ()
    assert result.issues == ("Windows sandbox backend requires a Windows host.",)


def test_windows_diagnostic_reports_missing_library_and_apis(monkeypatch):
    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(windows.platform, "version", lambda: "10.0.19045")
    monkeypatch.setattr(windows.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(
        windows, "_load_library",
        lambda name: FakeLibrary(windows._REQUIRED_APIS[name])
        if name == "kernel32" else None,
    )

    result = windows.inspect_windows_host()

    assert result.is_windows is True
    assert result.version == "10.0.19045"
    assert result.build == 19045
    assert result.architecture == "AMD64"
    assert result.api_libraries_available is False
    assert "kernel32.CreateProcessW" in result.available_apis
    assert "userenv.CreateAppContainerProfile" in result.missing_apis
    assert "advapi32.SetEntriesInAclW" in result.missing_apis
    assert result.issues == ("One or more required Windows APIs are unavailable.",)


def test_windows_diagnostic_reports_all_required_apis(monkeypatch):
    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(windows.platform, "version", lambda: "10.0.22631")
    monkeypatch.setattr(windows.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(
        windows, "_load_library",
        lambda name: FakeLibrary(windows._REQUIRED_APIS[name]),
    )

    result = windows.inspect_windows_host()

    assert result.is_windows is True
    assert result.build == 22631
    assert result.has_required_apis is True
    assert result.api_libraries_available is True
    assert result.missing_apis == ()
    assert result.issues == ()


def test_windows_diagnostic_handles_unparseable_build(monkeypatch):
    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(windows.platform, "version", lambda: "unknown")
    monkeypatch.setattr(windows.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(
        windows, "_load_library",
        lambda name: FakeLibrary(windows._REQUIRED_APIS[name]),
    )

    result = windows.inspect_windows_host()

    assert result.is_windows is True
    assert result.build is None
    assert "Windows build number could not be determined." in result.issues
