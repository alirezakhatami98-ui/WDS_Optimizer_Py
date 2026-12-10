from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "native"))
from handle_audit_snapshot import (  # noqa: E402
    SnapshotError,
    compare_inventory,
    parse_snapshot,
    target_inventory,
)

HEADER = struct.Struct("<QQ")
ENTRY = struct.Struct("<QQQIHHII")
PID = 4242


def record(handle, *, pid=PID, obj=None, access=0x1000,
           type_index=7, attrs=0):
    if obj is None:
        obj = 0xABC000 + handle
    return ENTRY.pack(obj, pid, handle, access, 0, type_index, attrs, 0)


def snapshot(*entries):
    return HEADER.pack(len(entries), 0) + b"".join(entries)


def test_parser_accepts_complete_x64_snapshot_and_filters_other_processes():
    parsed = parse_snapshot(snapshot(record(4), record(8, pid=99)))
    inventory = target_inventory(parsed, PID)
    assert set(inventory) == {4}
    assert inventory[4].granted_access == 0x1000


def test_parser_rejects_short_header_and_truncated_entry():
    with pytest.raises(SnapshotError):
        parse_snapshot(b"\0" * 15)
    raw = HEADER.pack(1, 0) + b"\0" * (ENTRY.size - 1)
    with pytest.raises(SnapshotError):
        parse_snapshot(raw)


def test_parser_rejects_count_larger_than_returned_extent():
    raw = HEADER.pack(2, 0) + record(4)
    with pytest.raises(SnapshotError, match="count"):
        parse_snapshot(raw)


def test_parser_rejects_invalid_returned_length():
    raw = snapshot(record(4))
    with pytest.raises(SnapshotError):
        parse_snapshot(raw, returned_length=len(raw) + 1)
    with pytest.raises(SnapshotError):
        parse_snapshot(raw, returned_length=15)


def test_parser_rejects_duplicate_target_handle_values():
    parsed = parse_snapshot(snapshot(record(4), record(4, obj=0xDEF000)))
    with pytest.raises(SnapshotError, match="duplicate"):
        target_inventory(parsed, PID)


def test_exact_comparator_accepts_matching_pre_and_post_snapshots():
    raw = snapshot(record(4), record(8))
    parsed = parse_snapshot(raw)
    compare_inventory(
        parsed, parsed, process_id=PID,
        expected={4: (0x1000, 7, 0), 8: (0x1000, 7, 0)},
    )


def test_exact_comparator_rejects_unlisted_and_missing_handles():
    before = parse_snapshot(snapshot(record(4), record(8)))
    after_extra = parse_snapshot(snapshot(record(4), record(8), record(12)))
    with pytest.raises(SnapshotError, match="allowlist"):
        compare_inventory(before, after_extra, process_id=PID,
                          expected={4: (0x1000, 7, 0), 8: (0x1000, 7, 0)})
    with pytest.raises(SnapshotError, match="allowlist"):
        compare_inventory(before, before, process_id=PID,
                          expected={4: (0x1000, 7, 0)})


def test_exact_comparator_rejects_access_type_and_attribute_mismatch():
    baseline = parse_snapshot(snapshot(record(4)))
    for altered, expected in (
        (record(4, access=0x2000), {4: (0x1000, 7, 0)}),
        (record(4, type_index=8), {4: (0x1000, 7, 0)}),
        (record(4, attrs=2), {4: (0x1000, 7, 0)}),
    ):
        with pytest.raises(SnapshotError):
            compare_inventory(parse_snapshot(snapshot(altered)), baseline,
                              process_id=PID, expected=expected)


def test_pre_post_comparison_rejects_changed_object_or_fields():
    before = parse_snapshot(snapshot(record(4)))
    after = parse_snapshot(snapshot(record(4, obj=0x999999)))
    with pytest.raises(SnapshotError, match="pre/post"):
        compare_inventory(before, after, process_id=PID,
                          expected={4: (0x1000, 7, 0)})
