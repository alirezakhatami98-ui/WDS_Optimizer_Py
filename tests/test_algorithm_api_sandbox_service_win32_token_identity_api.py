from __future__ import annotations

import ctypes
import os
import re
import sys
import struct
import threading

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_token_identity_api import (
    ERROR_INSUFFICIENT_BUFFER,
    MAX_TOKEN_INFORMATION_BYTES,
    SE_GROUP_LOGON_ID,
    TOKEN_GROUPS_CLASS,
    TOKEN_OWNER_CLASS,
    TOKEN_QUERY,
    Win32TokenIdentityApi,
    Win32TokenIdentityError,
    _SID_AND_ATTRIBUTES,
    _TOKEN_GROUPS,
    _TOKEN_OWNER,
)


OWNER_SID = bytes([1, 1, 0, 0, 0, 0, 0, 5]) + struct.pack("<I", 18)
LOGON_SID = bytes([1, 2, 0, 0, 0, 0, 0, 5]) + struct.pack("<II", 5, 12345)


class Fn:
    def __init__(self, callback=None, result=1):
        self.argtypes = None
        self.restype = None
        self.callback = callback
        self.result = result
        self.calls = 0

    def __call__(self, *args):
        self.calls += 1
        return self.callback(*args) if self.callback else self.result


class FakeApis:
    def __init__(self, *, group_attributes=SE_GROUP_LOGON_ID, group_count=1,
                 bad_owner_pointer=False, bad_group_pointer=False,
                 sizing_error=ERROR_INSUFFICIENT_BUFFER, close_result=1,
                 free_result=0):
        self.errors = []
        self.allocated_strings = []
        self.owner_size = ctypes.sizeof(_TOKEN_OWNER) + len(OWNER_SID)
        self.groups_size = (_TOKEN_GROUPS.Groups.offset + group_count * ctypes.sizeof(_SID_AND_ATTRIBUTES) + len(LOGON_SID))
        self.group_attributes = group_attributes
        self.group_count = group_count
        self.bad_owner_pointer = bad_owner_pointer
        self.bad_group_pointer = bad_group_pointer
        self.sizing_error = sizing_error
        self.close_result = close_result
        self.free_result = free_result

        self.kernel = type("Kernel", (), {})()
        self.kernel.GetCurrentProcess = Fn(result=ctypes.c_void_p(-1).value)
        self.kernel.CloseHandle = Fn(result=close_result)
        self.kernel.LocalFree = Fn(result=free_result)

        self.advapi = type("Advapi", (), {})()
        self.advapi.OpenProcessToken = Fn(self.open_token)
        self.advapi.GetTokenInformation = Fn(self.get_info)
        self.advapi.IsValidSid = Fn(result=1)
        self.advapi.GetLengthSid = Fn(self.sid_length)
        self.advapi.ConvertSidToStringSidW = Fn(self.convert_sid)

    def open_token(self, process, access, out):
        assert access == TOKEN_QUERY
        ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x1234
        return 1

    def sid_length(self, sid):
        address = sid.value
        header = ctypes.string_at(address, 8)
        return 8 + 4 * header[1]

    def convert_sid(self, sid, out):
        raw = ctypes.string_at(sid.value, self.sid_length(sid))
        value = "S-1-5-18" if raw == OWNER_SID else "S-1-5-5-5-12345"
        storage = ctypes.create_unicode_buffer(value)
        self.allocated_strings.append(storage)
        ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(storage)
        return 1

    def get_info(self, token, info_class, output, output_size, returned):
        assert token.value == 0x1234
        required = self.owner_size if info_class == TOKEN_OWNER_CLASS else self.groups_size
        returned_ptr = ctypes.cast(returned, ctypes.POINTER(ctypes.c_uint32))
        if not output:
            returned_ptr.contents.value = required
            self.errors.insert(0, self.sizing_error)
            return 0
        if output_size < required:
            self.errors.insert(0, 122)
            return 0
        base = ctypes.cast(output, ctypes.c_void_p).value
        returned_ptr.contents.value = required
        if info_class == TOKEN_OWNER_CLASS:
            owner_offset = ctypes.sizeof(_TOKEN_OWNER)
            owner_address = base + owner_offset
            if self.bad_owner_pointer:
                owner_address = base + required + 8
            ctypes.cast(base, ctypes.POINTER(_TOKEN_OWNER)).contents.Owner = owner_address
            ctypes.memmove(owner_address if not self.bad_owner_pointer else base + owner_offset,
                           OWNER_SID, len(OWNER_SID))
        else:
            groups = ctypes.cast(base, ctypes.POINTER(_TOKEN_GROUPS)).contents
            groups.GroupCount = self.group_count
            if self.group_count:
                sid_offset = _TOKEN_GROUPS.Groups.offset + self.group_count * ctypes.sizeof(_SID_AND_ATTRIBUTES)
                sid_address = base + sid_offset
                if self.bad_group_pointer:
                    sid_address = base + required + 8
                for index in range(self.group_count):
                    entry_address = base + _TOKEN_GROUPS.Groups.offset + index * ctypes.sizeof(_SID_AND_ATTRIBUTES)
                    entry = ctypes.cast(entry_address, ctypes.POINTER(_SID_AND_ATTRIBUTES)).contents
                    entry.Sid = sid_address
                    entry.Attributes = self.group_attributes if index == 0 else SE_GROUP_LOGON_ID
                ctypes.memmove(base + sid_offset, LOGON_SID, len(LOGON_SID))
        return 1

    def last_error(self):
        if self.kernel.LocalFree.calls and self.free_result:
            return 8
        return self.errors.pop(0) if self.errors else 0


def make_reader(fake=None):
    fake = fake or FakeApis()
    reader = Win32TokenIdentityApi(
        fake.kernel, fake.advapi, last_error=fake.last_error
    )
    return reader, fake


def test_constructor_only_configures_signatures_without_native_calls():
    reader, fake = make_reader()
    assert fake.kernel.GetCurrentProcess.calls == 0
    assert ctypes.sizeof(fake.advapi.OpenProcessToken.argtypes[1]) == ctypes.sizeof(ctypes.c_uint32)
    assert fake.advapi.GetTokenInformation.restype is ctypes.c_int


def test_reads_token_owner_and_unique_logon_sid_using_query_only_access():
    reader, fake = make_reader()
    result = reader.read_current_process_identity()
    assert result.owner_sid == "S-1-5-18"
    assert result.logon_sid == "S-1-5-5-5-12345"
    assert fake.kernel.CloseHandle.calls == 1
    assert fake.kernel.LocalFree.calls == 2


def test_unexpected_sizing_error_fails_closed():
    reader, fake = make_reader(FakeApis(sizing_error=5))
    with pytest.raises(Win32TokenIdentityError, match="error 5"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_zero_logon_sid_fails_closed_and_closes_token():
    reader, fake = make_reader(FakeApis(group_attributes=0))
    with pytest.raises(Win32TokenIdentityError, match="exactly one"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_multiple_logon_sid_entries_fail_closed():
    reader, fake = make_reader(FakeApis(group_count=2))
    with pytest.raises(Win32TokenIdentityError, match="exactly one"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_owner_sid_pointer_outside_returned_buffer_is_rejected():
    reader, fake = make_reader(FakeApis(bad_owner_pointer=True))
    with pytest.raises(Win32TokenIdentityError, match="outside"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_logon_sid_pointer_outside_returned_buffer_is_rejected():
    reader, fake = make_reader(FakeApis(bad_group_pointer=True))
    with pytest.raises(Win32TokenIdentityError, match="outside"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_oversized_token_information_buffer_is_rejected():
    class Oversized(FakeApis):
        def get_info(self, token, info_class, output, output_size, returned):
            if not output:
                ctypes.cast(returned, ctypes.POINTER(ctypes.c_uint32)).contents.value = MAX_TOKEN_INFORMATION_BYTES + 1
                self.errors.append(ERROR_INSUFFICIENT_BUFFER)
                return 0
            return 0
    fake = Oversized()
    reader = Win32TokenIdentityApi(fake.kernel, fake.advapi, last_error=fake.last_error)
    with pytest.raises(Win32TokenIdentityError, match="outside supported bounds"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_close_handle_failure_is_reported():
    reader, fake = make_reader(FakeApis(close_result=0))
    fake.errors.append(6)
    with pytest.raises(Win32TokenIdentityError, match="CloseHandle"):
        reader.read_current_process_identity()


def test_local_free_failure_is_not_silently_ignored():
    reader, fake = make_reader(FakeApis(free_result=0x9999))
    fake.errors.append(8)
    with pytest.raises(Win32TokenIdentityError, match="LocalFree"):
        reader.read_current_process_identity()




def test_open_process_token_failure_closes_unexpected_partial_handle():
    reader, fake = make_reader()

    def fail_with_partial_handle(_process, _access, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x1234
        fake.errors.insert(0, 5)
        return 0

    fake.advapi.OpenProcessToken.callback = fail_with_partial_handle
    with pytest.raises(Win32TokenIdentityError, match="OpenProcessToken.*error 5"):
        reader.read_current_process_identity()
    assert fake.kernel.CloseHandle.calls == 1


def test_partial_token_handle_cleanup_failure_is_chained_to_open_failure():
    reader, fake = make_reader(FakeApis(close_result=0))

    def fail_with_partial_handle(_process, _access, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x1234
        fake.errors.insert(0, 5)
        return 0

    fake.advapi.OpenProcessToken.callback = fail_with_partial_handle
    fake.errors.append(6)
    with pytest.raises(Win32TokenIdentityError, match="OpenProcessToken.*error 5") as caught:
        reader.read_current_process_identity()
    assert isinstance(caught.value.__cause__, Win32TokenIdentityError)
    assert "CloseHandle(partial token)" in str(caught.value.__cause__)


def test_invalid_sid_is_rejected_without_fabricating_a_win32_error():
    reader, fake = make_reader()
    fake.advapi.IsValidSid.callback = lambda _sid: 0

    with pytest.raises(Win32TokenIdentityError, match="not a valid SID"):
        reader.read_current_process_identity()

    assert fake.advapi.ConvertSidToStringSidW.calls == 0
    assert fake.kernel.CloseHandle.calls == 1

def test_native_token_calls_are_restricted_to_constructing_os_thread():
    reader, fake = make_reader()
    errors = []

    def invoke():
        try:
            reader.read_current_process_identity()
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=invoke)
    worker.start()
    worker.join()
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)
    assert "owner OS thread" in str(errors[0])
    assert fake.kernel.GetCurrentProcess.calls == 0



@pytest.mark.skipif(sys.platform != "win32", reason="native Windows token identity read")
@pytest.mark.skipif(
    os.environ.get("WDS_RUN_WINDOWS_TOKEN_IDENTITY_TESTS") != "1",
    reason="Opt-in native read-only current-process token identity probe",
)
def test_native_current_process_token_owner_and_logon_sid_are_readable():
    """Read current-process identity without printing or persisting SID values."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    reader = Win32TokenIdentityApi(
        kernel32, advapi32, last_error=ctypes.get_last_error
    )

    identity = reader.read_current_process_identity()

    sid_pattern = re.compile(r"S-1-\\d+(?:-\\d+)+\\Z")
    assert sid_pattern.fullmatch(identity.owner_sid)
    assert sid_pattern.fullmatch(identity.logon_sid)
    assert identity.owner_sid.startswith("S-1-")
    assert identity.logon_sid.startswith("S-1-")
