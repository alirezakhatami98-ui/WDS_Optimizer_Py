"""Tests for the fail-closed trusted Worker bootstrap."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = (
    REPOSITORY_ROOT
    / "src"
    / "wds_optimizer"
    / "algorithm_api"
    / "sandbox"
    / "worker_bootstrap.py"
)


def _run_bootstrap(*arguments: str, isolated: bool = True):
    command = [sys.executable]
    if isolated:
        command.extend(["-I", "-S"])
    command.extend([str(BOOTSTRAP), *arguments])
    return subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )


def test_bootstrap_self_check_runs_in_isolated_no_site_subprocess():
    completed = _run_bootstrap("--self-check")

    assert completed.returncode == 0, (
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_bootstrap_rejects_non_isolated_interpreter():
    completed = _run_bootstrap("--self-check", isolated=False)

    assert completed.returncode == 78
    assert "isolated, no-site flags" in completed.stderr


def test_bootstrap_rejects_unrecognized_arguments_without_dispatch():
    completed = _run_bootstrap("--execute", "untrusted.py")

    assert completed.returncode == 64
    assert "unsupported bootstrap arguments" in completed.stderr


def test_bootstrap_does_not_dispatch_runtime_without_implementation():
    completed = _run_bootstrap()

    assert completed.returncode == 78
    assert "runtime dispatch is not implemented" in completed.stderr


def test_bootstrap_validation_does_not_import_host_or_gui_modules():
    script = f"""
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("wds_worker_bootstrap", {str(BOOTSTRAP)!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
root = module.validate_bootstrap_environment()

assert sys.dont_write_bytecode is True
assert root.is_absolute()
assert str(root) not in sys.path
forbidden = (
    "wds_optimizer.api",
    "wds_optimizer.hydraulics",
    "wntr",
    "streamlit",
    "plotly",
)
loaded = sorted(
    name
    for name in sys.modules
    if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden)
)
assert not loaded, f"forbidden imports: {{loaded}}"
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script],
        cwd=REPOSITORY_ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, (
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
