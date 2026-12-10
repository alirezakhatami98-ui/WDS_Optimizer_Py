"""Bounded parser and baseline/delta comparators for x64 handle snapshots.

This is a test-only feasibility component. A stable baseline is used only to
measure changes made by the fixture; it does not certify ambient handles safe.
"""
from __future__ import annotations

from dataclasses import dataclass
import struct
from collections.abc import Mapping

_HEADER = struct.Struct("<QQ")
_ENTRY = struct.Struct("<QQQIHHII")
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024


class SnapshotError(ValueError):
    """Raised when a captured snapshot is malformed or inconsistent."""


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


def _same_entry(left: HandleEntry, right: HandleEntry) -> bool:
    return (
        left.object_token,
        left.granted_access,
        left.object_type_index,
        left.attributes,
        left.process_id,
    ) == (
        right.object_token,
        right.granted_access,
        right.object_type_index,
        right.attributes,
        right.process_id,
    )


def compare_baseline(
    first: Snapshot, second: Snapshot, *, process_id: int
) -> None:
    """Require two pre-fixture snapshots to contain the same unchanged inventory."""
    before = target_inventory(first, process_id)
    after = target_inventory(second, process_id)
    if set(before) != set(after):
        raise SnapshotError("baseline handle set changed")
    for handle, entry in before.items():
        if not _same_entry(entry, after[handle]):
            raise SnapshotError(f"baseline fields changed for handle {handle}")


def compare_inventory(
    baseline: Snapshot,
    current: Snapshot,
    *,
    process_id: int,
    expected_fixture: Mapping[int, tuple[int, int, int]],
) -> None:
    """Require baseline preservation plus exactly the declared fixture delta."""
    ambient = target_inventory(baseline, process_id)
    observed = target_inventory(current, process_id)
    for handle, entry in ambient.items():
        candidate = observed.get(handle)
        if candidate is None:
            raise SnapshotError(f"baseline handle {handle} is missing")
        if not _same_entry(entry, candidate):
            raise SnapshotError(f"baseline fields changed for handle {handle}")

    fixture_values = set(expected_fixture)
    observed_new = set(observed) - set(ambient)
    if observed_new != fixture_values:
        raise SnapshotError(
            "fixture delta differs from expectation "
            f"(missing={sorted(fixture_values - observed_new)}, "
            f"unexpected={sorted(observed_new - fixture_values)})"
        )
    for handle, entry in observed.items():
        if handle in ambient:
            continue
        access, type_index, attributes = expected_fixture[handle]
        if (entry.granted_access, entry.object_type_index, entry.attributes) != (
            access, type_index, attributes
        ):
            raise SnapshotError(f"fixture fields mismatch for handle {handle}")


def compare_pre_post(
    before: Snapshot, after: Snapshot, *, process_id: int
) -> None:
    """Require exact target handle sets and all captured fields to remain stable."""
    first = target_inventory(before, process_id)
    second = target_inventory(after, process_id)
    if set(first) != set(second):
        raise SnapshotError("pre/post handle set changed")
    for handle, entry in first.items():
        if not _same_entry(entry, second[handle]):
            raise SnapshotError(f"pre/post fields changed for handle {handle}")
