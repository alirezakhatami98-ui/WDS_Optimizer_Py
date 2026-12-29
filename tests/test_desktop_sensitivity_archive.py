"""Tests for durable desktop sensitivity batch archives."""
from __future__ import annotations

import math
import sqlite3

import pytest

from wds_optimizer.persistence.desktop_archive import (
    ARCHIVE_SCHEMA_VERSION,
    DATABASE_SCHEMA_VERSION,
    DesktopArchiveError,
    DesktopArchiveStore,
)
from wds_optimizer.persistence.desktop_sensitivity_archive import (
    SENSITIVITY_BATCH_SCHEMA_VERSION,
    SensitivityBatchArchiveStore,
    validate_sensitivity_batch,
)


def _batch(batch_id="sweep-001"):
    return {
        "batch_schema_version": SENSITIVITY_BATCH_SCHEMA_VERSION,
        "id": batch_id,
        "name": "GA / Hanoi / sensitivity",
        "created_at": "2026-12-29T10:00:00+00:00",
        "status": "cancelled",
        "network_name": "Hanoi",
        "points_done": 1,
        "total_points": 2,
        "n_runs": 3,
        "elapsed_seconds": 12.5,
        "input_fingerprints": {
            "inp": "a" * 64, "diameter": "b" * 64, "cost": "c" * 64,
        },
        "manifest": {
            "manifest_schema_version": 1,
            "contract_version": 1,
            "catalogue_revision": "d" * 64,
            "selected_algorithms": ["GA"],
            "plan_rows": [{
                "row_id": "row-1", "parameter": "GA.pc", "algorithm": "GA",
                "values": [0.7, 0.8],
            }],
            "n_runs": 3,
            "experiment_seed": 42,
            "optimization": {"ns": 20, "max_gen": 30},
        },
        "points": [
            {
                "id": f"{batch_id}-point-001", "point_index": 0, "row_id": "row-1",
                "parameter": "GA.pc", "algorithm": "GA", "value": 0.7,
                "status": "Success", "best_score": 100.0, "mean_score": 110.0,
                "std_score": 5.0, "feasible_pct": 100.0,
                "elapsed_seconds": 6.0, "error": "",
                "diagnostics": {"algorithm": "GA", "effective_parameters": {"ga_pc": 0.7}},
                "optimization_archive_id": None,
            },
            {
                "id": f"{batch_id}-point-002", "point_index": 1, "row_id": "row-1",
                "parameter": "GA.pc", "algorithm": "GA", "value": 0.8,
                "status": "NotStarted", "best_score": float("inf"),
                "mean_score": float("nan"), "std_score": float("nan"),
                "feasible_pct": 0.0, "elapsed_seconds": None, "error": "",
                "optimization_archive_id": None,
            },
        ],
    }


def _optimization_archive(archive_id="exp-001"):
    return {
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "id": archive_id,
        "name": "GA / Hanoi",
        "created_at": "2026-12-29T09:00:00",
        "status": "completed",
        "network_name": "Hanoi",
        "algorithms": ["GA"],
        "requested_run_count": 1,
        "completed_run_count": 1,
        "best_algorithm": "GA",
        "best_run_index": 0,
        "best_cost": 100.0,
        "feasible": True,
        "input_fingerprints": {"inp": "a" * 64, "diameter": None, "cost": None},
        "snapshot": {"version": "0.4.0", "experiment": {"runs": {}}},
    }


def test_database_schema_four_migration_preserves_existing_optimization(tmp_path):
    path = tmp_path / "history.sqlite3"
    base = DesktopArchiveStore(path)
    base.insert_archive(_optimization_archive())

    # Recreate a genuine schema-v2 starting point with the existing experiment
    # row intact, then let the normal constructor apply the additive migration.
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE sensitivity_batch_points")
        db.execute("DROP TABLE sensitivity_batches")
        db.execute(
            "UPDATE app_metadata SET value = '2' WHERE key = 'schema_version'"
        )

    migrated = DesktopArchiveStore(path)
    assert DATABASE_SCHEMA_VERSION == 4
    assert migrated.get_archive("exp-001")["best_cost"] == 100.0
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT value FROM app_metadata WHERE key='schema_version'"
        ).fetchone()[0] == "4"
        tables = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {"experiments", "sensitivity_batches", "sensitivity_batch_points"} <= tables


def test_schema_v3_database_migrates_point_diagnostics_column(tmp_path):
    path = tmp_path / "history.sqlite3"
    store = SensitivityBatchArchiveStore(str(path))
    store.insert_batch(_batch())
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE sensitivity_batch_points DROP COLUMN diagnostics_json")
        db.execute("UPDATE app_metadata SET value='3' WHERE key='schema_version'")
    DesktopArchiveStore(path)
    points = SensitivityBatchArchiveStore(str(path)).list_points("sweep-001", limit=10)
    assert points[0]["diagnostics"] == {}
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT value FROM app_metadata WHERE key='schema_version'"
        ).fetchone()[0] == "4"


def test_batch_and_points_roundtrip_with_bounded_metadata_listing(tmp_path):
    path = tmp_path / "history.sqlite3"
    store = SensitivityBatchArchiveStore(str(path))
    inserted = store.insert_batch(_batch())
    assert inserted["id"] == "sweep-001"
    assert inserted["manifest"]["catalogue_revision"] == "d" * 64

    reopened = SensitivityBatchArchiveStore(str(path))
    metadata = reopened.list_batches()
    assert len(metadata) == 1
    assert metadata[0]["kind"] == "sensitivity_batch"
    assert "manifest" not in metadata[0]
    assert "points" not in metadata[0]

    points = reopened.list_points("sweep-001", limit=1)
    assert len(points) == 1
    assert points[0]["id"] == "sweep-001-point-001"
    assert points[0]["diagnostics"] == {
        "algorithm": "GA", "effective_parameters": {"ga_pc": 0.7},
    }
    remaining = reopened.list_points("sweep-001", limit=10, offset=1)
    assert remaining[0]["status"] == "NotStarted"
    assert math.isinf(remaining[0]["best_score"])
    assert math.isnan(remaining[0]["mean_score"])


def test_duplicate_batch_id_is_rejected_without_overwrite(tmp_path):
    store = SensitivityBatchArchiveStore(str(tmp_path / "history.sqlite3"))
    store.insert_batch(_batch())
    duplicate = _batch()
    duplicate["name"] = "replacement"
    with pytest.raises(DesktopArchiveError, match="already exists"):
        store.insert_batch(duplicate)
    assert store.get_batch("sweep-001")["name"] == "GA / Hanoi / sensitivity"


def test_invalid_point_and_duplicate_indices_fail_before_insert(tmp_path):
    store = SensitivityBatchArchiveStore(str(tmp_path / "history.sqlite3"))
    invalid = _batch()
    invalid["points"][1]["point_index"] = 0
    with pytest.raises(DesktopArchiveError, match="Duplicate sensitivity point index"):
        store.insert_batch(invalid)
    assert store.list_batches() == []

    invalid = _batch()
    invalid["points"][1]["status"] = "Unknown"
    with pytest.raises(DesktopArchiveError, match="Unsupported sensitivity point status"):
        validate_sensitivity_batch(invalid)

    invalid = _batch()
    invalid["status"] = {"unexpected": "object"}
    with pytest.raises(DesktopArchiveError, match="Unsupported sensitivity batch status"):
        validate_sensitivity_batch(invalid)

    invalid = _batch()
    invalid["points"][1]["status"] = ["unexpected"]
    with pytest.raises(DesktopArchiveError, match="Unsupported sensitivity point status"):
        validate_sensitivity_batch(invalid)


def test_oversized_manifest_and_nonfinite_plan_value_are_rejected():
    invalid = _batch()
    invalid["manifest"] = {
        "manifest_schema_version": 1,
        "payload": "x" * (4 * 1024 * 1024 + 1),
    }
    with pytest.raises(DesktopArchiveError, match="manifest exceeds"):
        validate_sensitivity_batch(invalid)

    invalid = _batch()
    invalid["manifest"]["manifest_schema_version"] = 99
    with pytest.raises(DesktopArchiveError, match="Unsupported sensitivity manifest schema"):
        validate_sensitivity_batch(invalid)

    invalid = _batch()
    invalid["points"][0]["value"] = float("nan")
    with pytest.raises(DesktopArchiveError, match="value must be finite"):
        validate_sensitivity_batch(invalid)

    invalid = _batch()
    invalid["points"][0]["diagnostics"] = []
    with pytest.raises(DesktopArchiveError, match="diagnostics must be an object"):
        validate_sensitivity_batch(invalid)


def test_batch_header_and_all_points_commit_atomically(tmp_path):
    path = tmp_path / "history.sqlite3"
    store = SensitivityBatchArchiveStore(str(path))
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TRIGGER reject_sensitivity_point
               BEFORE INSERT ON sensitivity_batch_points
               BEGIN SELECT RAISE(ABORT, 'forced test failure'); END"""
        )
    with pytest.raises(DesktopArchiveError, match="could not be stored"):
        store.insert_batch(_batch())
    assert store.list_batches() == []
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT COUNT(*) FROM sensitivity_batch_points"
        ).fetchone()[0] == 0


def test_optional_optimization_reference_must_exist_and_is_not_cascaded(tmp_path):
    path = tmp_path / "history.sqlite3"
    optimization_store = DesktopArchiveStore(path)
    optimization_store.insert_archive(_optimization_archive())
    store = SensitivityBatchArchiveStore(str(path))

    batch = _batch()
    batch["points"][0]["optimization_archive_id"] = "missing"
    with pytest.raises(DesktopArchiveError, match="does not exist"):
        store.insert_batch(batch)

    batch = _batch()
    batch["points"][0]["optimization_archive_id"] = "exp-001"
    store.insert_batch(batch)
    store.delete_batch("sweep-001")
    assert optimization_store.get_archive("exp-001")["id"] == "exp-001"


def test_rename_delete_and_pagination_are_scoped_to_batch_id(tmp_path):
    store = SensitivityBatchArchiveStore(str(tmp_path / "history.sqlite3"))
    store.insert_batch(_batch("one"))
    newer_batch = _batch("two")
    newer_batch["created_at"] = "2026-12-29T11:00:00+00:00"
    store.insert_batch(newer_batch)
    store.rename_batch("one", "Reviewed batch")
    assert store.get_batch("one")["name"] == "Reviewed batch"
    assert [item["id"] for item in store.list_batches(limit=1)] == ["two"]

    with pytest.raises(DesktopArchiveError, match="page size"):
        store.list_batches(limit=501)
    with pytest.raises(DesktopArchiveError, match="offset"):
        store.list_points("one", offset=-1)

    store.delete_batch("one")
    assert [item["id"] for item in store.list_batches()] == ["two"]
    with pytest.raises(DesktopArchiveError, match="was not found"):
        store.get_batch("one")


def test_unknown_batch_schema_is_rejected():
    invalid = _batch()
    invalid["batch_schema_version"] = 999
    with pytest.raises(DesktopArchiveError, match="Unsupported sensitivity batch schema"):
        validate_sensitivity_batch(invalid)
