"""Read-only preflight and evidence helpers for the T8 native feasibility suite.

This module does not provision Windows resources. Native write probes are
separate, opt-in operations and require a separately authorized fixture.
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import hashlib
import json
import ntpath
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple, Protocol


_RESULTS = {"PASS", "FAIL", "INCONCLUSIVE", "ABORTED", "NOT RUN", "NOT APPLICABLE"}
_DEFAULT_VHDX_HYPOTHESIS = 16 * 1024**3
_T8_VOLUME_MARKER_NAME = "WDS-T8-DEDICATED-VOLUME.json"
_T8_VOLUME_MARKER_SCHEMA = "wds-p2-t8-dedicated-volume-v1"
_T8_VOLUME_MARKER_PURPOSE = "WDS-P2-T8-DEDICATED-TEST-VOLUME"
_MAX_T8_VOLUME_MARKER_BYTES = 4096
_FILE_TYPE_DISK = 1
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_FILE_ATTRIBUTE_DEVICE = 0x40
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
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


class _T8MarkerHandleInfo(NamedTuple):
    file_type: int
    file_attributes: int
    volume_serial_number: int
    file_index: int
    file_size: int
    final_path: str


class _T8MarkerHandleApi(Protocol):
    def open_marker(self, path: str) -> Any: ...

    def inspect_marker_handle(self, handle: Any) -> _T8MarkerHandleInfo: ...

    def read_marker_handle(self, handle: Any, maximum_bytes: int) -> bytes: ...

    def close_handle(self, handle: Any) -> None: ...


class _CtypesT8MarkerHandleApi:
    """Open, inspect, read, and close the T8 marker using one Windows handle."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Native T8 marker verification requires Windows.")
        from ctypes import wintypes

        try:
            self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise RuntimeError("Windows marker APIs are unavailable.") from exc

        class _FileTime(ctypes.Structure):
            _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

        class _ByHandleFileInformation(ctypes.Structure):
            _fields_ = [
                ("attributes", wintypes.DWORD),
                ("creation_time", _FileTime),
                ("last_access_time", _FileTime),
                ("last_write_time", _FileTime),
                ("volume_serial_number", wintypes.DWORD),
                ("file_size_high", wintypes.DWORD),
                ("file_size_low", wintypes.DWORD),
                ("number_of_links", wintypes.DWORD),
                ("file_index_high", wintypes.DWORD),
                ("file_index_low", wintypes.DWORD),
            ]

        self._file_info_type = _ByHandleFileInformation
        self._create_file = self._kernel.CreateFileW
        self._create_file.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        self._create_file.restype = wintypes.HANDLE
        self._get_file_info = self._kernel.GetFileInformationByHandle
        self._get_file_info.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_ByHandleFileInformation),
        )
        self._get_file_info.restype = wintypes.BOOL
        self._get_file_type = self._kernel.GetFileType
        self._get_file_type.argtypes = (wintypes.HANDLE,)
        self._get_file_type.restype = wintypes.DWORD
        self._get_final_path = self._kernel.GetFinalPathNameByHandleW
        self._get_final_path.argtypes = (
            wintypes.HANDLE,
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        )
        self._get_final_path.restype = wintypes.DWORD
        self._read_file = self._kernel.ReadFile
        self._read_file.argtypes = (
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        )
        self._read_file.restype = wintypes.BOOL
        self._close = self._kernel.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL

    @staticmethod
    def _last_error(operation: str) -> OSError:
        error_code = ctypes.get_last_error()
        return OSError(error_code, f"{operation} failed with Win32 error {error_code}.")

    def open_marker(self, path: str) -> Any:
        from ctypes import wintypes

        handle = self._create_file(
            path,
            0x80000000,
            0x00000001,
            None,
            3,
            0x00200000 | 0x02000000,
            None,
        )
        handle_value = (
            handle if isinstance(handle, int) else getattr(handle, "value", None)
        )
        if handle_value is None or handle_value == _INVALID_HANDLE_VALUE:
            raise self._last_error("CreateFileW(T8 marker)")
        return wintypes.HANDLE(handle_value)

    def inspect_marker_handle(self, handle: Any) -> _T8MarkerHandleInfo:
        info = self._file_info_type()
        if not self._get_file_info(handle, ctypes.byref(info)):
            raise self._last_error("GetFileInformationByHandle(T8 marker)")
        file_type = int(self._get_file_type(handle))
        if file_type == 0:
            raise self._last_error("GetFileType(T8 marker)")
        final_buffer = ctypes.create_unicode_buffer(32768)
        final_length = self._get_final_path(
            handle, final_buffer, len(final_buffer), 0
        )
        if not final_length or final_length >= len(final_buffer):
            raise self._last_error("GetFinalPathNameByHandleW(T8 marker)")
        return _T8MarkerHandleInfo(
            file_type=file_type,
            file_attributes=int(info.attributes),
            volume_serial_number=int(info.volume_serial_number),
            file_index=(int(info.file_index_high) << 32)
            | int(info.file_index_low),
            file_size=(int(info.file_size_high) << 32)
            | int(info.file_size_low),
            final_path=final_buffer.value,
        )

    def read_marker_handle(self, handle: Any, maximum_bytes: int) -> bytes:
        from ctypes import wintypes

        content = bytearray()
        while len(content) <= maximum_bytes:
            requested = min(1024, maximum_bytes + 1 - len(content))
            buffer = ctypes.create_string_buffer(requested)
            bytes_read = wintypes.DWORD()
            if not self._read_file(
                handle,
                buffer,
                requested,
                ctypes.byref(bytes_read),
                None,
            ):
                raise self._last_error("ReadFile(T8 marker)")
            if bytes_read.value == 0:
                break
            if bytes_read.value > requested:
                raise RuntimeError("ReadFile returned an invalid marker byte count.")
            content.extend(buffer.raw[: bytes_read.value])
        return bytes(content)

    def close_handle(self, handle: Any) -> None:
        if not self._close(handle):
            raise self._last_error("CloseHandle(T8 marker)")


def _normalize_windows_final_path(path: str) -> str:
    normalized = path.replace("/", "\\")
    if normalized.startswith("\\\\?\\UNC\\"):
        normalized = "\\\\" + normalized[8:]
    elif normalized.startswith("\\\\?\\"):
        normalized = normalized[4:]
    elif normalized.startswith("\\??\\"):
        normalized = normalized[4:]
    return ntpath.normcase(ntpath.normpath(normalized))


def validate_t8_dedicated_volume_marker(
    volume_root: Path,
    *,
    observed_volume_serial_number: int,
    _api: _T8MarkerHandleApi | None = None,
) -> dict[str, Any]:
    """Verify marker metadata and bytes through one no-reparse Windows handle."""
    root = Path(volume_root)
    if not root.is_absolute():
        raise ValueError("T8 volume root must be an absolute path.")
    if (
        isinstance(observed_volume_serial_number, bool)
        or not isinstance(observed_volume_serial_number, int)
        or observed_volume_serial_number < 0
    ):
        raise ValueError("Observed volume serial number is invalid.")

    marker = root / _T8_VOLUME_MARKER_NAME
    api = _api if _api is not None else _CtypesT8MarkerHandleApi()
    handle = api.open_marker(str(marker))
    try:
        info = api.inspect_marker_handle(handle)
        if not isinstance(info, _T8MarkerHandleInfo):
            raise RuntimeError("Windows returned invalid T8 marker handle metadata.")
        if info.file_type != _FILE_TYPE_DISK:
            raise ValueError("The T8 marker handle is not a disk file.")
        if info.file_attributes & (
            _FILE_ATTRIBUTE_DIRECTORY
            | _FILE_ATTRIBUTE_DEVICE
            | _FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("The T8 marker handle is not a regular file.")
        if (
            isinstance(info.volume_serial_number, bool)
            or not isinstance(info.volume_serial_number, int)
            or info.volume_serial_number != observed_volume_serial_number
        ):
            raise ValueError("The T8 marker handle volume serial does not match.")
        if (
            isinstance(info.file_index, bool)
            or not isinstance(info.file_index, int)
            or info.file_index < 0
            or isinstance(info.file_size, bool)
            or not isinstance(info.file_size, int)
            or info.file_size < 0
            or info.file_size > _MAX_T8_VOLUME_MARKER_BYTES
        ):
            raise ValueError("The T8 dedicated-volume marker is malformed.")
        if (
            not isinstance(info.final_path, str)
            or _normalize_windows_final_path(info.final_path)
            != _normalize_windows_final_path(str(marker))
        ):
            raise ValueError(
                "The T8 marker handle final path does not match its location."
            )

        marker_bytes = api.read_marker_handle(
            handle, _MAX_T8_VOLUME_MARKER_BYTES
        )
        if not isinstance(marker_bytes, bytes):
            raise RuntimeError("Windows returned invalid T8 marker bytes.")
        if (
            len(marker_bytes) > _MAX_T8_VOLUME_MARKER_BYTES
            or len(marker_bytes) != info.file_size
        ):
            raise ValueError("The T8 dedicated-volume marker is malformed.")
    finally:
        api.close_handle(handle)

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
