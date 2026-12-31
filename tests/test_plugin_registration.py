"""Tests for explicit source registration and separate execution approval."""
from __future__ import annotations

import pytest

from wds_optimizer.algorithms.registry import ALGORITHM_REGISTRY
from wds_optimizer import plugins


META = {
    "short_id": "RegisteredAlgo",
    "display_name": "Registered Algorithm",
    "category": "Custom",
    "paper_faithful": False,
    "description": "A registration test algorithm.",
    "references": ["-"],
    "params": [],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}


SOURCE = """\
ALGORITHM_META = {
    "short_id": "RegisteredAlgo",
    "display_name": "Registered Algorithm",
    "category": "Custom",
    "paper_faithful": False,
    "description": "A registration test algorithm.",
    "references": ["-"],
    "params": [],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}
def run(problem, config, **kwargs):
    return 0.0, None, None, True
"""


@pytest.fixture
def plugin_env(tmp_path, monkeypatch):
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    plugins._reset_for_tests()
    yield tmp_path
    plugins._reset_for_tests()


def _fake_inspection(monkeypatch):
    monkeypatch.setattr(
        plugins,
        "inspect_plugin",
        lambda path, **kwargs: {
            "ok": True,
            "has_meta": True,
            "meta": dict(META),
            "has_run": True,
            "run_info": {
                "introspectable": True,
                "positional": 2,
                "has_var_kw": True,
                "names": ["problem", "config", "kwargs"],
                "positional_only": [],
            },
            "inspection_api_version": 1,
        },
    )


def test_registration_inspects_and_persists_without_execution_consent(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "outside-plugins-folder" / "custom.py"
    source.parent.mkdir()
    original = SOURCE.encode("utf-8")
    source.write_bytes(original)

    result = plugins.register_plugin(source)

    assert result.status == "pending"
    assert result.short_id == "RegisteredAlgo"
    assert result.metadata["short_id"] == "RegisteredAlgo"
    assert not plugins.is_plugin_trusted(source)
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY
    assert source.read_bytes() == original

    entries = plugins.list_registered_plugins()
    assert len(entries) == 1
    assert entries[0]["source_path"] == str(source.resolve())


def test_approval_is_a_separate_explicit_step(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "external.py"
    source.write_text(SOURCE, encoding="utf-8")

    registered = plugins.register_plugin(source)
    assert registered.status == "pending"
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY

    approved = plugins.approve_registered_plugin(source)

    assert approved.status == "loaded"
    assert approved.short_id == "RegisteredAlgo"
    assert plugins.is_plugin_trusted(source)
    assert "RegisteredAlgo" in ALGORITHM_REGISTRY


def test_changed_source_cannot_inherit_registered_approval(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "external.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    source.write_text(SOURCE + "\n# changed revision\n", encoding="utf-8")
    result = plugins.approve_registered_plugin(source)

    assert result.status == "pending"
    assert "changed since registration" in result.error
    assert not plugins.is_plugin_trusted(source)
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY


def test_restore_loads_only_explicitly_registered_sources(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    legacy_dir = plugin_env / "legacy-plugins"
    legacy_dir.mkdir()
    legacy_file = legacy_dir / "ignored.py"
    legacy_file.write_text(SOURCE.replace(
        "RegisteredAlgo", "LegacyFolderAlgo"
    ), encoding="utf-8")
    source = plugin_env / "registered.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    report = plugins.restore_registered_plugins()

    assert report.loaded == []
    assert len(report.pending) == 1
    assert report.pending[0][0] == str(source.resolve())
    assert "LegacyFolderAlgo" not in ALGORITHM_REGISTRY
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY


def test_remove_registration_never_deletes_user_source(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "external.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    assert plugins.remove_registered_plugin(source) is True
    assert plugins.list_registered_plugins() == []
    assert source.read_text(encoding="utf-8") == SOURCE



def test_trust_refuses_a_digest_that_does_not_match_current_source(
        plugin_env):
    source = plugin_env / "external.py"
    source.write_text(SOURCE, encoding="utf-8")
    with pytest.raises(ValueError, match="no longer matches"):
        plugins.trust_plugin(source, expected_sha256="0" * 64)
    assert not plugins.is_plugin_trusted(source)



def test_registration_reuses_only_an_existing_exact_hash_approval(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "previously-approved.py"
    source.write_text(SOURCE, encoding="utf-8")
    plugins.trust_plugin(source)

    result = plugins.register_plugin(source)

    assert result.status == "loaded"
    assert result.short_id == "RegisteredAlgo"
    assert "RegisteredAlgo" in ALGORITHM_REGISTRY



def test_manifest_loader_rejects_a_source_changed_after_inspection(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "pinned.py"
    source.write_text(SOURCE, encoding="utf-8")
    registered = plugins.register_plugin(source)
    assert registered.status == "pending"

    plugins.trust_plugin(source, expected_sha256=registered.sha256)
    source.write_text(SOURCE + "\n# changed after inspection\n", encoding="utf-8")
    result = plugins.load_plugin_from_file(
        source, expected_sha256=registered.sha256
    )

    assert result.status == "pending"
    assert "does not match" in result.error
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY



def _refresh_inspection(path, **kwargs):
    source = path.read_text(encoding="utf-8")
    if "INVALID_SOURCE" in source:
        return {"ok": False, "error": "Syntax error at line 1"}
    meta = dict(META)
    if "CHANGED_IDENTITY" in source:
        meta["short_id"] = "DifferentRegisteredAlgo"
    return {
        "ok": True,
        "has_meta": True,
        "meta": meta,
        "has_run": True,
        "run_info": {
            "introspectable": True,
            "positional": 2,
            "has_var_kw": True,
            "names": ["problem", "config", "kwargs"],
            "positional_only": [],
        },
        "inspection_api_version": 1,
    }


def test_refresh_unchanged_source_is_noop(plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    result = plugins.refresh_registered_plugin(source)

    assert result.status == "unchanged"
    assert result.sha256 == plugins.list_registered_plugins()[0]["sha256"]
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY


def test_refresh_changed_valid_source_updates_manifest_without_trust(
        plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"
    assert plugins.approve_registered_plugin(source).status == "loaded"
    old_sha = plugins.list_registered_plugins()[0]["sha256"]

    source.write_text(SOURCE + "\n# valid revision 2\n", encoding="utf-8")
    new_sha = plugins.file_sha256(source)
    result = plugins.refresh_registered_plugin(source)

    entry = plugins.list_registered_plugins()[0]
    assert result.status == "updated"
    assert result.sha256 == new_sha
    assert entry["source_path"] == str(source.resolve())
    assert entry["sha256"] == new_sha
    assert entry["sha256"] != old_sha
    assert entry["last_refreshed_at"]
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY
    assert not plugins.is_plugin_trusted(source)


def test_refresh_invalid_revision_unloads_old_plugin_and_keeps_old_manifest(
        plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"
    assert plugins.approve_registered_plugin(source).status == "loaded"
    old_sha = plugins.list_registered_plugins()[0]["sha256"]

    source.write_text("def broken(:  # INVALID_SOURCE\n", encoding="utf-8")
    result = plugins.refresh_registered_plugin(source)

    assert result.status == "failed"
    assert "Syntax error" in result.error
    assert plugins.list_registered_plugins()[0]["sha256"] == old_sha
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY


def test_refresh_identity_change_requires_explicit_reregistration(
        plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"
    old_sha = plugins.list_registered_plugins()[0]["sha256"]

    source.write_text(
        SOURCE.replace("RegisteredAlgo", "DifferentRegisteredAlgo")
        + "\n# CHANGED_IDENTITY\n", encoding="utf-8")
    result = plugins.refresh_registered_plugin(source)

    assert result.status == "identity_changed"
    assert "DifferentRegisteredAlgo" in result.error
    assert plugins.list_registered_plugins()[0]["sha256"] == old_sha


def test_refresh_missing_source_is_reported(plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"
    assert plugins.approve_registered_plugin(source).status == "loaded"
    source.unlink()

    result = plugins.refresh_registered_plugin(source)

    assert result.status == "missing"
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY


def test_refresh_inaccessible_source_is_reported(
        plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"
    assert plugins.approve_registered_plugin(source).status == "loaded"
    monkeypatch.setattr(
        plugins, "file_sha256",
        lambda path: (_ for _ in ()).throw(PermissionError("access denied")),
    )

    result = plugins.refresh_registered_plugin(source)

    assert result.status == "unavailable"
    assert "access denied" in result.error


def test_changed_revision_requires_explicit_approval_after_refresh(
        plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    source.write_text(SOURCE + "\n# revision requiring approval\n", encoding="utf-8")
    refreshed = plugins.refresh_registered_plugin(source)
    assert refreshed.status == "updated"
    assert not plugins.is_plugin_trusted(source)
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY

    approved = plugins.approve_registered_plugin(source)

    assert approved.status == "loaded"
    assert plugins.is_plugin_trusted(source)
    assert "RegisteredAlgo" in ALGORITHM_REGISTRY



def test_revoke_uses_registered_digest_when_source_has_changed(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "revoke-changed.py"
    source.write_text(SOURCE, encoding="utf-8")
    registered = plugins.register_plugin(source)
    assert registered.status == "pending"
    assert plugins.approve_registered_plugin(source).status == "loaded"
    registered_sha = plugins.list_registered_plugins()[0]["sha256"]

    source.write_text(SOURCE + "\\n# changed after approval\\n", encoding="utf-8")
    changed_sha = plugins.file_sha256(source)
    assert changed_sha != registered_sha

    assert plugins.revoke_registered_plugin(source) is True
    from wds_optimizer.plugin_sandbox.consent import ConsentStore
    store = ConsentStore(plugins._state_dir())
    assert not store.is_trusted(registered_sha)
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY
    assert plugins.list_registered_plugins()[0]["sha256"] == registered_sha


def test_remove_revokes_registered_digest_and_unloads_without_touching_source(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "remove-approved.py"
    original = SOURCE.encode("utf-8")
    source.write_bytes(original)
    registered = plugins.register_plugin(source)
    assert registered.status == "pending"
    assert plugins.approve_registered_plugin(source).status == "loaded"

    assert plugins.remove_registered_plugin(source) is True

    from wds_optimizer.plugin_sandbox.consent import ConsentStore
    assert not ConsentStore(plugins._state_dir()).is_trusted(registered.sha256)
    assert plugins.list_registered_plugins() == []
    assert "RegisteredAlgo" not in ALGORITHM_REGISTRY
    assert source.read_bytes() == original


def test_remove_revokes_registered_digest_not_changed_file_digest(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "remove-changed.py"
    source.write_text(SOURCE, encoding="utf-8")
    registered = plugins.register_plugin(source)
    assert registered.status == "pending"
    plugins.trust_plugin(source, expected_sha256=registered.sha256)

    source.write_text(SOURCE + "\\n# changed bytes\\n", encoding="utf-8")
    changed_sha = plugins.file_sha256(source)
    assert plugins.is_plugin_trusted(source) is False

    assert plugins.remove_registered_plugin(source) is True

    from wds_optimizer.plugin_sandbox.consent import ConsentStore
    store = ConsentStore(plugins._state_dir())
    assert not store.is_trusted(registered.sha256)
    assert not store.is_trusted(changed_sha)
    assert source.read_text(encoding="utf-8") == SOURCE + "\\n# changed bytes\\n"



def test_refresh_rejects_stale_registered_digest_without_inspecting(
        plugin_env, monkeypatch):
    monkeypatch.setattr(plugins, "inspect_plugin", _refresh_inspection)
    source = plugin_env / "refresh-stale.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"
    registered_sha = plugins.list_registered_plugins()[0]["sha256"]
    source.write_text(SOURCE + "\\n# revision changed\\n", encoding="utf-8")
    monkeypatch.setattr(
        plugins, "inspect_plugin",
        lambda *_args, **_kwargs: pytest.fail("stale action must not inspect source"),
    )

    result = plugins.refresh_registered_plugin(
        source, expected_sha256="0" * 64
    )

    assert result.status == "failed"
    assert "registered revision changed" in result.error
    assert plugins.list_registered_plugins()[0]["sha256"] == registered_sha



def test_approval_rejects_stale_manifest_digest_before_recording_consent(
        plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "approve-stale.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    result = plugins.approve_registered_plugin(
        source, expected_sha256="0" * 64
    )

    assert result.status == "pending"
    assert "registered revision changed" in result.error
    assert not plugins.is_plugin_trusted(source)


def test_revoke_rejects_stale_manifest_digest(plugin_env, monkeypatch):
    _fake_inspection(monkeypatch)
    source = plugin_env / "revoke-stale.py"
    source.write_text(SOURCE, encoding="utf-8")
    assert plugins.register_plugin(source).status == "pending"

    with pytest.raises(ValueError, match="revision changed"):
        plugins.revoke_registered_plugin(source, expected_sha256="0" * 64)

    assert plugins.list_registered_plugins()[0]["sha256"] == plugins.file_sha256(source)
