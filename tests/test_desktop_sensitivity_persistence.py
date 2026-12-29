from __future__ import annotations

from wds_optimizer.desktop_adapter import Adapter
from wds_optimizer.persistence import desktop_archive
from wds_optimizer.persistence.desktop_sensitivity_archive import (
    SensitivityBatchArchiveStore,
)


def _validated_plan() -> dict:
    return {
        "contract_version": 1,
        "catalogue_revision": "a" * 64,
        "selected_algorithms": ["GA"],
        "total_points": 3,
        "n_runs": 2,
        "experiment_seed": 17,
        "plan_rows": [
            {
                "row_id": "row-global",
                "parameter": "NS",
                "algorithm": "GA",
                "values": [10, 20],
            },
            {
                "row_id": "row-algorithm",
                "parameter": "GA.mutation_rate",
                "algorithm": "GA",
                "values": [0.1],
            },
        ],
    }


def test_sensitivity_batch_failure_status_uses_point_summaries():
    from types import SimpleNamespace

    from wds_optimizer.desktop_adapter import _sensitivity_batch_failed

    assert _sensitivity_batch_failed(
        SimpleNamespace(cancelled=False),
        [{"status": "Failed"}, {"status": "Failed"}],
    )
    assert not _sensitivity_batch_failed(
        SimpleNamespace(cancelled=False),
        [{"status": "Failed"}, {"status": "Success"}],
    )
    assert not _sensitivity_batch_failed(
        SimpleNamespace(cancelled=False),
        [{"status": "AllInfeasible"}, {"status": "AllInfeasible"}],
    )
    assert not _sensitivity_batch_failed(
        SimpleNamespace(cancelled=True),
        [{"status": "Failed"}, {"status": "Failed"}],
    )


def test_adapter_archives_all_planned_points_and_keeps_unstarted_values(
    tmp_path, monkeypatch,
):
    database = tmp_path / "history.sqlite3"
    monkeypatch.setattr(
        desktop_archive, "default_archive_database_path", lambda: str(database)
    )
    adapter = Adapter()
    validated = _validated_plan()
    optimization = {
        "inp_path": "C:/private/network.inp",
        "ns": 20,
        "max_gen": 30,
        "constraint_policy": "deb_prefers",
    }
    summary_points = [
        {
            "row_id": "row-global",
            "parameter": "NS",
            "algorithm": "GA",
            "value": 10,
            "status": "Success",
            "best_score": 123.0,
            "mean_score": 130.0,
            "std_score": 4.0,
            "feasible_pct": 100.0,
            "elapsed_seconds": 2.5,
            "error": "",
            "diagnostics": {
                "schema_version": 1, "algorithm": "GA",
                "effective_parameters": {"ga_pc": 0.6, "ga_pm": 0.03},
                "crossover": {"pair_opportunities": 10, "events": 6, "observed_rate": 0.6},
                "mutation": {"gene_trials": 100, "genes_selected": 3,
                    "genes_applied": 2, "genes_changed": 2,
                    "selected_rate": 0.03, "applied_rate": 0.02},
            },
        },
        {
            "row_id": "row-global",
            "parameter": "NS",
            "algorithm": "GA",
            "value": 20,
            "status": "Cancelled",
            "error": "Cancellation requested",
        },
    ]

    archived = adapter._persist_sensitivity_batch(
        validated,
        optimization,
        summary_points,
        status="cancelled",
        points_done=2,
        elapsed_seconds=5.0,
        input_fingerprints={
            "inp": "1" * 64,
            "diameter": "2" * 64,
            "cost": "3" * 64,
        },
        network_name="network.inp",
    )

    assert archived["status"] == "saved"
    store = SensitivityBatchArchiveStore(str(database))
    batches = store.list_batches()
    assert len(batches) == 1
    assert batches[0]["id"] == archived["id"]
    assert batches[0]["status"] == "cancelled"

    batch = store.get_batch(archived["id"])
    assert batch["manifest"]["catalogue_revision"] == "a" * 64
    assert batch["manifest"]["plan_rows"] == validated["plan_rows"]
    assert "inp_path" not in batch["manifest"]["base_optimization"]

    points = store.list_points(archived["id"], limit=10)
    assert [point["status"] for point in points] == [
        "Success", "Cancelled", "NotStarted",
    ]
    assert [point["value"] for point in points] == [10, 20, 0.1]
    assert points[0]["best_score"] == 123.0
    assert points[0]["diagnostics"]["effective_parameters"] == {
        "ga_pc": 0.6, "ga_pm": 0.03,
    }
    assert points[1]["error"] == "Cancellation requested"
    assert points[1]["diagnostics"] == {}


def test_adapter_archives_failed_batch_with_all_remaining_points(
    tmp_path, monkeypatch,
):
    database = tmp_path / "history.sqlite3"
    monkeypatch.setattr(
        desktop_archive, "default_archive_database_path", lambda: str(database)
    )
    adapter = Adapter()
    validated = _validated_plan()

    archived = adapter._persist_sensitivity_batch(
        validated,
        {},
        [],
        status="failed",
        points_done=0,
        elapsed_seconds=0.25,
        input_fingerprints={"inp": None, "diameter": None, "cost": None},
        network_name="Unknown network",
    )

    store = SensitivityBatchArchiveStore(str(database))
    batch = store.get_batch(archived["id"])
    assert batch["status"] == "failed"
    assert batch["points_done"] == 0
    assert [point["status"] for point in store.list_points(archived["id"], limit=10)] == [
        "NotStarted", "NotStarted", "NotStarted",
    ]
