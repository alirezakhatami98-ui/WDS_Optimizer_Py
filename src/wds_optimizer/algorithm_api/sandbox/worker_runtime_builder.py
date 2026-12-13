"""Build the curated, source-derived API v2 Worker package.

The builder copies an explicit allowlist only. It never imports copied modules,
executes plugin code, bundles NumPy, or modifies the Host source tree.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any


_RUNTIME_FILES = {
    "src/wds_optimizer/algorithm_api/context.py":
        "wds_optimizer/algorithm_api/context.py",
    "src/wds_optimizer/algorithm_api/models.py":
        "wds_optimizer/algorithm_api/models.py",
    "src/wds_optimizer/algorithm_api/runner.py":
        "wds_optimizer/algorithm_api/runner.py",
}
_PACKAGE_INIT = (
    '"""Curated API v2 package exposed to the isolated Worker."""\n'
    '__version__ = "0.2.0"\n'
)
_API_INIT = '"""Curated public API v2 Worker modules."""\n'


class WorkerRuntimeBuildError(RuntimeError):
    """Raised when the curated Worker runtime cannot be built safely."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_worker_runtime(destination: str | os.PathLike[str]) -> Path:
    """Create a new curated runtime directory and return its root.

    The destination must not already exist. The build is staged in a sibling
    temporary directory and renamed into place only after all files and the
    manifest have been written successfully.
    """
    destination_path = Path(destination).expanduser().resolve()
    if destination_path.exists():
        raise WorkerRuntimeBuildError(
            f"Destination already exists: {destination_path}"
        )

    # This file lives under src/wds_optimizer/algorithm_api/sandbox; the
    # repository root is therefore parents[4], while the allowlist below
    # deliberately records paths relative to that root.
    source_root = Path(__file__).resolve().parents[4]
    source_package = source_root / "src" / "wds_optimizer"
    required_source = (
        source_package / "__init__.py",
        source_package / "algorithm_api" / "runner.py",
    )
    if any(not path.is_file() or path.is_symlink() for path in required_source):
        raise WorkerRuntimeBuildError(
            "Required API v2 source package files are missing or symlinked."
        )

    destination_path.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(
            prefix=f".{destination_path.name}.staging-",
            dir=destination_path.parent,
        )
    )

    entries: list[dict[str, Any]] = []
    try:
        package_dir = staging / "wds_optimizer"
        api_dir = package_dir / "algorithm_api"
        api_dir.mkdir(parents=True)

        generated_files = {
            "wds_optimizer/__init__.py": _PACKAGE_INIT.encode("utf-8"),
            "wds_optimizer/algorithm_api/__init__.py": _API_INIT.encode("utf-8"),
        }
        for relative, content in generated_files.items():
            target = staging / relative
            target.write_bytes(content)
            entries.append({
                "path": relative,
                "size": len(content),
                "sha256": _sha256(content),
                "origin": "generated-minimal-package",
            })

        for source_relative, runtime_relative in sorted(_RUNTIME_FILES.items()):
            source = source_root / source_relative
            if not source.is_file() or source.is_symlink():
                raise WorkerRuntimeBuildError(
                    f"Required Worker source is missing or symlinked: "
                    f"{source_relative}"
                )
            content = source.read_bytes()
            target = staging / runtime_relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            entries.append({
                "path": runtime_relative,
                "size": len(content),
                "sha256": _sha256(content),
                "origin": source_relative,
            })

        bootstrap_source = Path(__file__).with_name("worker_bootstrap.py")
        if not bootstrap_source.is_file() or bootstrap_source.is_symlink():
            raise WorkerRuntimeBuildError(
                "Trusted Worker bootstrap source is missing or symlinked."
            )
        bootstrap_content = bootstrap_source.read_bytes()
        (staging / "worker_bootstrap.py").write_bytes(bootstrap_content)
        entries.append({
            "path": "worker_bootstrap.py",
            "size": len(bootstrap_content),
            "sha256": _sha256(bootstrap_content),
            "origin": "src/wds_optimizer/algorithm_api/sandbox/worker_bootstrap.py",
        })

        entries.sort(key=lambda item: item["path"])
        manifest = {
            "format": "wds-worker-runtime-manifest",
            "format_version": 1,
            "api_version": 2,
            "python": {
                "minimum": "3.11",
                "maximum_exclusive": "3.14",
            },
            "numpy": {
                "required": True,
                "bundled": False,
                "note": (
                    "NumPy must be supplied by a separately verified, "
                    "product-controlled runtime layout."
                ),
            },
            "plugin_execution_enabled": False,
            "files": entries,
        }
        manifest_bytes = (
            json.dumps(
                manifest,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            ) + "\n"
        ).encode("utf-8")
        (staging / "worker-runtime-manifest.json").write_bytes(
            manifest_bytes
        )

        os.replace(staging, destination_path)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return destination_path
