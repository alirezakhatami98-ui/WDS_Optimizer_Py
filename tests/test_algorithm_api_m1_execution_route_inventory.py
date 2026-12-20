"""M1 tests for the retired legacy plugin route and current Worker boundary."""
from __future__ import annotations

import ast
from pathlib import Path

from wds_optimizer.plugins import (
    discover_plugins,
    load_plugin_from_file,
    plugin_execution_available,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPOSITORY_ROOT / "src" / "wds_optimizer"


def _module(relative_path: str) -> ast.Module:
    path = SOURCE_ROOT / relative_path
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _function(module: ast.Module, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    matches = [
        node for node in ast.walk(module)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    ]
    assert len(matches) == 1, f"Expected exactly one function named {name!r}"
    return matches[0]


def _calls(function: ast.AST, name: str) -> bool:
    return any(
        isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == name)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == name)
        )
        for node in ast.walk(function)
    )


def test_m1_discovery_does_not_read_import_or_execute_plugin_source(
    tmp_path, monkeypatch
):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    marker = tmp_path / "must-not-exist.txt"
    plugin = plugin_dir / "probe.py"
    plugin.write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed', encoding='utf-8')\n"
        "ALGORITHM_META = {}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(plugin_dir))
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)

    report = discover_plugins()

    assert report.enabled is False
    assert report.loaded == []
    assert report.failed == []
    assert report.skipped == []
    assert any("isolated Worker" in warning for warning in report.warnings)
    assert plugin.exists()
    assert not marker.exists()


def test_m1_legacy_loader_is_fail_closed_and_contains_no_import_path():
    plugins = _module("plugins.py")
    imports = []
    for node in ast.walk(plugins):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    assert not any(name == "importlib" or name.startswith("importlib.") for name in imports)
    assert not any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "_import_module_from_path"
        for node in ast.walk(plugins)
    )
    loader = _function(plugins, "load_plugin_from_file")
    discovery = _function(plugins, "discover_plugins")
    assert not _calls(loader, "exec_module")
    assert not _calls(loader, "_import_module_from_path")
    assert not _calls(discovery, "load_plugin_from_file")
    assert plugin_execution_available() is False

    # Direct calls to the compatibility loader are also fail-closed.
    result = load_plugin_from_file("does-not-need-to-exist.py")
    assert result.status == "skipped"
    assert "isolated Worker" in result.error


def test_m1_inventory_tracks_builtin_runner_callers():
    """The legacy runner remains for trusted built-ins, not user plugin files."""
    assert _calls(_function(_module("api.py"), "run_optimization"), "run_experiment")
    assert _calls(
        _function(_module("sensitivity/runner.py"), "run_single_sweep"),
        "run_experiment",
    )
    assert _calls(
        _function(_module("sensitivity/batch.py"), "run_batch_sweep"),
        "run_experiment",
    )
    app = _module("app/streamlit_app.py")
    assert _calls(app, "run_experiment")
    cli = _module("cli.py")
    assert _calls(_function(cli, "cmd_run"), "run_optimization")


def test_m1_inventory_confirms_sandbox_coordinator_is_not_product_wired():
    coordinator = SOURCE_ROOT / "algorithm_api" / "sandbox" / "run_coordinator.py"
    references: list[str] = []
    for path in SOURCE_ROOT.rglob("*.py"):
        if path == coordinator:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "SandboxRunCoordinator":
                references.append(str(path.relative_to(SOURCE_ROOT)))
            elif isinstance(node, ast.Attribute) and node.attr == "SandboxRunCoordinator":
                references.append(str(path.relative_to(SOURCE_ROOT)))
    assert references == []


def test_m1_inventory_confirms_api_v2_runner_has_no_product_call_site():
    references: list[str] = []
    for path in SOURCE_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "run_algorithm":
                references.append(str(path.relative_to(SOURCE_ROOT)))
            elif isinstance(node.func, ast.Attribute) and node.func.attr == "run_algorithm":
                references.append(str(path.relative_to(SOURCE_ROOT)))
    assert references == []
