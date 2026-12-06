"""Tests for exclusive per-execution plugin snapshot creation and verification."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from wds_optimizer.algorithm_api.plugin_snapshot import (
    PluginSnapshotStore,
    PluginSourceError,
    read_plugin_source,
)


PLUGIN = b"""
ALGORITHM_META = {
    "short_id": "SnapshotPlugin",
    "display_name": "Snapshot Plugin",
    "category": "Custom",
    "paper_faithful": False,
    "description": "Snapshot test plugin.",
    "references": ["-"],
    "params": [],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}
"""


def _make_source(tmp_path: Path, payload: bytes = PLUGIN):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir(exist_ok=True)
    source_path = plugin_dir / "algorithm.py"
    source_path.write_bytes(payload)
    return read_plugin_source(source_path)


def _make_store(tmp_path: Path) -> PluginSnapshotStore:
    root = tmp_path / "host-snapshots"
    root.mkdir(parents=True, exist_ok=True)
    return PluginSnapshotStore(root)


def test_creates_snapshot_with_exact_bytes_and_hash(tmp_path):
    source = _make_source(tmp_path)
    store = _make_store(tmp_path)

    snapshot = store.create(source)

    assert snapshot.path.read_bytes() == source.source_bytes
    assert snapshot.sha256 == hashlib.sha256(snapshot.path.read_bytes()).hexdigest()
    assert snapshot.sha256 == source.sha256
    assert snapshot.size_bytes == len(source.source_bytes)
    store.verify(snapshot)


def test_snapshot_is_independent_of_later_original_file_changes(tmp_path):
    source = _make_source(tmp_path)
    store = _make_store(tmp_path)

    snapshot = store.create(source)
    source.original_path.write_bytes(b"ALGORITHM_META = {'different': True}\n")

    assert snapshot.path.read_bytes() == source.source_bytes
    store.verify(snapshot)


def test_each_execution_gets_a_distinct_exclusive_directory(tmp_path):
    source = _make_source(tmp_path)
    store = _make_store(tmp_path)

    first = store.create(source)
    second = store.create(source)

    assert first.directory != second.directory
    assert first.path != second.path
    assert first.path.read_bytes() == second.path.read_bytes() == source.source_bytes


def test_rejects_snapshot_root_inside_plugin_directory(tmp_path):
    source = _make_source(tmp_path)
    store = PluginSnapshotStore(source.original_path.parent)

    with pytest.raises(PluginSourceError, match="outside"):
        store.create(source)


def test_rejects_snapshot_root_that_is_not_absolute(tmp_path):
    with pytest.raises(PluginSourceError, match="absolute"):
        PluginSnapshotStore(Path("relative-snapshot-root"))


def test_rejects_snapshot_root_that_is_not_a_directory(tmp_path):
    root_file = tmp_path / "root-file"
    root_file.write_text("not a directory", encoding="utf-8")

    with pytest.raises(PluginSourceError, match="directory"):
        PluginSnapshotStore(root_file)


def test_rejects_snapshot_root_symlink_when_supported(tmp_path):
    real_root = tmp_path / "real-root"
    real_root.mkdir()
    link_root = tmp_path / "linked-root"
    try:
        link_root.symlink_to(real_root, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    with pytest.raises(PluginSourceError, match="symbolic links|reparse"):
        PluginSnapshotStore(link_root)


def test_rejects_forged_source_hash_before_creating_snapshot(tmp_path):
    from dataclasses import replace

    source = _make_source(tmp_path)
    forged = replace(source, sha256="0" * 64)
    store = _make_store(tmp_path)

    with pytest.raises(PluginSourceError, match="content hash"):
        store.create(forged)

    assert list(store.root.iterdir()) == []


def test_detects_snapshot_tampering(tmp_path):
    source = _make_source(tmp_path)
    store = _make_store(tmp_path)
    snapshot = store.create(source)

    snapshot.path.write_bytes(b"ALGORITHM_META = {'tampered': True}\n")

    with pytest.raises(PluginSourceError, match="size|SHA-256"):
        store.verify(snapshot)


def test_rejects_snapshot_from_another_store(tmp_path):
    source = _make_source(tmp_path)
    first_store = _make_store(tmp_path / "first")
    second_store = _make_store(tmp_path / "second")
    snapshot = first_store.create(source)

    with pytest.raises(PluginSourceError, match="does not belong"):
        second_store.verify(snapshot)


def test_failed_write_does_not_return_or_leave_accepted_snapshot(tmp_path, monkeypatch):
    source = _make_source(tmp_path)
    store = _make_store(tmp_path)

    def fail_write(fd, data):
        os.write(fd, data[:8])
        raise OSError("simulated disk write failure")

    monkeypatch.setattr(PluginSnapshotStore, "_write_all", staticmethod(fail_write))

    with pytest.raises(OSError, match="simulated"):
        store.create(source)

    assert list(store.root.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory mode bits are not portable to Windows ACLs")
def test_snapshot_directory_is_owner_only_on_posix(tmp_path):
    source = _make_source(tmp_path)
    store = _make_store(tmp_path)

    snapshot = store.create(source)

    assert snapshot.directory.stat().st_mode & 0o777 == 0o700


def test_random_directory_collision_is_not_reused_or_overwritten(tmp_path, monkeypatch):
    import wds_optimizer.algorithm_api.plugin_snapshot as snapshot_module

    source = _make_source(tmp_path)
    store = _make_store(tmp_path)
    collision = store.root / "wds-plugin-collision"
    collision.mkdir()
    sentinel = collision / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    names = iter(["collision", "fresh-directory"])
    monkeypatch.setattr(snapshot_module.secrets, "token_hex", lambda _: next(names))

    snapshot = store.create(source)

    assert snapshot.directory.name == "wds-plugin-fresh-directory"
    assert sentinel.read_text(encoding="utf-8") == "keep"

