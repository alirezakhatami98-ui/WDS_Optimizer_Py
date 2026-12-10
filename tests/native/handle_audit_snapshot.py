"""Bounded parser/comparator for x64 SystemExtendedHandleInformation snapshots.

This is a test-only feasibility component. It does not call Windows APIs and does
not claim that the undocumented native structure is stable across Windows builds.
"""
from __future__ import annotations

from dataclasses import dataclass
import struct
from collections.abc import Mapping

_HEADER = struct.Struct("<QQ")
_ENTRY = struct.Struct("<QQQIHHII")
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024


class SnapshotError(ValueError):
    """Raised when a captured snapshot is malformed or incomplete."""


@dataclass(frozen=True)
class HandleEntry:
    object_token: int
    process_id: int
    handle_value: int
    granted_access: int
    object_type_index: int
    attributes: int


@dataclass(frozen=True)
class Snapshot:
    number_of_handles: int
    entries: tuple[HandleEntry, ...]


def parse_snapshot(data: bytes, *, returned_length: int | None = None) -> Snapshot:
    """Parse a bounded x64 snapshot buffer; reject truncation and overflow."""
    if not isinstance(data, bytes):
        raise SnapshotError("snapshot must be immutable bytes")
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise SnapshotError("snapshot input exceeds byte limit")
    length = len(data) if returned_length is None else returned_length
    if not isinstance(length, int) or length < _HEADER.size or length > len(data):
        raise SnapshotError("invalid returned length")
    if length > MAX_SNAPSHOT_BYTES:
        raise SnapshotError("snapshot exceeds byte limit")

    count, _reserved = _HEADER.unpack_from(data, 0)
    capacity = (length - _HEADER.size) // _ENTRY.size
    if count > capacity:
        raise SnapshotError("entry count exceeds returned buffer extent")
    expected_end = _HEADER.size + count * _ENTRY.size
    if expected_end > length:
        raise SnapshotError("truncated entry array")

    entries: list[HandleEntry] = []
    for index in range(count):
        values = _ENTRY.unpack_from(data, _HEADER.size + index * _ENTRY.size)
        obj, pid, handle, access, _trace, type_index, attrs, _reserved = values
        entries.append(HandleEntry(obj, pid, handle, access, type_index, attrs))
    return Snapshot(count, tuple(entries))


def target_inventory(snapshot: Snapshot, process_id: int) -> dict[int, HandleEntry]:
    """Return the exact target-process handle set, rejecting duplicate values."""
    result: dict[int, HandleEntry] = {}
    for entry in snapshot.entries:
        if entry.process_id != process_id:
            continue
        if entry.handle_value in result:
            raise SnapshotError("duplicate numeric handle value for target PID")
        result[entry.handle_value] = entry
    return result


def compare_inventory(
    before: Snapshot,
    after: Snapshot,
    *,
    process_id: int,
    expected: Mapping[int, tuple[int, int, int]],
) -> None:
    """Require exact handle values and exact (access, type-index, attributes)."""
    first = target_inventory(before, process_id)
    second = target_inventory(after, process_id)
    expected_values = set(expected)
    if set(first) != expected_values:
        raise SnapshotError("baseline handle set differs from exact allowlist")
    if set(second) != expected_values:
        raise SnapshotError("final handle set differs from exact allowlist")

    for handle, entry in first.items():
        access, type_index, attributes = expected[handle]
        if (entry.granted_access, entry.object_type_index, entry.attributes) != (
            access, type_index, attributes
        ):
            raise SnapshotError(f"baseline fields mismatch for handle {handle}")
        final = second[handle]
        if (
            final.granted_access,
            final.object_type_index,
            final.attributes,
            final.object_token,
            final.process_id,
        ) != (
            entry.granted_access,
            entry.object_type_index,
            entry.attributes,
            entry.object_token,
            entry.process_id,
        ):
            raise SnapshotError(f"pre/post snapshot mismatch for handle {handle}")
