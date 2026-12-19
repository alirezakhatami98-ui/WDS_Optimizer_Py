from __future__ import annotations

import ctypes
import os
import sys
import uuid

from wds_optimizer.algorithm_api.sandbox.service_win32_token_identity_api import (
    Win32TokenIdentityApi,
)
from wds_optimizer.algorithm_api.sandbox.service_win32_named_pipe_api import (
    Win32NamedPipeApi,
)
from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_security import (
    RestrictivePipeDacl,
    build_named_pipe_security_attributes,
)

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
    ACCESS_ALLOWED_ACE_TYPE,
    ACL_REVISION,
    DACL_SECURITY_INFORMATION,
    CREATOR_PIPE_ACCESS_MASK,
    FILE_GENERIC_READ,
    SE_FILE_OBJECT,
    SE_KERNEL_OBJECT,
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
    verify_protected_file_object_security_descriptor,
)


class FakeFunction:
    def __init__(self, name, owner):
        self.name = name
        self.owner = owner
        self.argtypes = None
        self.restype = None
        self.callback = None

    def __call__(self, *args):
        self.owner.calls.append((self.name, args))
        if self.callback is not None:
            return self.callback(*args)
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
    owner_defaulted=False,
    acl_revision=ACL_REVISION,
    aces=None,
):
    entries = aces or (
        AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, CREATOR_PIPE_ACCESS_MASK,
                    "S-1-5-21-1-2-3-1001"),
        AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                    "S-1-5-21-1-2-3-1002"),
    )
    return SecurityDescriptorSnapshot(
        owner_sid=owner,
        owner_defaulted=owner_defaulted,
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
        ExpectedAce("S-1-5-21-1-2-3-1001", CREATOR_PIPE_ACCESS_MASK),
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
    assert call[1][1] == SE_KERNEL_OBJECT  # Named Pipe handle security is queried as a kernel object.
    assert call[1][2] == OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    assert kernel.calls[-1][0] == "LocalFree"
    assert kernel.calls[-1][1][0].value == 0x7770


def test_get_security_info_failure_releases_any_partial_descriptor():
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


def test_get_security_info_error_remains_primary_when_partial_cleanup_fails():
    reader, advapi, kernel = make_reader()

    def get_info_failure(*args):
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x8881
        return 5

    advapi.GetSecurityInfo.callback = get_info_failure
    kernel.results["LocalFree"] = 0x9999

    with pytest.raises(Win32SecurityDescriptorError, match="GetSecurityInfo failed with Win32 error 5") as caught:
        reader.read_named_pipe_security_descriptor(0x1234)

    assert isinstance(caught.value.__cause__, Win32SecurityDescriptorError)
    assert "LocalFree" in str(caught.value.__cause__)
    assert kernel.calls[-1][1][0].value == 0x8881


def test_get_security_info_success_with_null_descriptor_is_rejected_without_free():
    reader, advapi, kernel = make_reader()
    advapi.GetSecurityInfo.callback = lambda *_args: 0

    with pytest.raises(Win32SecurityDescriptorError, match="without returning"):
        reader.read_named_pipe_security_descriptor(0x1234)

    assert kernel.calls == []


@pytest.mark.parametrize(
    "failure_at, message",
    [
        ("GetSecurityDescriptorOwner", "GetSecurityDescriptorOwner"),
        ("GetSecurityDescriptorControl", "GetSecurityDescriptorControl"),
        ("GetSecurityDescriptorDacl", "GetSecurityDescriptorDacl"),
        ("GetAclInformation", "GetAclInformation"),
    ],
)
def test_descriptor_is_freed_once_when_each_descriptor_reader_stage_fails(
    failure_at, message
):
    import struct

    reader, advapi, kernel = make_reader()
    descriptor_address = 0x7770
    sid_bytes = bytes([1, 1, 0, 0, 0, 0, 0, 5]) + struct.pack("<I", 21)
    sid_buffer = ctypes.create_string_buffer(sid_bytes)
    sid_text = ctypes.create_unicode_buffer("S-1-5-21")
    acl_bytes = struct.pack("<BBHHH", ACL_REVISION, 0, 8, 0, 0)
    acl_buffer = ctypes.create_string_buffer(acl_bytes)
    kernel.results["LocalFree"] = 0

    def get_security_info(*args):
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = descriptor_address
        return 0

    def get_owner(_descriptor, owner_out, defaulted_out):
        ctypes.cast(owner_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(sid_buffer)
        ctypes.cast(defaulted_out, ctypes.POINTER(ctypes.c_int)).contents.value = 0
        return 0 if failure_at == "GetSecurityDescriptorOwner" else 1

    def get_control(_descriptor, control_out, revision_out):
        ctypes.cast(control_out, ctypes.POINTER(ctypes.c_ushort)).contents.value = SE_DACL_PRESENT | SE_DACL_PROTECTED
        ctypes.cast(revision_out, ctypes.POINTER(ctypes.c_uint32)).contents.value = 1
        return 0 if failure_at == "GetSecurityDescriptorControl" else 1

    def get_dacl(_descriptor, present_out, dacl_out, defaulted_out):
        ctypes.cast(present_out, ctypes.POINTER(ctypes.c_int)).contents.value = 1
        ctypes.cast(dacl_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(acl_buffer)
        ctypes.cast(defaulted_out, ctypes.POINTER(ctypes.c_int)).contents.value = 0
        return 0 if failure_at == "GetSecurityDescriptorDacl" else 1

    def get_acl_info(_acl, info_out, _length, _info_class):
        if failure_at == "GetAclInformation":
            return 0
        values = ctypes.cast(info_out, ctypes.POINTER(ctypes.c_uint32))
        values[0] = 0
        values[1] = 8
        values[2] = 0
        return 1

    def convert_sid(_sid, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(sid_text)
        return 1

    advapi.GetSecurityInfo.callback = get_security_info
    advapi.GetSecurityDescriptorOwner.callback = get_owner
    advapi.GetSecurityDescriptorControl.callback = get_control
    advapi.GetSecurityDescriptorDacl.callback = get_dacl
    advapi.GetAclInformation.callback = get_acl_info
    advapi.IsValidSid.callback = lambda *_args: 1
    advapi.GetLengthSid.callback = lambda *_args: len(sid_bytes)
    advapi.ConvertSidToStringSidW.callback = convert_sid

    with pytest.raises(Win32SecurityDescriptorError, match=message):
        reader.read_named_pipe_security_descriptor(0x1234)

    freed = [call[1][0].value for call in kernel.calls if call[0] == "LocalFree"]
    assert freed.count(descriptor_address) == 1
    if failure_at == "GetSecurityDescriptorOwner":
        assert len(freed) == 1
    else:
        assert freed.count(ctypes.addressof(sid_text)) == 1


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
        (snapshot(acl_revision=4), "revision"),
        (snapshot(aces=(AceSnapshot(1, 0, 20, 1, "S-1-5-21-1-2-3-1001"),)), "ACE count"),
        (snapshot(aces=(
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 1, 20, CREATOR_PIPE_ACCESS_MASK,
                        "S-1-5-21-1-2-3-1001"),
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                        "S-1-5-21-1-2-3-1002"),
        )), "flags"),
        (snapshot(aces=(
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, FILE_GENERIC_READ,
                        "S-1-5-21-1-2-3-1001"),
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, PIPE_CLIENT_DATA_ACCESS,
                        "S-1-5-21-1-2-3-1002"),
        )), "mask"),
        (snapshot(aces=(
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, CREATOR_PIPE_ACCESS_MASK,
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


def test_reader_parses_owner_control_and_each_allowed_ace_then_frees_allocations():
    import struct

    owner_sid_bytes = bytes([1, 1, 0, 0, 0, 0, 0, 5]) + struct.pack("<I", 21)
    client_sid_bytes = bytes([1, 1, 0, 0, 0, 0, 0, 5]) + struct.pack("<I", 22)
    owner_sid = ctypes.create_string_buffer(owner_sid_bytes)
    ace1 = struct.pack("<BBHI", ACCESS_ALLOWED_ACE_TYPE, 0, 8 + len(owner_sid_bytes),
                       CREATOR_PIPE_ACCESS_MASK) + owner_sid_bytes
    ace2 = struct.pack("<BBHI", ACCESS_ALLOWED_ACE_TYPE, 0, 8 + len(client_sid_bytes),
                       PIPE_CLIENT_DATA_ACCESS) + client_sid_bytes
    acl_bytes = (
        struct.pack("<BBHHH", ACL_REVISION, 0, 8 + len(ace1) + len(ace2), 2, 0)
        + ace1 + ace2
    )
    acl = ctypes.create_string_buffer(acl_bytes)
    client_sid = ctypes.create_string_buffer(client_sid_bytes)
    owner_string = ctypes.create_unicode_buffer("S-1-5-21")
    client_string = ctypes.create_unicode_buffer("S-1-5-22")
    descriptor_address = 0x7770

    reader, advapi, kernel = make_reader()
    kernel.results["LocalFree"] = 0

    def get_security_info(*args):
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = descriptor_address
        return 0

    def get_owner(_descriptor, owner_out, defaulted_out):
        ctypes.cast(owner_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(owner_sid)
        ctypes.cast(defaulted_out, ctypes.POINTER(ctypes.c_int)).contents.value = 0
        return 1

    def get_control(_descriptor, control_out, revision_out):
        ctypes.cast(control_out, ctypes.POINTER(ctypes.c_ushort)).contents.value = (
            SE_DACL_PRESENT | SE_DACL_PROTECTED
        )
        ctypes.cast(revision_out, ctypes.POINTER(ctypes.c_uint32)).contents.value = 1
        return 1

    def get_dacl(_descriptor, present_out, dacl_out, defaulted_out):
        ctypes.cast(present_out, ctypes.POINTER(ctypes.c_int)).contents.value = 1
        ctypes.cast(dacl_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(acl)
        ctypes.cast(defaulted_out, ctypes.POINTER(ctypes.c_int)).contents.value = 0
        return 1

    def get_acl_info(_acl, info_out, _length, _info_class):
        values = ctypes.cast(info_out, ctypes.POINTER(ctypes.c_uint32))
        values[0] = 2
        values[1] = len(acl_bytes)
        values[2] = 0
        return 1

    def get_ace(_acl, index, ace_out):
        offset = 8 + (0 if index == 0 else len(ace1))
        ctypes.cast(ace_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = (
            ctypes.addressof(acl) + offset
        )
        return 1

    def is_valid_sid(_sid):
        return 1

    def get_length_sid(_sid):
        return len(owner_sid_bytes)

    def convert_sid(sid_pointer, string_out):
        address = sid_pointer.value if isinstance(sid_pointer, ctypes.c_void_p) else int(sid_pointer)
        sid_value = ctypes.string_at(address, len(owner_sid_bytes))
        if sid_value == owner_sid_bytes:
            result = owner_string
        elif sid_value == client_sid_bytes:
            result = client_string
        else:
            raise AssertionError("ConvertSidToStringSidW received an unexpected SID address.")
        ctypes.cast(string_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(result)
        return 1

    advapi.GetSecurityInfo.callback = get_security_info
    advapi.GetSecurityDescriptorOwner.callback = get_owner
    advapi.GetSecurityDescriptorControl.callback = get_control
    advapi.GetSecurityDescriptorDacl.callback = get_dacl
    advapi.GetAclInformation.callback = get_acl_info
    advapi.GetAce.callback = get_ace
    advapi.IsValidSid.callback = is_valid_sid
    advapi.GetLengthSid.callback = get_length_sid
    advapi.ConvertSidToStringSidW.callback = convert_sid

    actual = reader.read_named_pipe_security_descriptor(0x1234)
    assert actual.owner_sid == "S-1-5-21"
    assert actual.owner_defaulted is False
    assert actual.dacl_present is True
    assert actual.dacl_defaulted is False
    assert actual.acl_revision == ACL_REVISION
    assert actual.ace_count == 2
    assert actual.aces[0].access_mask == CREATOR_PIPE_ACCESS_MASK
    assert actual.aces[0].trustee_sid == "S-1-5-21"
    assert actual.aces[1].access_mask == PIPE_CLIENT_DATA_ACCESS
    assert actual.aces[1].trustee_sid == "S-1-5-22"
    assert len([call for call in kernel.calls if call[0] == "LocalFree"]) == 4


@pytest.mark.parametrize(
    "address, offset, message",
    [
        (0x2000, 8, "expected ACL sequence"),
        (0x1004, 8, "expected ACL sequence"),
        (0x101e, 30, "complete ACE header"),
        (0x1010, 8, "expected ACL sequence"),
    ],
)
def test_ace_pointer_is_rejected_before_dereference(address, offset, message):
    from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
        _validate_ace_location,
    )

    with pytest.raises(Win32SecurityDescriptorError, match=message):
        _validate_ace_location(
            acl_base=0x1000,
            acl_size=64,
            bytes_in_use=32,
            expected_offset=offset,
            ace_address=address,
            index=0,
        )


@pytest.mark.parametrize(
    "header, available, expected, message",
    [
        (bytes([1, 1, 0, 0, 0, 0, 0, 5]), 12, 12, None),
        (bytes([1, 2, 0, 0, 0, 0, 0, 5]), 12, None, "exceeds its ACE bounds"),
        (bytes([2, 1, 0, 0, 0, 0, 0, 5]), 12, None, "invalid SID header"),
        (bytes([1, 16, 0, 0, 0, 0, 0, 5]), 72, None, "invalid SID header"),
    ],
)
def test_sid_header_length_is_bounded_before_win32_sid_calls(
    header, available, expected, message
):
    from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
        _sid_payload_length,
    )

    if message:
        with pytest.raises(Win32SecurityDescriptorError, match=message):
            _sid_payload_length(header, available=available, index=0)
    else:
        assert _sid_payload_length(header, available=available, index=0) == expected


def test_sid_conversion_failure_frees_non_null_output_pointer():
    reader, advapi, kernel = make_reader()
    sid = ctypes.create_string_buffer(bytes([1, 1, 0, 0, 0, 0, 0, 5, 21, 0, 0, 0]))
    allocated_string = ctypes.create_unicode_buffer("S-1-5-21")
    kernel.results["LocalFree"] = 0

    advapi.GetLengthSid.callback = lambda _sid: 12

    def convert_failure(_sid, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p)).contents.value = (
            ctypes.addressof(allocated_string)
        )
        return 0

    advapi.ConvertSidToStringSidW.callback = convert_failure
    with pytest.raises(Win32SecurityDescriptorError, match="ConvertSidToStringSidW"):
        reader._sid_to_string(ctypes.addressof(sid))

    assert [call[0] for call in kernel.calls] == ["LocalFree"]
    assert kernel.calls[0][1][0].value == ctypes.addressof(allocated_string)


def test_sid_conversion_surfaces_local_free_failure():
    reader, advapi, kernel = make_reader()
    sid = ctypes.create_string_buffer(bytes([1, 1, 0, 0, 0, 0, 0, 5, 21, 0, 0, 0]))
    allocated_string = ctypes.create_unicode_buffer("S-1-5-21")
    advapi.GetLengthSid.callback = lambda _sid: 12

    def convert_success(_sid, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p)).contents.value = (
            ctypes.addressof(allocated_string)
        )
        return 1

    advapi.ConvertSidToStringSidW.callback = convert_success
    kernel.results["LocalFree"] = 0x9999

    with pytest.raises(Win32SecurityDescriptorError, match="LocalFree"):
        reader._sid_to_string(ctypes.addressof(sid))


def test_descriptor_cleanup_failure_is_not_silently_ignored():
    reader, advapi, kernel = make_reader()

    def get_security_info(*args):
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x7770
        return 0

    advapi.GetSecurityInfo.callback = get_security_info
    advapi.GetSecurityDescriptorOwner.callback = lambda *_args: 0
    kernel.results["LocalFree"] = 0x9999

    with pytest.raises(Win32SecurityDescriptorError, match="LocalFree") as caught:
        reader.read_named_pipe_security_descriptor(0x1234)

    assert isinstance(caught.value.__context__, Win32SecurityDescriptorError)
    assert "GetSecurityDescriptorOwner" in str(caught.value.__context__)


def test_verifier_accepts_defaulted_owner_when_sid_matches_token_owner():
    # A Named Pipe created from an SDDL descriptor without an explicit O:
    # owner can legitimately receive the creating token's TOKEN_OWNER SID.
    # The defaulted flag is diagnostic; exact SID equality is authoritative.
    candidate = snapshot(
        owner_defaulted=True,
        control=SE_DACL_PRESENT | SE_DACL_PROTECTED | SE_OWNER_DEFAULTED,
    )
    verify_named_pipe_security_descriptor(
        candidate,
        expected_owner_sid="S-1-5-21-1-2-3-1001",
        expected_aces=expected(),
    )


@pytest.mark.skipif(sys.platform != "win32", reason="native Windows Named Pipe DACL read-back")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NAMED_PIPE_DACL_TESTS") != "1",
    reason="Opt-in native local Named Pipe DACL read-back probe",
)
def test_native_named_pipe_effective_dacl_matches_explicit_policy():
    """Create one disposable local pipe and read back its effective owner/DACL."""
    from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
        ACCESS_ALLOWED_ACE_TYPE,
        CREATOR_PIPE_ACCESS_MASK,
        PIPE_CLIENT_DATA_ACCESS,
        SE_DACL_PRESENT,
        SE_DACL_PROTECTED,
        Win32SecurityDescriptorApi,
    )

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    pipe_api = Win32NamedPipeApi(kernel32, last_error=ctypes.get_last_error)
    descriptor_api = Win32SecurityDescriptorApi(
        advapi32, kernel32, last_error=ctypes.get_last_error
    )
    policy = RestrictivePipeDacl(
        service_sid="S-1-5-18",
        allowed_user_sids=("S-1-5-18",),
    )
    descriptor = build_named_pipe_security_attributes(policy)
    pipe_handle = None
    try:
        pipe_name = rf"\\.\pipe\wds-dacl-probe-{uuid.uuid4().hex}"
        pipe_handle = pipe_api.create_local_duplex_server(
            pipe_name,
            security_attributes=ctypes.addressof(descriptor.security_attributes),
        )
        # SECURITY_ATTRIBUTES is needed only for the synchronous create call;
        # the kernel object retains its own effective security descriptor.
        descriptor.close()
        actual = descriptor_api.read_named_pipe_security_descriptor(pipe_handle)
        assert actual.owner_sid
        assert actual.dacl_present
        assert actual.control & SE_DACL_PRESENT
        assert actual.control & SE_DACL_PROTECTED
        assert not actual.dacl_defaulted
        assert actual.ace_count == 2
        assert len(actual.aces) == 2
        assert [ace.ace_type for ace in actual.aces] == [
            ACCESS_ALLOWED_ACE_TYPE,
            ACCESS_ALLOWED_ACE_TYPE,
        ]
        assert [ace.ace_flags for ace in actual.aces] == [0, 0]
        assert [ace.trustee_sid for ace in actual.aces] == [
            "S-1-5-18",
            "S-1-5-18",
        ]
        assert [ace.access_mask for ace in actual.aces] == [
            CREATOR_PIPE_ACCESS_MASK,
            PIPE_CLIENT_DATA_ACCESS,
        ]
    finally:
        if pipe_handle is not None:
            pipe_api.close_handle(pipe_handle)
        descriptor.close()



@pytest.mark.skipif(sys.platform != "win32", reason="native Windows runtime-identity Named Pipe DACL read-back")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_NAMED_PIPE_DACL_TESTS") != "1",
    reason="Opt-in native local Named Pipe DACL read-back probe",
)
def test_native_named_pipe_effective_dacl_matches_current_process_token_identity():
    """Verify a disposable pipe DACL against current-process owner and logon SIDs."""
    from wds_optimizer.algorithm_api.sandbox.service_win32_security_descriptor_api import (
        CREATOR_PIPE_ACCESS_MASK,
        PIPE_CLIENT_DATA_ACCESS,
        Win32SecurityDescriptorApi,
    )

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    token_api = Win32TokenIdentityApi(
        kernel32, advapi32, last_error=ctypes.get_last_error
    )
    identity = token_api.read_current_process_identity()

    pipe_api = Win32NamedPipeApi(kernel32, last_error=ctypes.get_last_error)
    descriptor_api = Win32SecurityDescriptorApi(
        advapi32, kernel32, last_error=ctypes.get_last_error
    )
    policy = RestrictivePipeDacl(
        service_sid=identity.owner_sid,
        allowed_user_sids=(identity.logon_sid,),
    )
    descriptor = build_named_pipe_security_attributes(policy)
    pipe_handle = None
    try:
        pipe_name = rf"\\.\pipe\wds-dacl-runtime-{uuid.uuid4().hex}"
        pipe_handle = pipe_api.create_local_duplex_server(
            pipe_name,
            security_attributes=ctypes.addressof(descriptor.security_attributes),
        )
        descriptor.close()
        actual = descriptor_api.read_named_pipe_security_descriptor(pipe_handle)
        verify_named_pipe_security_descriptor(
            actual,
            expected_owner_sid=identity.owner_sid,
            expected_aces=(
                ExpectedAce(identity.owner_sid, CREATOR_PIPE_ACCESS_MASK),
                ExpectedAce(identity.logon_sid, PIPE_CLIENT_DATA_ACCESS),
            ),
        )
        assert actual.dacl_present
        assert actual.ace_count == 2
        assert [ace.ace_type for ace in actual.aces] == [
            ACCESS_ALLOWED_ACE_TYPE,
            ACCESS_ALLOWED_ACE_TYPE,
        ]
        assert [ace.ace_flags for ace in actual.aces] == [0, 0]
    finally:
        if pipe_handle is not None:
            pipe_api.close_handle(pipe_handle)
        descriptor.close()


def test_file_object_descriptor_uses_se_file_object_and_frees_descriptor():
    reader, advapi, kernel = make_reader()
    descriptor_address = 0x7771

    def get_security_info(*args):
        ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_void_p)).contents.value = descriptor_address
        return 0

    advapi.GetSecurityInfo.callback = get_security_info
    advapi.GetSecurityDescriptorOwner.callback = lambda *_args: 0
    kernel.results["LocalFree"] = 0

    with pytest.raises(Win32SecurityDescriptorError, match="GetSecurityDescriptorOwner"):
        reader.read_file_object_security_descriptor(0x2345)

    call = next(item for item in advapi.calls if item[0] == "GetSecurityInfo")
    assert call[1][0].value == 0x2345
    assert call[1][1] == SE_FILE_OBJECT
    assert call[1][2] == OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    assert kernel.calls[-1][0] == "LocalFree"
    assert kernel.calls[-1][1][0].value == descriptor_address


def test_security_descriptor_rejects_unknown_object_type_before_native_call():
    reader, advapi, kernel = make_reader()

    with pytest.raises(ValueError, match="object_type"):
        reader.read_security_descriptor(0x2345, object_type=999)

    assert advapi.calls == []
    assert kernel.calls == []


def test_security_descriptor_rejects_boolean_object_type_before_native_call():
    reader, advapi, kernel = make_reader()

    with pytest.raises(ValueError, match="object_type"):
        reader.read_security_descriptor(0x2345, object_type=True)

    assert advapi.calls == []
    assert kernel.calls == []



def _filesystem_policy_aces():
    return (
        ExpectedAce("S-1-5-18", 0x001F01FF),
        ExpectedAce("S-1-5-80-1-2-3-4-5", 0x001200A0),
    )


def _filesystem_snapshot(**overrides):
    values = {
        "owner": "S-1-5-18",
        "control": SE_DACL_PRESENT | SE_DACL_PROTECTED,
        "aces": (
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, 0x001F01FF, "S-1-5-18"),
            AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, 0x001200A0, "S-1-5-80-1-2-3-4-5"),
        ),
    }
    values.update(overrides)
    return snapshot(**values)


def test_protected_file_object_policy_accepts_exact_noninherited_allow_list():
    verify_protected_file_object_security_descriptor(
        _filesystem_snapshot(),
        expected_owner_sid="S-1-5-18",
        expected_aces=_filesystem_policy_aces(),
    )


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"owner_defaulted": True}, "Defaulted owner"),
        ({"control": SE_DACL_PRESENT}, "not protected"),
        ({"dacl_defaulted": True}, "Defaulted DACL"),
        ({"control": SE_DACL_PROTECTED}, "no DACL"),
        ({"acl_revision": ACL_REVISION + 1}, "revision"),
    ],
)
def test_protected_file_object_policy_rejects_untrusted_descriptor_metadata(overrides, message):
    with pytest.raises(SandboxSetupError, match=message):
        verify_protected_file_object_security_descriptor(
            _filesystem_snapshot(**overrides),
            expected_owner_sid="S-1-5-18",
            expected_aces=_filesystem_policy_aces(),
        )


@pytest.mark.parametrize(
    "ace, message",
    [
        (AceSnapshot(1, 0, 20, 0x001F01FF, "S-1-5-18"), "not a basic access-allowed"),
        (AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0x02, 20, 0x001F01FF, "S-1-5-18"), "inheritance or audit"),
        (AceSnapshot(ACCESS_ALLOWED_ACE_TYPE, 0, 20, 0x001F01FE, "S-1-5-18"), "access mask"),
    ],
)
def test_protected_file_object_policy_rejects_noncanonical_aces(ace, message):
    current = _filesystem_snapshot()
    altered = SecurityDescriptorSnapshot(
        owner_sid=current.owner_sid,
        owner_defaulted=current.owner_defaulted,
        control=current.control,
        descriptor_revision=current.descriptor_revision,
        dacl_present=current.dacl_present,
        dacl_defaulted=current.dacl_defaulted,
        acl_revision=current.acl_revision,
        ace_count=2,
        aces=(ace, current.aces[1]),
    )
    with pytest.raises(SandboxSetupError, match=message):
        verify_protected_file_object_security_descriptor(
            altered,
            expected_owner_sid="S-1-5-18",
            expected_aces=_filesystem_policy_aces(),
        )


def test_protected_file_object_policy_rejects_wrong_owner_and_ace_order():
    current = _filesystem_snapshot()
    with pytest.raises(SandboxSetupError, match="owner"):
        verify_protected_file_object_security_descriptor(
            _filesystem_snapshot(owner="S-1-5-32-544"),
            expected_owner_sid="S-1-5-18",
            expected_aces=_filesystem_policy_aces(),
        )
    reordered = SecurityDescriptorSnapshot(
        owner_sid=current.owner_sid,
        owner_defaulted=current.owner_defaulted,
        control=current.control,
        descriptor_revision=current.descriptor_revision,
        dacl_present=current.dacl_present,
        dacl_defaulted=current.dacl_defaulted,
        acl_revision=current.acl_revision,
        ace_count=2,
        aces=tuple(reversed(current.aces)),
    )
    with pytest.raises(SandboxSetupError, match="trustee SID"):
        verify_protected_file_object_security_descriptor(
            reordered,
            expected_owner_sid="S-1-5-18",
            expected_aces=_filesystem_policy_aces(),
        )
