from __future__ import annotations

import importlib.util
from pathlib import Path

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
        (1816, "quota_exceeded"),
        (5, "unrecognized_or_inconclusive"),
        (None, "unrecognized_or_inconclusive"),
    ],
)
def test_only_recognized_windows_limit_errors_are_classified(error_code, expected):
    assert _PROBE.classify_limit_error(error_code) == expected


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
