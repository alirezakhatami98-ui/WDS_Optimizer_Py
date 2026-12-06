"""Tests for the bounded persistent plugin consent ledger."""

from __future__ import annotations

import json
import multiprocessing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

import wds_optimizer.algorithm_api.plugin_consent_store as store_module
from wds_optimizer.algorithm_api.plugin_consent import (
    ConsentChoice,
    ConsentKey,
    PluginConsentManager,
)
from wds_optimizer.algorithm_api.plugin_snapshot import (
    PluginSnapshotStore,
    read_plugin_source,
)
from wds_optimizer.algorithm_api.plugin_consent_store import (
    LEDGER_FORMAT_VERSION,
    MAX_CONSENT_LEDGER_BYTES,
    MAX_CONSENT_RECORDS,
    ConsentLedgerError,
    JsonFileConsentLedger,
)


def _key(number: int) -> ConsentKey:
    return ConsentKey(f"{number:064x}", 1)


def _accept_in_child_process(root: str, number: int) -> None:
    JsonFileConsentLedger(root).accept(_key(number))


def _ledger(tmp_path):
    root = tmp_path / "host-state"
    root.mkdir(parents=True)
    return JsonFileConsentLedger(root)


def _raw_record(key: ConsentKey) -> dict:
    return {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "decision": "always_accept_version",
        "policy_version": key.policy_version,
        "sha256": key.sha256,
    }


def _write_document(ledger, records, *, version=LEDGER_FORMAT_VERSION):
    ledger.path.write_text(
        json.dumps({"format_version": version, "records": records}),
        encoding="utf-8",
    )


def test_new_ledger_starts_empty_and_round_trips_records(tmp_path):
    ledger = _ledger(tmp_path)
    assert ledger.records() == ()
    ledger.accept(_key(1))
    ledger.accept(_key(2))

    reopened = JsonFileConsentLedger(ledger.root)
    assert reopened.contains(_key(1))
    assert reopened.contains(_key(2))
    assert [record.key for record in reopened.records()] == [_key(1), _key(2)]
    assert reopened.path.stat().st_size <= MAX_CONSENT_LEDGER_BYTES


def test_persistent_ledger_works_through_consent_manager(tmp_path):
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    plugin_path = plugin_dir / "algorithm.py"
    plugin_path.write_text("ALGORITHM_META = {}\n", encoding="utf-8")
    snapshot_root = tmp_path / "snapshots"
    snapshot_root.mkdir()
    snapshot_store = PluginSnapshotStore(snapshot_root)
    snapshot = snapshot_store.create(read_plugin_source(plugin_path))

    ledger = _ledger(tmp_path)
    manager = PluginConsentManager(ledger=ledger)
    assert manager.decide(
        snapshot,
        snapshot_store,
        run_id="first-run",
        choice=ConsentChoice.ALWAYS_ACCEPT_VERSION,
    )
    reopened_manager = PluginConsentManager(
        ledger=JsonFileConsentLedger(ledger.root)
    )
    assert reopened_manager.is_accepted(
        snapshot, snapshot_store, run_id="second-run"
    )


def test_accept_is_idempotent_and_preserves_original_timestamp(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.accept(_key(1))
    original = ledger.records()[0]
    ledger.accept(_key(1))
    assert ledger.records() == (original,)


def test_revoke_and_revoke_all_persist(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.accept(_key(1))
    ledger.accept(_key(2))
    assert ledger.revoke(_key(1)) is True
    assert ledger.revoke(_key(1)) is False
    assert not ledger.contains(_key(1))
    assert ledger.contains(_key(2))
    assert ledger.revoke_all() == 1
    assert ledger.records() == ()
    assert ledger.revoke_all() == 0


def test_ledger_uses_deterministic_serialization(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.accept(_key(9))
    ledger.accept(_key(2))
    original = ledger.path.read_bytes()
    # Idempotent acceptance does not rewrite timestamps or serialization.
    ledger.accept(_key(2))
    assert ledger.path.read_bytes() == original


@pytest.mark.parametrize(
    "payload",
    [
        b'{"format_version":1,"format_version":1,"records":[]}',
        b'{"format_version":1,"records":[],"extra":0}',
        b'{"format_version":true,"records":[]}',
        b'{"format_version":99,"records":[]}',
        b'{"format_version":1,"records":',
        b'not-json',
        b'\xff',
    ],
)
def test_malformed_or_unknown_ledger_fails_closed(tmp_path, payload):
    ledger = _ledger(tmp_path)
    ledger.path.write_bytes(payload)
    with pytest.raises(ConsentLedgerError):
        ledger.contains(_key(1))
    # A subsequent write must not silently replace the corrupt ledger.
    with pytest.raises(ConsentLedgerError):
        ledger.accept(_key(2))
    assert ledger.path.read_bytes() == payload


def test_duplicate_json_keys_inside_a_record_are_rejected(tmp_path):
    ledger = _ledger(tmp_path)
    digest = "a" * 64
    payload = (
        '{"format_version":1,"records":[{'
        '"sha256":"' + digest + '","sha256":"' + digest + '",'
        '"policy_version":1,"decision":"always_accept_version",'
        '"created_at_utc":"2026-01-01T00:00:00+00:00"}]}'
    )
    ledger.path.write_text(payload, encoding="utf-8")
    with pytest.raises(ConsentLedgerError, match="duplicate JSON key"):
        ledger.contains(_key(1))


def test_duplicate_consent_keys_are_rejected(tmp_path):
    ledger = _ledger(tmp_path)
    record = _raw_record(_key(1))
    _write_document(ledger, [record, dict(record)])
    with pytest.raises(ConsentLedgerError, match="duplicate consent keys"):
        ledger.contains(_key(1))


@pytest.mark.parametrize(
    "record",
    [
        {"sha256": "A" * 64, "policy_version": 1, "decision": "always_accept_version",
         "created_at_utc": "2026-01-01T00:00:00+00:00"},
        {"sha256": "a" * 64, "policy_version": True, "decision": "always_accept_version",
         "created_at_utc": "2026-01-01T00:00:00+00:00"},
        {"sha256": "a" * 64, "policy_version": 1, "decision": "accept_this_run",
         "created_at_utc": "2026-01-01T00:00:00+00:00"},
        {"sha256": "a" * 64, "policy_version": 1, "decision": "always_accept_version",
         "created_at_utc": "2026-01-01T00:00:00"},
        {"sha256": "a" * 64, "policy_version": 1, "decision": "always_accept_version",
         "created_at_utc": "2026-01-01T01:00:00+01:00"},
        {"sha256": "a" * 64, "policy_version": 1, "decision": "always_accept_version",
         "created_at_utc": "2026-01-01T00:00:00Z"},
        {"sha256": "a" * 64, "policy_version": 1, "decision": "always_accept_version",
         "created_at_utc": "2026-01-01T00:00:00+00:00", "extra": "not allowed"},
    ],
)
def test_invalid_record_fields_and_values_are_rejected(tmp_path, record):
    ledger = _ledger(tmp_path)
    _write_document(ledger, [record])
    with pytest.raises(ConsentLedgerError):
        ledger.contains(_key(1))


def test_oversized_ledger_is_rejected_without_replacement(tmp_path):
    ledger = _ledger(tmp_path)
    payload = b" " * (MAX_CONSENT_LEDGER_BYTES + 1)
    ledger.path.write_bytes(payload)
    with pytest.raises(ConsentLedgerError, match="size limit"):
        ledger.contains(_key(1))
    with pytest.raises(ConsentLedgerError):
        ledger.revoke_all()
    assert ledger.path.read_bytes() == payload


def test_record_count_limit_is_enforced_on_read_and_write(tmp_path):
    ledger = _ledger(tmp_path)
    records = [_raw_record(_key(i)) for i in range(1, MAX_CONSENT_RECORDS + 2)]
    _write_document(ledger, records)
    with pytest.raises(ConsentLedgerError, match="record collection"):
        ledger.contains(_key(1))
    # A valid ledger at the record ceiling cannot be extended.
    _write_document(ledger, records[:MAX_CONSENT_RECORDS])
    with pytest.raises(ConsentLedgerError, match="record limit"):
        ledger.accept(_key(MAX_CONSENT_RECORDS + 1))
    assert len(ledger.records()) == MAX_CONSENT_RECORDS


def test_atomic_replace_failure_preserves_previous_ledger(tmp_path, monkeypatch):
    ledger = _ledger(tmp_path)
    ledger.accept(_key(1))
    original = ledger.path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(store_module.os, "replace", fail_replace)
    with pytest.raises(ConsentLedgerError, match="committed atomically"):
        ledger.accept(_key(2))
    assert ledger.path.read_bytes() == original
    assert not list(ledger.root.glob(".plugin-consent-*.tmp"))


def test_concurrent_instances_do_not_lose_updates(tmp_path):
    initial = _ledger(tmp_path)

    def add(number):
        JsonFileConsentLedger(initial.root).accept(_key(number))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add, range(1, 33)))

    final = JsonFileConsentLedger(initial.root)
    assert len(final.records()) == 32
    assert all(final.contains(_key(number)) for number in range(1, 33))


def test_concurrent_processes_do_not_lose_updates(tmp_path):
    ledger = _ledger(tmp_path)
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(
            target=_accept_in_child_process,
            args=(str(ledger.root), number),
        )
        for number in range(101, 109)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
        if process.is_alive():
            process.terminate()
            process.join()
            pytest.fail("Consent ledger child process did not finish in time.")
        assert process.exitcode == 0

    reopened = JsonFileConsentLedger(ledger.root)
    assert all(reopened.contains(_key(number)) for number in range(101, 109))
    assert len(reopened.records()) == 8


def test_lock_file_and_ledger_must_not_be_reparse_points(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.accept(_key(1))
    lock_path = ledger.lock_path
    lock_path.unlink()
    lock_path.mkdir()
    with pytest.raises(ConsentLedgerError):
        ledger.contains(_key(1))


def test_root_must_be_absolute_existing_directory(tmp_path):
    with pytest.raises(ConsentLedgerError):
        JsonFileConsentLedger("relative/path")
    with pytest.raises(ConsentLedgerError):
        JsonFileConsentLedger(tmp_path / "missing")
