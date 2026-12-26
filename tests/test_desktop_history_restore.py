import pytest

from wds_optimizer.desktop_adapter import (
    Adapter,
    ProtocolError,
    _build_desktop_result_dto_from_archive,
)
from wds_optimizer.persistence.desktop_archive import (
    _encode_snapshot_nonfinite_floats,
    load_portable_snapshot,
    portable_snapshot_from_archive,
    save_portable_snapshot,
)


def _snapshot():
    units = {
        "System": "LPS",
        "DiameterUnit": "mm",
        "PressureUnit": "m",
        "VelocityUnit": "m/s",
        "LengthUnit": "m",
        "FlowUnit": "LPS",
    }
    return {
        "version": "0.4.0",
        "timestamp": "2026-12-20T14:15:16",
        "environment": {},
        "config": {"constraint_policy": "deb_prefers"},
        "problem": {
            "pipe_names": ["P-1", "P-2"],
            "junction_names": ["J-1"],
            "FixedPipes": [1],
            "Pmin": 30.0,
            "Pmax": 100.0,
            "Vmin": 0.0,
            "Vmax": 2.5,
            "use_pmin": True,
            "use_pmax": False,
            "use_vmin": False,
            "use_vmax": True,
            "Units": units,
        },
        "experiment": {
            "experiment_id": "history-exp-1",
            "number_of_runs": 1,
            "algorithms": ["GA"],
            "experiment_seed": 17,
            "NS": 10,
            "MaxGen": 5,
            "cancelled": False,
            "runs": {
                "GA": [{
                    "algorithm": "GA",
                    "run_index": 1,
                    "seed": 17,
                    "score": 12.5,
                    "position": [0.1, 0.2],
                    "feasible": True,
                    "execution_time": 1.25,
                    "convergence": [30.0, 20.0, 12.5],
                    "status": "Success",
                    "error_message": "",
                    "nfe": 50,
                    "n_sim": 20,
                    "nfe_to_best": 40,
                    "extra": {},
                }],
            },
        },
        "best": {
            "algorithm": "GA",
            "run_index": 1,
            "position": [0.1, 0.2],
        },
        "hydraulics": {
            "node_pressures": [31.0],
            "pipe_velocities": [1.2, 1.3],
            "converged": True,
        },
    }


def _archive(snapshot=None):
    value = _snapshot() if snapshot is None else snapshot
    value = _encode_snapshot_nonfinite_floats(value)
    value["__wds_optimizer_desktop_metadata_v1__"] = {"elapsed_seconds": 4.75}
    return {
        "archive_schema_version": 1,
        "id": "history-exp-1",
        "name": "Historical GA run",
        "created_at": "2026-12-20T14:15:16",
        "status": "completed",
        "network_name": "hanoi",
        "algorithms": ["GA"],
        "requested_run_count": 1,
        "completed_run_count": 1,
        "best_algorithm": "GA",
        "best_run_index": 1,
        "best_cost": 12.5,
        "feasible": True,
        "input_fingerprints": {
            "inp": "a" * 64,
            "diameter": "b" * 64,
            "cost": "c" * 64,
        },
        "snapshot": value,
    }


def test_history_snapshot_restores_through_authoritative_desktop_dto():
    dto = _build_desktop_result_dto_from_archive(_archive())

    assert dto["result_schema_version"] == 1
    assert dto["experiment"]["id"] == "history-exp-1"
    assert dto["experiment"]["timestamp"] == "2026-12-20T14:15:16"
    assert dto["experiment"]["elapsed_seconds"] == 4.75
    assert dto["best_run"]["id"] == "GA:1"
    assert dto["runs"][0]["seed"] == 17
    assert dto["runs"][0]["convergence"]["values"] == [30.0, 20.0, 12.5]
    assert dto["runs"][0]["design"]["pipes"][1]["design_status"] == "fixed"
    assert dto["hydraulics"]["pressure"]["values"][0]["value"] == 31.0
    assert dto["hydraulics"]["velocity"]["values"][1]["value"] == 1.3


def test_history_snapshot_restores_tagged_nonfinite_convergence_as_gap():
    snapshot = _snapshot()
    snapshot["experiment"]["runs"]["GA"][0]["convergence"] = [20.0, float("inf"), 10.0]
    dto = _build_desktop_result_dto_from_archive(_archive(snapshot))

    assert dto["runs"][0]["convergence"]["values"] == [20.0, None, 10.0]


def test_history_snapshot_rejects_missing_best_run():
    snapshot = _snapshot()
    snapshot["best"]["run_index"] = 2
    archive = _archive(snapshot)
    archive["best_run_index"] = 2
    with pytest.raises(ProtocolError, match="declared best run"):
        _build_desktop_result_dto_from_archive(archive)


def test_history_snapshot_without_result_is_not_openable():
    archive = _archive()
    archive["status"] = "failed"
    archive["snapshot"] = None
    with pytest.raises(ProtocolError, match="no result snapshot"):
        _build_desktop_result_dto_from_archive(archive)


def test_open_history_result_reports_fingerprint_match(monkeypatch):
    archive = _archive()

    class Store:
        def get_archive(self, _archive_id):
            return archive

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    adapter._loaded_network_digest = "a" * 64
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "open-history-1",
        "type": "open_history_result",
        "payload": {"id": "history-exp-1"},
    })

    assert len(emitted) == 1
    kind, request_id, payload = emitted[0]
    assert (kind, request_id) == ("history_result", "open-history-1")
    assert payload["network_matches"] is True
    assert payload["archive"]["id"] == "history-exp-1"
    assert payload["result"]["experiment"]["id"] == "history-exp-1"


def test_open_history_result_does_not_match_a_different_loaded_network(monkeypatch):
    archive = _archive()

    class Store:
        def get_archive(self, _archive_id):
            return archive

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    adapter._loaded_network_digest = "d" * 64
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "open-history-2",
        "type": "open_history_result",
        "payload": {"id": "history-exp-1"},
    })

    assert emitted[0][2]["network_matches"] is False



def test_history_details_return_metadata_without_transferring_snapshot(monkeypatch):
    archive = _archive()

    class Store:
        def get_archive(self, _archive_id):
            return archive

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "history-detail-1",
        "type": "get_history_item",
        "payload": {"id": "history-exp-1"},
    })

    metadata = emitted[0][2]["archive"]
    assert emitted[0][0:2] == ("history_item", "history-detail-1")
    assert metadata["has_snapshot"] is True
    assert "snapshot" not in metadata



def test_history_restore_preserves_pre_pmax_vmin_snapshot_defaults():
    snapshot = _snapshot()
    snapshot["version"] = "0.3.0"
    for key in ("Pmax", "Vmin", "use_pmin", "use_pmax", "use_vmin", "use_vmax"):
        snapshot["problem"].pop(key, None)
    dto = _build_desktop_result_dto_from_archive(_archive(snapshot))

    constraints = dto["experiment"]["constraints"]
    assert constraints["Pmin"]["enabled"] is True
    assert constraints["Pmin"]["value"] == 30.0
    assert constraints["Pmax"]["enabled"] is False
    assert constraints["Vmin"]["enabled"] is False
    assert constraints["Vmax"]["enabled"] is True
    assert constraints["Vmax"]["value"] == 2.5



def test_open_history_result_reports_unknown_when_no_network_is_loaded(monkeypatch):
    archive = _archive()

    class Store:
        def get_archive(self, _archive_id):
            return archive

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    adapter._loaded_network_digest = None
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "open-history-no-network",
        "type": "open_history_result",
        "payload": {"id": "history-exp-1"},
    })

    assert emitted[0][2]["network_matches"] is None



def test_history_restore_rejects_unknown_snapshot_version():
    snapshot = _snapshot()
    snapshot["version"] = "99.0.0"
    with pytest.raises(ProtocolError, match="Unsupported historical snapshot version"):
        _build_desktop_result_dto_from_archive(_archive(snapshot))


def test_export_history_snapshot_writes_portable_python_snapshot(tmp_path):
    archive = _archive()

    class Store:
        def get_archive(self, _archive_id):
            return archive

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    destination = tmp_path / "historical-run.wdsnapshot"

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "export-snapshot-1",
        "type": "export_history_snapshot",
        "payload": {"id": archive["id"], "path": str(destination)},
    })

    portable = load_portable_snapshot(destination)
    assert portable["version"] == "0.4.0"
    assert portable["__wds_optimizer_desktop_metadata_v1__"]["archive"]["id"] == archive["id"]
    assert emitted[0][0:2] == ("history_snapshot_exported", "export-snapshot-1")
    assert emitted[0][2]["file_name"] == destination.name


def test_import_history_snapshot_validates_before_inserting(tmp_path):
    archive = _archive()
    portable = portable_snapshot_from_archive(archive)
    source = tmp_path / "portable.wdsnapshot"
    save_portable_snapshot(portable, source)
    inserted = []
    emitted = []

    class Store:
        def insert_archive(self, value):
            inserted.append(value)

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "import-snapshot-1",
        "type": "import_history_snapshot",
        "payload": {"path": str(source)},
    })

    assert len(inserted) == 1
    assert inserted[0]["id"] == archive["id"]
    assert _build_desktop_result_dto_from_archive(inserted[0]) == (
        _build_desktop_result_dto_from_archive(archive)
    )
    assert emitted[0][0:2] == ("history_snapshot_imported", "import-snapshot-1")
    assert emitted[0][2]["archive"]["has_snapshot"] is True


def test_import_history_snapshot_rejects_duplicate_or_invalid_restore_before_insert(tmp_path):
    archive = _archive()
    portable = portable_snapshot_from_archive(archive)
    portable["best"]["run_index"] = 999
    source = tmp_path / "invalid.wdsnapshot"
    save_portable_snapshot(portable, source)
    inserted = []
    emitted = []

    class Store:
        def insert_archive(self, value):
            inserted.append(value)

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "import-snapshot-invalid",
        "type": "import_history_snapshot",
        "payload": {"path": str(source)},
    })

    assert inserted == []
    assert emitted[0][0:2] == ("error", "import-snapshot-invalid")
    assert "best-run identity" in emitted[0][2]["message"]
