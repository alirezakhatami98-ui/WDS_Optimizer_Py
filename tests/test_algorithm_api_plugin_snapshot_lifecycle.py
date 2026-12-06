"""Tests for snapshot leases, cleanup, and conservative crash recovery."""

from __future__ import annotations

import json

from wds_optimizer.algorithm_api.plugin_snapshot import (
    PluginSnapshotStore,
    read_plugin_source,
)


PLUGIN = b"""
ALGORITHM_META = {
    "short_id": "LifecyclePlugin",
    "display_name": "Lifecycle Plugin",
    "category": "Custom",
    "paper_faithful": False,
    "description": "Snapshot lifecycle test.",
    "references": ["-"],
    "params": [],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}
"""


def _setup(tmp_path):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    original = plugin_dir / "algorithm.py"
    original.write_bytes(PLUGIN)
    root = tmp_path / "host-snapshots"
    root.mkdir()
    store = PluginSnapshotStore(root)
    source = read_plugin_source(original)
    return store, source


def test_cleanup_removes_snapshot_after_confirmed_worker_exit(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)

    assert store.cleanup(snapshot, worker_exit_confirmed=True) is True
    assert list(store.root.iterdir()) == []


def test_cleanup_refuses_when_worker_exit_is_not_confirmed(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)

    assert store.cleanup(snapshot, worker_exit_confirmed=False) is False
    assert snapshot.path.exists()
    assert store.cleanup(snapshot, worker_exit_confirmed=True) is True


def test_worker_shared_lease_prevents_cleanup_until_released(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    worker_lease = store.acquire_worker_lease(snapshot.directory)

    assert store.cleanup(snapshot, worker_exit_confirmed=True) is False
    assert snapshot.path.exists()

    worker_lease.close()
    assert store.cleanup(snapshot, worker_exit_confirmed=True) is True
    assert list(store.root.iterdir()) == []


def test_recovery_removes_stale_snapshot_after_all_leases_are_released(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    snapshot.lease.close()

    report = store.recover_stale()

    assert report == {"cleaned": 1, "active": 0, "preserved": 0}
    assert list(store.root.iterdir()) == []


def test_recovery_preserves_snapshot_with_active_worker_lease(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    worker_lease = store.acquire_worker_lease(snapshot.directory)
    snapshot.lease.close()

    report = store.recover_stale()

    assert report == {"cleaned": 0, "active": 1, "preserved": 0}
    assert snapshot.path.exists()

    worker_lease.close()
    report = store.recover_stale()
    assert report == {"cleaned": 1, "active": 0, "preserved": 0}
    assert list(store.root.iterdir()) == []


def test_recovery_preserves_directory_with_invalid_manifest(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    snapshot.lease.close()
    (snapshot.directory / ".owner.json").write_text("{broken", encoding="utf-8")

    report = store.recover_stale()

    assert report == {"cleaned": 0, "active": 0, "preserved": 1}
    assert snapshot.directory.exists()


def test_recovery_preserves_directory_with_unrecognized_artifacts(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    snapshot.lease.close()
    (snapshot.directory / "unexpected.txt").write_text("keep", encoding="utf-8")

    report = store.recover_stale()

    assert report == {"cleaned": 0, "active": 0, "preserved": 1}
    assert (snapshot.directory / "unexpected.txt").read_text(encoding="utf-8") == "keep"


def test_recovery_removes_known_incomplete_write_artifact(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    snapshot.path.unlink()
    partial = snapshot.directory / ".plugin.py.partial"
    partial.write_bytes(source.source_bytes[:12])
    snapshot.lease.close()

    report = store.recover_stale()

    assert report == {"cleaned": 1, "active": 0, "preserved": 0}
    assert list(store.root.iterdir()) == []


def test_recovery_preserves_tampered_completed_snapshot(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    snapshot.lease.close()
    snapshot.path.write_bytes(b"tampered")

    report = store.recover_stale()

    assert report == {"cleaned": 0, "active": 0, "preserved": 1}
    assert snapshot.path.read_bytes() == b"tampered"


def test_worker_lease_requires_valid_owner_manifest(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    snapshot.lease.close()
    (snapshot.directory / ".owner.json").write_text(
        json.dumps({"format_version": 999}), encoding="utf-8"
    )

    try:
        store.acquire_worker_lease(snapshot.directory)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid owner manifest was accepted")


def test_recovery_treats_host_lease_as_active(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)

    report = store.recover_stale()

    assert report == {"cleaned": 0, "active": 1, "preserved": 0}
    assert snapshot.path.exists()

    snapshot.lease.close()
    assert store.recover_stale() == {"cleaned": 1, "active": 0, "preserved": 0}


def test_cleanup_preserves_unrecognized_files_and_releases_its_lock(tmp_path):
    store, source = _setup(tmp_path)
    snapshot = store.create(source)
    extra = snapshot.directory / "unexpected.bin"
    extra.write_bytes(b"do not delete")

    assert store.cleanup(snapshot, worker_exit_confirmed=True) is False
    assert extra.read_bytes() == b"do not delete"
    assert store.recover_stale() == {"cleaned": 0, "active": 0, "preserved": 1}


def test_recovery_preserves_unmarked_wds_named_directory(tmp_path):
    store, _ = _setup(tmp_path)
    unknown = store.root / ("wds-plugin-" + "a" * 32)
    unknown.mkdir()
    sentinel = unknown / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")

    report = store.recover_stale()

    assert report == {"cleaned": 0, "active": 0, "preserved": 1}
    assert sentinel.read_text(encoding="utf-8") == "keep"

