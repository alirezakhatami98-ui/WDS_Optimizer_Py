"""Import-boundary regression tests for the API v2 Worker runtime."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPOSITORY_ROOT / "src"


def _subprocess_environment() -> dict[str, str]:
    environment = os.environ.copy()
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        str(SOURCE_ROOT)
        if not existing
        else os.pathsep.join((str(SOURCE_ROOT), existing))
    )
    return environment


def test_api_v2_runner_import_does_not_load_host_or_gui_modules():
    script = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "src"))
import wds_optimizer.algorithm_api.runner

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
assert not loaded, f"Worker import boundary violated: {loaded}"
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=REPOSITORY_ROOT,
        env=_subprocess_environment(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, (
        "Fresh-process Worker import check failed.\n"
        f"stdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )


def test_package_root_keeps_legacy_api_exports_lazy():
    script = """
import sys
import wds_optimizer

assert wds_optimizer.__version__ == "0.2.0"
assert "wds_optimizer.api" not in sys.modules
assert "wntr" not in sys.modules

# Accessing a legacy public symbol must still resolve through api.py.
assert callable(wds_optimizer.run_optimization)
assert "wds_optimizer.api" in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPOSITORY_ROOT,
        env=_subprocess_environment(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, (
        "Legacy public API compatibility check failed.\n"
        f"stdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )
