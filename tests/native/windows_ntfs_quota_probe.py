"""Opt-in fixed-code probe for a pre-provisioned NTFS hard-quota fixture.

This helper never creates accounts, changes quota policy, changes ACLs, or
cleans up evidence. Run it only as a separately authorized native experiment.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.util
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any


_OPT_IN = "WDS_RUN_WINDOWS_NTFS_QUOTA_PROBE"
_CHUNK_BYTES = 64 * 1024
_MINIMUM_VOLUME_RESERVE_BYTES = 64 * 1024 * 1024
_MAX_PROBE_WRITE_BYTES = 256 * 1024 * 1024
_SID_PATTERN = re.compile(r"S-1-(?:\d+-)*\d+\Z", re.IGNORECASE)


def _load_experiment_helpers():
    helper_path = Path(__file__).with_name("windows_t8_experiment.py")
    spec = importlib.util.spec_from_file_location(
        "windows_t8_experiment", helper_path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("The T8 experiment helper could not be loaded.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _result_vocabulary(classification: str) -> str:
    if classification == "OVERFLOW_NOT_REJECTED":
        return "FAIL"
    if classification.startswith("ABORTED_"):
        return "ABORTED"
    return "INCONCLUSIVE"


def _positive_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def validate_probe_inputs(
    workspace: Path,
    *,
    quota_limit_bytes: int,
    within_quota_bytes: int,
    overflow_bytes: int,
    expected_owner_sid: str,
) -> Path:
    """Validate a pre-existing, dedicated test workspace and quota scenario."""
    root = Path(workspace)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("workspace must be an existing absolute directory.")
    if root.is_symlink():
        raise ValueError("workspace must not be a symbolic link.")
    if root.drive.casefold() == "f:":
        raise ValueError("F: is a personal-data volume and cannot be a quota test target.")

    limit = _positive_integer(quota_limit_bytes, "quota_limit_bytes")
    within = _positive_integer(within_quota_bytes, "within_quota_bytes")
    overflow = _positive_integer(overflow_bytes, "overflow_bytes")
    if within >= limit or within + overflow <= limit:
        raise ValueError(
            "The write must fit below quota, and the overflow attempt must cross it."
        )
    if within + overflow > _MAX_PROBE_WRITE_BYTES:
        raise ValueError("The combined probe write must not exceed 256 MiB.")
    if (
        not isinstance(expected_owner_sid, str)
        or len(expected_owner_sid) > 184
        or not _SID_PATTERN.fullmatch(expected_owner_sid)
    ):
        raise ValueError("expected_owner_sid must be a valid SID string.")
    return root


def classify_limit_error(error_code: int | None) -> str:
    """Classify the reported Win32 error without inferring its quota owner."""
    if error_code == 112:
        return "disk_full"
    if error_code == 1816:
        return "generic_quota_error"
    if error_code == 1295:
        return "storage_quota_exceeded"
    return "unrecognized_or_inconclusive"


def classify_probe_outcome(
    *,
    within_quota_written: int,
    within_quota_requested: int,
    overflow_written: int,
    overflow_requested: int,
    overflow_error_code: int | None,
    physical_free_after: int | None,
    minimum_free_required: int,
    file_owner_matches: bool | None,
) -> str:
    """Classify a write outcome without asserting hard-quota enforcement."""
    if within_quota_written != within_quota_requested:
        return "INCONCLUSIVE_WITHIN_QUOTA_WRITE"
    if (
        physical_free_after is None
        or isinstance(physical_free_after, bool)
        or not isinstance(physical_free_after, int)
        or physical_free_after < 0
    ):
        return "INCONCLUSIVE_VOLUME_FREE_SPACE_UNKNOWN"
    if physical_free_after < minimum_free_required:
        return "ABORTED_VOLUME_FREE_SPACE_RESERVE"
    if not isinstance(file_owner_matches, bool):
        return "INCONCLUSIVE_OWNER_UNVERIFIED"
    if not file_owner_matches:
        return "INCONCLUSIVE_OWNER_MISMATCH"
    if overflow_written >= overflow_requested and overflow_requested > 0:
        return "OVERFLOW_NOT_REJECTED"
    if overflow_error_code is None:
        return "INCONCLUSIVE_MISSING_WINERROR"

    error_class = classify_limit_error(overflow_error_code)
    if error_class == "disk_full":
        return "DISK_FULL_NOT_QUOTA_PROOF"
    if error_class == "generic_quota_error":
        return "INCONCLUSIVE_GENERIC_QUOTA_ERROR"
    if error_class == "storage_quota_exceeded":
        return "QUOTA_EXCEEDED_CONFIGURATION_UNVERIFIED"
    return "INCONCLUSIVE_UNRECOGNIZED_ERROR"


def _current_process_user_sid() -> str:
    if sys.platform != "win32":
        raise RuntimeError("The native quota probe requires Windows.")

    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    get_current_process = kernel32.GetCurrentProcess
    get_current_process.argtypes = ()
    get_current_process.restype = wintypes.HANDLE
    open_process_token = kernel32.OpenProcessToken
    open_process_token.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    open_process_token.restype = wintypes.BOOL
    get_token_information = advapi32.GetTokenInformation
    get_token_information.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    get_token_information.restype = wintypes.BOOL
    convert_sid = advapi32.ConvertSidToStringSidW
    convert_sid.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    convert_sid.restype = wintypes.BOOL
    local_free = kernel32.LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not open_process_token(
        get_current_process(), 0x0008, ctypes.byref(token)
    ):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken failed.")
    try:
        needed = wintypes.DWORD()
        get_token_information(token, 1, None, 0, ctypes.byref(needed))
        if needed.value <= 0 or needed.value > 65536:
            raise RuntimeError("TokenUser returned an invalid buffer size.")
        buffer = ctypes.create_string_buffer(needed.value)
        if not get_token_information(
            token, 1, buffer, len(buffer), ctypes.byref(needed)
        ):
            raise OSError(ctypes.get_last_error(), "TokenUser query failed.")

        sid = ctypes.c_void_p.from_buffer(buffer).value
        if not sid:
            raise RuntimeError("TokenUser did not contain a SID.")
        text = wintypes.LPWSTR()
        if not convert_sid(sid, ctypes.byref(text)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW failed.")
        try:
            return str(text.value)
        finally:
            if local_free(ctypes.cast(text, ctypes.c_void_p)):
                raise OSError(ctypes.get_last_error(), "LocalFree failed.")
    finally:
        if not close_handle(token):
            raise OSError(ctypes.get_last_error(), "CloseHandle failed.")


def _current_process_is_elevated() -> bool:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    get_current_process = kernel32.GetCurrentProcess
    get_current_process.argtypes = ()
    get_current_process.restype = wintypes.HANDLE
    open_process_token = kernel32.OpenProcessToken
    open_process_token.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    open_process_token.restype = wintypes.BOOL
    get_token_information = advapi32.GetTokenInformation
    get_token_information.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    get_token_information.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not open_process_token(
        get_current_process(), 0x0008, ctypes.byref(token)
    ):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken failed.")
    try:
        elevated = wintypes.DWORD()
        needed = wintypes.DWORD()
        if not get_token_information(
            token,
            20,
            ctypes.byref(elevated),
            ctypes.sizeof(elevated),
            ctypes.byref(needed),
        ):
            raise OSError(ctypes.get_last_error(), "TokenElevation query failed.")
        return elevated.value != 0
    finally:
        if not close_handle(token):
            raise OSError(ctypes.get_last_error(), "CloseHandle failed.")


def _write_exact(stream: Any, byte_count: int) -> int:
    written = 0
    try:
        while written < byte_count:
            size = min(_CHUNK_BYTES, byte_count - written)
            data = os.urandom(size)
            count = stream.write(data)
            if count is None or count <= 0 or count > size:
                raise OSError("The probe stream returned an invalid write count.")
            written += count
    except OSError as exc:
        exc.bytes_written = written
        raise
    return written


def _write_and_flush(stream: Any, byte_count: int) -> tuple[int, OSError | None]:
    written = 0
    try:
        written = _write_exact(stream, byte_count)
        os.fsync(stream.fileno())
    except OSError as exc:
        written = getattr(exc, "bytes_written", written)
        return written, exc
    return written, None


def _volume_space(path: Path) -> tuple[int, int, int]:
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_disk_free_space = kernel32.GetDiskFreeSpaceExW
    get_disk_free_space.argtypes = (
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong),
    )
    get_disk_free_space.restype = wintypes.BOOL
    available_to_caller = ctypes.c_ulonglong()
    volume_capacity = ctypes.c_ulonglong()
    physical_free = ctypes.c_ulonglong()
    if not get_disk_free_space(
        str(path),
        ctypes.byref(available_to_caller),
        ctypes.byref(volume_capacity),
        ctypes.byref(physical_free),
    ):
        raise OSError(ctypes.get_last_error(), "GetDiskFreeSpaceExW failed.")
    return available_to_caller.value, volume_capacity.value, physical_free.value


def run_probe(
    workspace: Path,
    *,
    quota_limit_bytes: int,
    within_quota_bytes: int,
    overflow_bytes: int,
    expected_owner_sid: str,
    evidence_directory: Path | None = None,
) -> dict[str, Any]:
    """Write a disposable file and record whether NTFS rejects quota overflow."""
    from wds_optimizer.algorithm_api.sandbox.windows_quota_probe import (
        inspect_created_file_owner_sid,
        inspect_volume_quota_capability,
    )
    from wds_optimizer.algorithm_api.sandbox.windows_acl import (
        inspect_trusted_windows_path,
    )
    from wds_optimizer.algorithm_api.sandbox.errors import SandboxError

    root = validate_probe_inputs(
        workspace,
        quota_limit_bytes=quota_limit_bytes,
        within_quota_bytes=within_quota_bytes,
        overflow_bytes=overflow_bytes,
        expected_owner_sid=expected_owner_sid,
    )
    if os.environ.get(_OPT_IN) != "1":
        raise RuntimeError(f"Set {_OPT_IN}=1 to run the native write probe.")
    if evidence_directory is None:
        raise RuntimeError(
            "An explicitly marked evidence directory is required before native writes."
        )
    if sys.platform != "win32":
        raise RuntimeError("The native quota probe requires Windows.")
    if _current_process_is_elevated():
        raise RuntimeError("Run the native quota probe without elevation.")
    experiment = _load_experiment_helpers()
    evidence_root = experiment._check_evidence_destination(
        evidence_directory,
        repository_root=Path(__file__).resolve().parents[2],
    )
    preflight = experiment.run_read_only_preflight(
        tuple(dict.fromkeys(("C", root.drive.rstrip(":\\").upper())))
    )
    os_facts = preflight.get("operating_system")
    machine_facts = preflight.get("machine")
    if not isinstance(os_facts, dict) or not isinstance(machine_facts, dict):
        raise RuntimeError(
            "Read-only OS/machine preflight is incomplete; no quota probe was started."
        )
    volume_errors = experiment.validate_preprovisioned_test_volume(
        preflight, root.drive.rstrip(":\\")
    )
    if volume_errors:
        raise RuntimeError(
            "The workspace volume failed read-only preflight: "
            + "; ".join(volume_errors)
        )
    path_snapshot = inspect_trusted_windows_path(str(root), expected_directory=True)
    volume = inspect_volume_quota_capability(root)
    if volume.filesystem.casefold() != "ntfs" or not volume.supports_quotas:
        raise RuntimeError("The probe requires a local NTFS volume with quota support.")
    dedicated_volume_identity = experiment.validate_t8_dedicated_volume_marker(
        Path(volume.volume_root),
        observed_volume_serial_number=path_snapshot.volume_serial_number,
    )
    workspace_entries = list(root.iterdir())
    if root.resolve() == Path(volume.volume_root).resolve():
        marker_path = Path(volume.volume_root) / dedicated_volume_identity["marker_name"]
        workspace_entries = [entry for entry in workspace_entries if entry != marker_path]
    if workspace_entries:
        raise RuntimeError("The disposable quota workspace must be empty.")

    required_free = within_quota_bytes + overflow_bytes + _MINIMUM_VOLUME_RESERVE_BYTES
    available_before, volume_capacity, physical_free_before = _volume_space(root)
    if physical_free_before < required_free:
        raise RuntimeError(
            "The test volume does not have enough physical free space to distinguish "
            "a per-user quota from volume exhaustion."
        )

    user_sid = _current_process_user_sid()
    if user_sid.casefold() != expected_owner_sid.casefold():
        raise RuntimeError("The process token user SID does not match the expected run SID.")

    base_evidence = {
        "test_id": "NATIVE-T8-QUOTA-01",
        "machine_model": machine_facts.get("model") or "UNKNOWN",
        "windows_edition": os_facts.get("edition") or "UNKNOWN",
        "windows_version": os_facts.get("version") or "UNKNOWN",
        "windows_build": os_facts.get("build") or "UNKNOWN",
        "architecture": os_facts.get("architecture") or "UNKNOWN",
        "volume_identity": (
            f"{volume.volume_root}|serial:{path_snapshot.volume_serial_number}"
        ),
        "dedicated_volume_marker": dedicated_volume_identity["marker_name"],
        "dedicated_volume_identity": dedicated_volume_identity["identity"],
        "dedicated_volume_serial_verified": (
            dedicated_volume_identity["volume_serial_verified"]
        ),
        "physical_disk_numbers": next(
            (
                item.get("physical_disk_numbers")
                for item in preflight.get("volumes", [])
                if isinstance(item, dict)
                and str(item.get("drive_letter", "")).rstrip(":\\").upper()
                == root.drive.rstrip(":\\").upper()
            ),
            None,
        ),
        "filesystem": volume.filesystem,
        "operation": "bounded fixed-code file writes and quota-overflow attempt",
        "expected_run_sid": expected_owner_sid,
        "token_user_sid": user_sid,
        "requested_quota_limit_bytes": quota_limit_bytes,
        "quota_configuration_source": "caller_supplied_only",
        "quota_configuration_independently_queried": False,
        "quota_configuration_verified_for_result": False,
        "quota_readback_status": "NOT AVAILABLE",
        "quota_tracking_state": "UNKNOWN",
        "quota_enforcement_state": "UNKNOWN",
        "observed_quota_limit_bytes": None,
        "observed_quota_usage_before_bytes": None,
        "observed_quota_usage_after_bytes": None,
        "preflight_elevation_state": preflight.get("elevation_state", "UNKNOWN"),
        "physical_free_bytes_before": physical_free_before,
        "physical_free_bytes_after": None,
        "evidence_files": [],
    }
    initial_evidence_ref = experiment.write_evidence_report(
        evidence_root,
        {**base_evidence, "result": "NOT RUN", "phase": "before_native_write"},
        repository_root=Path(__file__).resolve().parents[2],
    )

    evidence_path = root / ("wds-t8-quota-" + uuid.uuid4().hex + ".bin")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    within_written = 0
    within_error: OSError | None = None
    overflow_written = 0
    overflow_error: OSError | None = None
    operation_error: OSError | None = None
    descriptor: int | None = None
    try:
        descriptor = os.open(evidence_path, flags, 0o600)
    except OSError as exc:
        operation_error = exc
        within_error = exc
    if descriptor is not None:
        try:
            with os.fdopen(descriptor, "wb", buffering=0) as stream:
                within_written, within_error = _write_and_flush(
                    stream, within_quota_bytes
                )
                if within_error is None:
                    overflow_written, overflow_error = _write_and_flush(
                        stream, overflow_bytes
                    )
        except OSError as exc:
            operation_error = exc
            if within_written < within_quota_bytes and within_error is None:
                within_error = exc
            elif overflow_error is None:
                overflow_error = exc

    physical_free_after: int | None
    space_after_error: OSError | None = None
    try:
        _, _, physical_free_after = _volume_space(root)
    except OSError as exc:
        physical_free_after = None
        space_after_error = exc
    file_owner_sid: str | None = None
    owner_error: SandboxError | OSError | None = None
    if evidence_path.exists():
        try:
            file_owner_sid = inspect_created_file_owner_sid(evidence_path)
        except (OSError, SandboxError) as exc:
            owner_error = exc
    overflow_winerror = (
        getattr(overflow_error, "winerror", None) if overflow_error else None
    )
    within_winerror = getattr(within_error, "winerror", None) if within_error else None
    classification = classify_probe_outcome(
        within_quota_written=within_written,
        within_quota_requested=within_quota_bytes,
        overflow_written=overflow_written,
        overflow_requested=overflow_bytes,
        overflow_error_code=overflow_winerror,
        physical_free_after=physical_free_after,
        minimum_free_required=_MINIMUM_VOLUME_RESERVE_BYTES,
        file_owner_matches=(
            file_owner_sid.casefold() == expected_owner_sid.casefold()
            if file_owner_sid is not None
            else None
        ),
    )
    result = _result_vocabulary(classification)
    try:
        evidence_hash = (
            _sha256_file(evidence_path) if evidence_path.exists() else None
        )
        evidence_files = (
            [{"name": evidence_path.name, "sha256": evidence_hash}]
            if evidence_hash
            else []
        )
        evidence_hash_status = "AVAILABLE" if evidence_hash else "NOT CREATED"
    except OSError as exc:
        evidence_files = []
        evidence_hash_status = "UNAVAILABLE"
        evidence_hash_error = str(exc)
    report = {
        **base_evidence,
        "claim_scope": (
            "A single identity was tested. The quota entry was not independently "
            "queried; this result cannot PASS hard-quota enforcement. Concurrent "
            "runs, aggregate capacity, and recovery are not verified."
        ),
        "result": result,
        "classification": classification,
        "process_id": os.getpid(),
        "volume_root": volume.volume_root,
        "file_volume_quotas_capability": volume.supports_quotas,
        "volume_capacity_bytes": volume_capacity,
        "physical_free_bytes_after": physical_free_after,
        "free_bytes_available_to_caller_before": available_before,
        "required_volume_free_bytes": required_free,
        "created_file_owner_sid": file_owner_sid,
        "owner_query_error": str(owner_error) if owner_error else None,
        "volume_space_after_error": (
            str(space_after_error) if space_after_error else None
        ),
        "operation_error_type": (
            type(operation_error).__name__ if operation_error else None
        ),
        "operation_error_winerror": (
            getattr(operation_error, "winerror", None) if operation_error else None
        ),
        "within_quota_requested_bytes": within_quota_bytes,
        "within_quota_written_bytes": within_written,
        "overflow_requested_bytes": overflow_bytes,
        "overflow_written_bytes": overflow_written,
        "within_write_winerror": within_winerror,
        "within_write_errno": getattr(within_error, "errno", None),
        "within_write_error_message": str(within_error) if within_error else None,
        "within_write_exception_type": (
            type(within_error).__name__ if within_error else None
        ),
        "overflow_winerror": overflow_winerror,
        "overflow_errno": getattr(overflow_error, "errno", None),
        "overflow_error_message": (
            str(overflow_error) if overflow_error else None
        ),
        "overflow_classification": classify_limit_error(overflow_winerror),
        "overflow_exception_type": (
            type(overflow_error).__name__ if overflow_error else None
        ),
        "evidence_file": str(evidence_path),
        "evidence_file_hash_status": evidence_hash_status,
        "evidence_files": evidence_files,
        "evidence_cleanup": "not_performed",
        "quota_configuration_changed": False,
        "accounts_changed": False,
        "acl_changed": False,
    }
    if evidence_hash_status == "UNAVAILABLE":
        report["evidence_file_hash_error"] = evidence_hash_error
    final_evidence_ref = experiment.write_evidence_report(
        evidence_root,
        report,
        repository_root=Path(__file__).resolve().parents[2],
    )
    report["evidence_report"] = final_evidence_ref
    report["initial_evidence_report"] = initial_evidence_ref
    return report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--quota-limit-bytes", type=int, required=True)
    parser.add_argument("--within-quota-bytes", type=int, required=True)
    parser.add_argument("--overflow-bytes", type=int, required=True)
    parser.add_argument("--expected-owner-sid", required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    from wds_optimizer.algorithm_api.sandbox.errors import SandboxError

    try:
        report = run_probe(
            args.workspace,
            quota_limit_bytes=args.quota_limit_bytes,
            within_quota_bytes=args.within_quota_bytes,
            overflow_bytes=args.overflow_bytes,
            expected_owner_sid=args.expected_owner_sid,
            evidence_directory=args.evidence_dir,
        )
    except (OSError, RuntimeError, ValueError, SandboxError) as exc:
        print(json.dumps({"result": "ABORTED", "error": str(exc)}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
