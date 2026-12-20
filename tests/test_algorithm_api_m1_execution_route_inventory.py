"""M1 characterization tests for algorithm discovery and execution routes.

These tests deliberately document the current legacy Host-side plugin route.
They do not endorse that route as secure. Replace the characterization with
denial/Worker-boundary assertions when the legacy route is retired.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

from wds_optimizer.plugins import discover_plugins, reset_plugins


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


def test_m1_characterization_legacy_discovery_executes_plugin_before_validation(
    tmp_path: Path, monkeypatch
):
    """A harmless temporary marker proves import-time code runs in the Host."""
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    marker = tmp_path / "executed-by-host.txt"
    plugin = plugin_dir / "invalid_but_executable.py"
    plugin.write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text(str(__import__('os').getpid()), "
        "encoding='utf-8')\n"
        "ALGORITHM_META = {}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("WDS_OPTIMIZER_PLUGINS_DIR", str(plugin_dir))
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)
    reset_plugins()
    try:
        report = discover_plugins()
        assert report.loaded == []
        assert len(report.failed) == 1
        assert marker.read_text(encoding="utf-8") == str(os.getpid())
    finally:
        reset_plugins()


def test_m1_inventory_tracks_the_legacy_host_import_and_dispatch_chain():
    """Keep the known legacy import -> registry -> callable route visible."""
    plugins = _module("plugins.py")
    assert _calls(_function(plugins, "_import_module_from_path"), "exec_module")
    assert _calls(_function(plugins, "load_plugin_from_file"), "_import_module_from_path")
    assert _calls(_function(plugins, "discover_plugins"), "load_plugin_from_file")

    runner = _function(_module("experiments/runner.py"), "run_experiment")
    registry_callable_assignment = False
    for node in ast.walk(runner):
        if not isinstance(node, ast.Assign) or not any(
            isinstance(target, ast.Name) and target.id == "algo_fn"
            for target in node.targets
        ):
            continue
        value = node.value
        if not isinstance(value, ast.Subscript):
            continue
        if not isinstance(value.slice, ast.Constant) or value.slice.value != "run":
            continue
        entry = value.value
        if (
            isinstance(entry, ast.Subscript)
            and isinstance(entry.value, ast.Name)
            and entry.value.id == "ALGORITHM_REGISTRY"
            and isinstance(entry.slice, ast.Name)
            and entry.slice.id == "algo"
        ):
            registry_callable_assignment = True
            break
    assert registry_callable_assignment
    assert _calls(runner, "algo_fn")


def test_m1_inventory_tracks_legacy_runner_callers():
    """GUI, API and sensitivity entry points still reach run_experiment."""
    assert _calls(_function(_module("api.py"), "run_optimization"), "run_experiment")
    assert _calls(_function(_module("sensitivity/runner.py"), "run_single_sweep"), "run_experiment")
    assert _calls(_function(_module("sensitivity/batch.py"), "run_batch_sweep"), "run_experiment")

    app = _module("app/streamlit_app.py")
    assert _calls(app, "run_experiment")
    assert _calls(app, "discover_plugins")
    assert _calls(app, "load_plugin_from_file")

    cli = _module("cli.py")
    assert _calls(_function(cli, "main"), "discover_plugins")
    assert _calls(_function(cli, "cmd_plugins_load"), "load_plugin_from_file")
    assert _calls(_function(cli, "cmd_run"), "run_optimization")


def test_m1_inventory_confirms_sandbox_coordinator_is_not_product_wired():
    """The coordinator exists, but no other production module composes it."""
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
    """The API v2 callable runner is not yet connected to production dispatch."""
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
