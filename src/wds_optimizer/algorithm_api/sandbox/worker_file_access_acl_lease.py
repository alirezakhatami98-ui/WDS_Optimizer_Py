"""Fail-closed ownership and rollback coordinator for temporary Worker ACLs.

This module deliberately contains no Win32 calls. The injected backend contract
requires a persistent, validated native handle and must apply/query the DACL on
that same handle. The concrete Windows opener/mutator is a separate layer.
"""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, Sequence

from .errors import SandboxSetupError
from .worker_file_access_acl_policy import (
    WorkerFileAclAcePlan,
    build_worker_file_acl_ace_plan,
)


SE_DACL_PROTECTED = 0x1000
ACL_REVISION = 2
ACL_HEADER_SIZE = 8
ACE_HEADER_SIZE = 4
ACCESS_ALLOWED_ACE_TYPE = 0
MAX_ACL_SIZE = 0xFFFF
MAX_ACE_COUNT = 128


class WorkerAclLeaseError(SandboxSetupError):
    """A temporary Worker ACL could not be safely acquired or restored."""


class WorkerAclLeaseState(str, Enum):
    NEW = "new"
    APPLYING = "applying"
    APPLIED = "applied"
    RESTORING = "restoring"
    RESTORED = "restored"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class WorkerAclTarget:
    path: str
    role: str
    expected_directory: bool

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path or "\\x00" in self.path:
            raise ValueError("target path must be a non-empty path without NUL.")
        if self.role not in {"runtime", "workspace"}:
            raise ValueError("only runtime and workspace ACL targets are supported.")
        if type(self.expected_directory) is not bool:
            raise TypeError("expected_directory must be bool.")


@dataclass(frozen=True, slots=True)
class WorkerAclObjectIdentity:
    final_path: str
    volume_serial_number: int
    file_id: int
    is_directory: bool
    link_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.final_path, str) or not self.final_path:
            raise ValueError("final_path must be non-empty.")
        limits = {
            "volume_serial_number": 0xFFFFFFFF,
            "file_id": 0xFFFFFFFFFFFFFFFF,
            "link_count": 0xFFFFFFFF,
        }
        for name, maximum in limits.items():
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError(f"{name} is outside its native unsigned range.")
        if self.link_count == 0:
            raise ValueError("link_count must be positive.")
        if type(self.is_directory) is not bool:
            raise TypeError("is_directory must be bool.")
        if not self.is_directory and self.link_count != 1:
            raise ValueError("file ACL targets must have exactly one hard link.")


@dataclass(frozen=True, slots=True)
class WorkerRawDaclSnapshot:
    """Exact bounded DACL bytes and the descriptor metadata relevant to restore."""

    owner_sid: str
    descriptor_control: int
    dacl_bytes: bytes
    dacl_defaulted: bool = False
    dacl_present: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.owner_sid, str) or not self.owner_sid:
            raise ValueError("owner_sid must be non-empty.")
        if type(self.descriptor_control) is not int or not 0 <= self.descriptor_control <= 0xFFFF:
            raise ValueError("descriptor_control must be an unsigned 16-bit integer.")
        if not isinstance(self.dacl_bytes, bytes):
            raise TypeError("dacl_bytes must be bytes.")
        if type(self.dacl_defaulted) is not bool or type(self.dacl_present) is not bool:
            raise TypeError("DACL state flags must be bool.")
        if not self.dacl_present or self.dacl_defaulted:
            raise ValueError("absent, NULL, or defaulted DACLs are not leaseable.")
        _validate_acl(self.dacl_bytes)

    @property
    def dacl_protected(self) -> bool:
        return bool(self.descriptor_control & SE_DACL_PROTECTED)

    @property
    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(self.owner_sid.encode("ascii", "strict"))
        digest.update(struct.pack("<H", self.descriptor_control))
        digest.update(bytes((self.dacl_defaulted, self.dacl_present)))
        digest.update(self.dacl_bytes)
        return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class WorkerAclLeaseEntry:
    target: WorkerAclTarget
    identity: WorkerAclObjectIdentity
    handle: object
    original: WorkerRawDaclSnapshot
    applied: WorkerRawDaclSnapshot


@dataclass(frozen=True, slots=True)
class WorkerAclRecoveryRecord:
    appcontainer_sid: str
    entries: tuple[WorkerAclLeaseEntry, ...]
    state: WorkerAclLeaseState
    reason: str | None = None


class WorkerAclLeaseBackend(Protocol):
    """Backend operations must use the same persistent handle for every call."""

    def open_validated_target(
        self, target: WorkerAclTarget
    ) -> tuple[object, WorkerAclObjectIdentity]: ...

    def read_raw_dacl(self, handle: object) -> WorkerRawDaclSnapshot: ...

    def write_raw_dacl(
        self, handle: object, dacl_bytes: bytes, *, protected: bool
    ) -> None: ...

    def close_handle(self, handle: object) -> None: ...


def _sid_to_bytes(value: str) -> bytes:
    parts = value.split("-") if isinstance(value, str) else []
    if len(parts) < 5 or parts[:3] != ["S", "1", "15"] or parts[3] != "2":
        raise WorkerAclLeaseError("ACE trustee is not a canonical AppContainer SID.")
    try:
        revision = int(parts[1])
        authority = int(parts[2])
        sub_authorities = [int(item) for item in parts[3:]]
        if any(str(number) != raw for number, raw in zip(sub_authorities, parts[3:])):
            raise ValueError("non-canonical SID component")
    except (TypeError, ValueError) as exc:
        raise WorkerAclLeaseError("ACE trustee SID is malformed.") from exc
    if (
        revision != 1
        or authority < 0
        or authority > 0xFFFFFFFFFFFF
        or not 1 <= len(sub_authorities) <= 15
        or any(item < 0 or item > 0xFFFFFFFF for item in sub_authorities)
    ):
        raise WorkerAclLeaseError("ACE trustee SID is outside supported bounds.")
    return (
        bytes((revision, len(sub_authorities)))
        + authority.to_bytes(6, "big")
        + b"".join(struct.pack("<I", item) for item in sub_authorities)
    )


def _validate_acl(value: bytes) -> tuple[int, int, int]:
    if not isinstance(value, bytes) or len(value) < ACL_HEADER_SIZE:
        raise WorkerAclLeaseError("Raw DACL is truncated.")
    revision, _sbz1, acl_size, ace_count, _sbz2 = struct.unpack_from("<BBHHH", value)
    if revision not in {ACL_REVISION, 4}:
        raise WorkerAclLeaseError("Raw DACL uses an unsupported ACL revision.")
    if acl_size != len(value) or acl_size > MAX_ACL_SIZE or ace_count > MAX_ACE_COUNT:
        raise WorkerAclLeaseError("Raw DACL size or ACE count is outside supported bounds.")
    offset = ACL_HEADER_SIZE
    for index in range(ace_count):
        if offset + ACE_HEADER_SIZE > len(value):
            raise WorkerAclLeaseError(f"Raw DACL ACE {index} header is truncated.")
        _kind, _flags, ace_size = struct.unpack_from("<BBH", value, offset)
        if ace_size < ACE_HEADER_SIZE or ace_size % 4 or offset + ace_size > len(value):
            raise WorkerAclLeaseError(f"Raw DACL ACE {index} has invalid bounds.")
        offset += ace_size
    if offset != len(value):
        raise WorkerAclLeaseError("Raw DACL contains unaccounted bytes or free ACL space.")
    return revision, ace_count, offset


def _snapshot_mismatch_details(
    expected: WorkerRawDaclSnapshot,
    observed: WorkerRawDaclSnapshot,
) -> str:
    """Describe exact read-back differences without weakening equality checks."""
    details: list[str] = []
    if expected.owner_sid != observed.owner_sid:
        details.append("owner SID differs")
    if expected.descriptor_control != observed.descriptor_control:
        details.append(
            f"descriptor_control expected=0x{expected.descriptor_control:04X} "
            f"observed=0x{observed.descriptor_control:04X}"
        )
    if expected.dacl_present != observed.dacl_present:
        details.append("DACL_PRESENT differs")
    if expected.dacl_defaulted != observed.dacl_defaulted:
        details.append("DACL_DEFAULTED differs")
    left = expected.dacl_bytes
    right = observed.dacl_bytes
    if left != right:
        first = next(
            (index for index, pair in enumerate(zip(left, right)) if pair[0] != pair[1]),
            min(len(left), len(right)),
        )
        start = max(0, first - 8)
        end = first + 16
        details.append(
            f"DACL bytes expected_len={len(left)} observed_len={len(right)} "
            f"first_difference={first} "
            f"expected_window={left[start:end].hex()} "
            f"observed_window={right[start:end].hex()} "
            f"expected_sha256={hashlib.sha256(left).hexdigest()} "
            f"observed_sha256={hashlib.sha256(right).hexdigest()}"
        )
        def ace_layout(value: bytes) -> str:
            _revision, count, _end = _validate_acl(value)
            entries: list[str] = []
            offset = ACL_HEADER_SIZE
            for _ in range(count):
                kind, flags, size = struct.unpack_from("<BBH", value, offset)
                entries.append(f"{kind:02X}/{flags:02X}/{size}")
                offset += size
            return "[" + ",".join(entries) + "]"
        details.append(
            f"ACE layout expected={ace_layout(left)} observed={ace_layout(right)}"
        )
    return "; ".join(details) if details else "fingerprints differ for an unclassified reason"


def append_worker_acl_aces(
    original_dacl: bytes,
    plan: Sequence[WorkerFileAclAcePlan],
) -> bytes:
    """Append exact allow ACEs while preserving all existing ACE bytes and order."""
    revision, ace_count, _ = _validate_acl(original_dacl)
    items = tuple(plan)
    if len(items) != 3 or any(not isinstance(item, WorkerFileAclAcePlan) for item in items):
        raise WorkerAclLeaseError("Each Worker ACL target requires exactly three reviewed ACEs.")
    if ace_count + len(items) > MAX_ACE_COUNT:
        raise WorkerAclLeaseError("Resulting DACL exceeds the supported ACE count.")
    sids = {item.trustee_sid for item in items}
    if len(sids) != 1:
        raise WorkerAclLeaseError("ACE plan must use exactly one trustee SID.")
    sid = next(iter(sids))
    if (
        items != build_worker_file_acl_ace_plan("runtime", sid)
        and items != build_worker_file_acl_ace_plan("workspace", sid)
    ):
        raise WorkerAclLeaseError("ACE plan does not exactly match a reviewed runtime/workspace policy.")
    appended = bytearray()
    for item in items:
        sid = _sid_to_bytes(item.trustee_sid)
        ace_size = ACE_HEADER_SIZE + 4 + len(sid)
        if ace_size % 4:
            raise WorkerAclLeaseError("Encoded ACE is not DWORD aligned.")
        appended.extend(struct.pack("<BBHI", ACCESS_ALLOWED_ACE_TYPE, item.ace_flags, ace_size, item.access_mask))
        appended.extend(sid)

    # Windows canonical DACL ordering places explicit ACEs before inherited
    # ACEs. Appending explicit Worker ACEs after inherited ACEs causes
    # SetSecurityInfo to reorder the ACL, making an exact read-back differ.
    # Preserve every existing ACE byte and its relative order, but insert the
    # new explicit allow ACEs immediately before the inherited suffix.
    insertion_offset = len(original_dacl)
    offset = ACL_HEADER_SIZE
    inherited_seen = False
    for index in range(ace_count):
        _kind, ace_flags, ace_size = struct.unpack_from("<BBH", original_dacl, offset)
        is_inherited = bool(ace_flags & 0x10)  # INHERITED_ACE
        if is_inherited:
            if not inherited_seen:
                insertion_offset = offset
                inherited_seen = True
        elif inherited_seen:
            raise WorkerAclLeaseError(
                "Raw DACL is non-canonical: an explicit ACE follows an inherited ACE."
            )
        offset += ace_size

    new_size = len(original_dacl) + len(appended)
    if new_size > MAX_ACL_SIZE:
        raise WorkerAclLeaseError("Resulting DACL exceeds the Windows ACL size limit.")
    header = bytearray(original_dacl[:ACL_HEADER_SIZE])
    struct.pack_into("<H", header, 2, new_size)
    struct.pack_into("<H", header, 4, ace_count + len(items))
    return (
        bytes(header)
        + original_dacl[ACL_HEADER_SIZE:insertion_offset]
        + bytes(appended)
        + original_dacl[insertion_offset:]
    )


class WorkerFileAccessAclLease:
    """Owns temporary ACL changes until verified restoration or quarantine."""

    def __init__(
        self,
        backend: WorkerAclLeaseBackend,
        *,
        appcontainer_sid: str,
        targets: Sequence[tuple[WorkerAclTarget, Sequence[WorkerFileAclAcePlan]]],
    ) -> None:
        if backend is None:
            raise TypeError("backend is required.")
        if not isinstance(appcontainer_sid, str) or not appcontainer_sid.startswith("S-1-15-2-"):
            raise ValueError("appcontainer_sid must be an AppContainer package SID.")
        self._backend = backend
        _sid_to_bytes(appcontainer_sid)
        self.appcontainer_sid = appcontainer_sid
        self._targets = tuple((target, tuple(plan)) for target, plan in targets)
        for target, plan in self._targets:
            if not isinstance(target, WorkerAclTarget):
                raise TypeError("targets must contain WorkerAclTarget entries.")
            if plan != build_worker_file_acl_ace_plan(target.role, appcontainer_sid):
                raise ValueError("ACE plan must exactly match the reviewed role policy and lease SID.")
        if not self._targets:
            raise ValueError("at least one ACL target is required.")
        self._handles: list[object] = []
        self._entries: list[WorkerAclLeaseEntry] = []
        self._state = WorkerAclLeaseState.NEW
        self._reason: str | None = None
        self._record: WorkerAclRecoveryRecord | None = None

    @property
    def state(self) -> WorkerAclLeaseState:
        return self._state

    @property
    def recovery_record(self) -> WorkerAclRecoveryRecord | None:
        return self._record

    def _quarantine(self, reason: str) -> None:
        self._state = WorkerAclLeaseState.QUARANTINED
        self._reason = reason
        self._record = WorkerAclRecoveryRecord(
            self.appcontainer_sid, tuple(self._entries), self._state, reason
        )

    def _close_all(self) -> None:
        failures: list[BaseException] = []
        while self._handles:
            handle = self._handles[-1]
            try:
                self._backend.close_handle(handle)
            except BaseException as exc:
                failures.append(exc)
                break
            else:
                self._handles.pop()
        if failures:
            raise WorkerAclLeaseError("One or more validated ACL handles could not be closed.") from failures[0]

    def apply(self) -> WorkerAclRecoveryRecord:
        if self._state is not WorkerAclLeaseState.NEW:
            raise WorkerAclLeaseError("ACL lease can only be applied once.")
        self._state = WorkerAclLeaseState.APPLYING
        identities: set[tuple[int, int]] = set()
        try:
            # Phase 1: open and validate every target, then capture every
            # original DACL. No filesystem security descriptor is changed in
            # this phase, so rollback data exists for the complete target set
            # before the first mutation begins.
            for target, plan in self._targets:
                handle, identity = self._backend.open_validated_target(target)
                if handle is None or not isinstance(identity, WorkerAclObjectIdentity):
                    raise WorkerAclLeaseError("Backend did not return a validated handle and identity.")
                self._handles.append(handle)
                if identity.is_directory is not target.expected_directory:
                    raise WorkerAclLeaseError("ACL target object type does not match policy.")
                key = (identity.volume_serial_number, identity.file_id)
                if key in identities:
                    raise WorkerAclLeaseError("Multiple ACL targets resolve to the same filesystem object.")
                identities.add(key)
                original = self._backend.read_raw_dacl(handle)
                if not isinstance(original, WorkerRawDaclSnapshot):
                    raise WorkerAclLeaseError("Backend returned an invalid raw DACL snapshot.")
                applied_bytes = append_worker_acl_aces(original.dacl_bytes, plan)
                expected_applied = WorkerRawDaclSnapshot(
                    owner_sid=original.owner_sid,
                    descriptor_control=original.descriptor_control,
                    dacl_bytes=applied_bytes,
                    dacl_defaulted=False,
                    dacl_present=True,
                )
                self._entries.append(WorkerAclLeaseEntry(
                    target, identity, handle, original, expected_applied
                ))

            # Phase 2: mutate only after the entire target set is open,
            # identity-checked, and recoverable from captured original DACLs.
            for entry in self._entries:
                self._backend.write_raw_dacl(
                    entry.handle,
                    entry.applied.dacl_bytes,
                    protected=entry.original.dacl_protected,
                )
                applied = self._backend.read_raw_dacl(entry.handle)
                if not isinstance(applied, WorkerRawDaclSnapshot):
                    raise WorkerAclLeaseError("DACL read-back returned an invalid snapshot.")
                if applied.fingerprint != entry.applied.fingerprint:
                    details = _snapshot_mismatch_details(entry.applied, applied)
                    raise WorkerAclLeaseError(
                        f"DACL read-back did not match the requested ACL: {details}"
                    )

            self._state = WorkerAclLeaseState.APPLIED
            self._record = WorkerAclRecoveryRecord(
                self.appcontainer_sid, tuple(self._entries), self._state
            )
            return self._record
        except BaseException as primary:
            try:
                self._rollback_applied()
                self._close_all()
                if getattr(self._backend, "has_quarantined_resources", False):
                    raise WorkerAclLeaseError(
                        "Backend retains quarantined native handles after ACL setup failure."
                    )
            except BaseException as rollback_error:
                self._quarantine(
                    f"ACL setup failed ({primary}); rollback was incomplete: {rollback_error}"
                )
                raise WorkerAclLeaseError(self._reason or "ACL setup rollback failed.") from primary
            self._state = WorkerAclLeaseState.RESTORED
            raise WorkerAclLeaseError(
                f"ACL lease setup failed ({primary}); prior changes were rolled back."
            ) from primary

    def _rollback_applied(self) -> None:
        for entry in reversed(self._entries):
            handle = entry.handle
            current = self._backend.read_raw_dacl(handle)
            if current.fingerprint == entry.original.fingerprint:
                continue
            if current.fingerprint != entry.applied.fingerprint:
                raise WorkerAclLeaseError("DACL changed during setup; refusing rollback overwrite.")
            self._backend.write_raw_dacl(
                handle, entry.original.dacl_bytes, protected=entry.original.dacl_protected
            )
            restored = self._backend.read_raw_dacl(handle)
            if restored.fingerprint != entry.original.fingerprint:
                raise WorkerAclLeaseError("DACL rollback read-back failed.")

    def restore_after_process_exit(self, *, process_exit_confirmed: bool) -> WorkerAclRecoveryRecord:
        if process_exit_confirmed is not True:
            raise WorkerAclLeaseError("ACL restoration requires confirmed Worker process exit.")
        if self._state is not WorkerAclLeaseState.APPLIED:
            raise WorkerAclLeaseError("Only an applied ACL lease can be restored.")
        self._state = WorkerAclLeaseState.RESTORING
        try:
            for entry in reversed(self._entries):
                handle = entry.handle
                current = self._backend.read_raw_dacl(handle)
                if current.fingerprint != entry.applied.fingerprint:
                    raise WorkerAclLeaseError("DACL diverged during Worker lifetime; refusing restore.")
                self._backend.write_raw_dacl(
                    handle, entry.original.dacl_bytes, protected=entry.original.dacl_protected
                )
                restored = self._backend.read_raw_dacl(handle)
                if restored.fingerprint != entry.original.fingerprint:
                    raise WorkerAclLeaseError("Original DACL restore read-back failed.")
            self._close_all()
            self._state = WorkerAclLeaseState.RESTORED
            self._record = WorkerAclRecoveryRecord(
                self.appcontainer_sid, tuple(self._entries), self._state
            )
            return self._record
        except BaseException as exc:
            self._quarantine(f"ACL restoration is incomplete: {exc}")
            raise WorkerAclLeaseError(self._reason or "ACL restoration failed.") from exc
