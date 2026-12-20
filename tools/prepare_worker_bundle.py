"""Prepare the pinned CPython + curated WDS Worker bundle for Windows packaging."""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "src"))
from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
    WorkerRuntimeBuildError, build_worker_runtime,
)

CPYTHON_VERSION = "3.13.17"
CPYTHON_ARCHIVE_URL = "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embeddable-amd64.zip"
CPYTHON_ARCHIVE_SHA256 = "0ba1ee4bfcbdc3a559d27e2e9ce76d04a7839947a23f46375872c755c0d463b8"
_MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
_MAX_EXPANDED_BYTES = 100 * 1024 * 1024
_MAX_FILES = 256
_REQUIRED_MEMBERS = {
    "python.exe", "python313.dll", "python3.dll",
    "python313.zip", "python313._pth",
}

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _safe_member(info: zipfile.ZipInfo) -> str | None:
    name = info.filename
    if (
        not isinstance(name, str) or not name or "\\" in name
        or "\x00" in name or name.startswith("/") or ":" in name
    ):
        raise WorkerRuntimeBuildError("CPython archive contains an unsafe member path.")
    raw_path = name[:-1] if name.endswith("/") else name
    raw_parts = raw_path.split("/")
    path = PurePosixPath(raw_path)
    if (
        path.is_absolute()
        or not raw_parts
        or any(part in ("", ".", "..") for part in raw_parts)
        or not path.parts
    ):
        raise WorkerRuntimeBuildError("CPython archive contains a traversal path.")
    mode = (info.external_attr >> 16) & 0xFFFF
    file_type = stat.S_IFMT(mode)
    if file_type == stat.S_IFLNK or file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise WorkerRuntimeBuildError("CPython archive contains a link or special file.")
    if info.flag_bits & 0x1:
        raise WorkerRuntimeBuildError("Encrypted CPython archive members are not accepted.")
    return None if info.is_dir() else path.as_posix()

def _is_link_or_reparse(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))

def _extract_verified_embeddable_python(archive: Path, destination: Path) -> None:
    if not archive.is_file() or _is_link_or_reparse(archive):
        raise WorkerRuntimeBuildError("The CPython embeddable archive is missing or unsafe.")
    if archive.stat().st_size > _MAX_ARCHIVE_BYTES:
        raise WorkerRuntimeBuildError("The CPython embeddable archive exceeds its size limit.")
    if _sha256(archive) != CPYTHON_ARCHIVE_SHA256:
        raise WorkerRuntimeBuildError("CPython embeddable archive SHA-256 mismatch.")
    seen: set[str] = set()
    total_actual = 0
    try:
        with zipfile.ZipFile(archive, "r") as source:
            members = source.infolist()
            if not 1 <= len(members) <= _MAX_FILES:
                raise WorkerRuntimeBuildError("CPython archive member count is outside policy.")
            for info in members:
                relative = _safe_member(info)
                if relative is None:
                    continue
                key = relative.casefold()
                if key in seen:
                    raise WorkerRuntimeBuildError(
                        "CPython archive contains duplicate/case-colliding paths."
                    )
                seen.add(key)
                if info.file_size < 0 or total_actual + info.file_size > _MAX_EXPANDED_BYTES:
                    raise WorkerRuntimeBuildError("Expanded CPython archive exceeds its size limit.")
                target = destination.joinpath(*PurePosixPath(relative).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                actual_size = 0
                with source.open(info, "r") as incoming, target.open("xb") as outgoing:
                    while True:
                        chunk = incoming.read(1024 * 1024)
                        if not chunk:
                            break
                        actual_size += len(chunk)
                        if (
                            actual_size > info.file_size
                            or total_actual + actual_size > _MAX_EXPANDED_BYTES
                        ):
                            raise WorkerRuntimeBuildError(
                                "CPython archive member expanded beyond its declared size."
                            )
                        outgoing.write(chunk)
                if actual_size != info.file_size:
                    raise WorkerRuntimeBuildError(
                        "Extracted CPython file size differs from the archive directory."
                    )
                total_actual += actual_size
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        if isinstance(exc, WorkerRuntimeBuildError):
            raise
        raise WorkerRuntimeBuildError(
            "CPython embeddable archive could not be safely extracted."
        ) from exc
    if not _REQUIRED_MEMBERS <= seen:
        missing = sorted(_REQUIRED_MEMBERS - seen)
        raise WorkerRuntimeBuildError(
            f"CPython embeddable archive omits required files: {missing!r}."
        )
    pth = destination / "python313._pth"
    try:
        active_lines = [
            line.strip()
            for line in pth.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    except (OSError, UnicodeDecodeError) as exc:
        raise WorkerRuntimeBuildError("CPython isolated path file is invalid.") from exc
    if active_lines != ["python313.zip", "."]:
        raise WorkerRuntimeBuildError(
            "CPython isolated path file must contain only python313.zip and the runtime directory."
        )

def _publish_staging_directory(staging: Path, destination: Path) -> None:
    """Publish a complete staging directory without replacing an existing target."""
    os.rename(staging, destination)

def prepare_bundle(*, embeddable_archive: Path, numpy_wheel: Path, destination: Path) -> Path:
    if os.name != "nt":
        raise WorkerRuntimeBuildError("The packaged Worker bundle must be prepared on Windows.")
    destination = destination.expanduser().absolute()
    if destination.exists():
        raise WorkerRuntimeBuildError(f"Destination already exists: {destination}")
    if not numpy_wheel.is_file() or _is_link_or_reparse(numpy_wheel):
        raise WorkerRuntimeBuildError("The pinned CPython 3.13 NumPy wheel is missing or unsafe.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(
        prefix=f".{destination.name}.staging-", dir=destination.parent,
    ))
    try:
        python_root = staging / "worker-python"
        python_root.mkdir()
        _extract_verified_embeddable_python(embeddable_archive, python_root)
        build_worker_runtime(
            staging / "worker-runtime",
            numpy_wheel=numpy_wheel,
            python_version=(3, 13),
        )
        interpreter = python_root / "python.exe"
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        completed = subprocess.run(
            [
                str(interpreter), "-I", "-S", "-c",
                "import struct,sys; "
                "print('.'.join(map(str,sys.version_info[:3]))); "
                "print(struct.calcsize('P') * 8)",
            ],
            cwd=str(python_root),
            env={
                "SystemRoot": system_root, "WINDIR": system_root,
                "PATH": str(python_root), "TEMP": str(python_root),
                "TMP": str(python_root), "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            capture_output=True, text=True, check=False, timeout=20,
        )
        if completed.returncode != 0 or completed.stdout.splitlines() != [
            CPYTHON_VERSION, "64"
        ]:
            raise WorkerRuntimeBuildError(
                "Bundled CPython failed its isolated version/architecture check: "
                + completed.stderr[-1000:]
            )
        _publish_staging_directory(staging, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return destination

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embeddable-python-zip", type=Path, required=True)
    parser.add_argument("--numpy-wheel", type=Path, required=True)
    parser.add_argument(
        "--destination", type=Path,
        default=REPOSITORY_ROOT / "build" / "worker-bundle",
    )
    args = parser.parse_args(argv)
    try:
        result = prepare_bundle(
            embeddable_archive=args.embeddable_python_zip,
            numpy_wheel=args.numpy_wheel,
            destination=args.destination,
        )
    except (WorkerRuntimeBuildError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"Worker bundle preparation failed: {exc}\n")
    print(f"WDS_WORKER_BUNDLE_READY path={result}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
