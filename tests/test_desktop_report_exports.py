from __future__ import annotations

from types import SimpleNamespace

import pytest

from wds_optimizer.desktop_adapter import (
    Adapter,
    ProtocolError,
    _atomic_save_export,
    _build_reproducibility_report_zip,
)


def _snapshot():
    return {
        "version": "0.4.0",
        "timestamp": "2026-01-02T03:04:05",
        "config": {"ns": 20, "max_gen": 10},
        "problem": {
            "pipe_names": ["P1"],
            "junction_names": ["J1"],
            "Pmin": 20.0,
            "Pmax": 100.0,
            "Vmin": 0.0,
            "Vmax": 2.5,
            "use_pmin": True,
            "use_pmax": False,
            "use_vmin": False,
            "use_vmax": True,
            "FixedPipes": [],
            "VariablePipes": [0],
            "D_m": [0.1, 0.2],
            "Units": {
                "DiameterUnit": "mm",
                "PressureUnit": "m",
                "VelocityUnit": "m/s",
            },
        },
        "experiment": {
            "experiment_id": "exp-1",
            "number_of_runs": 1,
            "algorithms": ["GA"],
            "experiment_seed": 42,
            "NS": 20,
            "MaxGen": 10,
            "cancelled": False,
            "runs": {"GA": []},
        },
        "best": {
            "algorithm": "GA",
            "run_index": 1,
            "position": [0.1],
        },
        "hydraulics": {
            "node_pressures": [30.0],
            "pipe_velocities": [1.2],
            "converged": True,
        },
        "inputs": {
            "inp": "[TITLE]\nEmbedded network\n",
            "D_txt": "0.1\n0.2\n",
            "cost_txt": "1\n2\n",
        },
    }


def test_report_builder_uses_only_embedded_input_content(tmp_path, monkeypatch):
    from wds_optimizer.persistence import snapshot as snapshot_module
    from wds_optimizer.reporting import report as report_module

    captured = {}

    def fake_restore(_snapshot):
        return SimpleNamespace(timestamp=None)

    def fake_build_report_zip(**kwargs):
        captured.update(kwargs)
        captured["inp_text"] = kwargs["inp_path"].read_text(encoding="utf-8")
        captured["diameter_text"] = kwargs["d_path"].read_text(encoding="utf-8")
        captured["cost_text"] = kwargs["cost_path"].read_text(encoding="utf-8")
        return b"PK-report"

    monkeypatch.setattr(snapshot_module, "restore_experiment", fake_restore)
    monkeypatch.setattr(report_module, "build_report_zip", fake_build_report_zip)

    result = _build_reproducibility_report_zip(_snapshot())

    assert result == b"PK-report"
    assert captured["inp_text"] == "[TITLE]\nEmbedded network\n"
    assert captured["diameter_text"] == "0.1\n0.2\n"
    assert captured["cost_text"] == "1\n2\n"
    assert captured["include_inputs"] is True
    assert captured["best_algo"] == "GA"
    assert captured["best_run_index"] == 1
    assert captured["experiment"].timestamp.isoformat() == "2026-01-02T03:04:05"


def test_report_builder_rejects_missing_embedded_inputs_without_path_fallback():
    snapshot = _snapshot()
    del snapshot["inputs"]["cost_txt"]

    with pytest.raises(ProtocolError, match="Cost.txt"):
        _build_reproducibility_report_zip(snapshot)


def test_atomic_zip_export_requires_explicit_overwrite_confirmation(tmp_path):
    destination = tmp_path / "report.zip"
    _atomic_save_export(b"first", str(destination), ".zip")
    with pytest.raises(ProtocolError, match="Confirm replacement"):
        _atomic_save_export(b"second", str(destination), ".zip")
    assert destination.read_bytes() == b"first"

    _atomic_save_export(
        b"second", str(destination), ".zip", overwrite_confirmed=True,
    )
    assert destination.read_bytes() == b"second"


def test_adapter_exports_historical_report_from_archive_snapshot(tmp_path, monkeypatch):
    from wds_optimizer import desktop_adapter
    from wds_optimizer.persistence import desktop_archive

    archive = {"id": "history-1", "snapshot": _snapshot()}

    class Store:
        def get_archive(self, archive_id):
            assert archive_id == "history-1"
            return archive

    adapter = Adapter()
    adapter._archive_store = lambda: Store()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )
    monkeypatch.setattr(desktop_archive, "validate_archive", lambda value: value)
    monkeypatch.setattr(
        desktop_archive, "decode_snapshot_nonfinite_floats", lambda value: value,
    )
    monkeypatch.setattr(
        desktop_adapter, "_build_desktop_result_dto_from_archive", lambda _value: {},
    )
    monkeypatch.setattr(
        desktop_adapter, "_build_reproducibility_report_zip", lambda _value: b"PK-report",
    )

    destination = tmp_path / "historical.zip"
    adapter._dispatch_history(
        "report-history-1", "export_report",
        {
            "archive_id": "history-1",
            "path": str(destination),
            "overwrite_confirmed": True,
        },
    )

    assert destination.read_bytes() == b"PK-report"
    assert emitted == [(
        "report_exported", "report-history-1",
        {"file_name": "historical.zip", "archive_id": "history-1"},
    )]


def test_adapter_reports_matplotlib_capability(monkeypatch):
    from wds_optimizer import desktop_adapter

    adapter = Adapter()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )
    monkeypatch.setattr(
        "importlib.util.find_spec",
        lambda name: object() if name == "matplotlib" else None,
    )

    adapter._dispatch({
        "protocol_version": 1,
        "request_id": "capability-1",
        "type": "get_report_capability",
        "payload": {},
    })

    assert emitted == [(
        "report_capability", "capability-1",
        {
            "available": True,
            "install_command": "pip install wds-optimizer[report]",
        },
    )]
