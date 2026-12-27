from __future__ import annotations

import csv
import io
from types import SimpleNamespace

import pandas as pd
import pytest

from wds_optimizer.api import OptimizationResult
from wds_optimizer.desktop_adapter import (
    Adapter,
    ProtocolError,
    _atomic_save_export,
)


def _record(**overrides):
    values = {
        "run_index": 1,
        "seed": 42,
        "status": "Success",
        "score": 123.5,
        "feasible": True,
        "execution_time": 1.23456,
        "nfe": 120,
        "n_sim": 80,
        "nfe_to_best": 90,
        "error_message": "",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _exporter(runs):
    return SimpleNamespace(experiment=SimpleNamespace(runs=runs))


def test_csv_exports_all_runs_unicode_and_fixed_header_even_when_empty():
    exporter = _exporter({
        "الگوریتم-آ": [_record(), _record(run_index=2, status="Failed",
                                            score=float("nan"), feasible=False,
                                            execution_time=float("nan"),
                                            error_message="خطای شبیه‌سازی")],
        "GA": [],
    })

    raw = OptimizationResult.to_csv(exporter)
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert len(rows) == 2
    assert rows[0]["Algorithm"] == "الگوریتم-آ"
    assert rows[1]["Status"] == "Failed"
    assert rows[1]["Cost"] == ""
    assert rows[1]["Time_s"] == ""
    assert rows[1]["Error"] == "خطای شبیه‌سازی"

    empty = OptimizationResult.to_csv(_exporter({}))
    assert empty.decode("utf-8-sig").splitlines() == [
        "Algorithm,Run,Seed,Status,Feasible,Cost,NFE,Simulations,NFE_to_best,Time_s,Error"
    ]


def test_xlsx_contains_summary_and_unique_safe_per_algorithm_sheets():
    exporter = _exporter({
        "Alpha/Beta": [_record()],
        "Alpha?Beta": [_record(run_index=2, status="Partial", feasible=False)],
        "算法": [_record(run_index=3)],
    })
    raw = OptimizationResult.to_excel(exporter)
    workbook = pd.ExcelFile(io.BytesIO(raw), engine="openpyxl")
    assert workbook.sheet_names[0] == "Summary"
    assert len(workbook.sheet_names) == 4
    assert len({name.casefold() for name in workbook.sheet_names}) == 4
    assert all(len(name) <= 31 and not any(ch in name for ch in "[]:*?/\\")
               for name in workbook.sheet_names)
    for name in workbook.sheet_names[1:]:
        frame = pd.read_excel(io.BytesIO(raw), sheet_name=name)
        assert {"Run", "Seed", "Status", "Cost", "Feasible", "Time (s)",
                "NFE", "Simulations", "NFE to best", "Error"}.issubset(frame.columns)

    empty_raw = OptimizationResult.to_excel(_exporter({"GA": []}))
    empty_runs = pd.read_excel(io.BytesIO(empty_raw), sheet_name="GA_runs")
    assert list(empty_runs.columns) == [
        "Run", "Seed", "Status", "Cost", "Feasible", "Time (s)",
        "NFE", "Simulations", "NFE to best", "Error",
    ]


def test_atomic_export_replaces_only_after_explicit_native_confirmation(tmp_path):
    destination = tmp_path / "résultats.csv"
    saved = _atomic_save_export(b"first", str(destination), ".csv")
    assert saved == destination.resolve()
    assert destination.read_bytes() == b"first"

    with pytest.raises(ProtocolError, match="Confirm replacement"):
        _atomic_save_export(b"replacement", str(destination), ".csv")
    assert destination.read_bytes() == b"first"

    saved = _atomic_save_export(
        b"replacement", str(destination), ".csv", overwrite_confirmed=True,
    )
    assert saved == destination.resolve()
    assert destination.read_bytes() == b"replacement"
    assert list(tmp_path.iterdir()) == [destination]


def test_atomic_export_rejects_wrong_extension_and_missing_folder(tmp_path):
    with pytest.raises(ProtocolError, match="ending in .xlsx"):
        _atomic_save_export(b"data", str(tmp_path / "report.csv"), ".xlsx")
    with pytest.raises(ProtocolError, match="folder does not exist"):
        _atomic_save_export(b"data", str(tmp_path / "missing" / "report.csv"), ".csv")


def test_adapter_exports_current_live_result_and_emits_completion(tmp_path, monkeypatch):
    adapter = Adapter()
    adapter._last_result = object()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )
    monkeypatch.setattr(OptimizationResult, "to_csv", lambda _self: b"Algorithm,Run\nGA,1\n")

    destination = tmp_path / "live.csv"
    adapter._dispatch_history(
        "export-1", "export_result",
        {"format": "csv", "path": str(destination), "overwrite_confirmed": True},
    )

    assert destination.read_bytes() == b"Algorithm,Run\nGA,1\n"
    assert emitted == [(
        "result_exported", "export-1",
        {"format": "csv", "file_name": "live.csv", "archive_id": None},
    )]


def test_adapter_live_export_reports_missing_result_without_creating_file(tmp_path):
    adapter = Adapter()
    adapter._last_result = None
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )
    destination = tmp_path / "missing.csv"

    adapter._dispatch_history(
        "export-2", "export_result",
        {"format": "csv", "path": str(destination)},
    )

    assert not destination.exists()
    assert emitted[0][0] == "error"
    assert "No current live experiment" in emitted[0][2]["message"]


def test_adapter_restores_historical_snapshot_before_export(tmp_path, monkeypatch):
    from wds_optimizer import desktop_adapter
    from wds_optimizer.api import OptimizationResult
    from wds_optimizer.persistence import desktop_archive, snapshot

    archive = {"id": "history-1", "snapshot": {"version": "0.4.0"}}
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
    restored = SimpleNamespace(runs={"GA": []})
    monkeypatch.setattr(desktop_archive, "validate_archive", lambda value: value)
    monkeypatch.setattr(desktop_archive, "decode_snapshot_nonfinite_floats", lambda value: value)
    monkeypatch.setattr(snapshot, "restore_experiment", lambda value: restored)
    monkeypatch.setattr(desktop_adapter, "_build_desktop_result_dto_from_archive", lambda value: {})
    monkeypatch.setattr(
        OptimizationResult, "to_excel",
        lambda exporter: b"restored:" + str(exporter.experiment is restored).encode("ascii"),
    )

    destination = tmp_path / "historical.xlsx"
    adapter._dispatch_history(
        "export-history-1", "export_result",
        {"archive_id": "history-1", "format": "xlsx", "path": str(destination), "overwrite_confirmed": True},
    )

    assert destination.read_bytes() == b"restored:True"
    assert emitted == [(
        "result_exported", "export-history-1",
        {"format": "xlsx", "file_name": "historical.xlsx", "archive_id": "history-1"},
    )]


def test_adapter_requires_explicit_native_overwrite_decision(tmp_path, monkeypatch):
    adapter = Adapter()
    adapter._last_result = object()
    emitted = []
    adapter.emit = lambda kind, request_id, payload: emitted.append(
        (kind, request_id, payload)
    )
    monkeypatch.setattr(OptimizationResult, "to_csv", lambda _self: b"new-data")
    destination = tmp_path / "existing.csv"
    destination.write_bytes(b"old-data")

    adapter._dispatch_history(
        "export-no-confirmation", "export_result",
        {"format": "csv", "path": str(destination)},
    )

    assert destination.read_bytes() == b"old-data"
    assert emitted[0][0] == "error"
    assert "overwrite_confirmed" in emitted[0][2]["message"]
