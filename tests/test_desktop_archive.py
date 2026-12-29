"""Tests for the SQLite-backed desktop experiment archive."""
from __future__ import annotations

import json
import sqlite3

import pytest

from wds_optimizer.persistence.desktop_archive import (
    ARCHIVE_SCHEMA_VERSION,
    archive_from_portable_snapshot,
    build_archive_from_optimization_result,
    build_failure_archive_from_request,
    DATABASE_SCHEMA_VERSION,
    DesktopArchiveError,
    DesktopArchiveStore,
    default_archive_database_path,
    decode_snapshot_nonfinite_floats,
    load_portable_snapshot,
    portable_snapshot_from_archive,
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





def test_failure_archive_captures_request_without_fabricating_snapshot(tmp_path):
    inp = tmp_path / "Hanoi.inp"
    diameter = tmp_path / "D.txt"
    cost = tmp_path / "Cost.txt"
    inp.write_text("[TITLE]\\nHanoi\\n", encoding="utf-8")
    diameter.write_text("diameters", encoding="utf-8")
    cost.write_text("costs", encoding="utf-8")

    class Request:
        inp_path = str(inp)
        d_path = str(diameter)
        cost_path = str(cost)
        diam_unit = "mm"
        algorithms = ("GA", "SADE")
        n_runs = 4
        seed = 42
        ns = 30
        max_gen = 80
        constraints = {
            "Pmin": {"enabled": True, "value": 30.0},
            "Pmax": {"enabled": False, "value": 100.0},
            "Vmin": {"enabled": False, "value": 0.0},
            "Vmax": {"enabled": True, "value": 2.5},
        }
        fixed_pipes = (1, 3)
        constraint_policy = "deb_prefers"
        algorithm_params = {"GA": {"pc": 0.8}}

    archive = build_failure_archive_from_request(
        Request(), diagnostic="RuntimeError: hydraulic solver failed",
    )
    assert archive["status"] == "failed"
    assert archive["snapshot"] is None
    assert archive["requested_run_count"] == 8
    assert archive["completed_run_count"] == 0
    assert archive["best_algorithm"] is None
    assert archive["failure"]["diagnostic"] == "RuntimeError: hydraulic solver failed"
    config = archive["failure"]["configuration"]
    assert config["seed"] == 42
    assert config["population_size"] == 30
    assert config["max_generations"] == 80
    assert config["fixed_pipe_indices"] == [1, 3]
    assert config["algorithm_params"] == {"GA": {"pc": 0.8}}
    assert archive["input_fingerprints"]["inp"] is not None

    cancelled = build_failure_archive_from_request(
        Request(), diagnostic="Cancelled by user", status="cancelled",
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["snapshot"] is None


def test_failure_archive_roundtrips_diagnostic_and_configuration(tmp_path):
    store = DesktopArchiveStore(tmp_path / "history.sqlite3")
    failed = _archive("failed-with-diagnostic")
    failed.update({
        "status": "failed",
        "completed_run_count": 0,
        "best_algorithm": None,
        "best_run_index": None,
        "best_cost": None,
        "feasible": None,
        "snapshot": None,
        "failure": {
            "diagnostic": "RuntimeError: solver initialization failed",
            "configuration": {"seed": 17, "population_size": 24},
        },
    })
    store.insert_archive(failed)
    restored = store.get_archive("failed-with-diagnostic")
    assert restored["snapshot"] is None
    assert restored["failure"] == failed["failure"]


def test_failure_archive_rejects_unbounded_or_malformed_diagnostics():
    failed = _archive("bad-failure")
    failed.update({
        "status": "failed", "completed_run_count": 0,
        "best_algorithm": None, "best_run_index": None,
        "best_cost": None, "feasible": None, "snapshot": None,
        "failure": {"diagnostic": "x" * 4001, "configuration": {}},
    })
    with pytest.raises(DesktopArchiveError, match="diagnostic"):
        validate_archive(failed)


def test_schema_v1_migrates_to_v2_without_losing_existing_history(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    item = _archive("legacy-v1")
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE app_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO app_metadata(key, value) VALUES('schema_version', '1')"
        )
        db.execute(
            """CREATE TABLE experiments (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
                status TEXT NOT NULL, network_name TEXT NOT NULL,
                algorithms_json TEXT NOT NULL, requested_run_count INTEGER NOT NULL,
                completed_run_count INTEGER NOT NULL, best_algorithm TEXT,
                best_run_index INTEGER, best_cost REAL, feasible INTEGER,
                archive_schema_version INTEGER NOT NULL, snapshot_json TEXT NOT NULL,
                input_fingerprints_json TEXT NOT NULL
            )"""
        )
        db.execute(
            """INSERT INTO experiments VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )""",
            (
                item["id"], item["name"], item["created_at"], item["status"],
                item["network_name"], json.dumps(item["algorithms"]),
                item["requested_run_count"], item["completed_run_count"],
                item["best_algorithm"], item["best_run_index"], item["best_cost"],
                1, item["archive_schema_version"], json.dumps(item["snapshot"]),
                json.dumps(item["input_fingerprints"]),
            ),
        )

    store = DesktopArchiveStore(path)
    restored = store.get_archive("legacy-v1")
    assert restored["snapshot"] == item["snapshot"]
    # Legacy archives retain their original public dictionary shape.
    assert "failure" not in restored
    with sqlite3.connect(path) as db:
        version = db.execute(
            "SELECT value FROM app_metadata WHERE key='schema_version'"
        ).fetchone()[0]
        columns = {row[1] for row in db.execute("PRAGMA table_info(experiments)")}
    assert version == str(DATABASE_SCHEMA_VERSION)
    assert "failure_json" in columns
    assert len(store.list_archives()) == 1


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



def _optimization_result_fixture(tmp_path, *, cancelled=False, run_status="Success", snapshot=None):
    cancelled_value = cancelled
    run_status_value = run_status
    snapshot_value = snapshot if snapshot is not None else {
        "version": "0.4.0",
        "inputs": {"inp": "[TITLE]\nHanoi\n[END]\n", "D_txt": "diameters", "cost_txt": "costs"},
        "experiment": {"runs": {"GA": [{"seed": 42}]}},
    }

    class Request:
        inp_path = str(tmp_path / "hanoi.inp")
        d_path = str(tmp_path / "D.txt")
        cost_path = str(tmp_path / "Cost.txt")

    class Record:
        status = run_status_value

    class Experiment:
        experiment_id = "experiment-auto-001"
        timestamp = __import__("datetime").datetime(2026, 12, 26, 12, 0, 0)
        number_of_runs = 2
        algorithms = ["GA"]
        experiment_seed = 42
        NS = 20
        runs = {"GA": [Record(), Record()]}
        cancelled = cancelled_value

    class Result:
        request = Request()
        experiment = Experiment()
        best_score = 942000.0
        best_algo = "GA"
        best_run_index = 1
        best_feasible = True

        @staticmethod
        def to_json(*, include_inputs=True):
            assert include_inputs is True
            return json.dumps(snapshot_value).encode("utf-8")

    (tmp_path / "hanoi.inp").write_text("[TITLE]\nHanoi\n[END]\n", encoding="utf-8")
    (tmp_path / "D.txt").write_text("diameters", encoding="utf-8")
    (tmp_path / "Cost.txt").write_text("costs", encoding="utf-8")
    return Result()


def test_archive_builder_preserves_snapshot_and_hashes_source_inputs(tmp_path):
    result = _optimization_result_fixture(tmp_path)
    archive = build_archive_from_optimization_result(
        result, {"experiment": {"timestamp": "2026-12-26T12:00:00"}}
    )
    assert archive["id"] == "experiment-auto-001"
    assert archive["status"] == "completed"
    assert archive["requested_run_count"] == 2
    assert archive["completed_run_count"] == 2
    assert archive["best_cost"] == 942000.0
    assert archive["snapshot"]["inputs"]["inp"] == "[TITLE]\nHanoi\n[END]\n"
    assert archive["source_inputs"]["inp"].endswith("hanoi.inp")
    assert len(archive["input_fingerprints"]["inp"]) == 64


def test_archive_builder_distinguishes_cancelled_and_partial_experiments(tmp_path):
    cancelled = build_archive_from_optimization_result(
        _optimization_result_fixture(tmp_path, cancelled=True),
        {"experiment": {"timestamp": "2026-12-26T12:00:00"}},
    )
    assert cancelled["status"] == "cancelled"

    partial = build_archive_from_optimization_result(
        _optimization_result_fixture(tmp_path, run_status="Partial"),
        {"experiment": {"timestamp": "2026-12-26T12:00:00"}},
    )
    assert partial["status"] == "partial"



def test_archive_builder_roundtrips_nonfinite_snapshot_values_as_explicit_tags(tmp_path):
    original = {
        "version": "0.4.0",
        "diagnostics": {
            "positive": float("inf"),
            "negative": float("-inf"),
            "not_a_number": float("nan"),
            "nested": [1.25, float("inf")],
        },
    }
    archive = build_archive_from_optimization_result(
        _optimization_result_fixture(tmp_path, snapshot=original),
        {"experiment": {"timestamp": "2026-12-26T12:00:00"}},
    )
    encoded = archive["snapshot"]
    assert encoded["__wds_optimizer_snapshot_encoding__"] == "tagged-nonfinite-v1"
    assert encoded["diagnostics"]["positive"] == {
        "__wds_optimizer_nonfinite_float_v1__": "positive_infinity"
    }
    restored = decode_snapshot_nonfinite_floats(encoded)
    assert restored["diagnostics"]["positive"] == float("inf")
    assert restored["diagnostics"]["negative"] == float("-inf")
    assert restored["diagnostics"]["not_a_number"] != restored["diagnostics"]["not_a_number"]
    assert restored["diagnostics"]["nested"] == [1.25, float("inf")]
    assert json.dumps(encoded, allow_nan=False)


def test_archive_builder_rejects_reserved_snapshot_encoding_keys(tmp_path):
    original = {
        "version": "0.4.0",
        "__wds_optimizer_snapshot_encoding__": "user-data",
    }
    with pytest.raises(DesktopArchiveError, match="reserved archive metadata key"):
        build_archive_from_optimization_result(
            _optimization_result_fixture(tmp_path, snapshot=original),
            {"experiment": {"timestamp": "2026-12-26T12:00:00"}},
        )


def test_snapshot_nonfinite_decoder_rejects_malformed_tag():
    malformed = {
        "version": "0.4.0",
        "__wds_optimizer_snapshot_encoding__": "tagged-nonfinite-v1",
        "value": {"__wds_optimizer_nonfinite_float_v1__": ["inf"]},
    }
    with pytest.raises(DesktopArchiveError, match="Unknown non-finite"):
        decode_snapshot_nonfinite_floats(malformed)


def _portable_experiment_snapshot():
    return {
        "version": "0.4.0",
        "timestamp": "2026-12-26T10:00:00",
        "problem": {"network_name": "Hanoi"},
        "experiment": {
            "experiment_id": "portable-exp-001",
            "number_of_runs": 1,
            "algorithms": ["GA"],
            "runs": {"GA": [{
                "algorithm": "GA", "run_index": 1, "score": 942000.0,
                "feasible": True, "status": "Success",
            }]},
        },
        "best": {"algorithm": "GA", "run_index": 1},
        "inputs": {
            "inp": "[TITLE]\\nHanoi\\n[END]\\n",
            "D_txt": "diameters",
            "cost_txt": "costs",
        },
    }


def test_portable_snapshot_preserves_archive_provenance_and_roundtrips():
    archive = _archive("portable-exp-001")
    archive["best_run_index"] = 1
    archive["snapshot"] = _portable_experiment_snapshot()
    portable = portable_snapshot_from_archive(archive)

    restored = archive_from_portable_snapshot(portable)
    assert restored["id"] == archive["id"]
    assert restored["name"] == archive["name"]
    assert restored["created_at"] == archive["created_at"]
    assert restored["input_fingerprints"] == archive["input_fingerprints"]
    assert restored["snapshot"] == portable


def test_portable_snapshot_import_derives_metadata_for_legacy_snapshot():
    snapshot = _portable_experiment_snapshot()
    restored = archive_from_portable_snapshot(snapshot)

    assert restored["id"] == "portable-exp-001"
    assert restored["network_name"] == "Hanoi"
    assert restored["status"] == "completed"
    assert restored["best_algorithm"] == "GA"
    assert restored["best_run_index"] == 1
    assert restored["input_fingerprints"]["inp"] is not None
    assert restored["input_fingerprints"]["diameter"] is not None
    assert restored["input_fingerprints"]["cost"] is not None


def test_portable_snapshot_import_rejects_provenance_mismatch():
    archive = _archive("portable-exp-001")
    archive["snapshot"] = _portable_experiment_snapshot()
    portable = portable_snapshot_from_archive(archive)
    portable["best"]["run_index"] = 99

    with pytest.raises(DesktopArchiveError, match="best-run identity"):
        archive_from_portable_snapshot(portable)
