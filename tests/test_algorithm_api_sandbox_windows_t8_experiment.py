from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest


_MODULE_PATH = Path(__file__).parent / "native" / "windows_t8_experiment.py"
_SPEC = importlib.util.spec_from_file_location("windows_t8_experiment", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_T8 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_T8)


def _verified_quota_evidence(**updates):
    evidence = {
        "readback_status": "VERIFIED",
        "readback_method": "IDiskQuotaControl",
        "readback_timestamp_utc": "2026-12-12T00:00:00Z",
        "readback_evidence_sha256": "a" * 64,
        "quota_sid": "S-1-5-21-1-2-3-1001",
        "run_sid": "S-1-5-21-1-2-3-1001",
        "file_owner_sid": "S-1-5-21-1-2-3-1001",
        "tracking_enabled": True,
        "enforcement_enabled": True,
        "hard_limit_bytes": 1000,
        "usage_before_bytes": 500,
        "usage_after_bytes": 1000,
        "within_write_bytes": 400,
        "within_write_requested_bytes": 400,
        "overflow_write_bytes": 100,
        "overflow_write_requested_bytes": 200,
        "overflow_winerror": 112,
        "physical_free_before_bytes": 10_000,
        "physical_free_after_bytes": 9_000,
        "host_reserve_bytes": 1_000,
    }
    evidence.update(updates)
    return evidence


def _native_preflight(
    *,
    drive_letter="T",
    target_disk_numbers=(2,),
    target_disk_records=None,
    inventory=None,
    inventory_status="AVAILABLE",
):
    if target_disk_records is None:
        target_disk_records = [
            {"number": number, "is_boot": False, "is_system": False}
            for number in target_disk_numbers
        ]
    if inventory is None:
        inventory = [
            {"number": 0, "is_boot": True, "is_system": True},
            {"number": 2, "is_boot": False, "is_system": False},
        ]
    return {
        "physical_disk_inventory_status": inventory_status,
        "physical_disks": inventory,
        "volumes": [
            {
                "drive_letter": f"{drive_letter}:",
                "query_status": "AVAILABLE",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "health": "Healthy",
                "physical_disk_numbers": list(target_disk_numbers),
                "physical_disks": target_disk_records,
            }
        ],
    }


def _write_t8_volume_marker(volume_root, *, serial_number=1234, **updates):
    marker = {
        "schema": _T8._T8_VOLUME_MARKER_SCHEMA,
        "purpose": _T8._T8_VOLUME_MARKER_PURPOSE,
        "volume_serial_number": serial_number,
    }
    marker.update(updates)
    path = volume_root / _T8._T8_VOLUME_MARKER_NAME
    path.write_text(json.dumps(marker), encoding="utf-8")
    return path


def test_command_classification_keeps_denied_and_empty_output_inconclusive():
    denied = _T8.classify_command_result(
        returncode=1, output="", error="Access is denied"
    )
    empty = _T8.classify_command_result(returncode=0, output="")
    missing = _T8.classify_command_result(
        returncode=1, output="", error="command not found"
    )
    unsupported = _T8.classify_command_result(
        returncode=1, output="", error="Operation not supported"
    )

    assert denied["status"] == "INACCESSIBLE"
    assert empty["status"] == "INCONCLUSIVE_EMPTY_OUTPUT"
    assert missing["status"] == "UNAVAILABLE"
    assert unsupported["status"] == "UNSUPPORTED"


def test_preflight_invalid_drive_input_is_rejected(monkeypatch):
    monkeypatch.setattr(_T8.sys, "platform", "win32")
    with pytest.raises(ValueError, match="one-letter drive identifiers"):
        _T8.run_read_only_preflight(("C", "F:\\"))


@pytest.mark.parametrize(
    ("completed", "expected_status"),
    [
        (subprocess.CompletedProcess([], 1, "", "Access is denied"), "INACCESSIBLE"),
        (subprocess.CompletedProcess([], 0, "", ""), "INCONCLUSIVE_EMPTY_OUTPUT"),
        (subprocess.CompletedProcess([], 0, "not json", ""), "INCONCLUSIVE_INVALID_OUTPUT"),
    ],
)
def test_preflight_never_converts_failed_queries_to_absence(
    monkeypatch, completed, expected_status
):
    monkeypatch.setattr(_T8.sys, "platform", "win32")
    monkeypatch.setattr(
        _T8,
        "_powershell_script_path",
        lambda: Path("C:\\fixture\\windows_t8_read_only_preflight.ps1"),
    )

    def fake_runner(*args, **kwargs):
        assert args[0][-2:] == ["-DriveLetters", "C"]
        assert kwargs["timeout"] == 60
        assert kwargs["check"] is False
        return completed

    report = _T8.run_read_only_preflight(("C",), runner=fake_runner)

    assert report["result"] == "INCONCLUSIVE"
    assert report["preflight_status"] == expected_status
    assert report["machine_state_changed"] is False


def test_preflight_success_parses_read_only_report(monkeypatch):
    monkeypatch.setattr(_T8.sys, "platform", "win32")
    monkeypatch.setattr(_T8, "_powershell_script_path", lambda: Path("preflight.ps1"))
    expected = {"schema": "fixture", "volumes": []}

    def fake_runner(command, **_kwargs):
        assert command[-2:] == ["-DriveLetters", "C,F"]
        return subprocess.CompletedProcess(command, 0, json.dumps(expected), "")

    report = _T8.run_read_only_preflight(
        ("c", "F"),
        runner=fake_runner,
    )

    assert report["schema"] == "fixture"
    assert report["machine_state_changed"] is False


@pytest.mark.parametrize(
    ("exception", "status"),
    [
        (FileNotFoundError("powershell.exe"), "UNAVAILABLE"),
        (subprocess.TimeoutExpired("powershell.exe", 60), "TIMEOUT"),
    ],
)
def test_preflight_reports_missing_or_timed_out_powershell(
    monkeypatch, exception, status
):
    monkeypatch.setattr(_T8.sys, "platform", "win32")

    def fail_runner(*_args, **_kwargs):
        raise exception

    report = _T8.run_read_only_preflight(("C",), runner=fail_runner)

    assert report["result"] == "INCONCLUSIVE"
    assert report["preflight_status"] == status
    assert report["machine_state_changed"] is False


def test_non_windows_preflight_does_not_run_external_commands(monkeypatch):
    monkeypatch.setattr(_T8.sys, "platform", "linux")

    def fail_runner(*_args, **_kwargs):
        pytest.fail("No platform-specific command should run.")

    report = _T8.run_read_only_preflight(runner=fail_runner)

    assert report["result"] == "INCONCLUSIVE"
    assert report["machine_state_changed"] is False


def test_plan_marks_16_gib_as_unapproved_and_requires_reserve_evidence():
    plan = _T8.build_experiment_plan(
        {"volumes": []},
        candidate_drive="C",
        host_reserve_bytes=None,
        metadata_reserve_bytes=None,
    )

    assert plan["storage_hypothesis"]["capacity_bytes"] == 16 * 1024**3
    assert plan["storage_hypothesis"]["capacity_is_approved"] is False
    assert plan["provisioning_recommended"] is False
    assert any("host free-space reserve" in reason for reason in plan["blockers"])
    assert plan["provisioning_implemented"] is False


def test_plan_capacity_math_can_be_ready_without_recommending_provisioning():
    preflight = {
        "schema": "wds-p2-t8-read-only-preflight-v1",
        "os_query_status": "AVAILABLE",
        "machine_query_status": "AVAILABLE",
        "physical_disk_inventory_status": "AVAILABLE",
        "physical_disks": [
            {"number": 0, "is_boot": True, "is_system": True},
            {"number": 1, "is_boot": False, "is_system": False},
        ],
        "volumes": [
            {
                "drive_letter": "D:",
                "query_status": "AVAILABLE",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "health": "Healthy",
                "free_bytes": 40 * 1024**3,
                "physical_disk_numbers": [1],
                "physical_disks": [
                    {"number": 1, "is_boot": False, "is_system": False}
                ],
            }
        ],
    }

    plan = _T8.build_experiment_plan(
        preflight,
        candidate_drive="D",
        host_reserve_bytes=8 * 1024**3,
        metadata_reserve_bytes=1 * 1024**3,
    )

    assert plan["technical_feasibility"] == "POTENTIALLY_FEASIBLE"
    assert (
        plan["storage_capacity_status"]
        == "SUFFICIENT_UNDER_UNAPPROVED_HYPOTHESIS"
    )
    assert plan["storage_capacity_verified"] is False
    assert plan["provisioning_authorized"] is False
    assert plan["native_tests_authorized"] is False
    assert plan["provisioning_execution_ready"] is False
    assert plan["provisioning_recommended"] is False
    assert plan["storage_hypothesis"]["maximum_aggregate_run_quota_bytes"] == (
        15 * 1024**3
    )
    rendered = _T8.render_plan_text(plan)
    assert "NOT RUN" in rendered
    assert "Provisioning authorized: False" in rendered


def test_capacity_failure_does_not_conflate_technical_feasibility_or_authorization():
    preflight = {
        "schema": "wds-p2-t8-read-only-preflight-v1",
        "os_query_status": "AVAILABLE",
        "machine_query_status": "AVAILABLE",
        "physical_disk_inventory_status": "AVAILABLE",
        "physical_disks": [
            {"number": 0, "is_boot": True, "is_system": True},
            {"number": 2, "is_boot": False, "is_system": False},
        ],
        "volumes": [
            {
                "drive_letter": "D:",
                "query_status": "AVAILABLE",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "health": "Healthy",
                "free_bytes": 10 * 1024**3,
                "physical_disk_numbers": [2],
                "physical_disks": [
                    {"number": 2, "is_boot": False, "is_system": False}
                ],
            }
        ],
    }

    plan = _T8.build_experiment_plan(
        preflight,
        candidate_drive="D",
        host_reserve_bytes=2 * 1024**3,
        metadata_reserve_bytes=1 * 1024**3,
    )

    assert plan["technical_feasibility"] == "POTENTIALLY_FEASIBLE"
    assert plan["storage_capacity_status"] == "INSUFFICIENT"
    assert plan["storage_capacity_verified"] is False
    assert plan["provisioning_authorized"] is False
    assert plan["native_tests_authorized"] is False
    assert plan["provisioning_execution_ready"] is False


@pytest.mark.parametrize(
    ("volume", "host_reserve", "metadata_reserve", "expected_reason"),
    [
        (
            {
                "drive_letter": "F:",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "free_bytes": 80 * 1024**3,
                "physical_disk_numbers": [0],
                "health": "Healthy",
            },
            20 * 1024**3,
            1 * 1024**3,
            "personal-data volume",
        ),
        (
            {
                "drive_letter": "D:",
                "filesystem": "exFAT",
                "drive_type": "Fixed",
                "free_bytes": 80 * 1024**3,
                "physical_disk_numbers": [1],
            },
            20 * 1024**3,
            1 * 1024**3,
            "not verified as NTFS",
        ),
        (
            {
                "drive_letter": "D:",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "free_bytes": 10 * 1024**3,
                "physical_disk_numbers": [1],
            },
            2 * 1024**3,
            1 * 1024**3,
            "violate the declared host reserve",
        ),
    ],
)
def test_plan_blocks_invalid_or_unsafe_storage_candidates(
    volume, host_reserve, metadata_reserve, expected_reason
):
    plan = _T8.build_experiment_plan(
        {"volumes": [volume]},
        candidate_drive=volume["drive_letter"],
        host_reserve_bytes=host_reserve,
        metadata_reserve_bytes=metadata_reserve,
    )

    assert plan["provisioning_execution_ready"] is False
    assert plan["provisioning_recommended"] is False
    assert any(expected_reason in reason for reason in plan["blockers"])


def test_plan_blocks_system_disk_and_unknown_physical_relationship():
    preflight = {
        "physical_disk_inventory_status": "AVAILABLE",
        "physical_disks": [
            {"number": 0, "is_boot": True, "is_system": True},
        ],
        "volumes": [
            {
                "drive_letter": "C:",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "free_bytes": 100 * 1024**3,
                "physical_disk_numbers": [0],
                "physical_disks": [{"number": 0, "is_boot": True, "is_system": True}],
            },
            {
                "drive_letter": "D:",
                "filesystem": "NTFS",
                "drive_type": "Fixed",
                "free_bytes": 100 * 1024**3,
                "physical_disk_numbers": [0],
                "physical_disks": [{"number": 0, "is_boot": True, "is_system": True}],
            },
        ]
    }
    plan = _T8.build_experiment_plan(
        preflight,
        candidate_drive="D",
        host_reserve_bytes=2 * 1024**3,
        metadata_reserve_bytes=1 * 1024**3,
    )

    assert any("boot/system volume" in reason for reason in plan["blockers"])
    unknown = _T8.build_experiment_plan(
        {"volumes": [{"drive_letter": "D:", "filesystem": "NTFS", "drive_type": "Fixed", "free_bytes": 1000}]},
        candidate_drive="D",
        host_reserve_bytes=100,
        metadata_reserve_bytes=100,
    )
    assert any("physical-disk" in reason for reason in unknown["blockers"])
    for disk_numbers in ([], [1]):
        missing_disk_facts = _T8.build_experiment_plan(
            {
                "volumes": [
                    {
                        "drive_letter": "D:",
                        "filesystem": "NTFS",
                        "drive_type": "Fixed",
                        "health": "Healthy",
                        "free_bytes": 1000,
                        "physical_disk_numbers": disk_numbers,
                    }
                ]
            },
            candidate_drive="D",
            host_reserve_bytes=100,
            metadata_reserve_bytes=100,
        )
        assert any(
            "physical-disk" in reason
            for reason in missing_disk_facts["blockers"]
        )


def test_native_probe_volume_preflight_rejects_personal_and_unverified_targets():
    preflight = _native_preflight()

    assert _T8.validate_preprovisioned_test_volume(preflight, "T") == []
    assert any(
        "F: is a personal-data volume" in message
        for message in _T8.validate_preprovisioned_test_volume(
            _native_preflight(drive_letter="F"), "F"
        )
    )
    assert any(
        "facts are missing" in message
        for message in _T8.validate_preprovisioned_test_volume(preflight, "R")
    )


@pytest.mark.parametrize(
    ("preflight", "expected_error"),
    [
        (
            _native_preflight(target_disk_records=[]),
            "physical-disk records are missing",
        ),
        (
            _native_preflight(
                inventory_status="UNAVAILABLE",
            ),
            "Complete physical-disk inventory is unavailable",
        ),
        (
            _native_preflight(
                inventory=[
                    {"number": 0, "is_boot": True, "is_system": True},
                    {"number": 2, "is_system": False},
                ]
            ),
            "unknown boot/system status",
        ),
        (
            _native_preflight(
                inventory=[
                    {"number": 0, "is_boot": True, "is_system": True},
                    {"number": 2, "is_boot": False},
                ]
            ),
            "unknown boot/system status",
        ),
        (
            _native_preflight(
                target_disk_numbers=("2",),
                target_disk_records=[
                    {"number": "2", "is_boot": False, "is_system": False}
                ],
            ),
            "malformed physical-disk mapping",
        ),
        (
            _native_preflight(
                inventory=[
                    {"number": 0, "is_boot": True, "is_system": True},
                    {"number": "2", "is_boot": False, "is_system": False},
                ]
            ),
            "malformed disk number",
        ),
        (
            _native_preflight(
                inventory=[
                    {"number": 0, "is_boot": True, "is_system": True},
                    {"number": 2, "is_boot": True, "is_system": False},
                ]
            ),
            "contradictory status",
        ),
        (
            _native_preflight(
                inventory=[
                    {"number": 0, "is_boot": True, "is_system": True},
                    {"number": 2, "is_boot": False, "is_system": False},
                    {"number": 2, "is_boot": False, "is_system": False},
                ]
            ),
            "duplicate disk numbers",
        ),
        (
            _native_preflight(
                inventory=[
                    {"number": 2, "is_boot": False, "is_system": False},
                ]
            ),
            "No boot/system disk was positively identified",
        ),
        (
            _native_preflight(
                target_disk_numbers=(0,),
                target_disk_records=[
                    {"number": 0, "is_boot": True, "is_system": True}
                ],
            ),
            "shares a physical disk with a boot/system volume",
        ),
    ],
)
def test_native_probe_volume_validation_fails_closed_on_disk_evidence(
    preflight, expected_error
):
    errors = _T8.validate_preprovisioned_test_volume(preflight, "T")
    assert any(expected_error in error for error in errors)


@pytest.mark.parametrize(
    ("target_record", "expected_error"),
    [
        ({"number": 2, "is_system": False}, "boot/system status is unknown"),
        ({"number": 2, "is_boot": False}, "boot/system status is unknown"),
    ],
)
def test_native_probe_volume_validation_rejects_missing_target_disk_flags(
    target_record, expected_error
):
    preflight = _native_preflight(target_disk_records=[target_record])
    assert any(
        expected_error in error
        for error in _T8.validate_preprovisioned_test_volume(preflight, "T")
    )


def test_native_probe_volume_validation_accepts_verified_independent_target():
    preflight = _native_preflight()

    assert _T8.validate_preprovisioned_test_volume(preflight, "T") == []


def test_t8_volume_marker_validates_expected_identity_and_volume_serial(tmp_path):
    _write_t8_volume_marker(tmp_path)

    identity = _T8.validate_t8_dedicated_volume_marker(
        tmp_path, observed_volume_serial_number=1234
    )

    assert identity == {
        "marker_name": "WDS-T8-DEDICATED-VOLUME.json",
        "identity": "WDS-P2-T8-DEDICATED-TEST-VOLUME",
        "volume_serial_verified": True,
    }


def test_t8_volume_marker_rejects_missing_marker(tmp_path):
    with pytest.raises(ValueError, match="marker is missing"):
        _T8.validate_t8_dedicated_volume_marker(
            tmp_path, observed_volume_serial_number=1234
        )


@pytest.mark.parametrize(
    "contents",
    [
        "not-json",
        "{}",
        json.dumps(
            {
                "schema": "wds-p2-t8-dedicated-volume-v1",
                "purpose": "WDS-P2-T8-DEDICATED-TEST-VOLUME",
                "volume_serial_number": True,
            }
        ),
    ],
)
def test_t8_volume_marker_rejects_malformed_content(tmp_path, contents):
    (tmp_path / _T8._T8_VOLUME_MARKER_NAME).write_text(
        contents, encoding="utf-8"
    )

    with pytest.raises(ValueError, match="marker is malformed"):
        _T8.validate_t8_dedicated_volume_marker(
            tmp_path, observed_volume_serial_number=1234
        )


@pytest.mark.parametrize(
    ("updates", "serial_number"),
    [
        ({"purpose": "OTHER-VOLUME"}, 1234),
        ({}, 5678),
    ],
)
def test_t8_volume_marker_rejects_mismatched_identity(tmp_path, updates, serial_number):
    _write_t8_volume_marker(tmp_path, **updates)

    with pytest.raises(ValueError, match="identity does not match"):
        _T8.validate_t8_dedicated_volume_marker(
            tmp_path, observed_volume_serial_number=serial_number
        )


def test_t8_volume_marker_rejects_inaccessible_marker(tmp_path, monkeypatch):
    marker = _write_t8_volume_marker(tmp_path)
    original_open = Path.open

    def deny_marker_open(path, *args, **kwargs):
        if path == marker:
            raise PermissionError("fixture access denied")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_marker_open)
    with pytest.raises(RuntimeError, match="marker is inaccessible"):
        _T8.validate_t8_dedicated_volume_marker(
            tmp_path, observed_volume_serial_number=1234
        )


def test_valid_t8_marker_does_not_bypass_physical_disk_separation(tmp_path):
    _write_t8_volume_marker(tmp_path)
    assert _T8.validate_t8_dedicated_volume_marker(
        tmp_path, observed_volume_serial_number=1234
    )
    shared_disk_preflight = _native_preflight(
        target_disk_numbers=(0,),
        target_disk_records=[
            {"number": 0, "is_boot": True, "is_system": True}
        ],
    )

    errors = _T8.validate_preprovisioned_test_volume(
        shared_disk_preflight, "T"
    )
    assert any("shares a physical disk" in error for error in errors)


def test_quota_classification_never_trusts_caller_supplied_readback_fields():
    missing = _T8.classify_quota_evidence({"overflow_winerror": 112})
    valid = _T8.classify_quota_evidence(_verified_quota_evidence())

    assert missing["result"] == "INCONCLUSIVE"
    assert valid["result"] == "INCONCLUSIVE"
    assert "No native adapter" in valid["reason"]
    assert "No native adapter" in missing["reason"]


def test_plan_exposes_threat_traceability_and_never_marks_native_cases_run():
    plan = _T8.build_experiment_plan(
        {"volumes": []},
        candidate_drive="C",
        host_reserve_bytes=None,
        metadata_reserve_bytes=None,
    )
    by_id = {case["test_id"]: case for case in plan["cases"]}

    assert len(by_id) == 9
    assert by_id["NATIVE-T8-IDENTITY-01"]["threats"] == ["T8"]
    assert "T17" in by_id["NATIVE-T8-INDEPENDENCE-01"]["threats"]
    assert all(case["result"] == "NOT RUN" for case in by_id.values())


def test_evidence_writer_requires_marked_external_directory_and_hashes_report(tmp_path):
    evidence_dir = tmp_path / "WDS-T8-evidence"
    evidence_dir.mkdir()
    (evidence_dir / "WDS-T8-EXPERIMENT-DIRECTORY.json").write_text(
        '{"purpose":"WDS-P2-T8-NATIVE-EVIDENCE"}', encoding="utf-8"
    )
    result = _T8.write_evidence_report(
        evidence_dir,
        {
            "test_id": "NATIVE-T8-IDENTITY-01",
            "result": "NOT RUN",
            "machine_model": "fixture",
            "windows_edition": "Windows 10 Pro",
            "windows_version": "10.0.19045",
            "windows_build": "19045",
            "architecture": "x64",
            "volume_identity": "fixture-volume-id",
            "filesystem": "NTFS",
            "operation": "identity observation",
        },
        repository_root=tmp_path / "repository",
    )
    report_path = Path(result["path"])

    assert report_path.is_file()
    assert result["sha256"] == hashlib.sha256(report_path.read_bytes()).hexdigest()
    saved_report = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved_report["result"] == "NOT RUN"
    aborted_report = dict(saved_report, result="ABORTED")
    aborted_ref = _T8.write_evidence_report(
        evidence_dir,
        aborted_report,
        repository_root=tmp_path / "repository",
    )
    assert json.loads(Path(aborted_ref["path"]).read_text(encoding="utf-8"))[
        "result"
    ] == "ABORTED"
    saved_report["result"] = "PASS"
    with pytest.raises(ValueError, match="cannot record PASS"):
        _T8.write_evidence_report(
            evidence_dir,
            saved_report,
            repository_root=tmp_path / "repository",
        )


def test_evidence_writer_rejects_unmarked_repo_and_secret_fields(tmp_path):
    repository = tmp_path / "repository"
    repository.mkdir()
    with pytest.raises(ValueError, match="inside the repository"):
        _T8.write_evidence_report(
            repository,
            {
                "test_id": "T8",
                "result": "NOT RUN",
                "machine_model": "fixture",
                "windows_edition": "test",
                "windows_version": "test",
                "windows_build": "test",
                "architecture": "test",
                "volume_identity": "test",
                "filesystem": "NTFS",
                "operation": "test",
            },
            repository_root=repository,
        )
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    (evidence_dir / "WDS-T8-EXPERIMENT-DIRECTORY.json").write_text(
        '{"purpose":"WDS-P2-T8-NATIVE-EVIDENCE"}', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="prohibited"):
        _T8.write_evidence_report(
            evidence_dir,
            {
                "test_id": "T8",
                "result": "NOT RUN",
                "machine_model": "fixture",
                "windows_edition": "test",
                "windows_version": "test",
                "windows_build": "test",
                "architecture": "test",
                "volume_identity": "test",
                "filesystem": "NTFS",
                "operation": "test",
                "nested": {"password": "do-not-store"},
            },
            repository_root=tmp_path / "repository",
        )


def test_preflight_script_is_read_only_and_does_not_enumerate_user_files():
    script = (
        Path(__file__).parent / "native" / "windows_t8_read_only_preflight.ps1"
    ).read_text(encoding="utf-8")
    lowered = script.casefold()

    assert "get-childitem" not in lowered
    assert "remove-" not in lowered
    assert "format-volume" not in lowered
    assert "new-vhd " not in lowered
    assert "new-localuser" not in lowered
    assert "set-acl" not in lowered
    mutating_commands = re.findall(
        r"(?im)^\s*(?:&\s*)?(?:New-VHD|Mount-VHD|Dismount-VHD|"
        r"Initialize-Disk|New-Partition|Format-Volume|New-LocalUser|"
        r"Set-Content|Set-Acl|Remove-Item|fsutil\s+quota\s+"
        r"(?:track|enforce|modify))\b",
        script,
    )
    assert mutating_commands == []
