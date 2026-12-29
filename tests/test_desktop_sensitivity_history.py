from __future__ import annotations

from wds_optimizer.desktop_adapter import Adapter
from wds_optimizer.persistence.desktop_archive import ARCHIVE_SCHEMA_VERSION, DesktopArchiveStore, default_archive_database_path
from wds_optimizer.persistence.desktop_sensitivity_archive import SensitivityBatchArchiveStore


def _record(batch_id: str = "batch-001") -> dict:
    return {
        "batch_schema_version": 1,
        "id": batch_id,
        "name": "Sensitivity / Hanoi",
        "created_at": "2026-12-29T10:00:00+00:00",
        "status": "cancelled",
        "network_name": "Hanoi",
        "points_done": 1,
        "total_points": 2,
        "n_runs": 3,
        "elapsed_seconds": 4.5,
        "input_fingerprints": {"inp": "a" * 64, "diameter": None, "cost": None},
        "manifest": {
            "manifest_schema_version": 1,
            "contract_version": 1,
            "catalogue_revision": "b" * 64,
            "selected_algorithms": ["GA"],
            "plan_rows": [{
                "row_id": "row-1", "parameter": "GA.pc", "algorithm": "GA",
                "values": [0.7, 0.8],
            }],
            "n_runs": 3,
            "experiment_seed": 12,
            "optimization": {"ns": 20, "max_gen": 30},
        },
        "points": [
            {
                "id": f"{batch_id}-p1", "point_index": 0, "row_id": "row-1",
                "parameter": "GA.pc", "algorithm": "GA", "value": 0.7,
                "status": "Success", "best_score": 10.0, "mean_score": 11.0,
                "std_score": 1.0, "feasible_pct": 100.0,
                "elapsed_seconds": 2.0, "error": "",
                "diagnostics": {
                    "schema_version": 1, "algorithm": "GA",
                    "effective_parameters": {"ga_pc": 0.7, "ga_pm": 0.03},
                    "crossover": {"pair_opportunities": 20, "events": 14, "observed_rate": 0.7},
                    "mutation": {"gene_trials": 200, "genes_selected": 6,
                        "genes_applied": 5, "genes_changed": 5,
                        "selected_rate": 0.03, "applied_rate": 0.025},
                },
                "optimization_archive_id": None,
            },
            {
                "id": f"{batch_id}-p2", "point_index": 1, "row_id": "row-1",
                "parameter": "GA.pc", "algorithm": "GA", "value": 0.8,
                "status": "NotStarted", "best_score": None, "mean_score": None,
                "std_score": None, "feasible_pct": None,
                "elapsed_seconds": None, "error": "",
                "optimization_archive_id": None,
            },
        ],
    }


def _adapter_with_events(monkeypatch, tmp_path):
    monkeypatch.setenv("WDS_DESKTOP_DATA_DIR", str(tmp_path))
    adapter = Adapter()
    events = []
    monkeypatch.setattr(adapter, "emit", lambda kind, request_id, payload: events.append((kind, request_id, payload)))
    return adapter, events


def test_history_list_includes_sensitivity_batches_and_kind(tmp_path, monkeypatch):
    adapter, events = _adapter_with_events(monkeypatch, tmp_path)
    archive_path = default_archive_database_path()
    optimization_store = DesktopArchiveStore(archive_path)
    optimization_store.insert_archive({
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "id": "optimization-001", "name": "Optimization / Hanoi",
        "created_at": "2026-12-29T09:00:00+00:00", "status": "completed",
        "network_name": "Hanoi", "algorithms": ["GA"],
        "requested_run_count": 1, "completed_run_count": 1,
        "best_algorithm": "GA", "best_run_index": 0, "best_cost": 10.0,
        "feasible": True,
        "input_fingerprints": {"inp": "a" * 64, "diameter": None, "cost": None},
        "snapshot": {"version": "0.4.0", "experiment": {"runs": {}}},
    })
    SensitivityBatchArchiveStore(archive_path).insert_batch(_record())

    adapter._dispatch_history("list-1", "list_history", {"limit": 50, "offset": 0})

    assert events[0][0:2] == ("history_list", "list-1")
    rows = events[0][2]["entries"]
    assert len(rows) == 2
    assert [row["kind"] for row in rows] == ["sensitivity_batch", "optimization"]
    assert rows[0]["id"] == "batch-001"
    assert rows[0]["points_done"] == 1
    assert rows[0]["total_points"] == 2
    assert rows[1]["id"] == "optimization-001"


def test_history_item_and_points_are_retrievable_with_bounded_pages(tmp_path, monkeypatch):
    adapter, events = _adapter_with_events(monkeypatch, tmp_path)
    archive_path = default_archive_database_path()
    DesktopArchiveStore(archive_path)
    SensitivityBatchArchiveStore(archive_path).insert_batch(_record())

    adapter._dispatch_history("item-1", "get_history_item", {
        "id": "batch-001", "kind": "sensitivity_batch",
    })
    kind, request_id, payload = events[-1]
    assert (kind, request_id) == ("history_item", "item-1")
    assert payload["archive"]["kind"] == "sensitivity_batch"
    assert payload["archive"]["has_more_points"] is False
    assert [point["status"] for point in payload["archive"]["points"]] == [
        "Success", "NotStarted",
    ]
    assert payload["archive"]["points"][0]["diagnostics"]["effective_parameters"] == {
        "ga_pc": 0.7, "ga_pm": 0.03,
    }

    adapter._dispatch_history("points-first", "list_sensitivity_batch_points", {
        "id": "batch-001", "limit": 1, "offset": 0,
    })
    kind, request_id, payload = events[-1]
    assert (kind, request_id) == ("history_batch_points", "points-first")
    assert payload["points"][0]["value"] == 0.7
    assert payload["points"][0]["diagnostics"]["crossover"]["events"] == 14
    assert payload["has_more_points"] is True

    adapter._dispatch_history("points-second", "list_sensitivity_batch_points", {
        "id": "batch-001", "limit": 1, "offset": 1,
    })
    kind, request_id, payload = events[-1]
    assert (kind, request_id) == ("history_batch_points", "points-second")
    assert payload["points"][0]["value"] == 0.8
    assert payload["offset"] == 1
    assert payload["has_more_points"] is False


def test_history_rename_and_delete_dispatch_by_batch_kind(tmp_path, monkeypatch):
    adapter, events = _adapter_with_events(monkeypatch, tmp_path)
    archive_path = default_archive_database_path()
    DesktopArchiveStore(archive_path)
    store = SensitivityBatchArchiveStore(archive_path)
    store.insert_batch(_record())

    adapter._dispatch_history("rename-1", "rename_history_item", {
        "id": "batch-001", "name": "Renamed batch", "kind": "sensitivity_batch",
    })
    assert events[-1][0:2] == ("ack", "rename-1")
    assert store.get_batch("batch-001")["name"] == "Renamed batch"

    adapter._dispatch_history("delete-1", "delete_history_item", {
        "id": "batch-001", "kind": "sensitivity_batch",
    })
    assert events[-1][0:2] == ("ack", "delete-1")
    assert store.list_batches() == []
