"""Bounded JSON-file persistence for plugin consent records.

This backend provides durable, atomic, serialized updates. It does NOT prove
that the selected directory is inaccessible to a restricted Worker or to
another process running as the same interactive user. It must not be enabled
for production consent until the separate Host-only ACL gate is verified.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from wds_optimizer.algorithm_api.plugin_consent import (
    ConsentError,
    ConsentKey,
    PersistentConsentRecord,
)
from wds_optimizer.algorithm_api.plugin_snapshot import (
    PluginSourceError,
    SnapshotLease,
    _is_reparse_point,
)


LEDGER_FORMAT_VERSION = 1
MAX_CONSENT_LEDGER_BYTES = 1024 * 1024
MAX_CONSENT_RECORDS = 4096
LOCK_TIMEOUT_SECONDS = 15.0
_LEDGER_NAME = "plugin-consent.json"
_LOCK_NAME = "plugin-consent.lock"
_RECORD_FIELDS = frozenset(
    {"sha256", "policy_version", "decision", "created_at_utc"}
)

_THREAD_LOCKS: dict[str, threading.RLock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock_for(path: Path) -> threading.RLock:
    identity = os.path.normcase(str(path))
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(identity)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[identity] = lock
        return lock


class ConsentLedgerError(ConsentError):
    """Raised when the persistent consent ledger is invalid or unavailable."""


def _validate_root(root: str | os.PathLike[str]) -> Path:
    try:
        candidate = Path(root)
    except (TypeError, ValueError, OSError) as exc:
        raise ConsentLedgerError("Consent ledger root path is invalid.") from exc
    if not candidate.is_absolute():
        raise ConsentLedgerError("Consent ledger root must be absolute.")
    absolute = Path(os.path.abspath(candidate))
    for component in reversed((absolute, *absolute.parents)):
        try:
            info = component.lstat()
        except OSError as exc:
            raise ConsentLedgerError(
                "Consent ledger root contains an inaccessible path component."
            ) from exc
        if stat.S_ISLNK(info.st_mode) or _is_reparse_point(info):
            raise ConsentLedgerError(
                "Consent ledger root must not contain links or reparse points."
            )
    info = absolute.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ConsentLedgerError("Consent ledger root must be an existing directory.")
    return absolute


def _validate_regular_file(path: Path, *, allow_missing: bool) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        if allow_missing:
            return False
        raise ConsentLedgerError(f"Required consent ledger file is missing: {path.name}.")
    except OSError as exc:
        raise ConsentLedgerError("Consent ledger file cannot be inspected.") from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse_point(info)
    ):
        raise ConsentLedgerError("Consent ledger artifacts must be regular files.")
    return True


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ConsentLedgerError("Consent ledger contains a duplicate JSON key.")
        result[key] = value
    return result


def _parse_timestamp(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ConsentLedgerError("Consent record timestamp must be a non-empty string.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ConsentLedgerError("Consent record timestamp is invalid.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ConsentLedgerError("Consent record timestamp must be UTC.")
    if parsed.isoformat() != value:
        raise ConsentLedgerError("Consent record timestamp is not canonical ISO-8601.")
    return value


def _decode_ledger(data: bytes) -> dict[ConsentKey, PersistentConsentRecord]:
    try:
        document = json.loads(
            data.decode("utf-8", errors="strict"),
            object_pairs_hook=_reject_duplicate_pairs,
        )
    except ConsentLedgerError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ConsentLedgerError("Consent ledger is not valid UTF-8 JSON.") from exc

    if not isinstance(document, dict) or set(document) != {"format_version", "records"}:
        raise ConsentLedgerError("Consent ledger has an unknown or invalid schema.")
    version = document["format_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConsentLedgerError("Consent ledger format version must be an integer.")
    if version != LEDGER_FORMAT_VERSION:
        raise ConsentLedgerError("Consent ledger format version is unsupported.")
    raw_records = document["records"]
    if not isinstance(raw_records, list) or len(raw_records) > MAX_CONSENT_RECORDS:
        raise ConsentLedgerError("Consent ledger record collection is invalid or oversized.")

    records: dict[ConsentKey, PersistentConsentRecord] = {}
    for raw in raw_records:
        if not isinstance(raw, dict) or set(raw) != _RECORD_FIELDS:
            raise ConsentLedgerError("Consent record has an unknown or invalid schema.")
        try:
            key = ConsentKey(raw["sha256"], raw["policy_version"])
        except (ConsentError, TypeError) as exc:
            raise ConsentLedgerError("Consent record key is invalid.") from exc
        if raw["decision"] != "always_accept_version":
            raise ConsentLedgerError("Consent record decision is unsupported.")
        timestamp = _parse_timestamp(raw["created_at_utc"])
        if key in records:
            raise ConsentLedgerError("Consent ledger contains duplicate consent keys.")
        records[key] = PersistentConsentRecord(
            key=key,
            created_at_utc=timestamp,
            decision="always_accept_version",
        )
    return records


def _encode_ledger(
    records: dict[ConsentKey, PersistentConsentRecord],
) -> bytes:
    if len(records) > MAX_CONSENT_RECORDS:
        raise ConsentLedgerError("Consent ledger record limit has been reached.")
    entries = []
    for key in sorted(records):
        record = records[key]
        entries.append(
            {
                "created_at_utc": _parse_timestamp(record.created_at_utc),
                "decision": "always_accept_version",
                "policy_version": key.policy_version,
                "sha256": key.sha256,
            }
        )
    document = {"format_version": LEDGER_FORMAT_VERSION, "records": entries}
    data = (
        json.dumps(
            document,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")
    if len(data) > MAX_CONSENT_LEDGER_BYTES:
        raise ConsentLedgerError("Serialized consent ledger exceeds its size limit.")
    return data


class JsonFileConsentLedger:
    """A bounded JSON ledger with cross-process serialized atomic updates.

    The caller must choose a Host-owned directory and independently establish
    its access-control boundary. This class does not set or verify Windows ACLs.
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = _validate_root(root)
        self.path = self.root / _LEDGER_NAME
        self.lock_path = self.root / _LOCK_NAME
        self._thread_lock = _thread_lock_for(self.lock_path)

    def _ensure_lock_file(self) -> None:
        if _validate_regular_file(self.lock_path, allow_missing=True):
            return
        fd = None
        try:
            fd = os.open(
                self.lock_path,
                os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0),
                0o600,
            )
            os.write(fd, b"\x00")
            os.fsync(fd)
        except FileExistsError:
            pass
        except OSError as exc:
            raise ConsentLedgerError("Consent ledger lock file cannot be created.") from exc
        finally:
            if fd is not None:
                os.close(fd)
        _validate_regular_file(self.lock_path, allow_missing=False)

    def _acquire_lock(self) -> SnapshotLease:
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            self._ensure_lock_file()
            try:
                return SnapshotLease.acquire(self.lock_path, exclusive=True)
            except (BlockingIOError, PluginSourceError) as exc:
                # A concurrent creator may have published the lock-file name
                # before its initial byte is fully written. Retry that narrow
                # initialization race; persistent invalidity still fails closed.
                if time.monotonic() >= deadline:
                    raise ConsentLedgerError(
                        "Timed out waiting for a valid consent ledger lock."
                    ) from exc
                time.sleep(0.025)
            except OSError as exc:
                raise ConsentLedgerError("Consent ledger lock cannot be acquired.") from exc

    def _read_records(self) -> dict[ConsentKey, PersistentConsentRecord]:
        if not _validate_regular_file(self.path, allow_missing=True):
            return {}
        try:
            if self.path.lstat().st_size > MAX_CONSENT_LEDGER_BYTES:
                raise ConsentLedgerError("Consent ledger exceeds its size limit.")
            with open(self.path, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(opened.st_mode)
                    or _is_reparse_point(opened)
                    or opened.st_size > MAX_CONSENT_LEDGER_BYTES
                ):
                    raise ConsentLedgerError("Consent ledger is not a bounded regular file.")
                data = stream.read(MAX_CONSENT_LEDGER_BYTES + 1)
                after = os.fstat(stream.fileno())
            if len(data) > MAX_CONSENT_LEDGER_BYTES:
                raise ConsentLedgerError("Consent ledger exceeds its size limit.")
            identity_before = (
                opened.st_dev, opened.st_ino, opened.st_size,
                opened.st_mtime_ns, opened.st_ctime_ns,
            )
            identity_after = (
                after.st_dev, after.st_ino, after.st_size,
                after.st_mtime_ns, after.st_ctime_ns,
            )
            if identity_before != identity_after or len(data) != after.st_size:
                raise ConsentLedgerError("Consent ledger changed while being read.")
            return _decode_ledger(data)
        except ConsentLedgerError:
            raise
        except OSError as exc:
            raise ConsentLedgerError("Consent ledger cannot be read.") from exc

    def _write_records(
        self, records: dict[ConsentKey, PersistentConsentRecord]
    ) -> None:
        data = _encode_ledger(records)
        temp_path = self.root / f".plugin-consent-{secrets.token_hex(16)}.tmp"
        fd = None
        try:
            fd = os.open(
                temp_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
            view = memoryview(data)
            offset = 0
            while offset < len(view):
                written = os.write(fd, view[offset:])
                if written <= 0:
                    raise ConsentLedgerError("Consent ledger write made no forward progress.")
                offset += written
            os.fsync(fd)
            os.close(fd)
            fd = None
            # Same-directory replacement is atomic on the supported local filesystems.
            os.replace(temp_path, self.path)
            if os.name != "nt":
                directory_fd = os.open(self.root, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        except ConsentLedgerError:
            raise
        except OSError as exc:
            raise ConsentLedgerError("Consent ledger could not be committed atomically.") from exc
        finally:
            if fd is not None:
                os.close(fd)
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                # A leftover uniquely named temp file is never interpreted as consent.
                pass

    def contains(self, key: ConsentKey) -> bool:
        if not isinstance(key, ConsentKey):
            raise TypeError("key must be a ConsentKey.")
        with self._thread_lock, self._acquire_lock():
            return key in self._read_records()

    def accept(self, key: ConsentKey) -> None:
        if not isinstance(key, ConsentKey):
            raise TypeError("key must be a ConsentKey.")
        with self._acquire_lock():
            records = self._read_records()
            if key not in records:
                records[key] = PersistentConsentRecord.create(key)
                self._write_records(records)

    def revoke(self, key: ConsentKey) -> bool:
        if not isinstance(key, ConsentKey):
            raise TypeError("key must be a ConsentKey.")
        with self._acquire_lock():
            records = self._read_records()
            if records.pop(key, None) is None:
                return False
            self._write_records(records)
            return True

    def revoke_all(self) -> int:
        with self._acquire_lock():
            records = self._read_records()
            count = len(records)
            if count:
                self._write_records({})
            return count

    def records(self) -> tuple[PersistentConsentRecord, ...]:
        with self._acquire_lock():
            records = self._read_records()
            return tuple(records[key] for key in sorted(records))
