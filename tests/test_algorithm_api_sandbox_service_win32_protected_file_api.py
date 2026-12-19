from __future__ import annotations

from dataclasses import replace

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_protected_file_api import (
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    FILE_TYPE_DISK,
    FileAttributeTagInfo,
    FileStandardInfo,
    ProtectedFileReadError,
    read_protected_file_handle_snapshot,
)


class FakeApi:
    def __init__(self, data: bytes = b'{"registry":1}') -> None:
        self.data = data
        self.offset = 0
        self.identity = (123456, b"\x11" * 16)
        self.standard = FileStandardInfo(len(data), 1, False, False)
        self.attributes = FileAttributeTagInfo(0x80, 0)
        self.file_type = FILE_TYPE_DISK
        self.read_calls = 0
        self.after_read = None
        self.short_read = False
        self.extra_byte = False

    def get_file_type(self, handle):
        return self.file_type

    def get_file_id_info(self, handle):
        return self.identity

    def get_file_standard_info(self, handle):
        return self.standard

    def get_file_attribute_tag_info(self, handle):
        return self.attributes

    def set_file_pointer(self, handle, offset):
        self.offset = offset
        return offset

    def read_file(self, handle, size):
        self.read_calls += 1
        if self.after_read is not None and self.read_calls == self.after_read[0]:
            self.identity = self.after_read[1]
        if self.extra_byte and self.offset >= len(self.data):
            return b"X"
        if self.offset >= len(self.data):
            return b""
        count = min(size, len(self.data) - self.offset)
        if self.short_read and count > 1:
            count = max(1, count // 2)
        result = self.data[self.offset:self.offset + count]
        self.offset += count
        return result


def test_reads_exact_bounded_snapshot_and_full_file_identity():
    api = FakeApi()
    result = read_protected_file_handle_snapshot(api, 42)
    assert result.raw_bytes == api.data
    assert result.file_size == len(api.data)
    assert result.volume_serial_number == 123456
    assert result.file_id == b"\x11" * 16
    assert result.hard_link_count == 1


@pytest.mark.parametrize("file_type", [0, 2, 3])
def test_rejects_non_disk_handles(file_type):
    api = FakeApi()
    api.file_type = file_type
    with pytest.raises(ProtectedFileReadError, match="not a disk"):
        read_protected_file_handle_snapshot(api, 42)


@pytest.mark.parametrize(
    "standard,attributes,match",
    [
        (FileStandardInfo(12, 1, False, True), FileAttributeTagInfo(0x10, 0), "Directories"),
        (FileStandardInfo(12, 1, False, False), FileAttributeTagInfo(FILE_ATTRIBUTE_REPARSE_POINT, 0xA000000C), "Reparse"),
        (FileStandardInfo(12, 2, False, False), FileAttributeTagInfo(0x80, 0), "hard link"),
        (FileStandardInfo(12, 1, True, False), FileAttributeTagInfo(0x80, 0), "deletion"),
        (FileStandardInfo(0, 1, False, False), FileAttributeTagInfo(0x80, 0), "size"),
        (FileStandardInfo(12, 1, False, False), FileAttributeTagInfo(FILE_ATTRIBUTE_DIRECTORY, 0), "Directories"),
    ],
)
def test_rejects_unsafe_file_metadata(standard, attributes, match):
    api = FakeApi()
    api.standard = standard
    api.attributes = attributes
    with pytest.raises(ProtectedFileReadError, match=match):
        read_protected_file_handle_snapshot(api, 42)


def test_rejects_file_larger_than_bound_before_reading():
    api = FakeApi(b"x" * 20)
    with pytest.raises(ProtectedFileReadError, match="stricter size bound"):
        read_protected_file_handle_snapshot(api, 42, max_bytes=10)
    assert api.read_calls == 0


def test_accepts_valid_partial_reads_until_exact_eof():
    api = FakeApi(b"x" * 100)
    api.short_read = True
    result = read_protected_file_handle_snapshot(api, 42)
    assert result.raw_bytes == api.data


def test_rejects_file_identity_change_during_read():
    api = FakeApi()
    api.after_read = (1, (123456, b"\x22" * 16))
    with pytest.raises(ProtectedFileReadError, match="changed during"):
        read_protected_file_handle_snapshot(api, 42)


def test_rejects_extra_bytes_after_reported_end_of_file():
    api = FakeApi()
    api.extra_byte = True
    with pytest.raises(ProtectedFileReadError, match="beyond"):
        read_protected_file_handle_snapshot(api, 42)


@pytest.mark.parametrize("handle", [0, -1, True, "42"])
def test_rejects_invalid_handle(handle):
    with pytest.raises(ValueError):
        read_protected_file_handle_snapshot(FakeApi(), handle)


@pytest.mark.parametrize("identity", [(1, b"x" * 15), (True, b"x" * 16), (1, bytearray(16))])
def test_rejects_malformed_file_identity(identity):
    api = FakeApi()
    api.identity = identity
    with pytest.raises(ProtectedFileReadError, match="FILE_ID_INFO"):
        read_protected_file_handle_snapshot(api, 42)


def test_rejects_unexpected_read_type():
    api = FakeApi()
    api.read_file = lambda handle, size: bytearray(b"x")
    with pytest.raises(ProtectedFileReadError, match="invalid or premature"):
        read_protected_file_handle_snapshot(api, 42)


class PrematureEofApi(FakeApi):
    def read_file(self, handle, size):
        if self.read_calls == 0:
            self.read_calls += 1
            return b""
        return super().read_file(handle, size)


def test_rejects_premature_eof_before_reported_file_size():
    with pytest.raises(ProtectedFileReadError, match="invalid or premature"):
        read_protected_file_handle_snapshot(PrematureEofApi(), 42)


def test_rejects_boolean_file_type_even_though_true_equals_disk_type():
    api = FakeApi()
    api.file_type = True
    with pytest.raises(ProtectedFileReadError, match="not a disk"):
        read_protected_file_handle_snapshot(api, 42)


class PrematureEofApi(FakeApi):
    def read_file(self, handle, size):
        if self.read_calls == 0:
            self.read_calls += 1
            return b""
        return super().read_file(handle, size)


def test_rejects_premature_eof_before_reported_file_size():
    with pytest.raises(ProtectedFileReadError, match="invalid or premature"):
        read_protected_file_handle_snapshot(PrematureEofApi(), 42)


def test_rejects_boolean_file_type_even_though_true_equals_disk_type():
    api = FakeApi()
    api.file_type = True
    with pytest.raises(ProtectedFileReadError, match="not a disk"):
        read_protected_file_handle_snapshot(api, 42)
