from __future__ import annotations

import ctypes
import struct

import pytest

from wds_optimizer.algorithm_api.sandbox.service_win32_raw_dacl_api import (
    DACL_SECURITY_INFORMATION,
    PROTECTED_DACL_SECURITY_INFORMATION,
    SE_FILE_OBJECT,
    Win32RawDaclApi,
)
from wds_optimizer.algorithm_api.sandbox.worker_file_access_acl_lease import (
    WorkerAclLeaseError,
)


class Fn:
    def __init__(self, callback=None, result=1):
        self.callback = callback
        self.result = result
        self.argtypes = None
        self.restype = None
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.callback(*args) if self.callback else self.result


class FakeApis:
    def __init__(self, *, null_dacl=False):
        self.owner_sid = bytes((1, 5, 0, 0, 0, 0, 0, 5)) + struct.pack("<IIIII", 21, 1, 2, 3, 1001)
        opaque_ace = bytes((0x7F, 0x55, 8, 0)) + b"ABCD"
        # AclSize includes unused capacity; AclBytesInUse does not.
        self.acl = bytearray(struct.pack("<BBHHH", 2, 0, 20, 1, 0) + opaque_ace + b"FREE")
        self.descriptor = ctypes.create_string_buffer(64)
        self.owner_buffer = ctypes.create_string_buffer(self.owner_sid)
        self.acl_buffer = ctypes.create_string_buffer(bytes(self.acl))
        self.sid_string = ctypes.create_unicode_buffer("S-1-5-21-1-2-3-1001")
        self.null_dacl = null_dacl
        self.local_free_count = 0

        self.advapi = type("Advapi", (), {})()
        self.kernel = type("Kernel", (), {})()
        self.advapi.GetSecurityInfo = Fn(self.get_security_info)
        self.advapi.SetSecurityInfo = Fn(self.set_security_info, result=0)
        self.advapi.GetSecurityDescriptorOwner = Fn(self.get_owner)
        self.advapi.GetSecurityDescriptorDacl = Fn(self.get_dacl)
        self.advapi.GetSecurityDescriptorControl = Fn(self.get_control)
        self.advapi.GetAclInformation = Fn(self.get_acl_info)
        self.advapi.IsValidSid = Fn(result=1)
        self.advapi.GetLengthSid = Fn(result=len(self.owner_sid))
        self.advapi.ConvertSidToStringSidW = Fn(self.convert_sid)
        self.kernel.LocalFree = Fn(self.local_free, result=0)

    @staticmethod
    def _write_pointer(out, value):
        ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p)).contents.value = value

    def get_security_info(self, handle, object_type, info, owner, group, dacl, sacl, descriptor_out):
        assert handle.value == 0x1234
        assert object_type == SE_FILE_OBJECT
        assert info == 0x00000001 | DACL_SECURITY_INFORMATION
        self._write_pointer(descriptor_out, ctypes.addressof(self.descriptor))
        return 0

    def get_owner(self, descriptor, owner_out, defaulted_out):
        self._write_pointer(owner_out, ctypes.addressof(self.owner_buffer))
        ctypes.cast(defaulted_out, ctypes.POINTER(ctypes.c_int)).contents.value = 0
        return 1

    def get_dacl(self, descriptor, present_out, dacl_out, defaulted_out):
        ctypes.cast(present_out, ctypes.POINTER(ctypes.c_int)).contents.value = 1
        self._write_pointer(dacl_out, 0 if self.null_dacl else ctypes.addressof(self.acl_buffer))
        ctypes.cast(defaulted_out, ctypes.POINTER(ctypes.c_int)).contents.value = 0
        return 1

    def get_control(self, descriptor, control_out, revision_out):
        ctypes.cast(control_out, ctypes.POINTER(ctypes.c_ushort)).contents.value = 0x1004
        ctypes.cast(revision_out, ctypes.POINTER(ctypes.c_uint32)).contents.value = 1
        return 1

    def get_acl_info(self, dacl, info_out, info_size, info_class):
        class Info(ctypes.Structure):
            _fields_ = [
                ("AceCount", ctypes.c_uint32),
                ("AclBytesInUse", ctypes.c_uint32),
                ("AclBytesFree", ctypes.c_uint32),
            ]
        info = ctypes.cast(info_out, ctypes.POINTER(Info)).contents
        info.AceCount = 1
        info.AclBytesInUse = 16
        info.AclBytesFree = 4
        return 1

    def convert_sid(self, sid, out):
        self._write_pointer(out, ctypes.addressof(self.sid_string))
        return 1

    def local_free(self, pointer):
        self.local_free_count += 1
        return 0

    def set_security_info(self, handle, object_type, info, owner, group, dacl, sacl):
        assert handle.value == 0x1234
        assert object_type == SE_FILE_OBJECT
        assert info == DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        address = ctypes.cast(dacl, ctypes.c_void_p).value
        header = ctypes.string_at(address, 8)
        revision, _sbz1, acl_size, count, _sbz2 = struct.unpack("<BBHHH", header)
        assert revision == 2
        assert acl_size >= 8
        assert count >= 0
        return 0


def make_api(fake=None):
    fake = fake or FakeApis()
    return Win32RawDaclApi(fake.advapi, fake.kernel, last_error=lambda: 5), fake


def test_reads_raw_acl_bytes_without_rebuilding_or_dropping_opaque_ace():
    api, fake = make_api()
    result = api.read_file_dacl(0x1234)
    assert result.owner_sid == "S-1-5-21-1-2-3-1001"
    assert result.dacl_bytes[8:16] == bytes(fake.acl[8:16])
    assert int.from_bytes(result.dacl_bytes[2:4], "little") == 16
    assert len(result.dacl_bytes) == 16
    assert result.dacl_protected
    assert fake.local_free_count == 2


def test_rejects_null_dacl_and_frees_descriptor():
    api, fake = make_api(FakeApis(null_dacl=True))
    with pytest.raises(WorkerAclLeaseError, match="Absent, NULL"):
        api.read_file_dacl(0x1234)
    assert fake.local_free_count == 2


def test_writes_only_dacl_and_explicit_protection_state():
    api, fake = make_api()
    acl = struct.pack("<BBHHH", 2, 0, 8, 0, 0)
    api.write_file_dacl(0x1234, acl, protected=True)
    assert len(fake.advapi.SetSecurityInfo.calls) == 1


def test_rejects_invalid_handle_and_malformed_dacl_before_native_write():
    api, fake = make_api()
    with pytest.raises(ValueError):
        api.read_file_dacl(0)
    with pytest.raises(WorkerAclLeaseError):
        api.write_file_dacl(0x1234, b"bad", protected=True)
    assert fake.advapi.SetSecurityInfo.calls == []
