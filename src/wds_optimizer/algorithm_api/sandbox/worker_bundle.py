"""Resolve and create a suspended Worker from the packaged runtime bundle."""
from __future__ import annotations
import json
import stat
from dataclasses import dataclass
from pathlib import Path
from .config import SandboxConfig, SandboxLimits
from .errors import SandboxSetupError
from .windows_appcontainer import WindowsAppContainerProfile
from .windows_process import WindowsSuspendedWorker, create_suspended_windows_worker

@dataclass(frozen=True)
class WorkerRuntimeBundle:
    root: Path
    python_root: Path
    runtime_root: Path
    interpreter: Path
    bootstrap: Path

def _is_reparse_or_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))

def _require_plain_directory(path: Path, label: str) -> None:
    if _is_reparse_or_link(path) or not path.is_dir():
        raise SandboxSetupError(f"Worker bundle {label} must be a plain directory.")

def _require_plain_file(path: Path, label: str) -> None:
    if _is_reparse_or_link(path) or not path.is_file():
        raise SandboxSetupError(f"Worker bundle {label} is missing or unsafe.")

def _reject_duplicate_manifest_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate runtime manifest key: {key!r}.")
        result[key] = value
    return result


def resolve_worker_runtime_bundle(bundle_root: str | Path) -> WorkerRuntimeBundle:
    """Validate the fixed on-disk layout without executing any bundle file."""
    supplied = Path(bundle_root)
    if not supplied.is_absolute():
        raise ValueError("bundle_root must be an absolute path.")
    _require_plain_directory(supplied, "root")
    root = supplied.resolve(strict=True)
    python_root = root / "worker-python"
    runtime_root = root / "worker-runtime"
    _require_plain_directory(python_root, "CPython directory")
    _require_plain_directory(runtime_root, "curated runtime directory")
    interpreter = python_root / "python.exe"
    bootstrap = runtime_root / "worker_bootstrap.py"
    manifest_path = runtime_root / "worker-runtime-manifest.json"
    for path, label in (
        (interpreter, "python.exe"),
        (python_root / "python313.dll", "python313.dll"),
        (python_root / "python3.dll", "python3.dll"),
        (python_root / "python313.zip", "python313.zip"),
        (python_root / "python313._pth", "python313._pth"),
        (bootstrap, "worker bootstrap"),
        (manifest_path, "runtime manifest"),
    ):
        _require_plain_file(path, label)
    try:
        raw = manifest_path.read_bytes()
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("manifest exceeds the size limit")
        manifest = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_manifest_keys,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise SandboxSetupError("Worker runtime manifest is unreadable or invalid.") from exc
    if not isinstance(manifest, dict):
        raise SandboxSetupError("Worker runtime manifest has an invalid top-level schema.")
    python_info = manifest.get("python")
    numpy_info = manifest.get("numpy")
    if (
        manifest.get("format") != "wds-worker-runtime-manifest"
        or (type(manifest.get("format_version")) is not int or manifest.get("format_version") != 1)
        or (type(manifest.get("api_version")) is not int or manifest.get("api_version") != 2)
        or manifest.get("plugin_execution_enabled") is not False
        or not isinstance(python_info, dict)
        or python_info.get("minimum") != "3.11"
        or python_info.get("maximum_exclusive") != "3.14"
        or python_info.get("target") != "3.13"
        or python_info.get("implementation") != "CPython"
        or python_info.get("platform") != "win_amd64"
        or not isinstance(numpy_info, dict)
        or numpy_info.get("required") is not True
        or numpy_info.get("bundled") is not True
        or numpy_info.get("version") != "2.2.6"
    ):
        raise SandboxSetupError(
            "Worker runtime manifest does not match the pinned CPython 3.13 policy."
        )
    try:
        pth_lines = [
            line.strip()
            for line in (python_root / "python313._pth").read_text(
                encoding="utf-8-sig"
            ).splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    except (OSError, UnicodeDecodeError) as exc:
        raise SandboxSetupError("CPython isolated path file is unreadable.") from exc
    if pth_lines != ["python313.zip", "."]:
        raise SandboxSetupError(
            "CPython isolated path file contains an unexpected import path or site activation."
        )
    return WorkerRuntimeBundle(
        root=root,
        python_root=python_root.resolve(strict=True),
        runtime_root=runtime_root.resolve(strict=True),
        interpreter=interpreter.resolve(strict=True),
        bootstrap=bootstrap.resolve(strict=True),
    )

def create_suspended_packaged_worker(
    bundle_root: str | Path,
    *,
    workspace_root: str | Path,
    profile: WindowsAppContainerProfile,
    limits: SandboxLimits,
    _api=None,
) -> WindowsSuspendedWorker:
    """Create an AppContainer/Job Worker and leave its primary thread suspended.

    This helper does not issue resume authorization or call resume(). A separate
    trusted verifier must establish M3 runtime-read and protected-installation
    ACL evidence before it can authorize activation. No plugin path or fallback
    is accepted here.
    """
    bundle = resolve_worker_runtime_bundle(bundle_root)
    workspace = Path(workspace_root)
    if not workspace.is_absolute():
        raise ValueError("workspace_root must be an absolute path.")
    _require_plain_directory(workspace, "workspace")
    workspace = workspace.resolve(strict=True)
    config = SandboxConfig(
        limits=limits,
        worker_entrypoint=bundle.interpreter,
        runtime_paths=(bundle.python_root, bundle.runtime_root),
        workspace_root=workspace,
    )
    return create_suspended_windows_worker(
        config,
        profile,
        arguments=(str(bundle.bootstrap), "--self-check"),
        _api=_api,
    )
