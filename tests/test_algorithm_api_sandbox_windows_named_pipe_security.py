from __future__ import annotations

import sys
import os

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox import windows_named_pipe_security as pipe_security
from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_security import (
    NamedPipeSecurityDescriptor,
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



def test_descriptor_close_surfaces_local_free_failure_and_allows_retry(monkeypatch):
    calls = []

    class FakeLocalFree:
        argtypes = None
        restype = None

        def __call__(self, pointer):
            calls.append(pointer.value)
            return 0x1234 if len(calls) == 1 else None

    class FakeKernel32:
        LocalFree = FakeLocalFree()

    monkeypatch.setattr(pipe_security.sys, "platform", "win32")
    monkeypatch.setattr(
        pipe_security.ctypes, "WinDLL", lambda *args, **kwargs: FakeKernel32(),
        raising=False,
    )
    descriptor = NamedPipeSecurityDescriptor(0x1234, object())

    with pytest.raises(SandboxSetupError, match="LocalFree failed"):
        descriptor.close()

    assert descriptor._closed is False
    descriptor.close()
    assert descriptor._closed is True
    descriptor.close()
    assert calls == [0x1234, 0x1234]


def test_descriptor_close_is_idempotent_after_success(monkeypatch):
    calls = []

    class FakeLocalFree:
        argtypes = None
        restype = None

        def __call__(self, pointer):
            calls.append(pointer.value)
            return None

    class FakeKernel32:
        LocalFree = FakeLocalFree()

    monkeypatch.setattr(pipe_security.sys, "platform", "win32")
    monkeypatch.setattr(
        pipe_security.ctypes, "WinDLL", lambda *args, **kwargs: FakeKernel32(),
        raising=False,
    )
    descriptor = NamedPipeSecurityDescriptor(0x5678, object())

    descriptor.close()
    descriptor.close()

    assert descriptor._closed is True
    assert calls == [0x5678]



def _install_fake_sddl_apis(monkeypatch, convert, local_free, error_code=87):
    class FakeConvert:
        argtypes = None
        restype = None

        def __call__(self, *args):
            return convert(*args)

    class FakeLocalFree:
        argtypes = None
        restype = None

        def __call__(self, pointer):
            return local_free(pointer)

    class FakeAdvapi32:
        ConvertStringSecurityDescriptorToSecurityDescriptorW = FakeConvert()

    class FakeKernel32:
        LocalFree = FakeLocalFree()

    def fake_windll(name, **kwargs):
        if name == "advapi32":
            return FakeAdvapi32()
        if name == "kernel32":
            return FakeKernel32()
        raise AssertionError(f"Unexpected DLL request: {name}")

    monkeypatch.setattr(pipe_security.sys, "platform", "win32")
    monkeypatch.setattr(pipe_security.ctypes, "WinDLL", fake_windll, raising=False)
    monkeypatch.setattr(pipe_security.ctypes, "get_last_error", lambda: error_code, raising=False)


def test_sddl_conversion_frees_partial_descriptor_when_conversion_fails(monkeypatch):
    freed = []

    def convert(sddl, revision, descriptor_out, length_out):
        ctypes.cast(descriptor_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x1234
        ctypes.cast(length_out, ctypes.POINTER(ctypes.c_ulong)).contents.value = 64
        return 0

    import ctypes
    _install_fake_sddl_apis(monkeypatch, convert, lambda pointer: freed.append(pointer.value) or None)

    policy = RestrictivePipeDacl("S-1-5-80-123", ("S-1-5-21-1-2-3-4",))
    with pytest.raises(SandboxSetupError, match="Win32 error 87"):
        build_named_pipe_security_attributes(policy)

    assert freed == [0x1234]


def test_sddl_conversion_preserves_primary_error_when_partial_cleanup_fails(monkeypatch):
    import ctypes

    def convert(sddl, revision, descriptor_out, length_out):
        ctypes.cast(descriptor_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x1234
        return 0

    _install_fake_sddl_apis(monkeypatch, convert, lambda pointer: 0x1234)

    policy = RestrictivePipeDacl("S-1-5-80-123", ("S-1-5-21-1-2-3-4",))
    with pytest.raises(SandboxSetupError, match="Win32 error 87") as caught:
        build_named_pipe_security_attributes(policy)

    assert isinstance(caught.value.__cause__, SandboxSetupError)
    assert "LocalFree failed" in str(caught.value.__cause__)


@pytest.mark.parametrize("descriptor_value,descriptor_length", [(0, 64), (0x1234, 0)])
def test_sddl_conversion_rejects_success_with_invalid_output_and_cleans_partial_descriptor(
    monkeypatch, descriptor_value, descriptor_length
):
    import ctypes

    freed = []

    def convert(sddl, revision, descriptor_out, length_out):
        ctypes.cast(descriptor_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = descriptor_value
        ctypes.cast(length_out, ctypes.POINTER(ctypes.c_ulong)).contents.value = descriptor_length
        return 1

    _install_fake_sddl_apis(monkeypatch, convert, lambda pointer: freed.append(pointer.value) or None)

    policy = RestrictivePipeDacl("S-1-5-80-123", ("S-1-5-21-1-2-3-4",))
    with pytest.raises(SandboxSetupError, match="valid descriptor pointer and length"):
        build_named_pipe_security_attributes(policy)

    assert freed == ([descriptor_value] if descriptor_value else [])


def test_sddl_conversion_keeps_descriptor_and_security_attributes_alive(monkeypatch):
    import ctypes

    def convert(sddl, revision, descriptor_out, length_out):
        assert sddl == "D:P(A;;GRGW;;;S-1-5-80-123)(A;;0x00000003;;;S-1-5-21-1-2-3-4)"
        assert revision == 1
        ctypes.cast(descriptor_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x5678
        ctypes.cast(length_out, ctypes.POINTER(ctypes.c_ulong)).contents.value = 72
        return 1

    freed = []
    _install_fake_sddl_apis(monkeypatch, convert, lambda pointer: freed.append(pointer.value) or None)
    policy = RestrictivePipeDacl("S-1-5-80-123", ("S-1-5-21-1-2-3-4",))
    descriptor = build_named_pipe_security_attributes(policy)
    try:
        assert descriptor.descriptor_address == 0x5678
        assert descriptor.security_attributes.nLength == ctypes.sizeof(
            descriptor.security_attributes
        )
        assert descriptor.security_attributes.lpSecurityDescriptor == 0x5678
        assert descriptor.security_attributes.bInheritHandle == 0
    finally:
        descriptor.close()

    assert freed == [0x5678]
