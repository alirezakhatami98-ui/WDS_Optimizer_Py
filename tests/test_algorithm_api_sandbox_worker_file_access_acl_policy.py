from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_policy import (
    CONTAINER_INHERIT_ACE,
    DELETE,
    FILE_ADD_FILE,
    FILE_ADD_SUBDIRECTORY,
    FILE_APPEND_DATA,
    FILE_DELETE_CHILD,
    FILE_EXECUTE,
    FILE_READ_ATTRIBUTES,
    FILE_READ_DATA,
    FILE_TRAVERSE,
    FILE_WRITE_DATA,
    INHERIT_ONLY_ACE,
    OBJECT_INHERIT_ACE,
    READ_CONTROL,
    SYNCHRONIZE,
    WRITE_DAC,
    WRITE_OWNER,
    WorkerFileAclAcePlan,
    build_worker_file_acl_ace_plan,
)

APP_SID = "S-1-15-2-123456789-234567890-345678901-456789012"


def test_runtime_plan_separates_root_file_and_directory_aces():
    root, files, directories = build_worker_file_acl_ace_plan("runtime", APP_SID)
    assert isinstance(root, WorkerFileAclAcePlan)
    assert root.trustee_sid == APP_SID
    assert root.scope == "root"
    assert root.ace_flags == 0
    assert root.access_mask == (
        FILE_READ_DATA | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
        | READ_CONTROL | SYNCHRONIZE
    )
    assert files.scope == "descendant_files"
    assert files.ace_flags == OBJECT_INHERIT_ACE | INHERIT_ONLY_ACE
    assert files.access_mask == (
        FILE_READ_DATA | FILE_EXECUTE | FILE_READ_ATTRIBUTES
        | READ_CONTROL | SYNCHRONIZE
    )
    assert directories.scope == "descendant_directories"
    assert directories.ace_flags == CONTAINER_INHERIT_ACE | INHERIT_ONLY_ACE
    assert directories.access_mask == (
        FILE_READ_DATA | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
        | READ_CONTROL | SYNCHRONIZE
    )
    forbidden = (
        FILE_WRITE_DATA | FILE_APPEND_DATA | DELETE | WRITE_DAC | WRITE_OWNER
    )
    assert all((ace.access_mask & forbidden) == 0 for ace in (root, files, directories))


def test_workspace_plan_separates_root_files_and_directories():
    root, files, directories = build_worker_file_acl_ace_plan("workspace", APP_SID)
    assert root.scope == "root"
    assert root.ace_flags == 0
    assert root.access_mask & DELETE == 0
    assert root.access_mask & FILE_ADD_FILE
    assert root.access_mask & FILE_ADD_SUBDIRECTORY
    assert root.access_mask & FILE_DELETE_CHILD
    assert files.scope == "descendant_files"
    assert files.ace_flags == OBJECT_INHERIT_ACE | INHERIT_ONLY_ACE
    assert files.access_mask & FILE_READ_DATA
    assert files.access_mask & FILE_WRITE_DATA
    assert files.access_mask & FILE_APPEND_DATA
    assert files.access_mask & DELETE
    assert files.access_mask & FILE_EXECUTE == 0
    assert files.access_mask & WRITE_DAC == 0
    assert files.access_mask & WRITE_OWNER == 0
    assert directories.scope == "descendant_directories"
    assert directories.ace_flags == CONTAINER_INHERIT_ACE | INHERIT_ONLY_ACE
    assert directories.access_mask & FILE_TRAVERSE
    assert directories.access_mask & FILE_ADD_FILE
    assert directories.access_mask & FILE_ADD_SUBDIRECTORY
    assert directories.access_mask & FILE_DELETE_CHILD
    assert directories.access_mask & DELETE
    assert directories.access_mask & FILE_EXECUTE  # traverse for directories
    assert directories.access_mask & WRITE_DAC == 0
    assert directories.access_mask & WRITE_OWNER == 0


@pytest.mark.parametrize("role", ["protected", "host", "unknown", "", None])
def test_non_allowlisted_role_is_rejected(role):
    with pytest.raises(ValueError, match="role"):
        build_worker_file_acl_ace_plan(role, APP_SID)


@pytest.mark.parametrize(
    "sid",
    [
        "S-1-1-0",
        "S-1-5-32-545",
        "S-1-15-2",
        "S-1-15-3-123",
        "S-1-15-2-01-2",
        "S-1-15-2-4294967296",
        "",
        None,
    ],
)
def test_rejects_noncanonical_or_non_appcontainer_sid(sid):
    with pytest.raises(SandboxSetupError, match="AppContainer"):
        build_worker_file_acl_ace_plan("runtime", sid)


def test_plan_is_immutable():
    plan = build_worker_file_access_acl_ace_plan("runtime", APP_SID)
    with pytest.raises((AttributeError, TypeError)):
        plan[0].access_mask = 0


def test_root_and_descendant_entries_are_bound_to_the_same_exact_sid():
    for role in ("runtime", "workspace"):
        plan = build_worker_file_acl_ace_plan(role, APP_SID)
        assert len(plan) == 3
        assert {ace.trustee_sid for ace in plan} == {APP_SID}
