"""Tests for fail-closed GUI integration of user-supplied plugins."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.plugins import _reset_for_tests, discover_plugins


with patch("streamlit.set_page_config"):
    from wds_optimizer.app import streamlit_app
    from wds_optimizer.app.streamlit_app import (
        _algo_display_label, _discover_plugins_if_needed,
    )


class FakeSessionState(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key, value):
        self[key] = value


@pytest.fixture(autouse=True)
def isolated_plugins(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(plugin_dir))
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)
    _reset_for_tests()
    yield plugin_dir
    _reset_for_tests()


def test_algo_label_builtin():
    for short_id in ("GA", "PSO", "DE", "SADE"):
        label = _algo_display_label(short_id)
        assert not label.startswith("[P]")
        assert short_id in label or label == short_id


def test_user_plugin_is_not_discovered_or_registered(isolated_plugins):
    marker = isolated_plugins.parent / "plugin-imported.txt"
    (isolated_plugins / "gui_plugin.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n"
        "ALGORITHM_META = {'short_id': 'GuiTestAlgo'}\n",
        encoding="utf-8",
    )

    report = discover_plugins()

    assert report.enabled is False
    assert "GuiTestAlgo" not in ALGORITHM_REGISTRY
    assert _algo_display_label("GuiTestAlgo") == "GuiTestAlgo"
    assert not marker.exists()


def test_algo_label_unknown_id():
    assert _algo_display_label("NotARealAlgo") == "NotARealAlgo"


def test_discover_runs_once(isolated_plugins, monkeypatch):
    fake = FakeSessionState()
    monkeypatch.setattr("streamlit.session_state", fake)
    call_count = {"n": 0}
    original = streamlit_app.discover_plugins

    def counting_discover(*args, **kwargs):
        call_count["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(streamlit_app, "discover_plugins", counting_discover)
    _discover_plugins_if_needed()
    assert fake["_plugins_discovered"] is True
    assert call_count["n"] == 1
    _discover_plugins_if_needed()
    assert call_count["n"] == 1


def test_discover_survives_exception(isolated_plugins, monkeypatch):
    fake = FakeSessionState()
    monkeypatch.setattr("streamlit.session_state", fake)

    def boom(*args, **kwargs):
        raise RuntimeError("simulated discovery failure")

    monkeypatch.setattr(streamlit_app, "discover_plugins", boom)
    _discover_plugins_if_needed()
    assert fake["_plugins_discovered"] is True
    assert "simulated discovery failure" in fake["_plugins_error"]
