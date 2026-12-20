from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_relative_handle_opener import (
    RelativeHandleFacts,
    RelativeHandleWorkerAclOpener,
    Win32WorkerAclLeaseBackend,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_lease import (
    WorkerAclLeaseError,
    WorkerAclTarget,
)


def facts(path, *, directory=True, volume=42, file_id=1, attributes=None):
    if attributes is None:
        attributes = 0x10 if directory else 0x80
    return RelativeHandleFacts(
        final_path=path,
        attributes=attributes,
        volume_serial_number=volume,
        file_id=file_id,
        filesystem="NTFS",
        filesystem_flags=0x8,
        link_count=1,
        dacl_present=True,
        dacl_nonnull=True,
    )


class FakeRelativeApi:
    def __init__(self):
        self.opened = []
        self.closed = []
        self.inspections = {}
        self.fail_component = None
        self.facts_by_handle = {}

    def open_volume_root(self, drive):
        handle = "root:" + drive
        self.opened.append(("root", drive, None, handle))
        self.facts_by_handle[handle] = facts(drive, file_id=100)
        return handle

    def open_relative(self, parent, component, *, directory, leaf):
        self.opened.append(("relative", component, parent, (directory, leaf)))
        if component == self.fail_component:
            raise OSError("injected relative-open failure")
        handle = f"{parent}/{component}"
        expected = self.facts_by_handle[parent].final_path.rstrip("\\\\") + "\\\\" + component
        self.facts_by_handle[handle] = facts(
            expected, directory=directory, file_id=len(self.opened) + 100
        )
        return handle

    def inspect(self, handle):
        return self.facts_by_handle[handle]

    def close(self, handle):
        self.closed.append(handle)


def test_opens_each_component_relative_to_retained_parent_and_closes_reverse():
    api = FakeRelativeApi()
    opener = RelativeHandleWorkerAclOpener(api)
    bundle = opener.open(WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True))

    relative = [item for item in api.opened if item[0] == "relative"]
    assert [item[1] for item in relative] == ["WDS", "runtime"]
    assert relative[0][2] == "root:C:\\"
    assert relative[1][2] == "root:C:\\/WDS"
    assert bundle.leaf == "root:C:\\/WDS/runtime"
    assert bundle.identity.is_directory is True

    backend = Win32WorkerAclLeaseBackend(opener, object())
    backend.close_handle(bundle)
    assert api.closed == [
        "root:C:\\/WDS/runtime",
        "root:C:\\/WDS",
        "root:C:\\",
    ]


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda f: facts(f.final_path, attributes=0x410), "Reparse-point"),
        (lambda f: facts(f.final_path, directory=False), "object type"),
        (lambda f: facts(f.final_path, volume=99), "volume boundary"),
        (lambda f: RelativeHandleFacts(f.final_path, f.attributes, f.volume_serial_number, f.file_id, "ReFS", f.filesystem_flags, f.link_count, True, True), "NTFS"),
        (lambda f: RelativeHandleFacts(f.final_path, f.attributes, f.volume_serial_number, f.file_id, f.filesystem, f.filesystem_flags, f.link_count, False, False), "DACL"),
        (lambda f: RelativeHandleFacts(f.final_path, f.attributes, f.volume_serial_number, f.file_id, f.filesystem, f.filesystem_flags, f.link_count, True, True, True), "defaulted DACL"),
        (lambda f: facts(r"C:\\Elsewhere\\runtime", file_id=f.file_id), "outside its expected parent"),
    ],
)
def test_rejects_untrusted_component_facts_and_closes_all_handles(mutate, message):
    api = FakeRelativeApi()
    original_inspect = api.inspect

    def inspect(handle):
        result = original_inspect(handle)
        if handle.endswith("/runtime"):
            return mutate(result)
        return result

    api.inspect = inspect
    opener = RelativeHandleWorkerAclOpener(api)
    with pytest.raises(WorkerAclLeaseError, match=message):
        opener.open(WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True))
    assert api.closed == [
        "root:C:\\/WDS/runtime",
        "root:C:\\/WDS",
        "root:C:\\",
    ]


def test_rejects_open_failure_and_closes_already_opened_parent_chain():
    api = FakeRelativeApi()
    api.fail_component = "runtime"
    opener = RelativeHandleWorkerAclOpener(api)
    with pytest.raises(OSError, match="injected"):
        opener.open(WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True))
    assert api.closed == ["root:C:\\/WDS", "root:C:\\"]


def test_backend_uses_same_leaf_handle_for_dacl_read_write_and_close():
    class FakeDacl:
        def __init__(self):
            self.read = []
            self.write = []

        def read_file_dacl(self, handle):
            self.read.append(handle)
            return "snapshot"

        def write_file_dacl(self, handle, value, *, protected):
            self.write.append((handle, value, protected))

    class IntegerHandleApi(FakeRelativeApi):
        """Mirror the native API contract: HANDLE values are integers."""

        def __init__(self):
            super().__init__()
            self._next_handle = 1000

        def _allocate(self, path, *, directory=True):
            self._next_handle += 1
            handle = self._next_handle
            self.facts_by_handle[handle] = facts(
                path, directory=directory, file_id=handle
            )
            return handle

        def open_volume_root(self, drive):
            handle = self._allocate(drive)
            self.opened.append(("root", drive, None, handle))
            return handle

        def open_relative(self, parent, component, *, directory, leaf):
            self.opened.append(("relative", component, parent, (directory, leaf)))
            path = self.facts_by_handle[parent].final_path.rstrip("\\\\") + "\\\\" + component
            return self._allocate(path, directory=directory)

    api = IntegerHandleApi()
    dacl = FakeDacl()
    opener = RelativeHandleWorkerAclOpener(api)
    backend = Win32WorkerAclLeaseBackend(opener, dacl)
    bundle, identity = backend.open_validated_target(
        WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True)
    )
    assert backend.read_raw_dacl(bundle) == "snapshot"
    backend.write_raw_dacl(bundle, b"acl", protected=True)
    assert dacl.read == [bundle.leaf]
    assert dacl.write == [(bundle.leaf, b"acl", True)]
    assert identity == bundle.identity
    opened_handles = tuple(bundle.handles)
    backend.close_handle(bundle)
    assert api.closed[-3:] == list(reversed(opened_handles))
    with pytest.raises(WorkerAclLeaseError, match="closed"):
        backend.read_raw_dacl(bundle)


def test_rejects_noncanonical_or_nonlocal_target_before_opening():
    api = FakeRelativeApi()
    opener = RelativeHandleWorkerAclOpener(api)
    for path in (r"\\server\share\x", r"C:\\", r"C:\\a\\..\\b", r"C:\\a:stream"):
        with pytest.raises(Exception):
            opener.open(WorkerAclTarget(path, "runtime", True))
    assert api.opened == []



def test_failed_open_cleanup_retains_handles_for_explicit_retry():
    from wds_optimizer.algorithm_api.sandbox.service_win32_relative_handle_opener import (
        RelativeHandleOpenError,
    )

    class CloseFailsOnce(FakeRelativeApi):
        def __init__(self):
            super().__init__()
            self.fail_close = "root:C:\\"
            self.failed = False

        def close(self, handle):
            if handle == self.fail_close and not self.failed:
                self.failed = True
                raise OSError("injected close failure")
            super().close(handle)

    api = CloseFailsOnce()
    api.fail_component = "runtime"
    opener = RelativeHandleWorkerAclOpener(api)
    with pytest.raises(RelativeHandleOpenError) as caught:
        opener.open(WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True))
    assert caught.value.remaining_handles == ("root:C:\\",)
    assert opener.quarantined_handles == ("root:C:\\",)
    opener.retry_quarantined_cleanup()
    assert opener.quarantined_handles == ()
    assert api.closed == ["root:C:\\/WDS", "root:C:\\"]



def test_rejects_reparse_point_in_intermediate_component():
    api = FakeRelativeApi()
    original_inspect = api.inspect

    def inspect(handle):
        result = original_inspect(handle)
        if handle.endswith("/WDS"):
            return facts(result.final_path, attributes=0x410)
        return result

    api.inspect = inspect
    opener = RelativeHandleWorkerAclOpener(api)
    with pytest.raises(WorkerAclLeaseError, match="Reparse-point"):
        opener.open(WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True))
    assert api.closed == ["root:C:\\/WDS", "root:C:\\",]


def test_rejects_file_target_with_multiple_hard_links():
    api = FakeRelativeApi()
    original_inspect = api.inspect

    def inspect(handle):
        result = original_inspect(handle)
        if handle.endswith("/artifact"):
            return RelativeHandleFacts(
                result.final_path, result.attributes, result.volume_serial_number,
                result.file_id, result.filesystem, result.filesystem_flags, 2,
                result.dacl_present, result.dacl_nonnull,
            )
        return result

    api.inspect = inspect
    opener = RelativeHandleWorkerAclOpener(api)
    with pytest.raises(WorkerAclLeaseError, match="hard links"):
        opener.open(WorkerAclTarget(r"C:\\WDS\\artifact", "runtime", False))
    assert api.closed == [
        "root:C:\\/WDS/artifact",
        "root:C:\\/WDS",
        "root:C:\\",
    ]


def test_backend_close_failure_keeps_remaining_bundle_for_retry():
    class CloseFailsOnce(FakeRelativeApi):
        def __init__(self):
            super().__init__()
            self.failed = False

        def close(self, handle):
            if handle.endswith("/WDS") and not self.failed:
                self.failed = True
                raise OSError("injected backend close failure")
            super().close(handle)

    api = CloseFailsOnce()
    opener = RelativeHandleWorkerAclOpener(api)
    backend = Win32WorkerAclLeaseBackend(opener, object())
    bundle, _ = backend.open_validated_target(
        WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True)
    )
    with pytest.raises(WorkerAclLeaseError, match="could not be closed|could not"):
        backend.close_handle(bundle)
    assert bundle.closed is False
    assert len(bundle.handles) == 2
    backend.close_handle(bundle)
    assert bundle.closed is True
    assert bundle.handles == []



def test_rejects_malformed_native_handle_facts():
    api = FakeRelativeApi()
    original_inspect = api.inspect

    def inspect(handle):
        result = original_inspect(handle)
        if handle.endswith("/runtime"):
            return RelativeHandleFacts(
                result.final_path, True, result.volume_serial_number,
                result.file_id, result.filesystem, result.filesystem_flags,
                result.link_count, result.dacl_present, result.dacl_nonnull,
            )
        return result

    api.inspect = inspect
    opener = RelativeHandleWorkerAclOpener(api)
    with pytest.raises(WorkerAclLeaseError, match="malformed facts"):
        opener.open(WorkerAclTarget(r"C:\\WDS\\runtime", "runtime", True))



def test_accepts_handle_reported_long_name_for_relative_8dot3_component():
    # The configured child may be addressed by its 8.3 alias while
    # GetFinalPathNameByHandleW reports the long-name spelling.
    long_name_facts = facts(r"C:\\Users\\bank jame", file_id=501)
    RelativeHandleWorkerAclOpener._validate_component(
        long_name_facts,
        r"C:\\Users\\BANKJA~1",
        directory=True,
        expected_volume=42,
        expected_parent_path=r"C:\\Users",
    )


def test_rejects_relative_child_resolved_under_different_parent():
    redirected_facts = facts(r"C:\\Elsewhere\\bank jame", file_id=502)
    with pytest.raises(WorkerAclLeaseError, match="outside its expected parent"):
        RelativeHandleWorkerAclOpener._validate_component(
            redirected_facts,
            r"C:\\Users\\BANKJA~1",
            directory=True,
            expected_volume=42,
            expected_parent_path=r"C:\\Users",
        )
