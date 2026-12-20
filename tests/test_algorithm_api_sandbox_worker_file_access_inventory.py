from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.windows_acl import WindowsPathSecuritySnapshot
from wds_optimizer.algorithm_api.sandbox.worker_file_access_inventory import (
    WorkerFileAccessInventory,
    inspect_worker_file_access_policy,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_policy import (
    build_worker_file_access_policy,
)


RUNTIME = (
    r"C:\Program Files\WDS Optimizer\worker-python",
    r"C:\Program Files\WDS Optimizer\worker-runtime",
)
WORKSPACE = r"C:\Users\tester\AppData\Local\Temp\wds-run-001"
PROTECTED = (r"C:\Program Files\WDS Optimizer\WDS_Optimizer.exe",)


def _policy():
    return build_worker_file_access_policy(
        runtime_roots=RUNTIME,
        workspace_root=WORKSPACE,
        protected_paths=PROTECTED,
    )


def _snapshot(path, *, directory, volume=10, file_index=1, links=1):
    return WindowsPathSecuritySnapshot(
        path=path,
        is_directory=directory,
        volume_serial_number=volume,
        file_index=file_index,
        link_count=links,
        ace_count=3,
        acl_bytes_in_use=72,
        dacl_protected=True,
    )


def test_inventory_inspects_each_trusted_root_with_expected_object_type():
    calls = []
    snapshots = {
        RUNTIME[0]: _snapshot(RUNTIME[0], directory=True, file_index=1),
        RUNTIME[1]: _snapshot(RUNTIME[1], directory=True, file_index=2),
        WORKSPACE: _snapshot(WORKSPACE, directory=True, volume=20, file_index=3),
        PROTECTED[0]: _snapshot(PROTECTED[0], directory=False, file_index=4),
    }

    def inspect(path, *, expected_directory):
        calls.append((path, expected_directory))
        return snapshots[path]

    inventory = inspect_worker_file_access_policy(_policy(), _inspector=inspect)

    assert isinstance(inventory, WorkerFileAccessInventory)
    assert len(inventory.entries) == 4
    assert [entry.role for entry in inventory.entries] == [
        "runtime", "runtime", "workspace", "protected"
    ]
    assert calls == [
        (RUNTIME[0], True),
        (RUNTIME[1], True),
        (WORKSPACE, True),
        (PROTECTED[0], None),
    ]
    assert inventory.entries_for("workspace")[0].is_directory is True
    assert inventory.entries_for("protected")[0].is_directory is False
    assert inventory.entries_for("runtime")[0].dacl_protected is True


def test_inventory_rejects_a_root_that_resolves_to_another_path():
    def inspect(path, *, expected_directory):
        return _snapshot(
            r"C:\unexpected\redirected",
            directory=bool(expected_directory),
            file_index=hash(path) & 0x7FFFFFFF,
        )

    with pytest.raises(SandboxSetupError, match="different filesystem path"):
        inspect_worker_file_access_policy(_policy(), _inspector=inspect)


def test_inventory_rejects_distinct_paths_that_alias_the_same_file_object():
    def inspect(path, *, expected_directory):
        return _snapshot(
            path,
            directory=bool(expected_directory),
            volume=10,
            file_index=77,
        )

    with pytest.raises(SandboxSetupError, match="same filesystem object"):
        inspect_worker_file_access_policy(_policy(), _inspector=inspect)


def test_inventory_rejects_runtime_or_workspace_roots_that_are_not_directories():
    def inspect(path, *, expected_directory):
        return _snapshot(
            path,
            directory=False,
            file_index=hash(path) & 0x7FFFFFFF,
        )

    with pytest.raises(SandboxSetupError, match="must identify a directory"):
        inspect_worker_file_access_policy(_policy(), _inspector=inspect)


@pytest.mark.parametrize(
    "field,value",
    [
        ("volume_serial_number", True),
        ("file_index", -1),
        ("link_count", 0),
    ],
)
def test_inventory_rejects_invalid_native_identity_metadata(field, value):
    def inspect(path, *, expected_directory):
        snapshot = _snapshot(
            path,
            directory=bool(expected_directory),
            file_index=hash(path) & 0x7FFFFFFF,
        )
        object.__setattr__(snapshot, field, value)
        return snapshot

    with pytest.raises(SandboxSetupError, match="invalid filesystem identity"):
        inspect_worker_file_access_policy(_policy(), _inspector=inspect)


def test_inventory_rejects_wrong_inspector_result_type():
    with pytest.raises(TypeError, match="WindowsPathSecuritySnapshot"):
        inspect_worker_file_access_policy(_policy(), _inspector=lambda *_a, **_k: object())


def test_inventory_requires_the_immutable_policy_type():
    with pytest.raises(TypeError, match="WorkerFileAccessPolicy"):
        inspect_worker_file_access_policy(object(), _inspector=lambda *_a, **_k: None)
