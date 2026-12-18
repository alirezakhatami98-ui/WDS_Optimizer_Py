from __future__ import annotations

import ctypes

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
    ACCESS_ALLOWED_ACE_TYPE,
    ACL_REVISION,
    DACL_SECURITY_INFORMATION,
    GENERIC_READ,
    GENERIC_WRITE,
    OWNER_SECURITY_INFORMATION,
    PIPE_CLIENT_DATA_ACCESS,
    SE_DACL_PRESENT,
    SE_OWNER_DEFAULTED,
    SE_DACL_PROTECTED,
    AceSnapshot,
    ExpectedAce,
    SecurityDescriptorSnapshot,
    Win32SecurityDescriptorApi,
    Win32SecurityDescriptorError,
    verify_named_pipe_security_descriptor,
)


class FakeFunction:
    def __init__(self, name, owner):
        self.name = name
        self.owner = owner
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.owner.calls.append((self.name, args))
        result = self.owner.results.get(self.name, 1)
        if isinstance(result, BaseException):
            raise result
        return result


class FakeApi:
    names = (
        "GetSecurityInfo", "GetSecurityDescriptorOwner",
        "GetSecurityDescriptorDacl", "GetSecurityDescriptorControl",
        "GetAclInformation", "GetAce", "IsValidSid", "GetLengthSid",
        "ConvertSidToStringSidW",
    )

    def __init__(self):
        self.calls = []
        self.results = {}
        for name in self.names:
            setattr(self, name, FakeFunction(name, self))


class FakeKernel:
    def __init__(self):
        self.calls = []
        self.results = {}
        self.LocalFree = FakeFunction("LocalFree", self)


def make_reader(advapi=None, kernel=None, errors=None):
    advapi = advapi or FakeApi()
    kernel = kernel or FakeKernel()
    errors = errors or []
    reader = Win32SecurityDescriptorApi(
        advapi, kernel, last_error=lambda: errors.pop(0) if errors else 0
    )
    return reader, advapi, kernel


def snapshot(
    *,
    owner="S-1-5-21-1-2-3-1001",
    control=SE_DACL_PRESENT | SE_DACL_PROTECTED,
    dacl_present=True,
    dacl_defaulted=False,
    acl_revision=ACL_REVISION,
    aces=None,
):
    entries = aces or (
        AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, GENERIC_READ | GENERIC_WRITE,
                    "S-1-5-21-1-2-3-1001"),
        AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                    "S-1-5-21-1-2-3-1002"),
    )
    return SecurityDescriptorSnapshot(
        owner_sid=owner,
        owner_defaulted=False,
        control=control,
        descriptor_revision=1,
        dacl_present=dacl_present,
        dacl_defaulted=dacl_defaulted,
        acl_revision=acl_revision,
        ace_count=len(entries),
        aces=tuple(entries),
    )


def expected():
    return (
        ExpectedAce("S-1-5-21-1-2-3-1001", GENERIC_READ | GENERIC_WRITE),
        ExpectedAce("S-1-5-21-1-2-3-1002", PIPE_CLIENT_DATA_ACCESS),
    )


def test_reader_constructor_configures_signatures_without_native_calls():
    reader, advapi, kernel = make_reader()
    assert advapi.calls == []
    assert kernel.calls == []
    assert advapi.GetSecurityInfo.restype is ctypes.c_uint32
    assert advapi.GetAce.restype is ctypes.c_int
    assert kernel.LocalFree.restype is ctypes.c_void_p


def test_get_security_info_requests_only_owner_and_dacl_and_returns_descriptor():
    reader, advapi, kernel = make_reader()
    # The fake writes a descriptor address through the final out pointer.
    def get_info(handle, object_type, security_info, owner, group, dacl, sacl, out_sd):
        ctypes.cast(out_sd, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x7770
        return 0
    class GetInfo(FakeFunction):
        def __call__(self, *args):
            self.owner.calls.append((self.name, args))
            ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x7770
            return 0
    advapi.GetSecurityInfo = GetInfo("GetSecurityInfo", advapi)
    kernel.results["LocalFree"] = 0
    # Force the first descriptor query to fail so the finally block is exercised.
    advapi.GetSecurityDescriptorOwner = FakeFunction("GetSecurityDescriptorOwner", advapi)
    advapi.GetSecurityDescriptorOwner.owner.results["GetSecurityDescriptorOwner"] = 0
    with pytest.raises(Win32SecurityDescriptorError):
        reader.read_named_pipe_security_descriptor(0x1234)
    call = next(item for item in advapi.calls if item[0] == "GetSecurityInfo")
    assert call[1][0].value == 0x1234
    assert call[1][1] == 1  # SE_FILE_OBJECT: GetSecurityInfo supports named pipes.
    assert call[1][2] == OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    assert kernel.calls[-1][0] == "LocalFree"
    assert kernel.calls[-1][1][0].value == 0x7770


def test_get_security_info_failure_is_reported_without_freeing_null_descriptor():
    reader, advapi, kernel = make_reader()
    class GetInfoFailure(FakeFunction):
        def __call__(self, *args):
            self.owner.calls.append((self.name, args))
            ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x8880
            return 5
    advapi.GetSecurityInfo = GetInfoFailure("GetSecurityInfo", advapi)
    kernel.results["LocalFree"] = 0
    with pytest.raises(Win32SecurityDescriptorError, match="5"):
        reader.read_named_pipe_security_descriptor(0x1234)
    assert kernel.calls[-1][0] == "LocalFree"
    assert kernel.calls[-1][1][0].value == 0x8880


def test_invalid_pipe_handle_is_rejected_before_api_call():
    reader, advapi, kernel = make_reader()
    with pytest.raises(ValueError):
        reader.read_named_pipe_security_descriptor(0)
    assert advapi.calls == []


@pytest.mark.parametrize(
    "actual, message",
    [
        (snapshot(owner="S-1-5-21-1-2-3-9999"), "owner"),
        (snapshot(control=SE_DACL_PRESENT), "protected"),
        (snapshot(control=0), "no DACL"),
        (snapshot(dacl_present=False), "no DACL"),
        (snapshot(dacl_defaulted=True), "Defaulted"),
        (snapshot(owner_defaulted=True), "Defaulted owner"),
        (snapshot(control=SE_DACL_PRESENT | SE_DACL_PROTECTED | SE_OWNER_DEFAULTED), "Defaulted owner"),
        (snapshot(acl_revision=4), "revision"),
        (snapshot(aces=(AceSnapshot(1, 0, 20, 1, "S-1-5-21-1-2-3-1001"),)), "ACE count"),
        (snapshot(aces=(
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 1, 20, GENERIC_READ | GENERIC_WRITE,
                        "S-1-5-21-1-2-3-1001"),
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                        "S-1-5-21-1-2-3-1002"),
        )), "flags"),
        (snapshot(aces=(
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, GENERIC_READ,
                        "S-1-5-21-1-2-3-1001"),
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                        "S-1-5-21-1-2-3-1002"),
        )), "mask"),
        (snapshot(aces=(
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, GENERIC_READ | GENERIC_WRITE,
                        "S-1-5-21-1-2-3-1001"),
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                        "S-1-5-21-1-2-3-9999"),
        )), "trustee"),
    ],
)
def test_verifier_rejects_mismatched_owner_or_dacl(actual, message):
    with pytest.raises(SandboxSetupError, match=message):
        verify_named_pipe_security_descriptor(
            actual,
            expected_owner_sid="S-1-5-21-1-2-3-1001",
            expected_aces=expected(),
        )


def test_verifier_accepts_exact_protected_owner_and_ordered_aces():
    verify_named_pipe_security_descriptor(
        snapshot(), expected_owner_sid="S-1-5-21-1-2-3-1001",
        expected_aces=expected(),
    )


def test_verifier_rejects_unknown_ace_type_and_duplicate_expected_principals():
    unknown = snapshot(aces=(
        AceSnapshot(5, 0, 24, None, None),
        AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                    "S-1-5-21-1-2-3-1002"),
    ))
    with pytest.raises(SandboxSetupError, match="not a basic"):
        verify_named_pipe_security_descriptor(
            unknown, expected_owner_sid="S-1-5-21-1-2-3-1001",
            expected_aces=expected(),
        )
    with pytest.raises(ValueError, match="duplicate"):
        verify_named_pipe_security_descriptor(
            snapshot(), expected_owner_sid="S-1-5-21-1-2-3-1001",
            expected_aces=(
                ExpectedAce("S-1-5-21-1-2-3-1001", 1),
                ExpectedAce("S-1-5-21-1-2-3-1001", 2),
            ),
        )


def test_verifier_rejects_inherited_or_extra_ace():
    extra = snapshot(aces=(
        *snapshot().aces,
        AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, 1, "S-1-1-0"),
    ))
    with pytest.raises(SandboxSetupError, match="ACE count"):
        verify_named_pipe_security_descriptor(
            extra, expected_owner_sid="S-1-5-21-1-2-3-1001",
            expected_aces=expected(),
        )
