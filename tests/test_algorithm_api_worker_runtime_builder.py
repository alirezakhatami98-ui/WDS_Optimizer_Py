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
    "wds_optimizer/algorithm_api/metadata.py",
    "wds_optimizer/algorithm_api/runner.py",
    "wds_optimizer/algorithm_api/sandbox/__init__.py",
    "wds_optimizer/algorithm_api/sandbox/errors.py",
    "wds_optimizer/algorithm_api/sandbox/protocol.py",
    "wds_optimizer/algorithm_api/sandbox/ipc.py",
    "wds_optimizer/algorithm_api/sandbox/evaluator_rpc_dto.py",
    "wds_optimizer/algorithm_api/sandbox/remote_evaluator.py",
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

    forbidden_filenames = {"api.py", "evaluator.py", "runtime.py"}
    forbidden_path_components = {"hydraulics", "wntr", "streamlit", "plotly"}
    assert not any(
        Path(path).name.lower() in forbidden_filenames
        or forbidden_path_components.intersection(part.lower() for part in Path(path).parts)
        for path in actual_files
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
    assert manifest["python"]["implementation"] == "CPython"
    assert manifest["python"]["platform"] == "win_amd64"
    assert manifest["numpy"]["required"] is True
    assert manifest["numpy"]["bundled"] is False
    assert "pinned CPython/Windows x64 NumPy wheel" in manifest["numpy"]["note"]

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




def test_builder_accepts_only_the_exact_empty_wheel_root_self_entry():
    import zipfile

    from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
        _validate_empty_wheel_self_entry,
    )

    expected = "numpy-2.2.6-cp312-cp312-win_amd64.whl"
    member = zipfile.ZipInfo(expected)
    member.file_size = 0
    member.compress_size = 2
    member.CRC = 0
    member.compress_type = zipfile.ZIP_DEFLATED
    member.external_attr = 0x81B60000

    _validate_empty_wheel_self_entry(member, expected_name=expected)


@pytest.mark.parametrize(
    ("filename", "file_size", "crc", "external_attr"),
    [
        ("other.whl", 0, 0, 0x81B60000),
        ("numpy-2.2.6-cp312-cp312-win_amd64.whl", 1, 0, 0x81B60000),
        ("numpy-2.2.6-cp312-cp312-win_amd64.whl", 0, 1, 0x81B60000),
        ("numpy-2.2.6-cp312-cp312-win_amd64.whl", 0, 0, 0xA1FF0000),
    ],
)
def test_builder_rejects_malformed_wheel_root_self_entry(
    filename, file_size, crc, external_attr
):
    import zipfile

    from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
        _validate_empty_wheel_self_entry,
    )

    member = zipfile.ZipInfo(filename)
    member.file_size = file_size
    member.compress_size = 2 if file_size == 0 else 3
    member.CRC = crc
    member.compress_type = zipfile.ZIP_DEFLATED
    member.external_attr = external_attr

    with pytest.raises(WorkerRuntimeBuildError, match="root self-entry"):
        _validate_empty_wheel_self_entry(
            member,
            expected_name="numpy-2.2.6-cp312-cp312-win_amd64.whl",
        )


def test_required_numpy_metadata_check_matches_casefolded_member_index():
    from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
        _has_required_numpy_members,
    )

    seen = {
        "numpy/__init__.py",
        "numpy-2.2.6.dist-info/metadata",
        "numpy-2.2.6.dist-info/record",
    }
    assert _has_required_numpy_members(seen)
    assert not _has_required_numpy_members(seen - {"numpy-2.2.6.dist-info/record"})


def test_builder_rejects_numpy_wheel_with_wrong_digest(tmp_path):
    from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
        _extract_verified_numpy_wheel,
    )

    wheel_name = "numpy-2.2.6-cp313-cp313-win_amd64.whl"
    wheel = tmp_path / wheel_name
    wheel.write_bytes(b"not-a-real-wheel")

    with pytest.raises(WorkerRuntimeBuildError, match="SHA-256 mismatch"):
        _extract_verified_numpy_wheel(
            wheel,
            tmp_path / "staging",
            python_version=(3, 13),
        )


@pytest.mark.parametrize(
    "member",
    [
        "../outside.py",
        "numpy/../outside.py",
        "numpy/./module.py",
        r"numpy\outside.py",
        "other_package/module.py",
    ],
)
def test_builder_rejects_unsafe_numpy_wheel_member_paths(member):
    from wds_optimizer.algorithm_api.sandbox.worker_runtime_builder import (
        _safe_wheel_member,
    )

    with pytest.raises(WorkerRuntimeBuildError):
        _safe_wheel_member(member)

def test_generated_package_init_files_contain_real_newlines(tmp_path):
    runtime = build_worker_runtime(tmp_path / "runtime")

    package_init = (
        runtime / "wds_optimizer" / "__init__.py"
    ).read_bytes()
    api_init = (
        runtime / "wds_optimizer" / "algorithm_api" / "__init__.py"
    ).read_bytes()

    assert b"\\n" not in package_init
    assert b"\\n" not in api_init
    assert b"\n" in package_init
    assert b"\n" in api_init
    sandbox_init = (
        runtime / "wds_optimizer" / "algorithm_api" / "sandbox" / "__init__.py"
    ).read_bytes()
    assert b"\\n" not in sandbox_init
    assert b"\n" in sandbox_init



def test_runtime_publication_uses_non_replacing_directory_rename(tmp_path, monkeypatch):
    import wds_optimizer.algorithm_api.sandbox.worker_runtime_builder as builder

    staging = tmp_path / ".runtime.staging-test"
    destination = tmp_path / "runtime"
    staging.mkdir()
    (staging / "marker.txt").write_text("complete", encoding="utf-8")

    calls = []
    real_rename = builder.os.rename

    def recording_rename(source, target):
        calls.append((Path(source), Path(target)))
        return real_rename(source, target)

    monkeypatch.setattr(builder.os, "rename", recording_rename)
    builder._publish_staging_directory(staging, destination)

    assert calls == [(staging, destination)]
    assert not staging.exists()
    assert (destination / "marker.txt").read_text(encoding="utf-8") == "complete"


def test_runtime_publication_does_not_replace_a_racing_destination(tmp_path):
    import wds_optimizer.algorithm_api.sandbox.worker_runtime_builder as builder

    staging = tmp_path / ".runtime.staging-race"
    destination = tmp_path / "runtime"
    staging.mkdir()
    (staging / "new.txt").write_text("new", encoding="utf-8")
    destination.mkdir()
    (destination / "keep.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(OSError):
        builder._publish_staging_directory(staging, destination)

    assert (destination / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (staging / "new.txt").read_text(encoding="utf-8") == "new"
