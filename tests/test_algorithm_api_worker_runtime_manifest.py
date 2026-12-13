"""Tests for fail-closed validation of the curated Worker runtime manifest."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

from wds_optimizer.algorithm_api.sandbox.worker_bootstrap import (
    WorkerBootstrapError,
    verify_runtime_manifest,
)


def _make_runtime(root: Path) -> dict:
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    wheel_hashes = {
        (3, 11): "e8213002e427c69c45a52bbd94163084025f533a55a59d6f9c5b820774ef3303",
        (3, 12): "c1f9540be57940698ed329904db803cf7a402f3fc200bfe599334c9bd84a40b2",
        (3, 13): "b0544343a702fa80c95ad5d3d608ea3599dd54d4632df855e4c8d24eb6ecfa1c",
    }
    files = {
        "worker_bootstrap.py": b"# trusted bootstrap\n",
        "wds_optimizer/__init__.py": b'__version__ = "0.2.0"\n',
        "wds_optimizer/algorithm_api/__init__.py": b"",
        "wds_optimizer/algorithm_api/context.py": b"# context\n",
        "wds_optimizer/algorithm_api/models.py": b"# models\n",
        "wds_optimizer/algorithm_api/metadata.py": b"# metadata\n",
        "wds_optimizer/algorithm_api/runner.py": b"# runner\n",
        "wds_optimizer/algorithm_api/sandbox/__init__.py": b"# sandbox\n",
        "wds_optimizer/algorithm_api/sandbox/errors.py": b"# errors\n",
        "wds_optimizer/algorithm_api/sandbox/protocol.py": b"# protocol\n",
        "wds_optimizer/algorithm_api/sandbox/ipc.py": b"# ipc\n",
        "wds_optimizer/algorithm_api/sandbox/evaluator_rpc_dto.py": b"# evaluator rpc dto\n",
        "wds_optimizer/algorithm_api/sandbox/remote_evaluator.py": b"# remote evaluator\n",
        "numpy/__init__.py": b"__version__ = '2.2.6'\n",
        "numpy-2.2.6.dist-info/METADATA": b"Name: numpy\nVersion: 2.2.6\n",
        "numpy-2.2.6.dist-info/RECORD": b"",
        "numpy.libs/test-native.dll": b"test native placeholder",
    }
    entries = []
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        entries.append({
            "path": relative,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "origin": "test-fixture",
        })
    manifest = {
        "format": "wds-worker-runtime-manifest",
        "format_version": 1,
        "api_version": 2,
        "python": {
            "minimum": "3.11",
            "maximum_exclusive": "3.14",
            "target": version,
            "implementation": "CPython",
            "platform": "win_amd64",
        },
        "numpy": {
            "required": True,
            "bundled": True,
            "version": "2.2.6",
            "wheel": f"numpy-2.2.6-{tag}-{tag}-win_amd64.whl",
            "wheel_sha256": wheel_hashes[(sys.version_info.major, sys.version_info.minor)],
        },
        "plugin_execution_enabled": False,
        "files": entries,
    }
    (root / "worker-runtime-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return manifest


@pytest.fixture
def windows_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    root = tmp_path / "runtime"
    root.mkdir()
    manifest = _make_runtime(root)
    return root, manifest


def test_manifest_verifies_all_listed_runtime_files(windows_runtime):
    root, manifest = windows_runtime

    verified = verify_runtime_manifest(root)

    assert verified == manifest


def test_manifest_rejects_modified_runtime_file(windows_runtime):
    root, _ = windows_runtime
    # Keep the byte length unchanged so this test reaches the SHA-256 check.
    (root / "wds_optimizer/algorithm_api/runner.py").write_bytes(b"# foobar\n")

    with pytest.raises(WorkerBootstrapError, match="SHA-256 mismatch"):
        verify_runtime_manifest(root)


def test_manifest_rejects_path_traversal(windows_runtime):
    root, manifest = windows_runtime
    manifest["files"][0]["path"] = "../outside.py"
    (root / "worker-runtime-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    with pytest.raises(WorkerBootstrapError, match="unsafe file path"):
        verify_runtime_manifest(root)


def test_manifest_rejects_plugin_execution_policy_enabled(windows_runtime):
    root, manifest = windows_runtime
    manifest["plugin_execution_enabled"] = True
    (root / "worker-runtime-manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    with pytest.raises(WorkerBootstrapError, match="identity or policy"):
        verify_runtime_manifest(root)


def test_manifest_rejects_duplicate_json_keys(windows_runtime):
    root, _ = windows_runtime
    (root / "worker-runtime-manifest.json").write_text(
        '{"format":"wds-worker-runtime-manifest",'
        '"format":"wds-worker-runtime-manifest"}',
        encoding="utf-8",
    )

    with pytest.raises(WorkerBootstrapError, match="duplicate JSON key"):
        verify_runtime_manifest(root)


def test_manifest_rejects_unlisted_runtime_file(windows_runtime):
    root, _ = windows_runtime
    (root / "wds_optimizer/algorithm_api/unlisted.py").write_text(
        "# not in manifest\n", encoding="utf-8"
    )

    with pytest.raises(WorkerBootstrapError, match="inventory differs"):
        verify_runtime_manifest(root)
