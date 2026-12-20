from __future__ import annotations

import struct

import pytest

from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_lease import (
    SE_DACL_PROTECTED,
    WorkerAclLeaseError,
    WorkerAclLeaseState,
    WorkerAclObjectIdentity,
    WorkerAclTarget,
    WorkerFileAccessAclLease,
    WorkerRawDaclSnapshot,
    append_worker_acl_aces,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_policy import (
    build_worker_file_acl_ace_plan,
)


APP_SID = "S-1-15-2-123-456"
OWNER_SID = "S-1-5-21-1-2-3-1001"


def empty_acl() -> bytes:
    return struct.pack("<BBHHH", 2, 0, 8, 0, 0)


def snapshot(dacl: bytes | None = None) -> WorkerRawDaclSnapshot:
    return WorkerRawDaclSnapshot(
        owner_sid=OWNER_SID,
        descriptor_control=SE_DACL_PROTECTED,
        dacl_bytes=empty_acl() if dacl is None else dacl,
    )


def target(name: str, role: str = "runtime") -> WorkerAclTarget:
    return WorkerAclTarget(name, role, True)


def plan(role: str = "runtime"):
    return build_worker_file_acl_ace_plan(role, APP_SID)


class FakeBackend:
    def __init__(self, names=("runtime", "workspace")):
        self.objects = {}
        self.identities = {}
        self.closed = []
        self.read_counts = {}
        self.fail_read_after_write = set()
        self.fail_write_after_mutation = set()
        self.write_counts = {}
        for index, name in enumerate(names, 1):
            handle = f"handle:{name}"
            self.objects[handle] = snapshot()
            self.identities[handle] = WorkerAclObjectIdentity(
                f"C:\\sandbox\\{name}", 7, index, True, 1
            )

    def open_validated_target(self, item):
        handle = f"handle:{item.path}"
        return handle, self.identities[handle]

    def read_raw_dacl(self, handle):
        self.read_counts[handle] = self.read_counts.get(handle, 0) + 1
        if handle in self.fail_read_after_write and self.read_counts[handle] == 2:
            raise OSError("injected read-back failure")
        return self.objects[handle]

    def write_raw_dacl(self, handle, dacl_bytes, *, protected):
        self.write_counts[handle] = self.write_counts.get(handle, 0) + 1
        current = self.objects[handle]
        control = current.descriptor_control
        if protected:
            control |= SE_DACL_PROTECTED
        else:
            control &= ~SE_DACL_PROTECTED
        self.objects[handle] = WorkerRawDaclSnapshot(
            current.owner_sid, control, dacl_bytes
        )
        if handle in self.fail_write_after_mutation:
            self.fail_write_after_mutation.remove(handle)
            raise OSError("injected post-mutation write failure")

    def close_handle(self, handle):
        self.closed.append(handle)


def make_lease(backend=None, targets=None):
    backend = backend or FakeBackend()
    targets = targets or (
        (target("runtime"), plan("runtime")),
        (target("workspace", "workspace"), plan("workspace")),
    )
    return WorkerFileAccessAclLease(
        backend, appcontainer_sid=APP_SID, targets=targets
    ), backend


def test_inserts_three_explicit_aces_before_inherited_opaque_ace():
    inherited_ace = bytes((0x7F, 0x10, 8, 0)) + b"ABCD"
    original = struct.pack("<BBHHH", 4, 0xA1, 16, 1, 0xB2C3) + inherited_ace
    result = append_worker_acl_aces(original, plan())
    revision, _sbz1, acl_size, count, _sbz2 = struct.unpack_from("<BBHHH", result)
    assert revision == 4
    assert acl_size == len(result)
    assert count == 4
    assert result[8] == 0  # First inserted ACCESS_ALLOWED_ACE_TYPE.
    assert result[-8:] == inherited_ace  # Existing inherited ACE remains byte-exact and last.


def test_rejects_noncanonical_explicit_ace_after_inherited_ace():
    inherited_ace = bytes((0x7F, 0x10, 8, 0)) + b"INHR"
    explicit_ace = bytes((0x7F, 0x00, 8, 0)) + b"EXPL"
    original = (
        struct.pack("<BBHHH", 4, 0, 24, 2, 0)
        + inherited_ace
        + explicit_ace
    )
    with pytest.raises(WorkerAclLeaseError, match="non-canonical"):
        append_worker_acl_aces(original, plan())


def test_rejects_truncated_malformed_or_oversized_raw_acl():
    with pytest.raises(WorkerAclLeaseError):
        append_worker_acl_aces(b"short", plan())
    malformed = struct.pack("<BBHHH", 2, 0, 12, 1, 0) + bytes((0, 0, 3, 0))
    with pytest.raises(WorkerAclLeaseError):
        append_worker_acl_aces(malformed, plan())


def test_lease_applies_both_target_policies_and_restores_exact_original_dacls():
    lease, backend = make_lease()
    originals = dict(backend.objects)
    record = lease.apply()
    assert record.state is WorkerAclLeaseState.APPLIED
    assert all(backend.objects[key].dacl_bytes != originals[key].dacl_bytes for key in originals)
    with pytest.raises(WorkerAclLeaseError, match="confirmed Worker process exit"):
        lease.restore_after_process_exit(process_exit_confirmed=False)
    restored = lease.restore_after_process_exit(process_exit_confirmed=True)
    assert restored.state is WorkerAclLeaseState.RESTORED
    assert backend.objects == originals
    assert set(backend.closed) == set(originals)


def test_refuses_restore_after_external_dacl_divergence_and_quarantines():
    lease, backend = make_lease()
    lease.apply()
    handle = "handle:runtime"
    backend.objects[handle] = snapshot(
        struct.pack("<BBHHH", 2, 0, 12, 1, 0) + bytes((0x7F, 0, 4, 0))
    )
    with pytest.raises(WorkerAclLeaseError, match="diverged"):
        lease.restore_after_process_exit(process_exit_confirmed=True)
    assert lease.state is WorkerAclLeaseState.QUARANTINED
    assert handle not in backend.closed
    assert lease.recovery_record is not None
    assert lease.recovery_record.reason


def test_rolls_back_if_readback_fails_after_acl_mutation():
    backend = FakeBackend(names=("runtime",))
    backend.fail_read_after_write.add("handle:runtime")
    original = dict(backend.objects)
    lease, _ = make_lease(backend, ((target("runtime"), plan()),))
    with pytest.raises(WorkerAclLeaseError, match="rolled back"):
        lease.apply()
    assert backend.objects == original
    assert backend.closed == ["handle:runtime"]
    assert lease.state is WorkerAclLeaseState.RESTORED


def test_rolls_back_if_write_reports_failure_after_mutating_target():
    backend = FakeBackend(names=("runtime",))
    backend.fail_write_after_mutation.add("handle:runtime")
    original = dict(backend.objects)
    lease, _ = make_lease(backend, ((target("runtime"), plan()),))
    with pytest.raises(WorkerAclLeaseError, match="rolled back"):
        lease.apply()
    assert backend.objects == original
    assert backend.closed == ["handle:runtime"]


def test_duplicate_object_identity_is_rejected_and_prior_target_is_rolled_back():
    backend = FakeBackend(names=("runtime", "workspace"))
    backend.identities["handle:workspace"] = backend.identities["handle:runtime"]
    original = dict(backend.objects)
    lease, _ = make_lease(backend)
    with pytest.raises(WorkerAclLeaseError, match="same filesystem object"):
        lease.apply()
    assert backend.objects == original
    assert set(backend.closed) == {"handle:runtime", "handle:workspace"}


def test_quarantines_when_rollback_cannot_prove_current_descriptor():
    backend = FakeBackend(names=("runtime",))
    backend.fail_write_after_mutation.add("handle:runtime")
    # Replace the expected applied descriptor after the injected write error,
    # simulating an external change before rollback inspects the object.
    original_write = backend.write_raw_dacl

    def write_then_diverge(handle, dacl_bytes, *, protected):
        original_write(handle, dacl_bytes, protected=protected)
        backend.objects[handle] = snapshot(
            struct.pack("<BBHHH", 2, 0, 12, 1, 0) + bytes((0x7F, 0, 4, 0))
        )

    backend.write_raw_dacl = write_then_diverge
    lease, _ = make_lease(backend, ((target("runtime"), plan()),))
    with pytest.raises(WorkerAclLeaseError, match="rollback was incomplete"):
        lease.apply()
    assert lease.state is WorkerAclLeaseState.QUARANTINED
    assert backend.closed == []
    assert lease.recovery_record is not None



def test_all_targets_are_opened_and_snapshotted_before_first_acl_mutation():
    class OrderedBackend(FakeBackend):
        def __init__(self):
            super().__init__()
            self.events = []

        def open_validated_target(self, item):
            self.events.append(("open", item.path))
            return super().open_validated_target(item)

        def read_raw_dacl(self, handle):
            self.events.append(("read", handle))
            return super().read_raw_dacl(handle)

        def write_raw_dacl(self, handle, dacl_bytes, *, protected):
            assert [event[0] for event in self.events].count("open") == 2
            assert [event[0] for event in self.events].count("read") >= 2
            self.events.append(("write", handle))
            return super().write_raw_dacl(handle, dacl_bytes, protected=protected)

    backend = OrderedBackend()
    lease, _ = make_lease(backend)
    lease.apply()
    first_write = next(index for index, event in enumerate(backend.events) if event[0] == "write")
    assert [event[0] for event in backend.events[:first_write]] == [
        "open", "read", "open", "read"
    ]
    lease.restore_after_process_exit(process_exit_confirmed=True)



def test_quarantines_lease_when_backend_reports_unclosed_relative_handles():
    class QuarantinedBackend(FakeBackend):
        has_quarantined_resources = False

        def open_validated_target(self, item):
            if item.path == "workspace":
                self.has_quarantined_resources = True
                raise WorkerAclLeaseError("relative opener cleanup failed")
            return super().open_validated_target(item)

    backend = QuarantinedBackend()
    lease, _ = make_lease(backend)
    with pytest.raises(WorkerAclLeaseError, match="rollback was incomplete"):
        lease.apply()
    assert lease.state is WorkerAclLeaseState.QUARANTINED
    assert backend.closed == ["handle:runtime"]
    assert lease.recovery_record is not None
    assert "quarantined native handles" in lease.recovery_record.reason
