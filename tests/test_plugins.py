"""Tests for fail-closed user plugin discovery and loading."""
from __future__ import annotations
from pathlib import Path

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer.plugins import (
    _reset_for_tests,
    discover_plugins,
    get_plugin_short_ids,
    last_report,
    load_plugin_from_file,
    plugin_execution_available,
    plugins_dir,
    plugins_enabled,
)


def _write(directory: Path, name: str, source: str) -> Path:
    path = directory / name
    path.write_text(source, encoding="utf-8")
    return path


def test_plugins_dir_uses_environment_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(tmp_path))
    assert plugins_dir() == tmp_path.resolve()


def test_plugins_dir_default(monkeypatch):
    monkeypatch.delenv("WDS_OPTIMIZER_PLUGINS_DIR", raising=False)
    assert plugins_dir() == Path.home() / ".wds_optimizer" / "plugins"


def test_plugins_enabled_reflects_environment_preference(monkeypatch):
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)
    assert plugins_enabled() is True
    monkeypatch.setenv("WDS_OPTIMIZER_DISABLE_PLUGINS", "1")
    assert plugins_enabled() is False


def test_plugin_execution_is_unavailable_until_worker_dispatch_is_verified():
    assert plugin_execution_available() is False
    assert get_plugin_short_ids() == set()


def test_load_plugin_returns_skipped_without_reading_or_executing_source(
    tmp_path,
):
    marker = tmp_path / "must-not-exist.txt"
    plugin = _write(
        tmp_path,
        "plugin.py",
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n"
        "ALGORITHM_META = {}\n",
    )
    result = load_plugin_from_file(plugin)
    assert result.status == "skipped"
    assert "isolated Worker" in result.error
    assert not marker.exists()
    assert "plugin.py" not in get_plugin_short_ids()

def test_load_plugin_returns_skipped_without_reading_or_executing_source(
    tmp_path,
):
    marker = tmp_path / "must-not-exist.txt"
    plugin = _write(
        tmp_path,
        "plugin.py",
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n",
    )
    result = load_plugin_from_file(plugin)
    assert result.status == "skipped"
    assert not marker.exists()


def test_cli_plugin_load_rejects_before_copying_source(tmp_path, monkeypatch, capsys):
    from argparse import Namespace

    from wds_optimizer.cli import EXIT_INVALID_INPUT, cmd_plugins_load

    source = _write(tmp_path, "candidate.py", "raise RuntimeError('must not run')\n")
    plugin_dir = tmp_path / "plugins"
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(plugin_dir))

    result = cmd_plugins_load(Namespace(path=str(source), force=True))

    assert result == EXIT_INVALID_INPUT
    assert not (plugin_dir / source.name).exists()
    assert "isolated Worker" in capsys.readouterr().err


def test_discovery_does_not_enumerate_or_execute_plugin_source(
    tmp_path, monkeypatch
):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    marker = tmp_path / "must-not-exist.txt"
    plugin = _write(
        plugin_dir,
        "plugin.py",
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n"
        "ALGORITHM_META = {}\n",
    )
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(plugin_dir))
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)
    _reset_for_tests()

    report = discover_plugins()

    assert report.enabled is False
    assert report.loaded == []
    assert report.failed == []
    assert report.skipped == []
    assert any("isolated Worker" in warning for warning in report.warnings)
    assert plugin.exists()
    assert not marker.exists()
    assert last_report() is report


def test_discovery_respects_environment_disable_without_touching_files(
    tmp_path, monkeypatch
):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    marker = tmp_path / "must-not-exist.txt"
    _write(
        plugin_dir,
        "plugin.py",
        f"open({str(marker)!r}, 'w', encoding='utf-8').write('executed')\n",
    )
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(plugin_dir))
    monkeypatch.setenv("WDS_OPTIMIZER_DISABLE_PLUGINS", "1")

    report = discover_plugins()

    assert report.enabled is False
    assert any("WDS_OPTIMIZER_DISABLE_PLUGINS" in item for item in report.warnings)
    assert not marker.exists()


def test_reset_plugins_preserves_builtin_algorithms():
    _reset_for_tests()
    assert {"GA", "PSO", "DE", "SADE"}.issubset(ALGORITHM_REGISTRY)
    assert get_plugin_short_ids() == set()
