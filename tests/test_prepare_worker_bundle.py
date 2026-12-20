from __future__ import annotations
import hashlib
import stat
import zipfile
from pathlib import Path
import pytest
from tools import prepare_worker_bundle as prep
from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import WorkerRuntimeBuildError

def _make_archive(path: Path, members=None):
    members = members or {
        "python.exe": b"exe", "python313.dll": b"dll",
        "python3.dll": b"dll3", "python313.zip": b"stdlib",
        "python313._pth": b"python313.zip\n.\n# import site\n",
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return path

def test_safe_member_rejects_traversal_and_windows_absolute_paths():
    for name in ("../outside", "nested/../../outside", "C:/outside", "/rooted", r"nested\\bad"):
        with pytest.raises(WorkerRuntimeBuildError):
            prep._safe_member(zipfile.ZipInfo(name))

def test_safe_member_rejects_symlink_entries():
    member = zipfile.ZipInfo("python.exe")
    member.create_system = 3
    member.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(WorkerRuntimeBuildError, match="link or special"):
        prep._safe_member(member)

def test_extractor_requires_official_archive_digest(tmp_path, monkeypatch):
    archive = _make_archive(tmp_path / "python.zip")
    monkeypatch.setattr(prep, "CPYTHON_ARCHIVE_SHA256", "0" * 64)
    destination = tmp_path / "extract"
    destination.mkdir()
    with pytest.raises(WorkerRuntimeBuildError, match="SHA-256 mismatch"):
        prep._extract_verified_embeddable_python(archive, destination)

def test_extractor_validates_layout_and_isolated_pth_policy(tmp_path, monkeypatch):
    archive = _make_archive(tmp_path / "python.zip")
    monkeypatch.setattr(prep, "CPYTHON_ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    destination = tmp_path / "extract"
    destination.mkdir()
    prep._extract_verified_embeddable_python(archive, destination)
    assert (destination / "python.exe").read_bytes() == b"exe"

def test_extractor_rejects_case_colliding_members(tmp_path, monkeypatch):
    archive = _make_archive(tmp_path / "python.zip", {
        "python.exe": b"a", "PYTHON.EXE": b"b",
        "python313.dll": b"dll", "python3.dll": b"dll3",
        "python313.zip": b"stdlib", "python313._pth": b"python313.zip\n.\n",
    })
    monkeypatch.setattr(prep, "CPYTHON_ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    destination = tmp_path / "extract"
    destination.mkdir()
    with pytest.raises(WorkerRuntimeBuildError, match="duplicate/case-colliding"):
        prep._extract_verified_embeddable_python(archive, destination)

def test_extractor_rejects_import_path_injection(tmp_path, monkeypatch):
    archive = _make_archive(tmp_path / "python.zip", {
        "python.exe": b"a", "python313.dll": b"dll",
        "python3.dll": b"dll3", "python313.zip": b"stdlib",
        "python313._pth": b"python313.zip\n.\nC:\\outside\n",
    })
    monkeypatch.setattr(prep, "CPYTHON_ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    destination = tmp_path / "extract"
    destination.mkdir()
    with pytest.raises(WorkerRuntimeBuildError, match="only python313.zip"):
        prep._extract_verified_embeddable_python(archive, destination)


def test_publish_staging_directory_uses_non_replacing_rename(tmp_path, monkeypatch):
    staging = tmp_path / ".worker-bundle.staging-test"
    destination = tmp_path / "worker-bundle"
    staging.mkdir()
    (staging / "marker.txt").write_text("complete", encoding="utf-8")

    calls = []
    real_rename = prep.os.rename

    def recording_rename(source, target):
        calls.append((Path(source), Path(target)))
        return real_rename(source, target)

    monkeypatch.setattr(prep.os, "rename", recording_rename)
    prep._publish_staging_directory(staging, destination)

    assert calls == [(staging, destination)]
    assert not staging.exists()
    assert (destination / "marker.txt").read_text(encoding="utf-8") == "complete"
