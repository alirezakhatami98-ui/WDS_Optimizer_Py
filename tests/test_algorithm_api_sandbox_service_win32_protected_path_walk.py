from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_protected_file_api import (
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_TYPE_DISK,
    FileAttributeTagInfo,
    FileStandardInfo,
    ProtectedFileReadError,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_protected_path_walk import (
    ProtectedPathCleanupError,
    ProtectedPathError,
    open_fixed_relative_registry_file,
    NT_DIRECTORY_DESIRED_ACCESS,
    NT_FILE_OPEN,
    NT_FILE_OPEN_REPARSE_POINT,
    NT_FILE_READ_ATTRIBUTES,
    NT_FILE_SHARE_READ,
    NT_FILE_SYNCHRONOUS_IO_NONALERT,
    NT_OBJ_CASE_INSENSITIVE,
    NT_REGISTRY_FILE_DESIRED_ACCESS,
    NT_RELATIVE_CREATE_OPTIONS,
    NT_SYNCHRONIZE,
)


def test_relative_ntcreatefile_policy_uses_documented_read_only_open_shape():
    assert NT_FILE_OPEN == 0x00000001
    assert NT_FILE_SHARE_READ == 0x00000001
    assert NT_OBJ_CASE_INSENSITIVE == 0x00000040
    assert NT_RELATIVE_CREATE_OPTIONS == 0x00200020
    assert NT_FILE_OPEN_REPARSE_POINT == 0x00200000
    assert NT_FILE_SYNCHRONOUS_IO_NONALERT == 0x00000020
    assert NT_SYNCHRONIZE == 0x00100000
    assert NT_DIRECTORY_DESIRED_ACCESS == 0x001000A0
    assert NT_REGISTRY_FILE_DESIRED_ACCESS == 0x00100081
    assert NT_DIRECTORY_DESIRED_ACCESS & 0x00000001 == 0
    assert NT_REGISTRY_FILE_DESIRED_ACCESS & 0x00000002 == 0
    assert NT_RELATIVE_CREATE_OPTIONS & 0x00000001 == 0
    assert NT_RELATIVE_CREATE_OPTIONS & 0x00000040 == 0


class FakePathApi:
    def __init__(self):
        self.data = b'{"registry":1}'
        self.handles = {
            10: {"identity": (100, b"R" * 16), "directory": True, "reparse": False},
            11: {"identity": (100, b"A" * 16), "directory": True, "reparse": False},
            12: {"identity": (100, b"B" * 16), "directory": True, "reparse": False},
            20: {"identity": (100, b"F" * 16), "directory": False, "reparse": False},
        }
        self.opened = []
        self.closed = []
        self.close_failures = set()
        self.next_directory = 11
        self.open_file_handle = 20
        self.file_offset = 0
        self.file_type_overrides = {}
        self.open_error_at = None

    def get_file_type(self, handle):
        return self.file_type_overrides.get(handle, FILE_TYPE_DISK)

    def get_file_id_info(self, handle):
        return self.handles[handle]["identity"]

    def get_file_standard_info(self, handle):
        item = self.handles[handle]
        return FileStandardInfo(
            end_of_file=len(self.data) if not item["directory"] else 0,
            number_of_links=1,
            delete_pending=False,
            directory=item["directory"],
        )

    def get_file_attribute_tag_info(self, handle):
        item = self.handles[handle]
        attrs = FILE_ATTRIBUTE_DIRECTORY if item["directory"] else 0x80
        if item["reparse"]:
            attrs |= 0x400
        return FileAttributeTagInfo(attrs, 0xA000000C if item["reparse"] else 0)

    def set_file_pointer(self, handle, offset):
        self.file_offset = offset
        return offset

    def read_file(self, handle, size):
        if self.file_offset >= len(self.data):
            return b""
        chunk = self.data[self.file_offset:self.file_offset + size]
        self.file_offset += len(chunk)
        return chunk

    def open_directory_relative(self, parent_handle, component):
        if self.open_error_at == ("dir", component):
            raise OSError("injected directory open failure")
        self.opened.append(("dir", parent_handle, component))
        handle = self.next_directory
        self.next_directory += 1
        identity = (100, bytes([handle]) * 16)
        self.handles[handle] = {"identity": identity, "directory": True, "reparse": False}
        return handle

    def open_file_relative(self, parent_handle, component):
        if self.open_error_at == ("file", component):
            raise OSError("injected file open failure")
        self.opened.append(("file", parent_handle, component))
        return self.open_file_handle

    def close_handle(self, handle):
        if handle in self.close_failures:
            raise OSError(f"injected close failure {handle}")
        self.closed.append(handle)


def test_walks_each_component_relative_to_the_previously_open_directory():
    api = FakePathApi()
    result = open_fixed_relative_registry_file(api, 10, ("WDSOptimizer", "Service", "Trust", "registry.json"))
    assert api.opened == [
        ("dir", 10, "WDSOptimizer"),
        ("dir", 11, "Service"),
        ("dir", 12, "Trust"),
        ("file", 13, "registry.json"),
    ]
    assert result.root_handle == 10
    assert result.directory_handles == (11, 12, 13)
    assert result.file_handle == 20
    assert result.file_snapshot.raw_bytes == api.data
    assert len(result.directory_observations) == 4


@pytest.mark.parametrize(
    "components",
    [
        (),
        ("..", "registry.json"),
        (".", "registry.json"),
        ("a/b", "registry.json"),
        ("a\\\\b", "registry.json"),
        ("C:", "registry.json"),
        ("file:stream",),
        ("CON",),
        ("nul.txt",),
        ("name.",),
        ("name ",),
        ("x" * 65,),
        (1,),
    ],
)
def test_rejects_noncanonical_components_before_opening(components):
    api = FakePathApi()
    with pytest.raises(ValueError):
        open_fixed_relative_registry_file(api, 10, components)
    assert api.opened == []


@pytest.mark.parametrize("root_handle", [0, -1, True, "10"])
def test_rejects_invalid_borrowed_root_handle(root_handle):
    with pytest.raises(ValueError):
        open_fixed_relative_registry_file(FakePathApi(), root_handle, ("registry.json",))


def test_rejects_root_that_is_not_a_directory():
    api = FakePathApi()
    api.handles[10]["directory"] = False
    with pytest.raises(ProtectedPathError, match="not a directory"):
        open_fixed_relative_registry_file(api, 10, ("registry.json",))


def test_rejects_malformed_root_directory_metadata():
    api = FakePathApi()
    api.get_file_standard_info = lambda handle: FileStandardInfo(True, 1, False, True)
    with pytest.raises(ProtectedPathError, match="metadata fields"):
        open_fixed_relative_registry_file(api, 10, ("registry.json",))


def test_rejects_directory_with_multiple_links():
    api = FakePathApi()
    original = api.get_file_standard_info

    def multiple_links(handle):
        info = original(handle)
        if handle == 10:
            return FileStandardInfo(info.end_of_file, 2, info.delete_pending, info.directory)
        return info

    api.get_file_standard_info = multiple_links
    with pytest.raises(ProtectedPathError, match="exactly one link"):
        open_fixed_relative_registry_file(api, 10, ("registry.json",))


def test_rejects_reparse_point_in_parent_and_closes_it():
    api = FakePathApi()
    original = api.open_directory_relative

    def open_reparse(parent, component):
        handle = original(parent, component)
        api.handles[handle]["reparse"] = True
        return handle

    api.open_directory_relative = open_reparse
    with pytest.raises(ProtectedPathError, match="reparse point"):
        open_fixed_relative_registry_file(api, 10, ("junction", "registry.json"))
    assert api.closed == [11]


def test_rejects_cross_volume_parent_and_closes_it():
    api = FakePathApi()
    original = api.open_directory_relative

    def open_other_volume(parent, component):
        handle = original(parent, component)
        api.handles[handle]["identity"] = (200, b"X" * 16)
        return handle

    api.open_directory_relative = open_other_volume
    with pytest.raises(ProtectedPathError, match="different volume"):
        open_fixed_relative_registry_file(api, 10, ("mounted", "registry.json"))
    assert api.closed == [11]


def test_rejects_ancestor_identity_alias_and_closes_it():
    api = FakePathApi()
    original = api.open_directory_relative

    def open_alias(parent, component):
        handle = original(parent, component)
        api.handles[handle]["identity"] = api.handles[10]["identity"]
        return handle

    api.open_directory_relative = open_alias
    with pytest.raises(ProtectedPathError, match="aliases an ancestor"):
        open_fixed_relative_registry_file(api, 10, ("alias", "registry.json"))
    assert api.closed == [11]


def test_rejects_file_on_another_volume_and_closes_all_children():
    api = FakePathApi()
    api.handles[20]["identity"] = (200, b"F" * 16)
    with pytest.raises(ProtectedPathError, match="different volume"):
        open_fixed_relative_registry_file(api, 10, ("Service", "registry.json"))
    assert api.closed == [20, 11]


def test_rejects_directory_returned_for_leaf_file_and_closes_it():
    api = FakePathApi()
    api.open_file_handle = 11
    with pytest.raises(ProtectedFileReadError):
        open_fixed_relative_registry_file(api, 10, ("registry.json",))
    assert api.closed == [11]


def test_open_failure_closes_all_previously_opened_directories():
    api = FakePathApi()
    api.open_error_at = ("file", "registry.json")
    with pytest.raises(OSError, match="injected file open failure"):
        open_fixed_relative_registry_file(api, 10, ("Service", "Trust", "registry.json"))
    assert api.closed == [12, 11]


def test_cleanup_failure_quarantines_and_does_not_retry_handles():
    api = FakePathApi()
    api.open_error_at = ("file", "registry.json")
    api.close_failures = {12}
    with pytest.raises(ProtectedPathCleanupError) as caught:
        open_fixed_relative_registry_file(api, 10, ("Service", "Trust", "registry.json"))
    assert caught.value.retained_handles == (12,)
    assert api.closed == [11]


def test_result_closes_file_then_directories_in_reverse_order():
    api = FakePathApi()
    result = open_fixed_relative_registry_file(api, 10, ("Service", "Trust", "registry.json"))
    result.close(api)
    result.close(api)
    assert api.closed == [20, 12, 11]
    assert result.closed is True
    assert result.quarantined is False


def test_result_quarantines_close_failure_and_refuses_retry():
    api = FakePathApi()
    result = open_fixed_relative_registry_file(api, 10, ("Service", "Trust", "registry.json"))
    api.close_failures = {20}
    with pytest.raises(ProtectedPathCleanupError) as caught:
        result.close(api)
    assert caught.value.retained_handles == (20,)
    assert result.quarantined is True
    assert api.closed == [12, 11]
    with pytest.raises(ProtectedPathCleanupError, match="must not be retried"):
        result.close(api)
    assert api.closed == [12, 11]
