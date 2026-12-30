import json
import threading

import pytest

from wds_optimizer.desktop_adapter import (
    Adapter,
    MAX_FRAME_BYTES,
    PROTOCOL_VERSION,
    ProtocolError,
    decode_frame,
    encode_frame,
)


def envelope(**overrides):
    message = {
        "protocol_version": PROTOCOL_VERSION,
        "request_id": "request-123",
        "type": "load_network",
        "payload": {"inp_path": "network.inp"},
    }
    message.update(overrides)
    return message


def test_encode_and_decode_round_trip():
    original = envelope()
    decoded = decode_frame(encode_frame(original).rstrip(b"\n"))
    assert decoded == original


def test_decode_rejects_non_object_json():
    with pytest.raises(ProtocolError, match="JSON object"):
        decode_frame(b"[]")


def test_decode_rejects_wrong_protocol_version():
    with pytest.raises(ProtocolError, match="protocol version"):
        decode_frame(json.dumps(envelope(protocol_version=99)).encode())


def test_decode_rejects_missing_or_invalid_request_id():
    with pytest.raises(ProtocolError, match="request_id"):
        decode_frame(json.dumps(envelope(request_id="")).encode())


def test_decode_rejects_unknown_request_type():
    with pytest.raises(ProtocolError, match="request type"):
        decode_frame(json.dumps(envelope(type="execute_shell")).encode())


def test_decode_accepts_portable_snapshot_requests():
    for request_type in ("export_history_snapshot", "import_history_snapshot", "export_result", "export_report", "export_sensitivity_batch", "get_report_capability", "start_sensitivity_batch", "cancel_sensitivity_batch", "list_sensitivity_batch_points"):
        decoded = decode_frame(json.dumps(envelope(type=request_type)).encode())
        assert decoded["type"] == request_type


def test_decode_rejects_non_object_payload():
    with pytest.raises(ProtocolError, match="payload"):
        decode_frame(json.dumps(envelope(payload=[])).encode())


def test_decode_rejects_oversized_frame():
    with pytest.raises(ProtocolError, match="size limit"):
        decode_frame(b"x" * (MAX_FRAME_BYTES + 1))


def test_encode_normalizes_non_finite_numbers_to_null():
    decoded = decode_frame(encode_frame(envelope(payload={"value": float("nan")})).rstrip(b"\n"))
    assert decoded["payload"]["value"] is None


def test_decode_rejects_non_string_request_type():
    with pytest.raises(ProtocolError, match="request type"):
        decode_frame(json.dumps(envelope(type=[])).encode())


def test_decode_rejects_boolean_protocol_version():
    with pytest.raises(ProtocolError, match="protocol version"):
        decode_frame(json.dumps(envelope(protocol_version=True)).encode())



def test_optimization_requires_the_loaded_network_path(tmp_path):
    loaded = tmp_path / "loaded.inp"
    requested = tmp_path / "different.inp"
    loaded.write_text("[TITLE]\nLoaded\n", encoding="utf-8")
    requested.write_text("[TITLE]\nDifferent\n", encoding="utf-8")

    adapter = Adapter()
    adapter._loaded_network_path = str(loaded.resolve())
    adapter._loaded_network_digest = adapter._file_digest(str(loaded.resolve()))
    messages = []
    adapter.emit = lambda kind, request_id, payload: messages.append(
        (kind, request_id, payload)
    )

    adapter._run_optimization(
        "run-1", {"inp_path": str(requested)}, threading.Event()
    )

    assert messages
    assert messages[0][0] == "error"
    assert messages[0][1] == "run-1"
    assert "differs from the currently loaded network" in messages[0][2]["message"]


def test_optimization_rejects_network_file_changed_after_load(tmp_path):
    inp = tmp_path / "network.inp"
    inp.write_text("[TITLE]\nOriginal\n", encoding="utf-8")
    resolved = str(inp.resolve())

    adapter = Adapter()
    adapter._loaded_network_path = resolved
    adapter._loaded_network_digest = adapter._file_digest(resolved)
    inp.write_text("[TITLE]\nModified after load\n", encoding="utf-8")
    messages = []
    adapter.emit = lambda kind, request_id, payload: messages.append(
        (kind, request_id, payload)
    )

    adapter._run_optimization(
        "run-2", {"inp_path": resolved}, threading.Event()
    )

    assert messages
    assert messages[0][0] == "error"
    assert "changed after it was loaded" in messages[0][2]["message"]



def test_failed_network_replacement_preserves_previous_network(tmp_path, monkeypatch):
    from wds_optimizer import api
    from wds_optimizer.app import map_payload
    from wds_optimizer.hydraulics import units

    first = tmp_path / "first.inp"
    second = tmp_path / "second.inp"
    first.write_text("first network", encoding="utf-8")
    second.write_text("second network", encoding="utf-8")

    class FakeNetwork:
        node_name_list = ["N1"]
        pipe_name_list = ["P1"]

    monkeypatch.setattr(api, "load_network_isolated", lambda _path: FakeNetwork())
    monkeypatch.setattr(units, "detect_network_units", lambda _wn: {"System": "LPS"})

    def build_map(_wn, *, run_label, **_kwargs):
        if run_label == second.name:
            raise ValueError("simulated map construction failure")
        return {"schema_version": 1}

    monkeypatch.setattr(map_payload, "build_network_map_payload", build_map)

    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )

    adapter._load_network("load-1", {"inp_path": str(first)})
    previous_path = adapter._loaded_network_path
    previous_digest = adapter._loaded_network_digest

    with pytest.raises(ValueError, match="simulated map construction failure"):
        adapter._load_network("load-2", {"inp_path": str(second)})

    assert adapter._loaded_network_path == previous_path
    assert adapter._loaded_network_digest == previous_digest
    assert emitted[0][2]["network_path"] == str(first.resolve())


def test_load_network_reports_incomplete_coordinates_clearly(tmp_path):
    inp = tmp_path / "incomplete_coordinates.inp"
    inp.write_text(
        "[TITLE]\nBad coordinates\n"
        "[JUNCTIONS]\nJ1 0 0\n"
        "[RESERVOIRS]\nR1 10\n"
        "[PIPES]\nP1 R1 J1 100 100 100 0\n"
        "[COORDINATES]\nR1 0 0\nJ1\n"
        "[OPTIONS]\nUnits LPS\nHeadloss H-W\n[END]\n",
        encoding="utf-8",
    )
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )

    adapter._dispatch(envelope(payload={"inp_path": str(inp)}))

    assert len(emitted) == 1
    assert emitted[0][0] == "error"
    assert emitted[0][2]["code"] == "LOAD_FAILED"
    assert "[COORDINATES]" in emitted[0][2]["message"]
    assert "J1" in emitted[0][2]["message"]
    assert "node ID, X, and Y" in emitted[0][2]["message"]


def test_unload_network_clears_active_network_identity():
    adapter = Adapter()
    adapter._loaded_network_path = "C:/networks/model.inp"
    adapter._loaded_network_digest = "abc123"
    messages = []
    adapter.emit = lambda kind, request_id, payload: messages.append(
        (kind, request_id, payload)
    )

    adapter._dispatch({
        "request_id": "unload-1",
        "type": "unload_network",
        "payload": {},
    })

    assert adapter._loaded_network_path is None
    assert adapter._loaded_network_digest is None
    assert messages == [("ack", "unload-1", {"network_unloaded": True})]



def test_network_changes_and_second_optimization_are_rejected_while_busy(monkeypatch):
    adapter = Adapter()
    cancel_event = threading.Event()
    adapter._active_request_id = "active-run"
    adapter._cancel_event = cancel_event
    adapter._loaded_network_path = "C:/networks/active.inp"
    adapter._loaded_network_digest = "loaded-digest"
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )
    monkeypatch.setattr(
        adapter,
        "_load_network",
        lambda *_args: pytest.fail("network load must not start while busy"),
    )

    adapter._dispatch({
        "request_id": "replace-network",
        "type": "load_network",
        "payload": {"inp_path": "C:/networks/other.inp"},
    })
    adapter._dispatch({
        "request_id": "unload-network",
        "type": "unload_network",
        "payload": {},
    })
    adapter._dispatch({
        "request_id": "second-run",
        "type": "run_optimization",
        "payload": {},
    })

    assert [(item[0], item[1], item[2]["code"]) for item in emitted] == [
        ("error", "replace-network", "BUSY"),
        ("error", "unload-network", "BUSY"),
        ("error", "second-run", "BUSY"),
    ]
    assert adapter._loaded_network_path == "C:/networks/active.inp"
    assert adapter._loaded_network_digest == "loaded-digest"
    assert not cancel_event.is_set()


def test_cancel_only_signals_the_matching_active_request():
    adapter = Adapter()
    cancel_event = threading.Event()
    adapter._active_request_id = "active-run"
    adapter._cancel_event = cancel_event
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )

    adapter._dispatch({
        "request_id": "wrong-cancel",
        "type": "cancel",
        "payload": {"target_request_id": "stale-run"},
    })
    assert not cancel_event.is_set()
    assert emitted[-1][0:2] == ("error", "wrong-cancel")
    assert emitted[-1][2]["code"] == "NOT_RUNNING"

    adapter._dispatch({
        "request_id": "valid-cancel",
        "type": "cancel",
        "payload": {"target_request_id": "active-run"},
    })
    assert cancel_event.is_set()
    assert emitted[-1] == (
        "ack", "valid-cancel", {"cancel_requested": True}
    )


def test_shutdown_signals_active_optimization_and_acknowledges():
    adapter = Adapter()
    cancel_event = threading.Event()
    adapter._active_request_id = "active-run"
    adapter._cancel_event = cancel_event
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )

    adapter._dispatch({
        "request_id": "shutdown-1",
        "type": "shutdown",
        "payload": {},
    })

    assert adapter._stopping is True
    assert cancel_event.is_set()
    assert emitted == [("ack", "shutdown-1", {"shutting_down": True})]


def test_fatal_protocol_error_stops_adapter_and_signals_worker():
    adapter = Adapter()
    cancel_event = threading.Event()
    adapter._cancel_event = cancel_event
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )

    adapter._fatal_protocol_error("invalid frame")

    assert adapter._stopping is True
    assert cancel_event.is_set()
    assert emitted == [
        ("protocol_error", None, {"message": "invalid frame"})
    ]


def test_decode_accepts_list_algorithms_request():
    decoded = decode_frame(encode_frame(envelope(type="list_algorithms", payload={})).rstrip(b"\\n"))
    assert decoded["type"] == "list_algorithms"


def test_algorithm_catalog_exposes_validated_api_v1_and_v2_metadata(monkeypatch):
    from wds_optimizer.algorithms import registry

    class FakeRun:
        pass

    registry_entries = {
        "VALID": {
            "run": FakeRun(),
            "meta": {
                "api_version": 2,
                "short_id": "VALID",
                "display_name": "Validated algorithm",
                "category": "Test",
                "paper_faithful": False,
                "description": "A test algorithm.",
                "references": [],
                "constraint_policy": "deb_prefers",
                "params": [{
                    "key": "rate",
                    "name": "Rate",
                    "display_name": "Rate",
                    "type": "float",
                    "default": 0.5,
                    "min": 0.0,
                    "max": 1.0,
                    "description": "A bounded rate.",
                }],
            },
        },
        "LEGACY": {
            "run": FakeRun(),
            "meta": {
                "api_version": 1,
                "short_id": "LEGACY",
                "display_name": "Legacy plugin",
                "category": "Custom",
                "paper_faithful": False,
                "description": "A legacy API v1 plugin.",
                "references": ["Test fixture."],
                "constraint_policy": "deb_prefers",
                "params": [{
                    "key": "iterations",
                    "name": "iterations",
                    "display_name": "Iterations",
                    "type": "int",
                    "default": 10,
                    "min": 1,
                    "max": 100,
                    "step": 1,
                    "maps_to": None,
                    "description": "Number of iterations.",
                }],
            },
        },
        "BROKEN": {"run": FakeRun(), "meta": {"short_id": "BROKEN"}},
    }
    monkeypatch.setattr(registry, "ALGORITHM_REGISTRY", registry_entries)
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._algorithm_catalog("catalog-1")

    assert emitted[0][0:2] == ("result", "catalog-1")
    payload = emitted[0][2]
    assert payload["operation"] == "algorithm_catalog"
    assert [item["id"] for item in payload["algorithms"]] == ["VALID", "LEGACY"]
    assert payload["algorithms"][0]["params"][0]["min"] == 0.0
    assert payload["algorithms"][1]["api_version"] == 1
    assert payload["algorithms"][1]["params"][0]["step"] == 1
    assert len(payload["warnings"]) == 1


def test_resolve_fixed_pipe_ids_uses_exact_network_names():
    from wds_optimizer.desktop_adapter import _resolve_fixed_pipe_ids

    names = ["P-1", "P-10", "Junction-Pipe", "P-2"]
    assert _resolve_fixed_pipe_ids(names, ["P-2", "P-1"]) == [0, 3]


@pytest.mark.parametrize("requested", [
    "P-1",
    ["P-1", "P-1"],
    ["P-100"],
    [1],
    [""],
])
def test_resolve_fixed_pipe_ids_rejects_invalid_selections(requested):
    from wds_optimizer.desktop_adapter import ProtocolError, _resolve_fixed_pipe_ids

    with pytest.raises(ProtocolError):
        _resolve_fixed_pipe_ids(["P-1", "P-2"], requested)



def test_optimization_terminal_event_is_emitted_after_worker_state_is_released():
    adapter = Adapter()
    adapter._active_request_id = "run-1"
    adapter._cancel_event = threading.Event()
    adapter._worker = object()
    observed = []

    def capture_terminal(kind, request_id, payload):
        observed.append((
            kind,
            request_id,
            payload,
            adapter._active_request_id,
            adapter._cancel_event,
            adapter._worker,
        ))

    adapter.emit = capture_terminal
    adapter._run_optimization("run-1", {"inp_path": ""}, threading.Event())

    assert len(observed) == 1
    kind, request_id, payload, active_id, cancel_event, worker = observed[0]
    assert kind == "error"
    assert request_id == "run-1"
    assert payload["code"] == "INVALID_REQUEST"
    assert active_id is None
    assert cancel_event is None
    assert worker is None


def _desktop_result_fixture():
    from datetime import datetime
    from types import SimpleNamespace
    import numpy as np

    request = SimpleNamespace(constraints={
        "Pmin": {"enabled": True, "value": 30.0},
        "Pmax": {"enabled": False, "value": 100.0},
        "Vmin": {"enabled": False, "value": 0.0},
        "Vmax": {"enabled": True, "value": 2.5},
    })
    runs = {
        "GA": [
            SimpleNamespace(
                run_index=1, seed=101, status="Success", feasible=True,
                score=12.5, execution_time=2.0, nfe=40, n_sim=18,
                nfe_to_best=22, error_message="", position=np.array([0.1, 0.2]),
                convergence=np.array([30.0, 20.0, 12.5]),
            ),
            SimpleNamespace(
                run_index=2, seed=202, status="Partial", feasible=False,
                score=18.0, execution_time=1.5, nfe=20, n_sim=10,
                nfe_to_best=15, error_message="Stopped by user",
                position=np.array([0.15, 0.25]),
                convergence=np.array([35.0, np.nan]),
            ),
            SimpleNamespace(
                run_index=3, seed=303, status="Failed", feasible=False,
                score=np.nan, execution_time=np.nan, nfe=0, n_sim=0,
                nfe_to_best=0, error_message="Synthetic failure",
                position=None, convergence=None,
            ),
            SimpleNamespace(
                run_index=4, seed=404, status="Cancelled", feasible=False,
                score=np.nan, execution_time=np.nan, nfe=0, n_sim=0,
                nfe_to_best=0, error_message="Cancelled before result",
                position=None, convergence=None,
            ),
            SimpleNamespace(
                run_index=5, seed=505, status="NotStarted", feasible=False,
                score=np.nan, execution_time=np.nan, nfe=0, n_sim=0,
                nfe_to_best=0, error_message="Experiment stopped",
                position=None, convergence=None,
            ),
        ]
    }
    experiment = SimpleNamespace(
        experiment_id="exp-1", timestamp=datetime(2026, 1, 2, 3, 4, 5),
        algorithms=["GA"], number_of_runs=5, experiment_seed=7,
        NS=10, MaxGen=5, constraint_policy="deb_prefers",
        cancelled=True, runs=runs,
    )
    result = SimpleNamespace(
        experiment=experiment, request=request, best_algo="GA",
        best_run_index=1, best_score=12.5, best_feasible=True,
        hydraulics_converged=True, elapsed_seconds=4.5,
        node_pressures_m=np.array([30.0, np.nan]),
        pipe_velocities_ms=np.array([1.2, 2.3]),
    )
    units = {
        "DiameterUnit": "mm", "PressureUnit": "m",
        "VelocityUnit": "m/s", "LengthUnit": "m", "FlowUnit": "LPS",
    }
    return result, units


def test_desktop_result_dto_preserves_run_identity_design_and_convergence():
    from wds_optimizer.desktop_adapter import _build_desktop_result_dto

    result, units = _desktop_result_fixture()
    dto = _build_desktop_result_dto(
        result, ["P-1", "P-2"], ["J-1", "J-2"], units,
        {1},
    )

    assert dto["result_schema_version"] == 1
    assert dto["experiment"]["requested_run_count"] == 5
    assert dto["best_run"]["id"] == "GA:1"
    assert [item["seed"] for item in dto["runs"]] == [101, 202, 303, 404, 505]
    assert [item["status"] for item in dto["runs"][-2:]] == ["Cancelled", "NotStarted"]
    assert dto["runs"][0]["design"]["pipes"][0]["id"] == "P-1"
    assert dto["runs"][0]["design"]["pipes"][0]["value"] == pytest.approx(100.0)
    assert dto["runs"][0]["design"]["pipes"][1]["design_status"] == "fixed"
    assert dto["runs"][0]["convergence"]["values"] == [30.0, 20.0, 12.5]
    assert dto["runs"][1]["convergence"]["values"] == [35.0, None]
    assert dto["runs"][2]["design"]["status"] == "unavailable"
    assert dto["runs"][2]["feasible"] is None
    assert dto["hydraulics"]["pressure"]["values"][1]["status"] == "invalid"
    assert dto["hydraulics"]["run_id"] == "GA:1"


def test_desktop_result_dto_marks_missing_hydraulics_explicitly():
    from wds_optimizer.desktop_adapter import _build_desktop_result_dto

    result, units = _desktop_result_fixture()
    result.node_pressures_m = None
    result.pipe_velocities_ms = None
    dto = _build_desktop_result_dto(
        result, ["P-1", "P-2"], ["J-1", "J-2"], units,
        {1},
    )

    assert dto["hydraulics"]["status"] == "unavailable"
    assert dto["hydraulics"]["pressure"]["status"] == "unavailable"
    assert all(item["status"] == "missing" for item in dto["hydraulics"]["pressure"]["values"])


def test_desktop_result_dto_rejects_misaligned_run_design():
    from wds_optimizer.desktop_adapter import _build_desktop_result_dto

    result, units = _desktop_result_fixture()
    result.experiment.runs["GA"][0].position = [0.1]
    with pytest.raises(ValueError, match="design is misaligned"):
        _build_desktop_result_dto(
            result, ["P-1", "P-2"], ["J-1", "J-2"], units,
            {1},
        )




@pytest.mark.parametrize(
    ("cancelled", "expected_status", "expected_code"),
    [
        (False, "failed", "EXECUTION_FAILED"),
        (True, "cancelled", "CANCELLED"),
    ],
)
def test_execution_failure_after_request_creation_is_archived_without_snapshot(
    tmp_path, monkeypatch, cancelled, expected_status, expected_code,
):
    from wds_optimizer import api
    from wds_optimizer.app import inp_coordinates
    from wds_optimizer.hydraulics import units

    inp = tmp_path / "network.inp"
    diameter = tmp_path / "D.txt"
    cost = tmp_path / "Cost.txt"
    inp.write_text("[TITLE]\\nNetwork\\n", encoding="utf-8")
    diameter.write_text("diameters", encoding="utf-8")
    cost.write_text("costs", encoding="utf-8")

    class FakeNetwork:
        pipe_name_list = ["P-1", "P-2"]

    monkeypatch.setattr(api, "load_network_isolated", lambda _path: FakeNetwork())
    monkeypatch.setattr(inp_coordinates, "read_inp_coordinate_names", lambda _path: [])
    monkeypatch.setattr(units, "detect_network_units", lambda _wn: {"System": "LPS"})

    cancel_event = threading.Event()

    def fail_run(*_args, **_kwargs):
        if cancelled:
            cancel_event.set()
        raise RuntimeError("simulated execution failure")

    monkeypatch.setattr(api, "run_optimization", fail_run)

    class Store:
        archives = []

        def insert_archive(self, archive):
            self.archives.append(archive)

    store = Store()
    adapter = Adapter()
    adapter._loaded_network_path = str(inp.resolve())
    adapter._loaded_network_digest = adapter._file_digest(str(inp.resolve()))
    adapter._archive_store = lambda: store
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )

    adapter._run_optimization(
        "failure-run",
        {
            "inp_path": str(inp),
            "d_path": str(diameter),
            "cost_path": str(cost),
            "algorithms": ["GA"],
            "n_runs": 2,
            "seed": 7,
            "ns": 20,
            "max_gen": 10,
            "constraint_units": "si",
            "constraints": {
                "Pmin": {"enabled": True, "value": 30.0},
                "Pmax": {"enabled": False, "value": 100.0},
                "Vmin": {"enabled": False, "value": 0.0},
                "Vmax": {"enabled": True, "value": 2.5},
            },
        },
        cancel_event,
    )

    assert len(store.archives) == 1
    archive = store.archives[0]
    assert archive["status"] == expected_status
    assert archive["snapshot"] is None
    assert archive["requested_run_count"] == 2
    assert archive["failure"]["diagnostic"] == "RuntimeError: simulated execution failure"
    assert archive["failure"]["configuration"]["seed"] == 7
    assert emitted[-1][0:2] == ("error", "failure-run")
    assert emitted[-1][2]["code"] == expected_code
    assert emitted[-1][2]["history_archive"]["status"] == "saved"


def test_desktop_result_frame_size_is_rejected_without_truncation():
    from wds_optimizer.desktop_adapter import _validate_result_frame_size

    with pytest.raises(ProtocolError, match="size limit"):
        _validate_result_frame_size("large-result", {
            "operation": "run_optimization",
            "result": {"scientific_data": "x" * MAX_FRAME_BYTES},
        })


def test_desktop_result_dto_rejects_misaligned_hydraulic_series():
    from wds_optimizer.desktop_adapter import _build_desktop_result_dto

    result, units = _desktop_result_fixture()
    result.pipe_velocities_ms = [1.0]
    with pytest.raises(ValueError, match="Pipe velocity result is misaligned"):
        _build_desktop_result_dto(
            result, ["P-1", "P-2"], ["J-1", "J-2"], units, {1}
        )


def test_desktop_result_dto_rejects_excessive_run_collection():
    from wds_optimizer.desktop_adapter import (
        MAX_DESKTOP_RESULT_RUNS, ProtocolError, _build_desktop_result_dto,
    )

    result, units = _desktop_result_fixture()
    result.experiment.runs = {
        "GA": [result.experiment.runs["GA"][0]] * (MAX_DESKTOP_RESULT_RUNS + 1)
    }
    with pytest.raises(ProtocolError, match="desktop limit"):
        _build_desktop_result_dto(
            result, ["P-1", "P-2"], ["J-1", "J-2"], units, {1}
        )



def test_history_list_request_returns_bounded_metadata(monkeypatch):
    from wds_optimizer.persistence import desktop_sensitivity_archive

    adapter = Adapter()
    emitted = []

    class Store:
        database_path = "test-history.sqlite3"

        def list_archives(self, **kwargs):
            assert kwargs == {"query": "Hanoi", "status": None, "limit": 25, "offset": 0}
            return [{"id": "exp-1", "name": "Hanoi", "created_at": "2026-12-29T10:00:00+00:00"}]

    class SensitivityStore:
        def __init__(self, database_path):
            assert database_path == Store.database_path

        def list_batches(self, **kwargs):
            assert kwargs == {"query": "Hanoi", "status": None, "limit": 25, "offset": 0}
            return []

    monkeypatch.setattr(desktop_sensitivity_archive, "SensitivityBatchArchiveStore", SensitivityStore)
    monkeypatch.setattr(adapter, "_archive_store", lambda: Store())
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    adapter._dispatch({
        "request_id": "history-list-1",
        "type": "list_history",
        "payload": {"query": "Hanoi", "limit": 25},
    })
    assert emitted == [(
        "history_list", "history-list-1",
        {"entries": [{"id": "exp-1", "name": "Hanoi", "created_at": "2026-12-29T10:00:00+00:00", "kind": "optimization"}], "limit": 25, "offset": 0},
    )]


def test_history_item_read_and_rename_delete_requests(monkeypatch):
    adapter = Adapter()
    emitted = []
    calls = []

    class Store:
        def get_archive(self, archive_id):
            calls.append(("get", archive_id))
            return {"id": archive_id, "snapshot": {"version": "0.4.0"}}

        def rename_archive(self, archive_id, name):
            calls.append(("rename", archive_id, name))

        def delete_archive(self, archive_id):
            calls.append(("delete", archive_id))

    monkeypatch.setattr(adapter, "_archive_store", lambda: Store())
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    for request_id, kind, payload in (
        ("get-1", "get_history_item", {"id": "exp-1"}),
        ("rename-1", "rename_history_item", {"id": "exp-1", "name": "Renamed"}),
        ("delete-1", "delete_history_item", {"id": "exp-1"}),
    ):
        adapter._dispatch({"request_id": request_id, "type": kind, "payload": payload})

    assert calls == [
        ("get", "exp-1"),
        ("rename", "exp-1", "Renamed"),
        ("delete", "exp-1"),
    ]
    assert [item[0] for item in emitted] == ["history_item", "ack", "ack"]


def test_history_store_errors_are_reported_as_actionable_ipc_errors(monkeypatch):
    adapter = Adapter()
    emitted = []
    monkeypatch.setattr(
        adapter, "_archive_store",
        lambda: (_ for _ in ()).throw(RuntimeError("database is unavailable")),
    )
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    adapter._dispatch({
        "request_id": "history-error-1",
        "type": "list_history",
        "payload": {},
    })
    assert emitted[0][0:2] == ("error", "history-error-1")
    assert emitted[0][2]["code"] == "HISTORY_FAILED"
    assert "database is unavailable" in emitted[0][2]["message"]


def test_decode_accepts_history_requests():
    for kind in (
        "list_history", "get_history_item",
        "rename_history_item", "delete_history_item",
    ):
        decoded = decode_frame(encode_frame(envelope(type=kind, payload={})).rstrip(b"\\n"))
        assert decoded["type"] == kind


def test_decode_accepts_algorithm_manager_catalog_request():
    decoded = decode_frame(
        encode_frame(envelope(type="list_algorithm_manager", payload={})).rstrip(b"\\n")
    )
    assert decoded["type"] == "list_algorithm_manager"


def test_algorithm_manager_catalog_reports_manifest_lifecycle_without_importing_plugins(
        tmp_path, monkeypatch):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    import hashlib
    from wds_optimizer import plugins
    from wds_optimizer.algorithms import registry
    from wds_optimizer.plugin_manifest import register_plugin_source
    from wds_optimizer.plugin_sandbox.consent import ConsentStore

    data_dir = tmp_path / "user-data"
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(data_dir))
    monkeypatch.setattr(plugins, "_PLUGIN_SHORT_IDS", {"Trusted"})
    monkeypatch.setattr(plugins, "plugins_enabled", lambda: True)

    def metadata(short_id):
        return {
            "short_id": short_id,
            "display_name": f"{short_id} Display",
            "description": "Catalog test plugin.",
            "api_version": 2,
            "params": [],
        }

    pending = tmp_path / "pending.py"
    changed = tmp_path / "changed.py"
    missing = tmp_path / "missing.py"
    trusted = tmp_path / "trusted.py"
    for source in (pending, changed, missing, trusted):
        source.write_text(f"# original revision: {source.stem}\\n", encoding="utf-8")
        register_plugin_source(
            source,
            metadata=metadata(source.stem.title().replace("_", "")),
            sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        )

    changed.write_text("# changed revision\\n", encoding="utf-8")
    missing.unlink()
    trusted_entry = next(
        item for item in __import__(
            "wds_optimizer.plugin_manifest", fromlist=["list_registered_plugins"]
        ).list_registered_plugins()
        if item["source_path"] == str(trusted.resolve())
    )
    ConsentStore(data_dir).trust(trusted_entry["sha256"], trusted.name)

    class FakeRun:
        pass

    registry_entries = {
        "GA": {"run": FakeRun(), "meta": {"short_id": "GA", "display_name": "Genetic Algorithm", "description": "Built in."}},
        "Trusted": {"run": FakeRun(), "meta": metadata("Trusted")},
        "UnregisteredRuntimeOnly": {"run": FakeRun(), "meta": metadata("UnregisteredRuntimeOnly")},
    }
    monkeypatch.setattr(registry, "ALGORITHM_REGISTRY", registry_entries)
    monkeypatch.setattr(
        plugins, "inspect_plugin_file",
        lambda *_args, **_kwargs: pytest.fail("catalog must never inspect or import source"),
    )

    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    adapter._algorithm_manager_catalog("manager-1")

    assert emitted[0][0:2] == ("result", "manager-1")
    payload = emitted[0][2]
    assert payload["operation"] == "algorithm_manager_catalog"
    by_id = {item["id"]: item for item in payload["algorithms"]}
    assert by_id["GA"]["kind"] == "builtin"
    assert by_id["GA"]["status"] == "builtin"
    assert by_id["GA"]["selectable"] is True
    assert by_id["Pending"]["status"] == "pending_trust"
    assert by_id["Changed"]["status"] == "changed"
    assert by_id["Missing"]["status"] == "missing"
    assert by_id["Trusted"]["status"] == "trusted"
    assert by_id["Trusted"]["selectable"] is True
    assert "UnregisteredRuntimeOnly" not in by_id
    assert by_id["Changed"]["selectable"] is False
    assert by_id["Missing"]["selectable"] is False


def test_algorithm_manager_catalog_marks_trusted_but_unrestored_plugin_invalid(
        tmp_path, monkeypatch):
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    import hashlib
    from wds_optimizer import plugins
    from wds_optimizer.algorithms import registry
    from wds_optimizer.plugin_manifest import register_plugin_source
    from wds_optimizer.plugin_sandbox.consent import ConsentStore

    data_dir = tmp_path / "user-data"
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(data_dir))
    monkeypatch.setattr(plugins, "_PLUGIN_SHORT_IDS", set())
    monkeypatch.setattr(plugins, "plugins_enabled", lambda: True)
    source = tmp_path / "broken.py"
    source.write_text("# trusted but failed to restore\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    register_plugin_source(
        source,
        metadata={
            "short_id": "BrokenAlgo", "display_name": "Broken",
            "description": "Broken restore test.", "api_version": 1, "params": [],
        },
        sha256=digest,
    )
    ConsentStore(data_dir).trust(digest, source.name)
    monkeypatch.setattr(registry, "ALGORITHM_REGISTRY", {})

    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(payload)
    adapter._algorithm_manager_catalog("manager-2")

    plugin = next(item for item in emitted[0]["algorithms"] if item["id"] == "BrokenAlgo")
    assert plugin["status"] == "invalid"
    assert plugin["selectable"] is False
    assert "could not be restored" in plugin["error"]


def test_algorithm_manager_catalog_is_rejected_while_optimization_is_active():
    adapter = Adapter()
    adapter._active_request_id = "active-run"
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "request_id": "manager-refresh",
        "type": "list_algorithm_manager",
        "payload": {},
    })

    assert emitted == [(
        "error",
        "manager-refresh",
        {
            "code": "BUSY",
            "message": "Cannot refresh Algorithm Manager while optimization is running.",
        },
    )]



def test_decode_accepts_algorithm_manager_source_requests():
    for kind in ("inspect_plugin_source", "register_inspected_plugin"):
        decoded = decode_frame(
            encode_frame(envelope(type=kind, payload={})).rstrip(b"\\n")
        )
        assert decoded["type"] == kind


def test_manager_inspection_runs_worker_and_returns_revision_pinned_source(
        tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from wds_optimizer import plugins

    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    source = tmp_path / "candidate.py"
    source.write_text("# inspected source\\n", encoding="utf-8")
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    metadata = {
        "short_id": "CandidateAlgo",
        "display_name": "Candidate Algorithm",
        "description": "Inspection fixture.",
        "api_version": 1,
        "params": [],
    }
    calls = []
    monkeypatch.setattr(
        plugins, "inspect_plugin_file",
        lambda path: calls.append(str(path)) or SimpleNamespace(
            status="inspected", error="", sha256=digest, metadata=metadata,
        ),
    )
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "request_id": "inspect-1", "type": "inspect_plugin_source",
        "payload": {"path": str(source)},
    })

    assert len(calls) == 1
    assert emitted[0][0:2] == ("plugin_source_inspected", "inspect-1")
    payload = emitted[0][2]
    assert payload["source_text"] == raw.decode("utf-8")
    assert payload["sha256"] == digest
    assert payload["metadata"] == metadata
    assert payload["inspection_id"] in adapter._manager_inspections


def test_manager_registration_requires_unchanged_inspected_revision(
        tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from wds_optimizer import plugins
    from wds_optimizer.plugin_manifest import list_registered_plugins

    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    source = tmp_path / "candidate.py"
    source.write_text("# inspected source\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    metadata = {
        "short_id": "CandidateAlgo",
        "display_name": "Candidate Algorithm",
        "description": "Inspection fixture.",
        "api_version": 1,
        "params": [],
    }
    monkeypatch.setattr(
        plugins, "inspect_plugin_file",
        lambda path: SimpleNamespace(
            status="inspected", error="", sha256=digest, metadata=metadata,
        ),
    )
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    adapter._dispatch({
        "request_id": "inspect-2", "type": "inspect_plugin_source",
        "payload": {"path": str(source)},
    })
    inspection_id = emitted[-1][2]["inspection_id"]
    source.write_text("# changed after inspection\\n", encoding="utf-8")

    adapter._dispatch({
        "request_id": "register-2", "type": "register_inspected_plugin",
        "payload": {"inspection_id": inspection_id, "metadata": {"short_id": "Forged"}},
    })

    assert emitted[-1][0:2] == ("error", "register-2")
    assert emitted[-1][2]["code"] == "PLUGIN_REGISTRATION_FAILED"
    assert "changed after inspection" in emitted[-1][2]["message"]
    assert list_registered_plugins() == []


def test_manager_registration_uses_worker_metadata_without_reinspection(
        tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from wds_optimizer import plugins
    from wds_optimizer.plugin_manifest import list_registered_plugins

    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    source = tmp_path / "candidate.py"
    source.write_text("# inspected source\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    metadata = {
        "short_id": "CandidateAlgo",
        "display_name": "Candidate Algorithm",
        "description": "Inspection fixture.",
        "api_version": 1,
        "params": [],
    }
    calls = []
    monkeypatch.setattr(
        plugins, "inspect_plugin_file",
        lambda path: calls.append(str(path)) or SimpleNamespace(
            status="inspected", error="", sha256=digest, metadata=metadata,
        ),
    )
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    adapter._dispatch({
        "request_id": "inspect-3", "type": "inspect_plugin_source",
        "payload": {"path": str(source)},
    })
    inspection_id = emitted[-1][2]["inspection_id"]

    adapter._dispatch({
        "request_id": "register-3", "type": "register_inspected_plugin",
        "payload": {"inspection_id": inspection_id, "metadata": {"short_id": "Forged"}},
    })

    assert len(calls) == 1
    assert emitted[-1][0:2] == ("plugin_source_registered", "register-3")
    entries = list_registered_plugins()
    assert len(entries) == 1
    assert entries[0]["short_id"] == "CandidateAlgo"
    assert entries[0]["metadata_snapshot"] == metadata
    assert entries[0]["sha256"] == digest
    assert not plugins.is_plugin_trusted(source)
    assert source.read_text(encoding="utf-8") == "# inspected source\\n"


def test_manager_registration_updates_existing_path_to_new_revision(
        tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from wds_optimizer import plugins
    from wds_optimizer.plugin_manifest import (
        list_registered_plugins, register_plugin_source,
    )

    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    source = tmp_path / "sample_plugin.py"
    source.write_text("# original revision\\n", encoding="utf-8")
    old_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    original_metadata = {
        "short_id": "MyRandomSearch",
        "display_name": "My Random Search",
        "description": "Original description.",
        "api_version": 1,
        "params": [],
    }
    register_plugin_source(
        source, metadata=original_metadata, sha256=old_digest,
    )

    source.write_text("# updated revision\\n", encoding="utf-8")
    new_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    updated_metadata = {
        **original_metadata,
        "description": "Updated description.",
    }
    monkeypatch.setattr(
        plugins, "inspect_plugin_file",
        lambda path: SimpleNamespace(
            status="inspected", error="", sha256=new_digest,
            metadata=updated_metadata,
        ),
    )
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "request_id": "inspect-existing", "type": "inspect_plugin_source",
        "payload": {"path": str(source)},
    })
    inspection_id = emitted[-1][2]["inspection_id"]
    adapter._dispatch({
        "request_id": "refresh-existing", "type": "register_inspected_plugin",
        "payload": {"inspection_id": inspection_id},
    })

    assert emitted[-1][0:2] == ("plugin_source_registered", "refresh-existing")
    assert emitted[-1][2]["status"] == "pending_trust"
    assert "separate trust approval" in emitted[-1][2]["message"]
    entries = list_registered_plugins()
    assert len(entries) == 1
    assert entries[0]["source_path"] == str(source.resolve())
    assert entries[0]["short_id"] == "MyRandomSearch"
    assert entries[0]["sha256"] == new_digest
    assert entries[0]["metadata_snapshot"] == updated_metadata
    assert not plugins.is_plugin_trusted(source)
    assert source.read_text(encoding="utf-8") == "# updated revision\\n"


def test_manager_registration_same_revision_is_idempotent(
        tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from wds_optimizer import plugins
    from wds_optimizer.plugin_manifest import (
        list_registered_plugins, register_plugin_source,
    )

    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(tmp_path / "user-data"))
    source = tmp_path / "sample_plugin.py"
    source.write_text("# same revision\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    metadata = {
        "short_id": "MyRandomSearch",
        "display_name": "My Random Search",
        "description": "Same revision.",
        "api_version": 1,
        "params": [],
    }
    original = register_plugin_source(source, metadata=metadata, sha256=digest)
    monkeypatch.setattr(
        plugins, "inspect_plugin_file",
        lambda path: SimpleNamespace(
            status="inspected", error="", sha256=digest, metadata=metadata,
        ),
    )
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))
    adapter._dispatch({
        "request_id": "inspect-same", "type": "inspect_plugin_source",
        "payload": {"path": str(source)},
    })
    inspection_id = emitted[-1][2]["inspection_id"]
    adapter._dispatch({
        "request_id": "register-same", "type": "register_inspected_plugin",
        "payload": {"inspection_id": inspection_id},
    })

    assert emitted[-1][0:2] == ("plugin_source_registered", "register-same")
    assert emitted[-1][2]["status"] == "unchanged"
    assert list_registered_plugins() == [original]



@pytest.mark.parametrize("request_type", [
    "trust_registered_plugin",
    "refresh_registered_plugin",
    "revoke_registered_plugin",
    "remove_registered_plugin",
])
def test_decode_accepts_algorithm_manager_lifecycle_requests(request_type):
    decoded = decode_frame(json.dumps(envelope(
        type=request_type,
        payload={"id": "CustomAlgo", "sha256": "a" * 64},
    )).encode())
    assert decoded["type"] == request_type


def test_manager_lifecycle_rejects_stale_registered_digest(monkeypatch):
    from wds_optimizer import plugin_manifest

    monkeypatch.setattr(plugin_manifest, "list_registered_plugins", lambda: [{
        "short_id": "CustomAlgo",
        "source_path": "C:/plugins/custom.py",
        "sha256": "b" * 64,
    }])
    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._manager_plugin_action(
        "stale-request", "revoke_registered_plugin",
        {"id": "CustomAlgo", "sha256": "a" * 64},
    )

    assert emitted[0][0] == "error"
    assert emitted[0][1] == "stale-request"
    assert "revision changed" in emitted[0][2]["message"]



def test_desktop_plugin_restore_skips_in_process_fallback_when_sandbox_is_disabled(
        monkeypatch):
    from wds_optimizer import plugins
    from wds_optimizer.desktop_adapter import _restore_desktop_plugins

    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "0")
    monkeypatch.setattr(
        plugins, "restore_registered_plugins",
        lambda **_kwargs: pytest.fail("desktop must not restore plugins in-process"),
    )

    warnings = _restore_desktop_plugins()

    assert len(warnings) == 1
    assert "Worker sandbox" in warnings[0]
    assert "WDS_PLUGIN_SANDBOX=0" in warnings[0]


def test_desktop_custom_algorithm_selection_rejects_disabled_sandbox(monkeypatch):
    from wds_optimizer.desktop_adapter import (
        ProtocolError, _validate_desktop_plugin_selection,
    )

    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "0")
    with pytest.raises(ProtocolError, match="Worker sandbox execution is disabled"):
        _validate_desktop_plugin_selection(["CustomAlgo"])


def test_desktop_custom_algorithm_selection_requires_registered_trusted_worker(
        tmp_path, monkeypatch):
    import hashlib
    from wds_optimizer.algorithms import registry
    from wds_optimizer.desktop_adapter import _validate_desktop_plugin_selection
    from wds_optimizer.plugin_manifest import register_plugin_source
    from wds_optimizer.plugin_sandbox.consent import ConsentStore

    data_dir = tmp_path / "user-data"
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)

    source = tmp_path / "custom.py"
    source.write_text("# trusted custom algorithm\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    register_plugin_source(
        source,
        metadata={
            "short_id": "CustomAlgo",
            "display_name": "Custom algorithm",
            "description": "Test plugin for desktop Worker validation.",
            "api_version": 1,
            "params": [],
        },
        sha256=digest,
    )
    ConsentStore(data_dir).trust(digest, source.name)

    def worker_run(*_args, **_kwargs):
        return None

    worker_run._wds_sandboxed = True
    worker_run._wds_plugin_path = str(source.resolve())
    worker_run._wds_sha256 = digest
    monkeypatch.setattr(
        registry, "ALGORITHM_REGISTRY",
        {"CustomAlgo": {
            "run": worker_run,
            "meta": {"short_id": "CustomAlgo", "api_version": 1},
        }},
    )

    _validate_desktop_plugin_selection(["CustomAlgo"])


def test_desktop_custom_algorithm_selection_rejects_changed_source(
        tmp_path, monkeypatch):
    import hashlib
    from wds_optimizer.algorithms import registry
    from wds_optimizer.desktop_adapter import (
        ProtocolError, _validate_desktop_plugin_selection,
    )
    from wds_optimizer.plugin_manifest import register_plugin_source
    from wds_optimizer.plugin_sandbox.consent import ConsentStore

    data_dir = tmp_path / "user-data"
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)

    source = tmp_path / "custom.py"
    source.write_text("# approved revision\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    register_plugin_source(
        source,
        metadata={
            "short_id": "CustomAlgo",
            "display_name": "Custom algorithm",
            "description": "Test plugin for desktop Worker validation.",
            "api_version": 1,
            "params": [],
        },
        sha256=digest,
    )
    ConsentStore(data_dir).trust(digest, source.name)
    source.write_text("# changed after approval\\n", encoding="utf-8")

    def worker_run(*_args, **_kwargs):
        return None

    worker_run._wds_sandboxed = True
    worker_run._wds_plugin_path = str(source.resolve())
    worker_run._wds_sha256 = digest
    monkeypatch.setattr(
        registry, "ALGORITHM_REGISTRY",
        {"CustomAlgo": {
            "run": worker_run,
            "meta": {"short_id": "CustomAlgo", "api_version": 1},
        }},
    )

    with pytest.raises(ProtocolError, match="source changed after trust approval"):
        _validate_desktop_plugin_selection(["CustomAlgo"])


def test_desktop_custom_algorithm_selection_rejects_in_process_callable(
        tmp_path, monkeypatch):
    import hashlib
    from wds_optimizer.algorithms import registry
    from wds_optimizer.desktop_adapter import (
        ProtocolError, _validate_desktop_plugin_selection,
    )
    from wds_optimizer.plugin_manifest import register_plugin_source
    from wds_optimizer.plugin_sandbox.consent import ConsentStore

    data_dir = tmp_path / "user-data"
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)

    source = tmp_path / "custom.py"
    source.write_text("# trusted custom algorithm\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    register_plugin_source(
        source,
        metadata={
            "short_id": "CustomAlgo",
            "display_name": "Custom algorithm",
            "description": "Test plugin for desktop Worker validation.",
            "api_version": 1,
            "params": [],
        },
        sha256=digest,
    )
    ConsentStore(data_dir).trust(digest, source.name)

    def local_run(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        registry, "ALGORITHM_REGISTRY",
        {"CustomAlgo": {
            "run": local_run,
            "meta": {"short_id": "CustomAlgo", "api_version": 1},
        }},
    )

    with pytest.raises(ProtocolError, match="not configured to run in the Worker"):
        _validate_desktop_plugin_selection(["CustomAlgo"])



def test_desktop_builtin_algorithms_remain_available_without_plugin_sandbox(
        monkeypatch):
    from wds_optimizer.desktop_adapter import _validate_desktop_plugin_selection

    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "0")

    _validate_desktop_plugin_selection(["GA", "PSO"])


def test_desktop_custom_algorithm_selection_rejects_revoked_consent(
        tmp_path, monkeypatch):
    import hashlib
    from wds_optimizer.algorithms import registry
    from wds_optimizer.desktop_adapter import (
        ProtocolError, _validate_desktop_plugin_selection,
    )
    from wds_optimizer.plugin_manifest import register_plugin_source
    from wds_optimizer.plugin_sandbox.consent import ConsentStore

    data_dir = tmp_path / "user-data"
    monkeypatch.setenv("WDS_OPTIMIZER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "1")
    monkeypatch.delenv("WDS_OPTIMIZER_DISABLE_PLUGINS", raising=False)

    source = tmp_path / "custom.py"
    source.write_text("# revoked revision\\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    register_plugin_source(
        source,
        metadata={
            "short_id": "CustomAlgo",
            "display_name": "Custom algorithm",
            "description": "Test plugin for desktop Worker validation.",
            "api_version": 1,
            "params": [],
        },
        sha256=digest,
    )

    def worker_run(*_args, **_kwargs):
        return None

    worker_run._wds_sandboxed = True
    worker_run._wds_plugin_path = str(source.resolve())
    worker_run._wds_sha256 = digest
    monkeypatch.setattr(
        registry, "ALGORITHM_REGISTRY",
        {"CustomAlgo": {
            "run": worker_run,
            "meta": {"short_id": "CustomAlgo", "api_version": 1},
        }},
    )

    with pytest.raises(ProtocolError, match="no longer has trust approval"):
        _validate_desktop_plugin_selection(["CustomAlgo"])


def test_desktop_startup_does_not_restore_custom_plugins_without_worker(
        monkeypatch):
    from wds_optimizer import plugins
    from wds_optimizer.desktop_adapter import _restore_desktop_plugins

    monkeypatch.setenv("WDS_PLUGIN_SANDBOX", "0")
    monkeypatch.setattr(
        plugins,
        "restore_registered_plugins",
        lambda **_kwargs: pytest.fail(
            "desktop startup must not restore custom plugins in the Host"
        ),
    )

    warnings = _restore_desktop_plugins()

    assert len(warnings) == 1
    assert "requires the Worker sandbox" in warnings[0]


def test_sensitivity_start_is_rejected_when_compute_slot_is_busy(monkeypatch):
    from wds_optimizer import desktop_sensitivity

    monkeypatch.setattr(
        desktop_sensitivity,
        "validate_sensitivity_plan_payload",
        lambda _payload: {
            "total_points": 1,
            "selected_algorithms": ["GA"],
            "plan_rows": [{"row_id": "row-1", "parameter": "NS", "algorithm": "GA", "values": [20]}],
            "n_runs": 1,
            "experiment_seed": 1,
        },
    )
    adapter = Adapter()
    adapter._active_request_id = "ordinary-optimization"
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "request_id": "sensitivity-1",
        "type": "start_sensitivity_batch",
        "payload": {},
    })

    assert emitted[-1][0:2] == ("error", "sensitivity-1")
    assert emitted[-1][2]["code"] == "BUSY"
    assert adapter._sensitivity_job is None


def test_sensitivity_cancel_signals_only_the_matching_job():
    from wds_optimizer.desktop_sensitivity_job import SensitivityJobLifecycle

    adapter = Adapter()
    lifecycle = SensitivityJobLifecycle("sensitivity-2", 3)
    lifecycle.mark_running()
    cancel_event = threading.Event()
    adapter._active_request_id = "sensitivity-2"
    adapter._cancel_event = cancel_event
    adapter._sensitivity_job = lifecycle
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append((kind, request_id, payload))

    adapter._dispatch({
        "request_id": "cancel-wrong",
        "type": "cancel_sensitivity_batch",
        "payload": {"target_job_id": "stale-job"},
    })
    assert not cancel_event.is_set()
    assert emitted[-1][2]["code"] == "NOT_RUNNING"

    adapter._dispatch({
        "request_id": "cancel-right",
        "type": "cancel_sensitivity_batch",
        "payload": {"target_job_id": "sensitivity-2"},
    })
    assert cancel_event.is_set()
    assert lifecycle.status == "cancelling"
    assert emitted[-1] == (
        "ack", "cancel-right",
        {"operation": "cancel_sensitivity_batch", "job_id": "sensitivity-2", "cancel_requested": True},
    )


def test_sensitivity_result_payload_is_flat_and_keeps_not_started_points():
    from types import SimpleNamespace

    adapter = Adapter()
    points = [
        SimpleNamespace(
            param="NS", algorithm="GA", value=20, status="Success",
            best_score=100.0, mean_score=110.0, std_score=2.0,
            feasible_pct=100.0, mean_time=1.5, error="", experiment=object(),
        ),
        SimpleNamespace(
            param="NS", algorithm="GA", value=40, status="NotStarted",
            best_score=float("inf"), mean_score=float("nan"), std_score=float("nan"),
            feasible_pct=0.0, mean_time=0.0, error="", experiment=None,
        ),
    ]
    batch = SimpleNamespace(
        params=[SimpleNamespace(
            param="NS", algorithm="GA", values=[20, 40],
            points=points, recommended_value=20, recommended_mean=110.0,
            reason="lowest_mean",
        )],
        cancelled=True, points_done=1, total_points=2, total_time_seconds=1.5,
        n_runs=1, experiment_seed=42,
    )

    payload = adapter._sensitivity_result_payload("batch-1", batch, {"NS": "row-1"})

    assert payload["status"] == "cancelled"
    assert payload["points"][0]["row_id"] == "row-1"
    assert payload["points"][0]["status"] == "Success"
    assert payload["points"][1]["status"] == "NotStarted"
    assert "experiment" not in payload["points"][0]
