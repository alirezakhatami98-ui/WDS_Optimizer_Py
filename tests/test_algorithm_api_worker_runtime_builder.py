"""Tests for the curated API v2 Worker runtime builder."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
    WorkerRuntimeBuildError,
    build_worker_runtime,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_RUNTIME_FILES = {
    "worker_bootstrap.py",
    "worker-runtime-manifest.json",
    "wds_optimizer/__init__.py",
    "wds_optimizer/algorithm_api/__init__.py",
    "wds_optimizer/algorithm_api/context.py",
    "wds_optimizer/algorithm_api/models.py",
    "wds_optimizer/algorithm_api/runner.py",
}


def test_builder_creates_only_the_explicit_curated_file_set(tmp_path):
    destination = tmp_path / "worker-runtime"
    result = build_worker_runtime(destination)

    assert result == destination.resolve()
    actual_files = {
        path.relative_to(result).as_posix()
        for path in result.rglob("*")
        if path.is_file()
    }
    assert actual_files == EXPECTED_RUNTIME_FILES

    forbidden = (
        "api.py",
        "evaluator.py",
        "runtime.py",
        "hydraulics",
        "wntr",
        "streamlit",
        "plotly",
    )
    assert not any(
        token in path.lower()
        for path in actual_files
        for token in forbidden
    )


def test_builder_manifest_hashes_match_the_packaged_files(tmp_path):
    runtime = build_worker_runtime(tmp_path / "runtime")
    manifest = json.loads(
        (runtime / "worker-runtime-manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert manifest["format"] == "wds-worker-runtime-manifest"
    assert manifest["format_version"] == 1
    assert manifest["api_version"] == 2
    assert manifest["plugin_execution_enabled"] is False
    assert manifest["numpy"] == {
        "required": True,
        "bundled": False,
        "note": (
            "NumPy must be supplied by a separately verified, "
            "product-controlled runtime layout."
        ),
    }

    for entry in manifest["files"]:
        content = (runtime / entry["path"]).read_bytes()
        assert len(content) == entry["size"]
        assert hashlib.sha256(content).hexdigest() == entry["sha256"]


def test_packaged_bootstrap_self_check_succeeds_without_site_or_host_path(
    tmp_path,
):
    runtime = build_worker_runtime(tmp_path / "runtime")
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(runtime / "worker_bootstrap.py"),
            "--self-check",
        ],
        cwd=REPOSITORY_ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, (
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_builder_refuses_to_overwrite_an_existing_destination(tmp_path):
    destination = tmp_path / "runtime"
    destination.mkdir()
    marker = destination / "keep.txt"
    marker.write_text("keep", encoding="utf-8")

    with pytest.raises(WorkerRuntimeBuildError, match="already exists"):
        build_worker_runtime(destination)

    assert marker.read_text(encoding="utf-8") == "keep"
