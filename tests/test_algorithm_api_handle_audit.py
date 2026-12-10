from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "native"))
from handle_audit_snapshot import (  # noqa: E402
    SnapshotError,
    compare_baseline,
    compare_inventory,
    compare_pre_post,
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


def test_two_pre_fixture_snapshots_accept_only_stable_baseline():
    first = parse_snapshot(snapshot(record(1), record(2)))
    same = parse_snapshot(snapshot(record(2), record(1)))
    compare_baseline(first, same, process_id=PID)

    changed = parse_snapshot(snapshot(record(1), record(2, access=0x2000)))
    with pytest.raises(SnapshotError, match="baseline fields"):
        compare_baseline(first, changed, process_id=PID)

    added = parse_snapshot(snapshot(record(1), record(2), record(3)))
    with pytest.raises(SnapshotError, match="baseline handle set"):
        compare_baseline(first, added, process_id=PID)


def test_fixture_delta_accepts_baseline_plus_exact_declared_handles():
    baseline = parse_snapshot(snapshot(record(1), record(2, pid=99)))
    current = parse_snapshot(snapshot(record(1), record(2, pid=99), record(4), record(8)))
    compare_inventory(
        baseline,
        current,
        process_id=PID,
        expected_fixture={4: (0x1000, 7, 0), 8: (0x1000, 7, 0)},
    )


def test_fixture_delta_rejects_unlisted_extra_and_missing_fixture_handles():
    baseline = parse_snapshot(snapshot(record(1)))
    extra = parse_snapshot(snapshot(record(1), record(4), record(8), record(12)))
    with pytest.raises(SnapshotError, match="fixture delta"):
        compare_inventory(
            baseline, extra, process_id=PID,
            expected_fixture={4: (0x1000, 7, 0), 8: (0x1000, 7, 0)},
        )

    missing = parse_snapshot(snapshot(record(1), record(4)))
    with pytest.raises(SnapshotError, match="fixture delta"):
        compare_inventory(
            baseline, missing, process_id=PID,
            expected_fixture={4: (0x1000, 7, 0), 8: (0x1000, 7, 0)},
        )


def test_fixture_delta_rejects_changed_or_missing_baseline_handle():
    baseline = parse_snapshot(snapshot(record(1), record(2)))
    changed = parse_snapshot(snapshot(record(1), record(2, obj=0x999999), record(4)))
    with pytest.raises(SnapshotError, match="baseline fields"):
        compare_inventory(
            baseline, changed, process_id=PID,
            expected_fixture={4: (0x1000, 7, 0)},
        )

    missing = parse_snapshot(snapshot(record(1), record(4)))
    with pytest.raises(SnapshotError, match="baseline handle"):
        compare_inventory(
            baseline, missing, process_id=PID,
            expected_fixture={4: (0x1000, 7, 0)},
        )


def test_fixture_delta_rejects_access_type_and_attribute_mismatch():
    baseline = parse_snapshot(snapshot(record(1)))
    for altered, expected in (
        (record(4, access=0x2000), {4: (0x1000, 7, 0)}),
        (record(4, type_index=8), {4: (0x1000, 7, 0)}),
        (record(4, attrs=2), {4: (0x1000, 7, 0)}),
    ):
        with pytest.raises(SnapshotError, match="fixture fields"):
            compare_inventory(
                baseline, parse_snapshot(snapshot(record(1), altered)),
                process_id=PID, expected_fixture=expected,
            )


def test_pre_post_comparison_rejects_changed_object_or_fields():
    before = parse_snapshot(snapshot(record(4)))
    after = parse_snapshot(snapshot(record(4, obj=0x999999)))
    with pytest.raises(SnapshotError, match="pre/post fields"):
        compare_pre_post(before, after, process_id=PID)


def test_pre_post_comparison_rejects_added_or_removed_handle():
    before = parse_snapshot(snapshot(record(4)))
    added = parse_snapshot(snapshot(record(4), record(8)))
    removed = parse_snapshot(snapshot())
    with pytest.raises(SnapshotError, match="pre/post handle set"):
        compare_pre_post(before, added, process_id=PID)
    with pytest.raises(SnapshotError, match="pre/post handle set"):
        compare_pre_post(before, removed, process_id=PID)
