"""Tests for the GUI-integration helpers of the plugin system.

Does not exercise Streamlit rendering. Covers:
- _algo_display_label for built-in and plugin algorithms
- manifest restoration runs once per Streamlit session
"""
from __future__ import annotations

import textwrap
from unittest.mock import patch

import pytest

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.plugins import (
    PluginLoadReport, _reset_for_tests, load_plugin_from_file,
)


with patch("streamlit.set_page_config"):
    from wds_optimizer.app import streamlit_app
    from wds_optimizer.app.streamlit_app import (
        _algo_display_label, _restore_registered_plugins_if_needed,
    )


VALID_PLUGIN = textwrap.dedent("""\
    ALGORITHM_META = {
        "short_id": "GuiTestAlgo",
        "display_name": "My Gui Test Algo",
        "category": "Custom",
        "paper_faithful": False,
        "description": "GUI test.",
        "references": ["-"],
        "params": [],
        "constraint_policy": "deb_prefers",
        "api_version": 1,
    }
    def run(problem, config, *, progress_callback=None,
            cancel_callback=None, meta=None):
        return 0.0, None, None, True
""")


class FakeSessionState(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)
    def __setattr__(self, k, v):
        self[k] = v


@pytest.fixture(autouse=True)
def isolated_plugins(tmp_path, monkeypatch):
    pdir = tmp_path / "plugins"
    pdir.mkdir()
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(pdir))  # ignored legacy path
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "wds-data"))
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)
    _reset_for_tests()
    yield pdir
    _reset_for_tests()


# ---------------------------------------------------------------------
#  _algo_display_label
# ---------------------------------------------------------------------

def test_algo_label_builtin():
    for sid in ("GA", "PSO", "DE", "SADE"):
        label = _algo_display_label(sid)
        assert not label.startswith("[P]")
        assert sid in label or label == sid


def test_algo_label_plugin(isolated_plugins):
    p = isolated_plugins / "gui.py"
    p.write_text(VALID_PLUGIN, encoding="utf-8")
    result = load_plugin_from_file(p, trust=True)
    assert result.status == "loaded"

    label = _algo_display_label("GuiTestAlgo")
    assert label.startswith("[P]")
    assert "My Gui Test Algo" in label


def test_algo_label_unknown_id():
    """Unknown id falls back to the id itself (defensive)."""
    assert _algo_display_label("NotARealAlgo") == "NotARealAlgo"


# ---------------------------------------------------------------------
#  _restore_registered_plugins_if_needed
# ---------------------------------------------------------------------

def test_restore_runs_once(monkeypatch):
    fake = FakeSessionState()
    monkeypatch.setattr("streamlit.session_state", fake)

    call_count = {"n": 0}

    def counting_restore(*args, **kwargs):
        call_count["n"] += 1
        return PluginLoadReport()

    monkeypatch.setattr(
        streamlit_app, "restore_registered_plugins", counting_restore,
    )

    _restore_registered_plugins_if_needed()
    assert fake["_plugins_discovered"] is True
    assert call_count["n"] == 1

    _restore_registered_plugins_if_needed()
    assert call_count["n"] == 1


def test_restore_survives_exception(monkeypatch):
    fake = FakeSessionState()
    monkeypatch.setattr("streamlit.session_state", fake)

    def boom(*args, **kwargs):
        raise RuntimeError("simulated registry failure")

    monkeypatch.setattr(streamlit_app, "restore_registered_plugins", boom)

    _restore_registered_plugins_if_needed()
    assert fake["_plugins_discovered"] is True
    assert "simulated registry failure" in fake["_plugins_error"]



def test_algorithm_manager_exposes_read_only_source_viewer_and_refresh():
    source = streamlit_app.__file__
    app_text = __import__("pathlib").Path(source).read_text(encoding="utf-8")

    assert 'key=f"plugin_refresh_{index}"' in app_text
    assert "refresh_registered_plugin(source" in app_text
    assert 'st.text_input(\n                        "Search within source"' in app_text
    assert 'language="python"' in app_text
    assert "line_numbers=True" in app_text
    assert "Read-only Python source" in app_text
    assert "tokenize.detect_encoding" in app_text
    assert "Update available" in app_text
    assert "Validation failed" in app_text
    assert "Source missing" in app_text
    assert "Trust required" in app_text



def test_algorithm_manager_dialog_survives_fragment_reruns():
    app_text = __import__("pathlib").Path(streamlit_app.__file__).read_text(
        encoding="utf-8"
    )
    start = app_text.index('@st.dialog("Algorithm Manager"')
    end = app_text.index('@st.dialog("Constraint Handling"', start)
    dialog_source = app_text[start:end]

    # The Manage button sets a one-shot flag; main consumes it before
    # invoking the dialog. Search and other widgets can then rerun the
    # dialog fragment without depending on the button's transient value.
    sidebar_start = app_text.index('key="open_algorithm_manager"')
    sidebar_end = app_text.index('if not algo:', sidebar_start)
    sidebar_source = app_text[sidebar_start:sidebar_end]
    assert 'st.session_state["algorithm_manager_dialog_open"] = True' in sidebar_source
    assert "_algorithm_manager_dialog()" not in sidebar_source
    main_source = app_text[app_text.index("def main():"):]
    assert 'st.session_state.pop("algorithm_manager_dialog_open", False)' in main_source
    assert "_algorithm_manager_dialog()" in main_source

    # Dialog widgets must not force a full-app rerun.
    assert "st.rerun(" not in dialog_source
    assert 'key=f"plugin_refresh_{index}"' in dialog_source
    assert 'key=f"plugin_source_search_{sid}"' in dialog_source
    assert 'key="plugin_inspect_register"' in dialog_source


def test_refresh_unchanged_status_is_not_hidden_by_enabled_state():
    app_text = __import__("pathlib").Path(streamlit_app.__file__).read_text(
        encoding="utf-8"
    )
    unchanged_pos = app_text.index('refresh_state.get("status") == "unchanged"')
    enabled_pos = app_text.index('elif sid in plugin_ids:', unchanged_pos)
    assert unchanged_pos < enabled_pos
    assert "This exact revision is also enabled for the current session." in app_text
