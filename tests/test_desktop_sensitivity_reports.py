from __future__ import annotations

import csv
import io

import pytest

from wds_optimizer.desktop_adapter import Adapter
from wds_optimizer.persistence.desktop_archive import DesktopArchiveStore
from wds_optimizer.persistence.desktop_sensitivity_archive import (
    SENSITIVITY_BATCH_SCHEMA_VERSION, SensitivityBatchArchiveStore,
)

from wds_optimizer.reporting.desktop_sensitivity import (
    batch_from_desktop_archive,
    desktop_batch_report_csv,
    desktop_batch_report_markdown,
)


def _archive(status="cancelled"):
    return {
        "id": "batch-001",
        "name": "GA / شبکه هانوی",
        "created_at": "2026-12-30T08:30:00+03:30",
        "status": status,
        "network_name": "Hanoi",
        "points_done": 1,
        "total_points": 3,
        "n_runs": 4,
        "elapsed_seconds": 9.5,
        "manifest": {
            "plan_rows": [{
                "row_id": "row-1", "parameter": "GA.ga_pc",
                "algorithm": "GA", "values": [0.2, 0.6, 1.0],
            }],
            "n_runs": 4,
            "experiment_seed": 123,
        },
    }


def _points():
    return [
        {
            "point_index": 0, "row_id": "row-1", "parameter": "GA.ga_pc",
            "algorithm": "GA", "value": 0.2, "status": "Success",
            "best_score": 100.0, "mean_score": 110.0, "std_score": 5.0,
            "feasible_pct": 100.0, "elapsed_seconds": 5.0, "error": "",
            "diagnostics": {"effective_parameters": {"ga_pc": 0.2}},
        },
        {
            "point_index": 1, "row_id": "row-1", "parameter": "GA.ga_pc",
            "algorithm": "GA", "value": 0.6, "status": "NotStarted",
            "best_score": float("inf"), "mean_score": float("nan"),
            "std_score": float("nan"), "feasible_pct": 0.0,
            "elapsed_seconds": None, "error": "", "diagnostics": {},
        },
        {
            "point_index": 2, "row_id": "row-1", "parameter": "GA.ga_pc",
            "algorithm": "GA", "value": 1.0, "status": "Failed",
            "best_score": float("inf"), "mean_score": float("nan"),
            "std_score": float("nan"), "feasible_pct": 0.0,
            "elapsed_seconds": 1.0, "error": "worker failed", "diagnostics": {},
        },
    ]


def test_rebuild_preserves_typed_values_statuses_and_order():
    batch = batch_from_desktop_archive(_archive(), _points())
    assert batch.total_points == 3
    assert batch.points_done == 1
    assert batch.cancelled is True
    assert [point.value for point in batch.params[0].points] == [0.2, 0.6, 1.0]
    assert [point.status for point in batch.params[0].points] == [
        "Success", "NotStarted", "Failed",
    ]
    # Only one point has a finite successful score; recommendation is intentionally withheld.
    assert batch.params[0].recommended_value is None


def test_markdown_discloses_cancelled_batch_and_point_errors():
    report = desktop_batch_report_markdown(_archive(), _points())
    assert "Status:** cancelled" in report
    assert "Points completed:** 1 / 3" in report
    assert "Incomplete batch" in report
    assert "NotStarted" in report
    assert "worker failed" in report
    assert "not formal significance tests" in report
    assert "شبکه هانوی" in report


def test_csv_is_self_describing_and_includes_every_planned_point():
    raw = desktop_batch_report_csv(_archive(), _points())
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert len(rows) == 3
    assert rows[0]["batch_status"] == "cancelled"
    assert rows[0]["network_name"] == "Hanoi"
    assert rows[0]["experiment_seed"] == "123"
    assert rows[1]["status"] == "NotStarted"
    assert rows[1]["best"] == ""
    assert rows[2]["status"] == "Failed"
    assert rows[2]["error"] == "worker failed"


@pytest.mark.parametrize("mutate, message", [
    (lambda archive, points: archive.update(total_points=4), "point count"),
    (lambda archive, points: points[1].update(point_index=0), "duplicate point indices"),
    (lambda archive, points: archive.update(status="unknown"), "terminal status"),
])
def test_invalid_archive_is_rejected(mutate, message):
    archive = _archive()
    points = _points()
    mutate(archive, points)
    with pytest.raises(ValueError, match=message):
        batch_from_desktop_archive(archive, points)



@pytest.mark.parametrize("export_format, suffix", [("csv", ".csv"), ("markdown", ".md")])
def test_adapter_exports_complete_archived_batch(tmp_path, monkeypatch, export_format, suffix):
    database = tmp_path / "history.sqlite3"
    archive = _archive()
    archive.update({
        "batch_schema_version": SENSITIVITY_BATCH_SCHEMA_VERSION,
        "input_fingerprints": {"inp": "a" * 64, "diameter": None, "cost": None},
        "manifest": {
            "manifest_schema_version": 1,
            "contract_version": 1,
            "catalogue_revision": "d" * 64,
            "selected_algorithms": ["GA"],
            "plan_rows": [{
                "row_id": "row-1", "parameter": "GA.ga_pc",
                "algorithm": "GA", "values": [0.2, 0.6, 1.0],
            }],
            "n_runs": 4,
            "experiment_seed": 123,
            "optimization": {"ns": 10, "max_gen": 5},
        },
        "points": [
            {
                **point,
                "id": f"batch-001-point-{point['point_index']}",
                "optimization_archive_id": None,
            }
            for point in _points()
        ],
    })
    SensitivityBatchArchiveStore(str(database)).insert_batch(archive)
    adapter = Adapter()
    monkeypatch.setattr(adapter, "_archive_store", lambda: DesktopArchiveStore(database))
    messages = []
    adapter.emit = lambda kind, request_id, payload: messages.append((kind, request_id, payload))
    destination = tmp_path / f"export{suffix}"

    adapter._dispatch_history("export-1", "export_sensitivity_batch", {
        "batch_id": "batch-001",
        "format": export_format,
        "path": str(destination),
        "overwrite_confirmed": False,
    })

    assert messages[-1][0] == "sensitivity_report_exported"
    assert messages[-1][1] == "export-1"
    assert messages[-1][2]["point_count"] == 3
    assert destination.exists()
    if export_format == "csv":
        assert destination.read_bytes().startswith(b"\xef\xbb\xbf")
    else:
        text = destination.read_text(encoding="utf-8")
        assert "Incomplete batch" in text
        assert "worker failed" in text


def test_adapter_rejects_unconfirmed_overwrite_for_sensitivity_export(tmp_path, monkeypatch):
    destination = tmp_path / "existing.md"
    destination.write_text("keep this", encoding="utf-8")
    database = tmp_path / "history.sqlite3"
    archive = _archive()
    archive.update({
        "batch_schema_version": SENSITIVITY_BATCH_SCHEMA_VERSION,
        "input_fingerprints": {"inp": "a" * 64, "diameter": None, "cost": None},
        "manifest": {
            "manifest_schema_version": 1, "contract_version": 1,
            "catalogue_revision": "d" * 64, "selected_algorithms": ["GA"],
            "plan_rows": [{
                "row_id": "row-1", "parameter": "GA.ga_pc",
                "algorithm": "GA", "values": [0.2, 0.6, 1.0],
            }],
            "n_runs": 4, "experiment_seed": 123,
            "optimization": {"ns": 10, "max_gen": 5},
        },
        "points": [
            {
                **point,
                "id": f"batch-001-point-{point['point_index']}",
                "optimization_archive_id": None,
            }
            for point in _points()
        ],
    })
    SensitivityBatchArchiveStore(str(database)).insert_batch(archive)
    adapter = Adapter()
    monkeypatch.setattr(adapter, "_archive_store", lambda: DesktopArchiveStore(database))
    messages = []
    adapter.emit = lambda kind, request_id, payload: messages.append((kind, request_id, payload))

    adapter._dispatch_history("export-2", "export_sensitivity_batch", {
        "batch_id": "batch-001", "format": "markdown",
        "path": str(destination), "overwrite_confirmed": False,
    })

    assert messages[-1][0] == "error"
    assert destination.read_text(encoding="utf-8") == "keep this"
