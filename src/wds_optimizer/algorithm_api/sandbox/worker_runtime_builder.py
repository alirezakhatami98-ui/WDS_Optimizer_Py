"""Build the curated, source-derived API v2 Worker package.

The builder copies an explicit source allowlist and can optionally extract
one hash-pinned CPython/Windows x64 NumPy wheel. It never imports copied
modules, executes plugin code, or modifies the Host source tree.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from typing import Any
import zipfile


_RUNTIME_FILES = {
    "src/wds_optimizer/algorithm_api/context.py":
        "wds_optimizer/algorithm_api/context.py",
    "src/wds_optimizer/algorithm_api/models.py":
        "wds_optimizer/algorithm_api/models.py",
    "src/wds_optimizer/algorithm_api/metadata.py":
        "wds_optimizer/algorithm_api/metadata.py",
    "src/wds_optimizer/algorithm_api/runner.py":
        "wds_optimizer/algorithm_api/runner.py",
    "src/wds_optimizer/algorithm_api/sandbox/errors.py":
        "wds_optimizer/algorithm_api/sandbox/errors.py",
    "src/wds_optimizer/algorithm_api/sandbox/protocol.py":
        "wds_optimizer/algorithm_api/sandbox/protocol.py",
    "src/wds_optimizer/algorithm_api/sandbox/ipc.py":
        "wds_optimizer/algorithm_api/sandbox/ipc.py",
    "src/wds_optimizer/algorithm_api/sandbox/evaluator_rpc_dto.py":
        "wds_optimizer/algorithm_api/sandbox/evaluator_rpc_dto.py",
    "src/wds_optimizer/algorithm_api/sandbox/remote_evaluator.py":
        "wds_optimizer/algorithm_api/sandbox/remote_evaluator.py",
}
_PACKAGE_INIT = (
    '"""Curated API v2 package exposed to the isolated Worker."""\n'
    '__version__ = "0.2.0"\n'
)
_API_INIT = '"""Curated public API v2 Worker modules."""\n'
_SANDBOX_INIT = '"""Curated Worker IPC support."""\n'

# Official PyPI SHA-256 digests for the CPython 3.11-3.13 Windows x64 wheels.
# These are build inputs, not runtime network dependencies.
_NUMPY_VERSION = "2.2.6"
_NUMPY_WHEELS = {
    (3, 11): (
        "numpy-2.2.6-cp311-cp311-win_amd64.whl",
        "e8213002e427c69c45a52bbd94163084025f533a55a59d6f9c5b820774ef3303",
    ),
    (3, 12): (
        "numpy-2.2.6-cp312-cp312-win_amd64.whl",
        "c1f9540be57940698ed329904db803cf7a402f3fc200bfe599334c9bd84a40b2",
    ),
    (3, 13): (
        "numpy-2.2.6-cp313-cp313-win_amd64.whl",
        "b0544343a702fa80c95ad5d3d608ea3599dd54d4632df855e4c8d24eb6ecfa1c",
    ),
}
_MAX_WHEEL_BYTES = 50 * 1024 * 1024
_MAX_EXPANDED_BYTES = 200 * 1024 * 1024
_MAX_WHEEL_FILES = 5000


class WorkerRuntimeBuildError(RuntimeError):
    """Raised when the curated Worker runtime cannot be built safely."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_wheel_member(name: str) -> PurePosixPath:
    raw_parts = name.split("/")
    if (
        not name
        or "\\" in name
        or name.startswith("/")
        or any(part in ("", ".", "..") for part in raw_parts)
    ):
        raise WorkerRuntimeBuildError("Wheel contains an unsafe member path.")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise WorkerRuntimeBuildError("Wheel contains an unsafe member path.")
    if not path.parts or path.parts[0] not in {
        "numpy", "numpy.libs", f"numpy-{_NUMPY_VERSION}.dist-info"
    }:
        raise WorkerRuntimeBuildError(
            f"Wheel contains a non-allowlisted top-level path: {name!r}"
        )
    return path



def _has_required_numpy_members(seen: set[str]) -> bool:
    """Check required paths against the case-folded member index."""
    required = {
        "numpy/__init__.py",
        f"numpy-{_NUMPY_VERSION}.dist-info/METADATA",
        f"numpy-{_NUMPY_VERSION}.dist-info/RECORD",
    }
    return {path.casefold() for path in required}.issubset(seen)


def _validate_empty_wheel_self_entry(
    member: zipfile.ZipInfo,
    *,
    expected_name: str,
) -> None:
    """Accept only the exact, empty root self-entry found in the pinned wheel."""
    mode = (member.external_attr >> 16) & 0xFFFF
    file_type = mode & 0o170000
    if (
        member.filename != expected_name
        or member.is_dir()
        or member.file_size != 0
        or member.CRC != 0
        or member.compress_size not in (0, 2)
        or member.compress_type not in (
            zipfile.ZIP_STORED,
            zipfile.ZIP_DEFLATED,
        )
        or file_type not in (0, 0o100000)
    ):
        raise WorkerRuntimeBuildError(
            "Wheel root self-entry is not the expected empty regular file."
        )


def _extract_verified_numpy_wheel(
    wheel_path: Path,
    staging: Path,
    *,
    python_version: tuple[int, int],
) -> dict[str, Any]:
    expected = _NUMPY_WHEELS.get(python_version)
    if expected is None:
        raise WorkerRuntimeBuildError(
            "Pinned NumPy wheel is unavailable for this CPython version."
        )
    expected_name, expected_hash = expected
    if wheel_path.name != expected_name:
        raise WorkerRuntimeBuildError(
            f"Expected {expected_name}, got {wheel_path.name!r}."
        )
    if not wheel_path.is_file() or wheel_path.is_symlink():
        raise WorkerRuntimeBuildError("NumPy wheel must be a regular file.")
    if wheel_path.stat().st_size > _MAX_WHEEL_BYTES:
        raise WorkerRuntimeBuildError("NumPy wheel exceeds the size limit.")
    actual_hash = _file_sha256(wheel_path)
    if actual_hash != expected_hash:
        raise WorkerRuntimeBuildError("NumPy wheel SHA-256 mismatch.")

    seen: set[str] = set()
    expanded = 0
    extracted: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(wheel_path, "r") as archive:
            members = archive.infolist()
            if len(members) > _MAX_WHEEL_FILES:
                raise WorkerRuntimeBuildError("NumPy wheel has too many files.")
            self_entry_seen = False
            for member in members:
                if member.is_dir():
                    continue
                if member.filename == expected_name:
                    if self_entry_seen:
                        raise WorkerRuntimeBuildError(
                            "NumPy wheel contains duplicate root self-entries."
                        )
                    _validate_empty_wheel_self_entry(
                        member,
                        expected_name=expected_name,
                    )
                    if archive.read(member) != b"":
                        raise WorkerRuntimeBuildError(
                            "NumPy wheel root self-entry is not empty."
                        )
                    self_entry_seen = True
                    continue
                relative = _safe_wheel_member(member.filename)
                key = relative.as_posix().casefold()
                if key in seen:
                    raise WorkerRuntimeBuildError(
                        "NumPy wheel contains duplicate/case-colliding paths."
                    )
                seen.add(key)
                mode = (member.external_attr >> 16) & 0xFFFF
                if mode and (mode & 0o170000) == 0o120000:
                    raise WorkerRuntimeBuildError(
                        "NumPy wheel may not contain symbolic links."
                    )
                if member.flag_bits & 0x1:
                    raise WorkerRuntimeBuildError(
                        "Encrypted wheel members are not accepted."
                    )
                expanded += member.file_size
                if expanded > _MAX_EXPANDED_BYTES:
                    raise WorkerRuntimeBuildError(
                        "NumPy wheel expanded size exceeds the limit."
                    )
                target = staging.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                content = archive.read(member)
                if len(content) != member.file_size:
                    raise WorkerRuntimeBuildError(
                        "NumPy wheel member size mismatch."
                    )
                target.write_bytes(content)
                extracted.append({
                    "path": relative.as_posix(),
                    "size": len(content),
                    "sha256": _sha256(content),
                    "origin": f"{expected_name}!/{relative.as_posix()}",
                })
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        if isinstance(exc, WorkerRuntimeBuildError):
            raise
        raise WorkerRuntimeBuildError("NumPy wheel could not be read safely.") from exc

    if not _has_required_numpy_members(seen):
        raise WorkerRuntimeBuildError(
            "NumPy wheel is missing required package metadata."
        )
    if not any(path.startswith("numpy.libs/") for path in seen):
        raise WorkerRuntimeBuildError(
            "NumPy wheel is missing its expected native library directory."
        )
    return {
        "version": _NUMPY_VERSION,
        "wheel": expected_name,
        "wheel_sha256": actual_hash,
        "files": extracted,
    }


def _publish_staging_directory(staging: Path, destination: Path) -> None:
    """Publish a complete runtime without replacing an existing target."""
    os.rename(staging, destination)


def build_worker_runtime(
    destination: str | os.PathLike[str],
    *,
    numpy_wheel: str | os.PathLike[str] | None = None,
    python_version: tuple[int, int] | None = None,
) -> Path:
    """Create a new curated runtime directory and return its root.

    NumPy is included only when the caller supplies the exact wheel matching
    the pinned CPython version and official SHA-256 digest. The destination
    must not already exist.
    """
    destination_path = Path(destination).expanduser().resolve()
    if destination_path.exists():
        raise WorkerRuntimeBuildError(
            f"Destination already exists: {destination_path}"
        )

    if python_version is None:
        import sys
        python_version = sys.version_info[:2]
    if (
        not isinstance(python_version, tuple)
        or len(python_version) != 2
        or any(type(part) is not int for part in python_version)
    ):
        raise WorkerRuntimeBuildError(
            "python_version must be a (major, minor) integer tuple."
        )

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
    numpy_record = None
    try:
        package_dir = staging / "wds_optimizer"
        api_dir = package_dir / "algorithm_api"
        api_dir.mkdir(parents=True)

        generated_files = {
            "wds_optimizer/__init__.py": _PACKAGE_INIT.encode("utf-8"),
            "wds_optimizer/algorithm_api/__init__.py": _API_INIT.encode("utf-8"),
            "wds_optimizer/algorithm_api/sandbox/__init__.py": _SANDBOX_INIT.encode("utf-8"),
        }
        for relative, content in generated_files.items():
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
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

        if numpy_wheel is not None:
            numpy_record = _extract_verified_numpy_wheel(
                Path(numpy_wheel).expanduser().resolve(),
                staging,
                python_version=python_version,
            )
            entries.extend(numpy_record["files"])

        entries.sort(key=lambda item: item["path"])
        manifest = {
            "format": "wds-worker-runtime-manifest",
            "format_version": 1,
            "api_version": 2,
            "python": {
                "minimum": "3.11",
                "maximum_exclusive": "3.14",
                "target": f"{python_version[0]}.{python_version[1]}",
                "implementation": "CPython",
                "platform": "win_amd64",
            },
            "numpy": (
                {
                    "required": True,
                    "bundled": True,
                    "version": numpy_record["version"],
                    "wheel": numpy_record["wheel"],
                    "wheel_sha256": numpy_record["wheel_sha256"],
                }
                if numpy_record is not None
                else {
                    "required": True,
                    "bundled": False,
                    "note": (
                        "Provide the pinned CPython/Windows x64 NumPy wheel "
                        "to create a complete Worker runtime."
                    ),
                }
            ),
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

        _publish_staging_directory(staging, destination_path)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return destination_path
