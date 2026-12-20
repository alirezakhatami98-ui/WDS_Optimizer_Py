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
    FILE_READ_ATTRIBUTES,
    FILE_READ_DATA,
    FILE_READ_EA,
    FILE_TRAVERSE,
    FILE_WRITE_ATTRIBUTES,
    FILE_WRITE_DATA,
    FILE_WRITE_EA,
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


def test_runtime_plan_has_root_and_inherit_only_read_execute_aces():
    plan = build_worker_file_acl_ace_plan("runtime", APP_SID)
    assert len(plan) == 2
    root, inherited = plan
    assert isinstance(root, WorkerFileAclAcePlan)
    assert root.trustee_sid == APP_SID
    assert root.scope == "root"
    assert root.ace_flags == 0
    assert root.access_mask == (
        FILE_READ_DATA | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
        | READ_CONTROL | SYNCHRONIZE
    )
    assert inherited.scope == "descendants"
    assert inherited.ace_flags == (
        OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE | INHERIT_ONLY_ACE
    )
    forbidden = (
        FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA
        | FILE_WRITE_ATTRIBUTES | DELETE | WRITE_DAC | WRITE_OWNER
    )
    assert inherited.access_mask & forbidden == 0


def test_workspace_plan_separates_root_rights_from_descendant_rights():
    plan = build_worker_file_acl_ace_plan("workspace", APP_SID)
    assert len(plan) == 2
    root, inherited = plan
    assert root.scope == "root"
    assert root.ace_flags == 0
    assert root.access_mask & DELETE == 0
    assert root.access_mask & FILE_ADD_FILE
    assert root.access_mask & FILE_ADD_SUBDIRECTORY
    assert root.access_mask & FILE_DELETE_CHILD
    assert inherited.scope == "descendants"
    assert inherited.ace_flags == (
        OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE | INHERIT_ONLY_ACE
    )
    assert inherited.access_mask & FILE_WRITE_DATA
    assert inherited.access_mask & FILE_APPEND_DATA
    assert inherited.access_mask & FILE_WRITE_EA
    assert inherited.access_mask & FILE_WRITE_ATTRIBUTES
    assert inherited.access_mask & DELETE
    assert inherited.access_mask & FILE_READ_ATTRIBUTES
    assert inherited.access_mask & READ_CONTROL
    assert inherited.access_mask & SYNCHRONIZE
    assert inherited.access_mask & WRITE_DAC == 0
    assert inherited.access_mask & WRITE_OWNER == 0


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
    plan = build_worker_file_acl_ace_plan("runtime", APP_SID)
    with pytest.raises((AttributeError, TypeError)):
        plan[0].access_mask = 0


def test_runtime_plan_contains_no_write_or_acl_control_rights():
    plan = build_worker_file_acl_ace_plan("runtime", APP_SID)
    forbidden = (
        FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA
        | FILE_WRITE_ATTRIBUTES | DELETE | WRITE_DAC | WRITE_OWNER
    )
    assert all((ace.access_mask & forbidden) == 0 for ace in plan)


def test_root_and_descendant_entries_are_bound_to_the_same_exact_sid():
    for role in ("runtime", "workspace"):
        plan = build_worker_file_acl_ace_plan(role, APP_SID)
        assert {ace.trustee_sid for ace in plan} == {APP_SID}
