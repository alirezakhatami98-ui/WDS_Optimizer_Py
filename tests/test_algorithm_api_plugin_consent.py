"""Tests for content- and policy-bound plugin consent decisions."""

from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.plugin_consent import (
    ConsentChoice,
    ConsentError,
    ConsentKey,
    ConsentPersistenceUnavailable,
    InMemoryConsentLedger,
    PluginConsentManager,
)
from wds_optimizer.algorithm_api.plugin_snapshot import (
    PluginSnapshotStore,
    read_plugin_source,
)


PLUGIN = b'''
ALGORITHM_META = {
    "short_id": "ConsentPlugin",
    "display_name": "Consent Plugin",
    "category": "Custom",
    "paper_faithful": False,
    "description": "Consent test.",
    "references": ["-"],
    "params": [],
    "constraint_policy": "deb_prefers",
    "api_version": 1,
}
'''


def _snapshot(tmp_path, name="algorithm.py", content=PLUGIN):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    original = plugin_dir / name
    original.write_bytes(content)
    root = tmp_path / "snapshots"
    root.mkdir(parents=True, exist_ok=True)
    store = PluginSnapshotStore(root)
    return store, store.create(read_plugin_source(original))


def test_consent_key_requires_lowercase_sha256_and_positive_integer_policy():
    valid = "a" * 64
    assert ConsentKey(valid, 1).policy_version == 1
    for digest in ("A" * 64, "a" * 63, "g" * 64, ""):
        with pytest.raises(ConsentError):
            ConsentKey(digest, 1)
    for version in (0, -1, True, 1.0, "1"):
        with pytest.raises(ConsentError):
            ConsentKey(valid, version)


def test_cancel_does_not_create_acceptance(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    manager = PluginConsentManager()
    assert manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.CANCEL) is False
    assert manager.is_accepted(snapshot, store, run_id="r1") is False


def test_accept_this_run_is_scoped_to_run_id(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    manager = PluginConsentManager()
    assert manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.ACCEPT_THIS_RUN)
    assert manager.is_accepted(snapshot, store, run_id="r1")
    assert not manager.is_accepted(snapshot, store, run_id="r2")


def test_accept_this_run_expires_when_run_ends(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    manager = PluginConsentManager()
    manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.ACCEPT_THIS_RUN)
    assert manager.end_run("r1") == 1
    # An unverifiable snapshot cannot be queried as accepted or rejected:
    # consent evaluation itself must fail closed.
    with pytest.raises(ValueError):
        manager.is_accepted(snapshot, store, run_id="r1")


def test_always_accept_fails_closed_without_ledger(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    manager = PluginConsentManager()
    with pytest.raises(ConsentPersistenceUnavailable):
        manager.decide(
            snapshot, store, run_id="r1",
            choice=ConsentChoice.ALWAYS_ACCEPT_VERSION,
        )
    assert not manager.is_accepted(snapshot, store, run_id="r1")


def test_ledger_acceptance_applies_only_to_exact_hash_and_policy(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    ledger = InMemoryConsentLedger()
    manager = PluginConsentManager(policy_version=3, ledger=ledger)
    assert manager.decide(
        snapshot, store, run_id="r1",
        choice=ConsentChoice.ALWAYS_ACCEPT_VERSION,
    )
    assert manager.is_accepted(snapshot, store, run_id="r2")

    changed_store, changed_snapshot = _snapshot(
        tmp_path / "changed", content=PLUGIN + b"\n# changed"
    )
    assert not manager.is_accepted(changed_snapshot, changed_store, run_id="r3")

    new_policy = PluginConsentManager(policy_version=4, ledger=ledger)
    assert not new_policy.is_accepted(snapshot, store, run_id="r4")


def test_same_content_at_different_path_uses_same_consent_key(tmp_path):
    store1, snapshot1 = _snapshot(tmp_path / "one", "first.py")
    store2, snapshot2 = _snapshot(tmp_path / "two", "renamed.py")
    ledger = InMemoryConsentLedger()
    manager = PluginConsentManager(ledger=ledger)
    manager.decide(
        snapshot1, store1, run_id="r1",
        choice=ConsentChoice.ALWAYS_ACCEPT_VERSION,
    )
    assert manager.is_accepted(snapshot2, store2, run_id="r2")


def test_snapshot_tampering_fails_before_consent_is_granted(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    manager = PluginConsentManager()
    snapshot.path.write_bytes(PLUGIN + b"\n# tampered")
    with pytest.raises(ValueError):
        manager.decide(
            snapshot, store, run_id="r1",
            choice=ConsentChoice.ACCEPT_THIS_RUN,
        )
    assert not manager.is_accepted(snapshot, store, run_id="r1")


def test_revocation_removes_matching_persistent_and_run_acceptance(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    ledger = InMemoryConsentLedger()
    manager = PluginConsentManager(ledger=ledger)
    manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.ACCEPT_THIS_RUN)
    manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.ALWAYS_ACCEPT_VERSION)
    key = ConsentKey(snapshot.sha256, manager.policy_version)
    assert manager.revoke(key)
    assert not manager.is_accepted(snapshot, store, run_id="r1")


def test_revoke_all_clears_all_acceptance_records(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    ledger = InMemoryConsentLedger()
    manager = PluginConsentManager(ledger=ledger)
    manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.ACCEPT_THIS_RUN)
    manager.decide(snapshot, store, run_id="r1", choice=ConsentChoice.ALWAYS_ACCEPT_VERSION)
    assert manager.revoke_all() == 2
    assert not manager.is_accepted(snapshot, store, run_id="r1")


def test_invalid_run_id_and_choice_are_rejected(tmp_path):
    store, snapshot = _snapshot(tmp_path)
    manager = PluginConsentManager()
    with pytest.raises(ConsentError):
        manager.decide(snapshot, store, run_id="", choice=ConsentChoice.CANCEL)
    with pytest.raises(ConsentError):
        manager.decide(snapshot, store, run_id="r1", choice="surprise")
