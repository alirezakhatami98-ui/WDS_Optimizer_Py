"""Tests for the persistent original-path plugin registry."""
from __future__ import annotations

import hashlib
import json

import pytest

from wds_optimizer import plugin_manifest as manifest


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    return tmp_path / "user-data"


def _metadata(short_id="ManifestAlgo"):
    return {
        "short_id": short_id,
        "display_name": f"{short_id} Display",
        "description": "Manifest test algorithm.",
        "api_version": 2,
        "params": [],
    }


def test_empty_manifest_is_not_created_until_registration(data_dir):
    assert manifest.list_registered_plugins() == []
    assert not (data_dir / manifest.MANIFEST_NAME).exists()


def test_register_persists_original_absolute_path_and_metadata(data_dir, tmp_path):
    source = tmp_path / "external" / "algo.py"
    source.parent.mkdir()
    source.write_text("# user-owned source\n", encoding="utf-8")

    entry = manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=hashlib.sha256(source.read_bytes()).hexdigest()
    )

    assert entry["source_path"] == str(source.resolve())
    assert entry["short_id"] == "ManifestAlgo"
    assert entry["metadata_snapshot"] == _metadata()
    assert manifest.list_registered_plugins() == [entry]
    assert source.read_text(encoding="utf-8") == "# user-owned source\n"


def test_register_does_not_copy_or_rewrite_source(data_dir, tmp_path):
    source = tmp_path / "my_algorithm.py"
    original = b"# exact source bytes\r\nvalue = 1\r\n"
    source.write_bytes(original)

    manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=hashlib.sha256(source.read_bytes()).hexdigest()
    )

    assert source.read_bytes() == original
    assert list(data_dir.iterdir()) == [data_dir / manifest.MANIFEST_NAME]


def test_duplicate_path_is_rejected(data_dir, tmp_path):
    source = tmp_path / "algo.py"
    source.write_text("pass\n", encoding="utf-8")
    manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=hashlib.sha256(source.read_bytes()).hexdigest()
    )
    with pytest.raises(ValueError, match="already registered"):
        manifest.register_plugin_source(
            source, metadata=_metadata("OtherAlgo"), sha256=hashlib.sha256(source.read_bytes()).hexdigest()
        )


def test_duplicate_short_id_is_rejected(data_dir, tmp_path):
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("pass\n", encoding="utf-8")
    second.write_text("pass\n", encoding="utf-8")
    manifest.register_plugin_source(
        first, metadata=_metadata(), sha256=hashlib.sha256(first.read_bytes()).hexdigest()
    )
    with pytest.raises(ValueError, match="already registered"):
        manifest.register_plugin_source(
            second, metadata=_metadata(), sha256=hashlib.sha256(second.read_bytes()).hexdigest()
        )


def test_unregister_removes_only_registration(data_dir, tmp_path):
    source = tmp_path / "user_algo.py"
    source.write_text("user_owned = True\n", encoding="utf-8")
    manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=hashlib.sha256(source.read_bytes()).hexdigest()
    )

    assert manifest.unregister_plugin_source(source) is True
    assert manifest.unregister_plugin_source(source) is False
    assert manifest.list_registered_plugins() == []
    assert source.read_text(encoding="utf-8") == "user_owned = True\n"


def test_corrupt_manifest_is_reported_and_not_overwritten(data_dir, tmp_path):
    data_dir.mkdir()
    path = data_dir / manifest.MANIFEST_NAME
    original = "{ definitely not json"
    path.write_text(original, encoding="utf-8")

    with pytest.raises(manifest.PluginManifestError, match="Cannot read"):
        manifest.list_registered_plugins()
    source = tmp_path / "algo.py"
    source.write_text("pass\\n", encoding="utf-8")
    with pytest.raises(manifest.PluginManifestError):
        manifest.register_plugin_source(
            source, metadata=_metadata(), sha256=hashlib.sha256(source.read_bytes()).hexdigest()
        )
    assert path.read_text(encoding="utf-8") == original


def test_unsupported_manifest_version_is_reported(data_dir):
    data_dir.mkdir()
    (data_dir / manifest.MANIFEST_NAME).write_text(
        json.dumps({"version": 999, "plugins": []}), encoding="utf-8"
    )
    with pytest.raises(manifest.PluginManifestError, match="Unsupported"):
        manifest.list_registered_plugins()


def test_malformed_entries_are_reported(data_dir):
    data_dir.mkdir()
    (data_dir / manifest.MANIFEST_NAME).write_text(
        json.dumps({"version": 1, "plugins": [{"source_path": "relative.py"}]}),
        encoding="utf-8",
    )
    with pytest.raises(manifest.PluginManifestError, match="absolute"):
        manifest.list_registered_plugins()



def test_registration_rejects_digest_if_source_changed_after_inspection(
        data_dir, tmp_path):
    source = tmp_path / "changing.py"
    source.write_text("first = True\n", encoding="utf-8")
    inspected_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    source.write_text("second = True\n", encoding="utf-8")

    with pytest.raises(ValueError, match="changed after Worker inspection"):
        manifest.register_plugin_source(
            source, metadata=_metadata(), sha256=inspected_digest
        )
    assert manifest.list_registered_plugins() == []



def test_update_registered_source_preserves_path_and_identity(data_dir, tmp_path):
    source = tmp_path / "external.py"
    source.write_text("revision = 1\n", encoding="utf-8")
    first_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    original = manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=first_sha
    )

    source.write_text("revision = 2\n", encoding="utf-8")
    second_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    updated_meta = _metadata()
    updated_meta["description"] = "Updated description"
    updated = manifest.update_registered_plugin_source(
        source,
        metadata=updated_meta,
        sha256=second_sha,
        expected_old_sha256=first_sha,
    )

    assert updated["source_path"] == original["source_path"]
    assert updated["short_id"] == original["short_id"]
    assert updated["sha256"] == second_sha
    assert updated["metadata_snapshot"] == updated_meta
    assert updated["last_refreshed_at"]
    assert manifest.list_registered_plugins() == [updated]


def test_update_registered_source_rejects_identity_change(data_dir, tmp_path):
    source = tmp_path / "external.py"
    source.write_text("revision = 1\n", encoding="utf-8")
    first_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=first_sha
    )
    source.write_text("revision = 2\n", encoding="utf-8")
    second_sha = hashlib.sha256(source.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="short_id changed"):
        manifest.update_registered_plugin_source(
            source,
            metadata=_metadata("DifferentIdentity"),
            sha256=second_sha,
            expected_old_sha256=first_sha,
        )
    assert manifest.list_registered_plugins()[0]["sha256"] == first_sha


def test_update_registered_source_rejects_stale_manifest_digest(data_dir, tmp_path):
    source = tmp_path / "external.py"
    source.write_text("revision = 1\n", encoding="utf-8")
    first_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest.register_plugin_source(
        source, metadata=_metadata(), sha256=first_sha
    )
    source.write_text("revision = 2\n", encoding="utf-8")
    second_sha = hashlib.sha256(source.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="changed during refresh"):
        manifest.update_registered_plugin_source(
            source,
            metadata=_metadata(),
            sha256=second_sha,
            expected_old_sha256="0" * 64,
        )
