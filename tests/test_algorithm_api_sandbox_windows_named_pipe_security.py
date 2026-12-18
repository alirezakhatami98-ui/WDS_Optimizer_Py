from __future__ import annotations

import sys
import os

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_security import (
    RestrictivePipeDacl,
    build_named_pipe_security_attributes,
)


def test_explicit_pipe_sddl_has_only_service_and_named_user_grants():
    policy = RestrictivePipeDacl(
        service_sid="S-1-5-80-123",
        allowed_user_sids=("S-1-5-21-100-200-300-1001",),
    )
    assert policy.sddl == (
        "D:P(A;;GRGW;;;S-1-5-80-123)"
        "(A;;0x00000003;;;S-1-5-21-100-200-300-1001)"
    )
    # The client ACE grants only FILE_READ_DATA | FILE_WRITE_DATA. In
    # particular, it does not grant FILE_CREATE_PIPE_INSTANCE (0x4).
    assert "FRFW" not in policy.sddl
    assert "FA" not in policy.sddl
    assert "WD" not in policy.sddl
    assert ";;;AU" not in policy.sddl
    assert ";;;WD" not in policy.sddl
    assert "Everyone" not in policy.sddl


def test_pipe_policy_rejects_empty_or_duplicate_principals():
    with pytest.raises(Exception):
        RestrictivePipeDacl(service_sid="S-1-5-80-123", allowed_user_sids=())
    with pytest.raises(Exception):
        RestrictivePipeDacl(
            service_sid="S-1-5-80-123",
            allowed_user_sids=("S-1-5-21-1-2-3-4", "S-1-5-21-1-2-3-4"),
        )


@pytest.mark.skipif(sys.platform == "win32", reason="exercise non-Windows fail-closed path")
def test_sddl_conversion_is_unavailable_off_windows():
    policy = RestrictivePipeDacl(
        service_sid="S-1-5-80-123",
        allowed_user_sids=("S-1-5-21-1-2-3-4",),
    )
    with pytest.raises(SandboxUnavailableError):
        build_named_pipe_security_attributes(policy)


@pytest.mark.skipif(sys.platform != "win32", reason="native Windows SDDL conversion")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NAMED_PIPE_SDDL_TESTS") != "1",
    reason="Opt-in native non-mutating Named Pipe SDDL conversion test",
)
def test_native_sddl_conversion_without_pipe_or_acl_mutation():
    policy = RestrictivePipeDacl(
        service_sid="S-1-5-18",
        allowed_user_sids=("S-1-5-21-1-2-3-4",),
    )
    descriptor = build_named_pipe_security_attributes(policy)
    try:
        assert descriptor.descriptor_address
        assert descriptor.security_attributes.lpSecurityDescriptor
    finally:
        descriptor.close()
