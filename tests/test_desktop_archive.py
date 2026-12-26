"""Tests for the SQLite-backed desktop experiment archive."""
from __future__ import annotations

import json
import sqlite3

import pytest

from wds_optimizer.persistence.desktop_archive import (
    ARCHIVE_SCHEMA_VERSION,
    DATABASE_SCHEMA_VERSION,
    DesktopArchiveError,
    DesktopArchiveStore,
    default_archive_database_path,
    load_portable_snapshot,
    save_portable_snapshot,
    validate_archive,
)


def _archive(archive_id="exp-001"):
    return {
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "id": archive_id,
        "name": "GA / Hanoi / seed=42",
        "created_at": "2026-12-26T10:00:00",
        "status": "completed",
        "network_name": "Hanoi",
        "algorithms": ["GA"],
        "requested_run_count": 3,
        "completed_run_count": 3,
        "best_algorithm": "GA",
        "best_run_index": 2,
        "best_cost": 942000.0,
        "feasible": True,
        "input_fingerprints": {
            "inp": "a" * 64, "diameter": "b" * 64, "cost": "c" * 64,
        },
        "snapshot": {
            "version": "0.4.0",
            "inputs": {"inp": "[TITLE]\nHanoi\n[END]\n"},
            "experiment": {"runs": {"GA": [{"run_index": 2, "score": 942000.0}]}},
        },
    }


def test_store_initializes_versioned_database(tmp_path):
    store = DesktopArchiveStore(tmp_path / "data" / "history.sqlite3")
    assert store.list_archives() == []
    with sqlite3.connect(store.database_path) as db:
        version = db.execute(
            "SELECT value FROM app_metadata WHERE key='schema_version'"
        ).fetchone()[0]
    assert int(version) == DATABASE_SCHEMA_VERSION


def test_archive_survives_store_reopen_and_roundtrips(tmp_path):
    path = tmp_path / "history.sqlite3"
    DesktopArchiveStore(path).insert_archive(_archive())
    reopened = DesktopArchiveStore(path)
    loaded = reopened.get_archive("exp-001")
    assert loaded == _archive()


def test_list_returns_metadata_without_snapshot_and_supports_filters(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    store.insert_archive(_archive())
    second = _archive("exp-002")
    second["name"] = "SADE / Twoloop"
    second["network_name"] = "Twoloop"
    second["status"] = "cancelled"
    store.insert_archive(second)

    rows = store.list_archives(query="hanoi")
    assert len(rows) == 1
    assert rows[0]["id"] == "exp-001"
    assert "snapshot" not in rows[0]
    assert store.list_archives(status="cancelled")[0]["id"] == "exp-002"


def test_duplicate_archive_id_is_rejected_without_overwriting(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    store.insert_archive(_archive())
    duplicate = _archive()
    duplicate["name"] = "replacement"
    with pytest.raises(DesktopArchiveError, match="already exists"):
        store.insert_archive(duplicate)
    assert store.get_archive("exp-001")["name"] == "GA / Hanoi / seed=42"


def test_rename_changes_only_display_name_and_delete_is_explicit(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    store.insert_archive(_archive())
    store.rename_archive("exp-001", "Reviewed Hanoi run")
    loaded = store.get_archive("exp-001")
    assert loaded["name"] == "Reviewed Hanoi run"
    assert loaded["snapshot"] == _archive()["snapshot"]
    store.delete_archive("exp-001")
    assert store.list_archives() == []


def test_failed_validation_does_not_insert_partial_record(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    invalid = _archive()
    invalid["snapshot"] = {"not_a_versioned_snapshot": True}
    with pytest.raises(DesktopArchiveError):
        store.insert_archive(invalid)
    assert store.list_archives() == []


def test_corrupt_snapshot_is_reported_without_crashing_history_list(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    store.insert_archive(_archive())
    with sqlite3.connect(store.database_path) as db:
        db.execute(
            "UPDATE experiments SET snapshot_json = ? WHERE id = ?",
            ("{broken", "exp-001"),
        )
    assert len(store.list_archives()) == 1
    with pytest.raises(DesktopArchiveError, match="corrupt"):
        store.get_archive("exp-001")


def test_unknown_archive_schema_is_rejected():
    invalid = _archive()
    invalid["archive_schema_version"] = 999
    with pytest.raises(DesktopArchiveError, match="Unsupported desktop archive schema"):
        validate_archive(invalid)


def test_invalid_numbers_and_fingerprints_are_rejected():
    invalid = _archive()
    invalid["best_cost"] = float("nan")
    with pytest.raises(DesktopArchiveError, match="finite"):
        validate_archive(invalid)

    invalid = _archive()
    invalid["input_fingerprints"]["inp"] = "not-a-sha256"
    with pytest.raises(DesktopArchiveError, match="SHA-256"):
        validate_archive(invalid)


def test_pagination_is_bounded(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    with pytest.raises(DesktopArchiveError, match="page size"):
        store.list_archives(limit=501)
    with pytest.raises(DesktopArchiveError, match="offset"):
        store.list_archives(offset=-1)



def test_default_database_path_uses_host_app_data_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("WDS_DESKTOP_DATA_DIR", str(tmp_path))
    assert default_archive_database_path() == (
        tmp_path.resolve() / "history" / "desktop-history.sqlite3"
    )


def test_default_database_path_requires_host_configuration(monkeypatch):
    monkeypatch.delenv("WDS_DESKTOP_DATA_DIR", raising=False)
    with pytest.raises(DesktopArchiveError, match="WDS_DESKTOP_DATA_DIR"):
        default_archive_database_path()



def test_failed_execution_archive_can_exist_without_scientific_snapshot(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    failed = _archive("failed-001")
    failed.update({
        "status": "failed",
        "completed_run_count": 0,
        "best_algorithm": None,
        "best_run_index": None,
        "best_cost": None,
        "feasible": None,
        "snapshot": None,
    })
    store.insert_archive(failed)
    restored = store.get_archive("failed-001")
    assert restored["status"] == "failed"
    assert restored["snapshot"] is None



def test_newer_database_schema_is_not_opened_or_downgraded(tmp_path):
    path = tmp_path / "history.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE app_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO app_metadata(key, value) VALUES('schema_version', '999')"
        )
    with pytest.raises(DesktopArchiveError, match="newer than supported"):
        DesktopArchiveStore(path)
    with sqlite3.connect(path) as db:
        version = db.execute(
            "SELECT value FROM app_metadata WHERE key='schema_version'"
        ).fetchone()[0]
    assert version == "999"


def test_failed_insert_transaction_rolls_back_without_partial_row(tmp_path):
    path = tmp_path / "history.sqlite3"
    store = DesktopArchiveStore(path)
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TRIGGER reject_archive BEFORE INSERT ON experiments
               BEGIN SELECT RAISE(ABORT, 'forced test failure'); END"""
        )
    with pytest.raises(DesktopArchiveError):
        store.insert_archive(_archive())
    with sqlite3.connect(path) as db:
        count = db.execute("SELECT COUNT(*) FROM experiments").fetchone()[0]
    assert count == 0



def test_portable_snapshot_roundtrip_uses_atomic_writer(tmp_path):
    snapshot = {
        "version": "0.4.0",
        "inputs": {"inp": "[TITLE]\nHanoi\n[END]\n"},
        "experiment": {"runs": {"GA": [{"seed": 42, "score": 123.0}]}},
    }
    destination = tmp_path / "nested" / "experiment.json"
    saved = save_portable_snapshot(snapshot, destination)
    assert saved == destination.resolve()
    assert load_portable_snapshot(destination) == snapshot
    assert not list(destination.parent.glob("*.tmp"))


def test_portable_snapshot_rejects_corrupt_json(tmp_path):
    source = tmp_path / "corrupt.json"
    source.write_text("{broken", encoding="utf-8")
    with pytest.raises(DesktopArchiveError, match="valid UTF-8 JSON"):
        load_portable_snapshot(source)


def test_portable_snapshot_rejects_missing_version(tmp_path):
    destination = tmp_path / "bad.json"
    with pytest.raises(DesktopArchiveError, match="version"):
        save_portable_snapshot({"experiment": {}}, destination)
    assert not destination.exists()



def test_portable_snapshot_does_not_overwrite_existing_file_without_opt_in(tmp_path):
    destination = tmp_path / "existing.json"
    destination.write_text('{"version":"old"}', encoding="utf-8")
    with pytest.raises(DesktopArchiveError, match="Could not atomically save"):
        save_portable_snapshot({"version": "0.4.0"}, destination)
    assert destination.read_text(encoding="utf-8") == '{"version":"old"}'

    save_portable_snapshot({"version": "0.4.0"}, destination, overwrite=True)
    assert load_portable_snapshot(destination) == {"version": "0.4.0"}
