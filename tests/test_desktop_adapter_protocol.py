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
