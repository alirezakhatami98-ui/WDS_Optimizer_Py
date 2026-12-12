"""Read-only preflight and evidence helpers for the T8 native feasibility suite.

This module does not provision Windows resources. Native write probes are
separate, opt-in operations and require a separately authorized fixture.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


_RESULTS = {"PASS", "FAIL", "INCONCLUSIVE", "ABORTED", "NOT RUN", "NOT APPLICABLE"}
_DEFAULT_VHDX_HYPOTHESIS = 16 * 1024**3
_T8_VOLUME_MARKER_NAME = "WDS-T8-DEDICATED-VOLUME.json"
_T8_VOLUME_MARKER_SCHEMA = "wds-p2-t8-dedicated-volume-v1"
_T8_VOLUME_MARKER_PURPOSE = "WDS-P2-T8-DEDICATED-TEST-VOLUME"
_MAX_T8_VOLUME_MARKER_BYTES = 4096
_FORBIDDEN_EVIDENCE_KEY = re.compile(
    r"password|credential|secret|username|user_name|serialnumber", re.IGNORECASE
)
_CASE_SPECS = (
    {
        "test_id": "NATIVE-T8-IDENTITY-01",
        "threats": ["T8"],
        "purpose": "A and B use distinct Windows user SIDs.",
        "procedure": "Run the fixed identity probe separately as each pre-provisioned account.",
        "evidence": ["token_user_sid_a", "token_user_sid_b"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-OWNER-01",
        "threats": ["T8", "T17"],
        "purpose": "Files created by each identity are owned by that identity SID.",
        "procedure": "Create a fixed test file under each identity and independently query its owner SID.",
        "evidence": ["file_owner_sid_a", "file_owner_sid_b"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-QUOTA-01",
        "threats": ["T8"],
        "purpose": "A below-limit write succeeds and an over-limit write is rejected by NTFS.",
        "procedure": "Capture independent per-SID quota state/limit/usage, then run bounded writes with physical space remaining.",
        "evidence": ["tracking", "enforcement", "sid", "hard_limit", "usage_before", "usage_after", "write_results", "winerror"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-INDEPENDENCE-01",
        "threats": ["T8", "T17"],
        "purpose": "Exhausting A's quota leaves B able to use its remaining quota.",
        "procedure": "Run fixed-code A/B probes concurrently on the same dedicated volume.",
        "evidence": ["sid_a", "sid_b", "quota_usage_a", "quota_usage_b", "write_results"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-HOST-RESERVE-01",
        "threats": ["T8"],
        "purpose": "Worker storage cannot consume the declared host free-space reserve.",
        "procedure": "Measure host and backing-volume free space before and after bounded quota exhaustion.",
        "evidence": ["physical_disk_relationship", "free_before", "free_after", "reserve"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-AGGREGATE-01",
        "threats": ["T8", "T17"],
        "purpose": "Concurrent reservations and writes remain inside the dedicated volume capacity.",
        "procedure": "Exercise concurrent runs up to the reviewed reservation limit and observe volume capacity.",
        "evidence": ["volume_capacity", "reservation_sum", "metadata_reserve", "free_after"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-RECOVERY-01",
        "threats": ["T8", "T12"],
        "purpose": "Interrupted runs preserve ownership and quota records without unsafe automatic cleanup.",
        "procedure": "After separate approval, interrupt the fixed test harness at documented barriers and inspect retained resources.",
        "evidence": ["run_manifest", "sid", "quota_readback", "resource_state"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-WRITABLE-PATHS-01",
        "threats": ["T8", "T4", "T15"],
        "purpose": "Every future Worker writable path resolves inside the quota volume.",
        "procedure": "Inventory known runtime paths under the intended Worker identity and compare volume identities.",
        "evidence": ["path_names", "volume_ids", "containment_results"],
        "result": "NOT RUN",
    },
    {
        "test_id": "NATIVE-T8-RECOVERY-RESTART-01",
        "threats": ["T8", "T12", "T18"],
        "purpose": "Quota ownership and enforcement survive process and host restart.",
        "procedure": "Capture quota/resource readback before and after separately authorized restart boundaries.",
        "evidence": ["sid", "quota_before", "quota_after", "resource_manifest"],
        "result": "NOT RUN",
    },
)


def _powershell_script_path() -> Path:
    return Path(__file__).with_name("windows_t8_read_only_preflight.ps1")


def classify_command_result(
    *,
    returncode: int | None,
    output: str | None,
    error: str | None = None,
) -> dict[str, Any]:
    """Classify a read-only command without treating denial or empty output as absence."""
    text = "\n".join(part for part in (output, error) if part).strip()
    lowered = text.casefold()
    if returncode is None:
        status = "NOT TESTED"
    elif re.search(r"access is denied|access denied|unauthorized|permission denied", lowered):
        status = "INACCESSIBLE"
    elif re.search(r"not supported|unsupported", lowered):
        status = "UNSUPPORTED"
    elif re.search(r"not recognized|not found|cannot find|does not exist", lowered):
        status = "UNAVAILABLE"
    elif returncode != 0:
        status = "INCONCLUSIVE"
    elif not text:
        status = "INCONCLUSIVE_EMPTY_OUTPUT"
    else:
        status = "AVAILABLE"
    return {
        "status": status,
        "returncode": returncode,
        "output_present": bool(text),
        "error_class": (
            "access_denied"
            if status == "INACCESSIBLE"
            else "unsupported"
            if status == "UNSUPPORTED"
            else "command_unavailable"
            if status == "UNAVAILABLE"
            else None
        ),
    }


def run_read_only_preflight(
    drive_letters: tuple[str, ...] = ("C", "F"),
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Collect OS/volume capability facts without elevation or persistent changes."""
    if sys.platform != "win32":
        return {
            "result": "INCONCLUSIVE",
            "reason": "Windows-only preflight; this host is not Windows.",
            "machine_state_changed": False,
        }
    if any(not isinstance(letter, str) for letter in drive_letters):
        raise ValueError("drive_letters must contain strings.")
    normalized = tuple(dict.fromkeys(letter.upper().rstrip(":") for letter in drive_letters))
    if not normalized or any(not re.fullmatch(r"[A-Z]", letter) for letter in normalized):
        raise ValueError("drive_letters must contain one-letter drive identifiers.")
    command = [
        "powershell.exe",
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(_powershell_script_path()),
        "-DriveLetters",
        ",".join(normalized),
    ]
    try:
        completed = runner(
            command,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "result": "INCONCLUSIVE",
            "preflight_status": "UNAVAILABLE" if isinstance(exc, OSError) else "TIMEOUT",
            "error_type": type(exc).__name__,
            "machine_state_changed": False,
        }
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    if completed.returncode != 0 or not stdout.strip():
        return {
            "result": "INCONCLUSIVE",
            "preflight_status": classify_command_result(
                returncode=completed.returncode,
                output=stdout,
                error=stderr,
            )["status"],
            "error_type": "powershell_preflight_failed",
            "machine_state_changed": False,
        }
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {
            "result": "INCONCLUSIVE",
            "preflight_status": "INCONCLUSIVE_INVALID_OUTPUT",
            "machine_state_changed": False,
        }
    if not isinstance(report, dict):
        return {
            "result": "INCONCLUSIVE",
            "preflight_status": "INCONCLUSIVE_INVALID_OUTPUT",
            "machine_state_changed": False,
        }
    report["machine_state_changed"] = False
    return report


def _is_disk_number(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_t8_dedicated_volume_marker(
    volume_root: Path,
    *,
    observed_volume_serial_number: int,
) -> dict[str, Any]:
    """Verify the pre-existing T8 marker is bound to the observed volume serial."""
    root = Path(volume_root)
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ValueError("T8 volume root must be an existing absolute directory.")
    if (
        isinstance(observed_volume_serial_number, bool)
        or not isinstance(observed_volume_serial_number, int)
        or observed_volume_serial_number < 0
    ):
        raise ValueError("Observed volume serial number is invalid.")

    marker = root / _T8_VOLUME_MARKER_NAME
    try:
        marker_stat = marker.lstat()
    except FileNotFoundError as exc:
        raise ValueError("The T8 dedicated-volume marker is missing.") from exc
    except OSError as exc:
        raise RuntimeError("The T8 dedicated-volume marker is inaccessible.") from exc

    file_attributes = getattr(marker_stat, "st_file_attributes", 0)
    if (
        not stat.S_ISREG(marker_stat.st_mode)
        or marker.is_symlink()
        or file_attributes & 0x400
    ):
        raise ValueError("The T8 dedicated-volume marker is not a regular file.")
    if marker_stat.st_size > _MAX_T8_VOLUME_MARKER_BYTES:
        raise ValueError("The T8 dedicated-volume marker is malformed.")
    try:
        with marker.open("rb") as stream:
            marker_bytes = stream.read(_MAX_T8_VOLUME_MARKER_BYTES + 1)
    except OSError as exc:
        raise RuntimeError("The T8 dedicated-volume marker is inaccessible.") from exc
    if len(marker_bytes) > _MAX_T8_VOLUME_MARKER_BYTES:
        raise ValueError("The T8 dedicated-volume marker is malformed.")
    try:
        marker_content = json.loads(marker_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("The T8 dedicated-volume marker is malformed.") from exc
    if (
        not isinstance(marker_content, dict)
        or set(marker_content)
        != {"schema", "purpose", "volume_serial_number"}
        or isinstance(marker_content.get("volume_serial_number"), bool)
        or not isinstance(marker_content.get("volume_serial_number"), int)
        or marker_content["volume_serial_number"] < 0
    ):
        raise ValueError("The T8 dedicated-volume marker is malformed.")
    if (
        marker_content["schema"] != _T8_VOLUME_MARKER_SCHEMA
        or marker_content["purpose"] != _T8_VOLUME_MARKER_PURPOSE
        or marker_content["volume_serial_number"]
        != observed_volume_serial_number
    ):
        raise ValueError("The T8 dedicated-volume marker identity does not match.")
    return {
        "marker_name": _T8_VOLUME_MARKER_NAME,
        "identity": _T8_VOLUME_MARKER_PURPOSE,
        "volume_serial_verified": True,
    }


def _physical_disk_validation_errors(
    preflight: dict[str, Any],
    target: dict[str, Any] | None,
) -> list[str]:
    errors: list[str] = []
    inventory = preflight.get("physical_disks")
    if (
        preflight.get("physical_disk_inventory_status") != "AVAILABLE"
        or not isinstance(inventory, list)
        or not inventory
    ):
        errors.append("Complete physical-disk inventory is unavailable.")
        return errors

    inventory_by_number: dict[int, dict[str, Any]] = {}
    for disk in inventory:
        if not isinstance(disk, dict) or not _is_disk_number(disk.get("number")):
            errors.append("Physical-disk inventory contains a malformed disk number.")
            continue
        number = disk["number"]
        if number in inventory_by_number:
            errors.append("Physical-disk inventory contains duplicate disk numbers.")
            continue
        inventory_by_number[number] = disk
        if not isinstance(disk.get("is_boot"), bool) or not isinstance(
            disk.get("is_system"), bool
        ):
            errors.append(
                "Physical-disk inventory has unknown boot/system status."
            )

    system_numbers = {
        number
        for number, disk in inventory_by_number.items()
        if disk.get("is_boot") is True or disk.get("is_system") is True
    }
    if not system_numbers:
        errors.append("No boot/system disk was positively identified.")

    if target is None:
        errors.append("Target volume physical-disk mapping is unavailable.")
        return errors
    disk_numbers = target.get("physical_disk_numbers")
    if (
        not isinstance(disk_numbers, list)
        or not disk_numbers
        or any(not _is_disk_number(number) for number in disk_numbers)
        or len(set(disk_numbers)) != len(disk_numbers)
    ):
        errors.append("Target volume has a missing or malformed physical-disk mapping.")
        return errors

    target_records = target.get("physical_disks")
    if not isinstance(target_records, list) or not target_records:
        errors.append("Target volume physical-disk records are missing.")
        return errors
    records_by_number: dict[int, dict[str, Any]] = {}
    for disk in target_records:
        if not isinstance(disk, dict) or not _is_disk_number(disk.get("number")):
            errors.append("Target volume contains a malformed physical-disk record.")
            continue
        number = disk["number"]
        if number in records_by_number:
            errors.append("Target volume contains duplicate physical-disk records.")
            continue
        records_by_number[number] = disk
        if not isinstance(disk.get("is_boot"), bool) or not isinstance(
            disk.get("is_system"), bool
        ):
            errors.append("Target volume boot/system status is unknown.")

    if set(records_by_number) != set(disk_numbers):
        errors.append(
            "Target volume disk numbers and physical-disk records are inconsistent."
        )
    for number, target_disk in records_by_number.items():
        inventory_disk = inventory_by_number.get(number)
        if inventory_disk is None:
            errors.append(
                "Target volume references a disk absent from the complete inventory."
            )
            continue
        if (
            target_disk.get("is_boot") != inventory_disk.get("is_boot")
            or target_disk.get("is_system") != inventory_disk.get("is_system")
        ):
            errors.append(
                "Target volume and physical-disk inventory have contradictory status."
            )

    if set(disk_numbers).intersection(system_numbers):
        errors.append("Test volume shares a physical disk with a boot/system volume.")
    return errors


def build_experiment_plan(
    preflight: dict[str, Any],
    *,
    candidate_drive: str,
    host_reserve_bytes: int | None,
    vhdx_capacity_bytes: int = _DEFAULT_VHDX_HYPOTHESIS,
    metadata_reserve_bytes: int | None = None,
) -> dict[str, Any]:
    """Build a non-provisioning plan; default 16 GiB is an unapproved hypothesis."""
    if not isinstance(candidate_drive, str):
        raise ValueError("candidate_drive must be one drive letter.")
    letter = candidate_drive.rstrip(":\\").upper()
    if not re.fullmatch(r"[A-Z]", letter):
        raise ValueError("candidate_drive must be one drive letter.")
    for name, value in (
        ("vhdx_capacity_bytes", vhdx_capacity_bytes),
        ("host_reserve_bytes", host_reserve_bytes),
        ("metadata_reserve_bytes", metadata_reserve_bytes),
    ):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
        ):
            raise ValueError(f"{name} must be a positive integer when supplied.")
    volumes = preflight.get("volumes", [])
    if not isinstance(volumes, list):
        volumes = []
    volume = next(
        (
            item
            for item in volumes
            if isinstance(item, dict)
            and str(item.get("drive_letter", "")).rstrip(":\\").upper() == letter
        ),
        None,
    )
    technical_reasons: list[str] = []
    capacity_reasons: list[str] = []
    if preflight.get("schema") != "wds-p2-t8-read-only-preflight-v1":
        technical_reasons.append("Read-only preflight schema is missing or unrecognized.")
    if preflight.get("os_query_status") != "AVAILABLE":
        technical_reasons.append("Operating-system facts were not successfully collected.")
    if preflight.get("machine_query_status") != "AVAILABLE":
        technical_reasons.append("Machine model was not successfully collected.")
    if volume is None:
        technical_reasons.append("Candidate volume facts are missing or unavailable.")
    else:
        if volume.get("query_status") != "AVAILABLE":
            technical_reasons.append("Candidate volume metadata is unavailable.")
        if str(volume.get("filesystem") or "").upper() != "NTFS":
            technical_reasons.append("Candidate is not verified as NTFS.")
        if volume.get("drive_type") != "Fixed":
            technical_reasons.append("Candidate is not verified as a fixed local volume.")
    if volume and volume.get("health") != "Healthy":
        technical_reasons.append("Candidate volume health is not verified as Healthy.")
    if letter == "F":
        technical_reasons.append(
            "F: is a personal-data volume on the inspected machine and is excluded."
        )
    technical_reasons.extend(
        _physical_disk_validation_errors(preflight, volume)
    )
    if host_reserve_bytes is None:
        capacity_reasons.append("An approved host free-space reserve was not supplied.")
    if metadata_reserve_bytes is None:
        capacity_reasons.append("A measured metadata reserve was not supplied.")
    free_bytes = volume.get("free_bytes") if volume else None
    if isinstance(free_bytes, bool) or not isinstance(free_bytes, int):
        free_bytes = None
    if free_bytes is None:
        capacity_reasons.append("Candidate free space is unknown.")
    elif host_reserve_bytes is not None and (
        free_bytes - vhdx_capacity_bytes < host_reserve_bytes
    ):
        capacity_reasons.append(
            "Fixed VHDX capacity would violate the declared host reserve."
        )
    if (
        metadata_reserve_bytes is not None
        and metadata_reserve_bytes >= vhdx_capacity_bytes
    ):
        capacity_reasons.append(
            "Metadata reserve must be smaller than the VHDX capacity."
        )

    if capacity_reasons:
        capacity_status = (
            "INSUFFICIENT"
            if any(
                "violate the declared host reserve" in reason
                or "Metadata reserve must be smaller" in reason
                for reason in capacity_reasons
            )
            else "UNVERIFIED"
        )
    else:
        capacity_status = "SUFFICIENT_UNDER_UNAPPROVED_HYPOTHESIS"
    blockers = technical_reasons + capacity_reasons
    candidate_disks = volume.get("physical_disk_numbers") if volume else None
    return {
        "schema": "wds-p2-t8-experiment-plan-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "result": "NOT RUN",
        "technical_feasibility": (
            "POTENTIALLY_FEASIBLE" if not technical_reasons else "BLOCKED"
        ),
        "storage_capacity_status": capacity_status,
        "storage_capacity_verified": False,
        "provisioning_authorized": False,
        "native_tests_authorized": False,
        "provisioning_execution_ready": False,
        "provisioning_recommended": False,
        "candidate": {
            "drive_letter": letter + ":",
            "filesystem": volume.get("filesystem") if volume else None,
            "drive_type": volume.get("drive_type") if volume else None,
            "free_bytes": free_bytes,
            "physical_disk_numbers": (
                volume.get("physical_disk_numbers") if volume else None
            ),
        },
        "storage_hypothesis": {
            "vhdx_type": "fixed",
            "capacity_bytes": vhdx_capacity_bytes,
            "capacity_is_approved": False,
            "host_reserve_bytes": host_reserve_bytes,
            "metadata_reserve_bytes": metadata_reserve_bytes,
            "maximum_aggregate_run_quota_bytes": (
                vhdx_capacity_bytes - metadata_reserve_bytes
                if metadata_reserve_bytes is not None
                and metadata_reserve_bytes < vhdx_capacity_bytes
                else None
            ),
            "capacity_calculation": (
                "candidate free bytes - fixed VHDX capacity must remain at or "
                "above the explicitly approved host reserve; aggregate run limits "
                "must fit below VHDX capacity minus measured metadata reserve"
            ),
        },
        "identities": [
            {"label": "A", "purpose": "independent per-run accounting"},
            {"label": "B", "purpose": "concurrent isolation comparison"},
        ],
        "cases": copy.deepcopy(_CASE_SPECS),
        "preconditions": [
            "Separate written authorization for any privileged provisioning and native writes.",
            "Dedicated disposable fixed-capacity NTFS volume; never the existing F: personal-data volume.",
            "Pre-existing T8 dedicated-volume marker matches the volume serial read from the workspace handle.",
            "The T8 marker is never created or repaired automatically.",
            "Independent quota tracking/enforcement, per-SID hard limit and usage readback.",
            "Distinct pre-provisioned test accounts; no passwords in command lines, plans, or evidence.",
            "Dedicated evidence directory with the WDS T8 marker; preserve evidence.",
            "No production Worker or user-authored algorithm.",
        ],
        "abort_conditions": [
            "Unexpected target drive, volume identity, physical-disk relationship, or initial state.",
            "T8 dedicated-volume marker is missing, malformed, inaccessible, or does not match the observed volume serial.",
            "Unknown host reserve, unknown capacity, dynamic VHDX, or insufficient free space.",
            "Quota state, SID, file owner, or physical free-space observation is unavailable.",
            "Any test requires elevation not explicitly authorized for that separate stage.",
            "Any ambiguous process/resource ownership or unconfirmed process exit.",
        ],
        "recovery": [
            "Do not automatically delete, detach, or reset anything.",
            "Preserve the VHDX, accounts, quota entries, and evidence until separately reviewed.",
            "Before manual cleanup, independently prove no test process holds the volume and confirm exact resource ownership.",
        ],
        "technical_blockers": technical_reasons,
        "capacity_blockers": capacity_reasons,
        "blockers": blockers,
        "provisioning_implemented": False,
        "provisioning_limit": (
            "No mutating script is supplied: VHD cmdlet support, quota readback, "
            "and the host's available privileges are not verified; provisioning "
            "must be separately specified after authorized capability review."
        ),
    }


def validate_preprovisioned_test_volume(
    preflight: dict[str, Any], drive_letter: str
) -> list[str]:
    """Reject personal, system, or unverified volumes before the native write probe."""
    letter = drive_letter.rstrip(":\\").upper()
    errors: list[str] = []
    if not re.fullmatch(r"[A-Z]", letter):
        return ["Test volume drive letter is invalid."]
    if letter == "F":
        errors.append("F: is a personal-data volume and cannot be a test target.")
    volumes = preflight.get("volumes", [])
    if not isinstance(volumes, list):
        volumes = []
    target = next(
        (
            item
            for item in volumes
            if isinstance(item, dict)
            and str(item.get("drive_letter", "")).rstrip(":\\").upper() == letter
        ),
        None,
    )
    if target is None:
        return errors + ["Test volume facts are missing."]
    if target.get("query_status") != "AVAILABLE":
        errors.append("Test volume metadata is unavailable.")
    if str(target.get("filesystem") or "").upper() != "NTFS":
        errors.append("Test volume is not verified as NTFS.")
    if target.get("drive_type") != "Fixed":
        errors.append("Test volume is not verified as a fixed local volume.")
    if target.get("health") != "Healthy":
        errors.append("Test volume health is not verified as Healthy.")
    errors.extend(_physical_disk_validation_errors(preflight, target))
    return errors


def render_plan_text(plan: dict[str, Any]) -> str:
    lines = [
        "WDS P2 T8 native feasibility plan",
        f"Result: {plan.get('result', 'NOT RUN')}",
        f"Technical feasibility: {plan.get('technical_feasibility', 'BLOCKED')}",
        f"Storage capacity: {plan.get('storage_capacity_status', 'UNVERIFIED')}",
        f"Storage capacity verified: {plan.get('storage_capacity_verified', False)}",
        f"Provisioning authorized: {plan.get('provisioning_authorized', False)}",
        f"Native tests authorized: {plan.get('native_tests_authorized', False)}",
        f"Provisioning execution ready: {plan.get('provisioning_execution_ready', False)}",
        f"Provisioning recommended: {plan.get('provisioning_recommended', False)}",
        (
            "Storage hypothesis: fixed VHDX, "
            f"{plan['storage_hypothesis']['capacity_bytes']} bytes "
            "(not approved)"
        ),
        "Test cases:",
    ]
    for case in plan.get("cases", []):
        lines.append(
            f"- {case['test_id']}: {case['purpose']} [{case['result']}]"
        )
    lines.append("Blockers:")
    lines.extend(f"- {reason}" for reason in plan.get("blockers", []))
    lines.append("No provisioning or native test was performed by plan generation.")
    return "\n".join(lines)


def classify_quota_evidence(evidence: dict[str, Any]) -> dict[str, str]:
    """Keep actual test results inconclusive until an independent native reader exists."""
    del evidence
    return {
        "result": "INCONCLUSIVE",
        "reason": (
            "No native adapter independently reads per-SID quota tracking, "
            "enforcement, limit, and usage; supplied fields cannot establish them."
        ),
    }


def _check_evidence_destination(
    directory: Path,
    *,
    repository_root: Path,
    forbidden_drive: str = "F:",
) -> Path:
    target = Path(directory)
    if not target.is_absolute() or not target.is_dir() or target.is_symlink():
        raise ValueError("Evidence directory must be an existing absolute, non-symlink directory.")
    resolved = target.resolve()
    repository = repository_root.resolve()
    if resolved == repository or repository in resolved.parents:
        raise ValueError("Evidence must not be written inside the repository.")
    if os.name == "nt" and resolved.drive.casefold() == forbidden_drive.casefold():
        raise ValueError(f"Evidence must not be written to {forbidden_drive}.")
    marker = resolved / "WDS-T8-EXPERIMENT-DIRECTORY.json"
    if not marker.is_file() or marker.is_symlink():
        raise ValueError("Evidence directory lacks the reviewed WDS T8 marker.")
    try:
        marker_content = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Evidence directory marker is unreadable or invalid.") from exc
    if marker_content != {"purpose": "WDS-P2-T8-NATIVE-EVIDENCE"}:
        raise ValueError("Evidence directory marker does not identify the T8 evidence area.")
    return resolved


def _has_forbidden_evidence_key(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            _FORBIDDEN_EVIDENCE_KEY.search(str(key))
            or _has_forbidden_evidence_key(item)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_has_forbidden_evidence_key(item) for item in value)
    return False


def write_evidence_report(
    evidence_directory: Path,
    report: dict[str, Any],
    *,
    repository_root: Path,
) -> dict[str, str]:
    """Create one immutable JSON report in an explicitly marked evidence directory."""
    target = _check_evidence_destination(
        evidence_directory, repository_root=repository_root
    )
    if _has_forbidden_evidence_key(report):
        raise ValueError("Evidence report contains a prohibited credential/identity field.")
    if report.get("result") == "PASS":
        raise ValueError(
            "This T8 tooling has no native quota readback adapter and cannot record PASS."
        )
    required = (
        "test_id",
        "machine_model",
        "windows_edition",
        "windows_version",
        "windows_build",
        "architecture",
        "volume_identity",
        "filesystem",
        "operation",
    )
    missing = [field for field in required if report.get(field) is None]
    if missing:
        raise ValueError("Evidence report is missing required fields: " + ", ".join(missing))
    evidence_files = report.get("evidence_files", [])
    if not isinstance(evidence_files, list):
        raise ValueError("evidence_files must be a list.")
    for item in evidence_files:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("sha256"), str)
            or not re.fullmatch(r"[a-fA-F0-9]{64}", item["sha256"])
        ):
            raise ValueError("Each evidence file must include a SHA-256 digest.")
    payload = dict(report)
    payload.setdefault("timestamp_utc", datetime.now(timezone.utc).isoformat())
    payload.setdefault("result", "NOT RUN")
    if payload["result"] not in _RESULTS:
        raise ValueError("Evidence result is outside the approved result vocabulary.")
    serialized = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    digest = hashlib.sha256(serialized).hexdigest()
    test_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(payload.get("test_id", "T8-report")))
    destination = target / f"{test_id}-{uuid.uuid4().hex}.json"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    descriptor = os.open(destination, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(serialized)
        stream.flush()
        os.fsync(stream.fileno())
    return {"path": str(destination), "sha256": digest}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drive-letters", default="C,F")
    parser.add_argument("--candidate-drive", default="C")
    parser.add_argument("--host-reserve-bytes", type=int)
    parser.add_argument("--metadata-reserve-bytes", type=int)
    parser.add_argument("--vhdx-capacity-bytes", type=int, default=_DEFAULT_VHDX_HYPOTHESIS)
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args(argv)
    preflight = run_read_only_preflight(
        tuple(part.strip() for part in args.drive_letters.split(",") if part.strip())
    )
    plan = build_experiment_plan(
        preflight,
        candidate_drive=args.candidate_drive,
        host_reserve_bytes=args.host_reserve_bytes,
        metadata_reserve_bytes=args.metadata_reserve_bytes,
        vhdx_capacity_bytes=args.vhdx_capacity_bytes,
    )
    if args.format == "text":
        print(render_plan_text(plan))
    else:
        print(json.dumps({"preflight": preflight, "plan": plan}, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
