from __future__ import annotations

import json
import importlib.util
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest


_PROBE_PATH = Path(__file__).parent / "native" / "windows_ntfs_quota_probe.py"
_SPEC = importlib.util.spec_from_file_location("windows_ntfs_quota_probe", _PROBE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_PROBE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_PROBE)


def test_probe_requires_existing_absolute_non_symlink_workspace(tmp_path):
    with pytest.raises(ValueError, match="existing absolute directory"):
        _PROBE.validate_probe_inputs(
            tmp_path / "missing",
            quota_limit_bytes=1024,
            within_quota_bytes=512,
            overflow_bytes=1024,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
        )
    with pytest.raises(ValueError, match="absolute directory"):
        _PROBE.validate_probe_inputs(
            Path("relative"),
            quota_limit_bytes=1024,
            within_quota_bytes=512,
            overflow_bytes=1024,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
        )


@pytest.mark.parametrize(
    ("limit", "within", "overflow"),
    [
        (1024, 1024, 1),
        (1024, 512, 512),
        (0, 1, 1024),
        (1024, True, 1024),
    ],
)
def test_probe_rejects_invalid_quota_boundaries(tmp_path, limit, within, overflow):
    with pytest.raises(ValueError):
        _PROBE.validate_probe_inputs(
            tmp_path,
            quota_limit_bytes=limit,
            within_quota_bytes=within,
            overflow_bytes=overflow,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
        )


def test_probe_bounds_total_native_write_size(tmp_path):
    with pytest.raises(ValueError, match="must not exceed 256 MiB"):
        _PROBE.validate_probe_inputs(
            tmp_path,
            quota_limit_bytes=200 * 1024 * 1024,
            within_quota_bytes=128 * 1024 * 1024,
            overflow_bytes=129 * 1024 * 1024,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
        )


@pytest.mark.parametrize("sid", ["", "not-a-sid", "S-1-5-21-" + "1" * 200])
def test_probe_rejects_invalid_expected_sid(tmp_path, sid):
    with pytest.raises(ValueError, match="expected_owner_sid"):
        _PROBE.validate_probe_inputs(
            tmp_path,
            quota_limit_bytes=1024,
            within_quota_bytes=512,
            overflow_bytes=1024,
            expected_owner_sid=sid,
        )


@pytest.mark.parametrize(
    ("error_code", "expected"),
    [
        (112, "disk_full"),
        (1816, "generic_quota_error"),
        (1295, "storage_quota_exceeded"),
        (5, "unrecognized_or_inconclusive"),
        (None, "unrecognized_or_inconclusive"),
    ],
)
def test_only_recognized_windows_limit_errors_are_classified(error_code, expected):
    assert _PROBE.classify_limit_error(error_code) == expected


class _PartialThenFailStream:
    def __init__(self, error):
        self.error = error
        self.calls = 0

    def write(self, _data):
        self.calls += 1
        if self.calls == 1:
            return 3
        raise self.error

    def fileno(self):
        return 1


def test_partial_write_error_preserves_progress_and_original_windows_error(
    monkeypatch,
):
    error = OSError("storage quota exceeded")
    error.winerror = 1295
    stream = _PartialThenFailStream(error)
    monkeypatch.setattr(_PROBE.os, "urandom", lambda size: b"x" * size)
    monkeypatch.setattr(_PROBE.os, "fsync", lambda _descriptor: None)

    written, caught = _PROBE._write_and_flush(stream, 10)

    assert written == 3
    assert caught is error
    assert caught.bytes_written == 3
    assert caught.winerror == 1295


@pytest.mark.parametrize(
    ("error_code", "expected"),
    [
        (112, "DISK_FULL_NOT_QUOTA_PROOF"),
        (1816, "INCONCLUSIVE_GENERIC_QUOTA_ERROR"),
        (1295, "QUOTA_EXCEEDED_CONFIGURATION_UNVERIFIED"),
        (5, "INCONCLUSIVE_UNRECOGNIZED_ERROR"),
    ],
)
def test_probe_outcome_never_confirms_unverified_quota_configuration(
    error_code, expected
):
    result = _PROBE.classify_probe_outcome(
        within_quota_written=64,
        within_quota_requested=64,
        overflow_written=16,
        overflow_requested=32,
        overflow_error_code=error_code,
        physical_free_after=1024,
        minimum_free_required=512,
        file_owner_matches=True,
    )

    assert result == expected
    assert result != "PASS"


def test_missing_windows_error_is_inconclusive_not_a_quota_rejection():
    result = _PROBE.classify_probe_outcome(
        within_quota_written=64,
        within_quota_requested=64,
        overflow_written=16,
        overflow_requested=32,
        overflow_error_code=None,
        physical_free_after=1024,
        minimum_free_required=512,
        file_owner_matches=True,
    )

    assert result == "INCONCLUSIVE_MISSING_WINERROR"


def test_probe_outcome_never_passes_without_a_native_quota_readback():
    result = _PROBE.classify_probe_outcome(
        within_quota_written=64,
        within_quota_requested=64,
        overflow_written=16,
        overflow_requested=32,
        overflow_error_code=1295,
        physical_free_after=1024,
        minimum_free_required=512,
        file_owner_matches=True,
    )

    assert result == "QUOTA_EXCEEDED_CONFIGURATION_UNVERIFIED"
    assert result != "PASS"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"within_quota_written": 63}, "INCONCLUSIVE_WITHIN_QUOTA_WRITE"),
        ({"overflow_written": 32}, "OVERFLOW_NOT_REJECTED"),
        ({"physical_free_after": 511}, "ABORTED_VOLUME_FREE_SPACE_RESERVE"),
        ({"file_owner_matches": False}, "INCONCLUSIVE_OWNER_MISMATCH"),
    ],
)
def test_probe_outcome_rejects_incomplete_or_ambiguous_evidence(
    overrides, expected
):
    inputs = {
        "within_quota_written": 64,
        "within_quota_requested": 64,
        "overflow_written": 16,
        "overflow_requested": 32,
        "overflow_error_code": 1295,
        "physical_free_after": 1024,
        "minimum_free_required": 512,
        "file_owner_matches": True,
    }
    inputs.update(overrides)

    assert _PROBE.classify_probe_outcome(**inputs) == expected


@pytest.mark.parametrize(
    ("overrides", "expected_classification", "expected_result"),
    [
        (
            {"physical_free_after": None},
            "INCONCLUSIVE_VOLUME_FREE_SPACE_UNKNOWN",
            "INCONCLUSIVE",
        ),
        (
            {"file_owner_matches": None},
            "INCONCLUSIVE_OWNER_UNVERIFIED",
            "INCONCLUSIVE",
        ),
        (
            {"file_owner_matches": False},
            "INCONCLUSIVE_OWNER_MISMATCH",
            "INCONCLUSIVE",
        ),
    ],
)
def test_missing_or_mismatched_evidence_is_never_a_proven_failure(
    overrides, expected_classification, expected_result
):
    inputs = {
        "within_quota_written": 64,
        "within_quota_requested": 64,
        "overflow_written": 32,
        "overflow_requested": 32,
        "overflow_error_code": None,
        "physical_free_after": 1024,
        "minimum_free_required": 512,
        "file_owner_matches": True,
    }
    inputs.update(overrides)

    classification = _PROBE.classify_probe_outcome(**inputs)
    assert classification == expected_classification
    assert _PROBE._result_vocabulary(classification) == expected_result


def test_completed_overflow_write_is_a_test_failure_when_context_is_verified():
    classification = _PROBE.classify_probe_outcome(
        within_quota_written=64,
        within_quota_requested=64,
        overflow_written=32,
        overflow_requested=32,
        overflow_error_code=None,
        physical_free_after=1024,
        minimum_free_required=512,
        file_owner_matches=True,
    )

    assert classification == "OVERFLOW_NOT_REJECTED"
    assert _PROBE._result_vocabulary(classification) == "FAIL"


@pytest.mark.parametrize(
    ("error_code", "expected_classification"),
    [
        (112, "DISK_FULL_NOT_QUOTA_PROOF"),
        (1816, "INCONCLUSIVE_GENERIC_QUOTA_ERROR"),
        (1295, "QUOTA_EXCEEDED_CONFIGURATION_UNVERIFIED"),
        (5, "INCONCLUSIVE_UNRECOGNIZED_ERROR"),
    ],
)
def test_ambiguous_or_unverified_os_errors_remain_inconclusive(
    error_code, expected_classification
):
    classification = _PROBE.classify_probe_outcome(
        within_quota_written=64,
        within_quota_requested=64,
        overflow_written=16,
        overflow_requested=32,
        overflow_error_code=error_code,
        physical_free_after=1024,
        minimum_free_required=512,
        file_owner_matches=True,
    )

    assert classification == expected_classification
    assert _PROBE._result_vocabulary(classification) == "INCONCLUSIVE"


def test_safety_precondition_violation_is_aborted_not_failed():
    classification = _PROBE.classify_probe_outcome(
        within_quota_written=64,
        within_quota_requested=64,
        overflow_written=16,
        overflow_requested=32,
        overflow_error_code=1295,
        physical_free_after=511,
        minimum_free_required=512,
        file_owner_matches=True,
    )

    assert _PROBE._result_vocabulary(classification) == "ABORTED"


def test_cli_reports_aborted_when_probe_cannot_proceed(monkeypatch, capsys):
    monkeypatch.setattr(
        _PROBE,
        "_parse_args",
        lambda _argv=None: Namespace(
            workspace=Path("."),
            quota_limit_bytes=1024,
            within_quota_bytes=512,
            overflow_bytes=1024,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
            evidence_dir=Path("."),
        ),
    )

    def abort_probe(*_args, **_kwargs):
        raise RuntimeError("required preflight evidence unavailable")

    monkeypatch.setattr(_PROBE, "run_probe", abort_probe)

    assert _PROBE.main() == 2
    assert json.loads(capsys.readouterr().out)["result"] == "ABORTED"


def test_probe_requires_opt_in_before_writing(tmp_path, monkeypatch):
    monkeypatch.delenv("WDS_RUN_WINDOWS_NTFS_QUOTA_PROBE", raising=False)
    with pytest.raises(RuntimeError, match="Set WDS_RUN_WINDOWS_NTFS_QUOTA_PROBE"):
        _PROBE.run_probe(
            tmp_path,
            quota_limit_bytes=1024,
            within_quota_bytes=512,
            overflow_bytes=1024,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
        )
    assert list(tmp_path.iterdir()) == []


def test_missing_dedicated_marker_aborts_before_target_or_evidence_writes(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    drive = workspace.drive.rstrip(":\\").upper()
    if not drive:
        pytest.skip("This ordering test uses Windows drive-letter path semantics.")
    if drive == "F":
        pytest.skip("F: is prohibited as a native probe target.")
    helpers = _PROBE._load_experiment_helpers()
    preflight = {
        "schema": "wds-p2-t8-read-only-preflight-v1",
        "operating_system": {"edition": "fixture"},
        "machine": {"model": "fixture"},
        "physical_disk_inventory_status": "AVAILABLE",
        "physical_disks": [
            {"number": 0, "is_boot": True, "is_system": True},
            {"number": 2, "is_boot": False, "is_system": False},
        ],
        "volumes": [
            {
                "drive_letter": drive + ":",
                "query_status": "AVAILABLE",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "health": "Healthy",
                "physical_disk_numbers": [2],
                "physical_disks": [
                    {"number": 2, "is_boot": False, "is_system": False}
                ],
            }
        ],
    }
    helpers.run_read_only_preflight = lambda _drives: preflight
    helpers._check_evidence_destination = lambda directory, **_kwargs: directory
    marker_checks = []

    def reject_missing_marker(volume_root, *, observed_volume_serial_number):
        marker_checks.append((volume_root, observed_volume_serial_number))
        raise ValueError("fixture marker is missing")

    helpers.validate_t8_dedicated_volume_marker = reject_missing_marker
    evidence_writes = []
    helpers.write_evidence_report = lambda *args, **kwargs: evidence_writes.append(
        (args, kwargs)
    )
    monkeypatch.setattr(_PROBE, "_load_experiment_helpers", lambda: helpers)
    monkeypatch.setattr(_PROBE, "_current_process_is_elevated", lambda: False)
    monkeypatch.setattr(_PROBE.sys, "platform", "win32")
    monkeypatch.setenv(_PROBE._OPT_IN, "1")

    from wds_optimizer.algorithm_api.sandbox import windows_acl, windows_quota_probe

    monkeypatch.setattr(
        windows_acl,
        "inspect_trusted_windows_path",
        lambda *_args, **_kwargs: SimpleNamespace(volume_serial_number=1234),
    )
    monkeypatch.setattr(
        windows_quota_probe,
        "inspect_volume_quota_capability",
        lambda _root: SimpleNamespace(
            volume_root=str(tmp_path),
            filesystem="NTFS",
            supports_quotas=True,
        ),
    )
    monkeypatch.setattr(
        _PROBE,
        "_volume_space",
        lambda *_args: pytest.fail("No space measurement should follow marker failure."),
    )

    with pytest.raises(ValueError, match="marker is missing"):
        _PROBE.run_probe(
            workspace,
            quota_limit_bytes=1024,
            within_quota_bytes=512,
            overflow_bytes=1024,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
            evidence_directory=tmp_path,
        )

    assert list(workspace.iterdir()) == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["workspace"]
    assert marker_checks == [(Path(tmp_path), 1234)]
    assert evidence_writes == []
