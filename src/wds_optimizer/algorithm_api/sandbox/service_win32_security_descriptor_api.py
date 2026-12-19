"""Read and verify effective security descriptors from already-open handles.

This module is an injected Win32 adapter plus pure policy verifiers. It does
not create objects, change security descriptors, inspect client tokens, or
authorize access. Returned descriptors are always freed with LocalFree,
including when parsing or verification fails.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import SandboxSetupError


SE_FILE_OBJECT = 1
SE_KERNEL_OBJECT = 6
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
SE_OWNER_DEFAULTED = 0x0001
SE_DACL_PRESENT = 0x0004
SE_DACL_PROTECTED = 0x1000
SE_DACL_DEFAULTED = 0x0008
ACL_REVISION = 2
ACL_SIZE_INFORMATION_CLASS = 2
ACCESS_ALLOWED_ACE_TYPE = 0
ACE_HEADER_SIZE = 4
ACCESS_ALLOWED_ACE_SID_OFFSET = 8
MAX_ACE_COUNT = 128
FILE_GENERIC_READ = 0x00120089
FILE_GENERIC_WRITE = 0x00120116
CREATOR_PIPE_ACCESS_MASK = FILE_GENERIC_READ | FILE_GENERIC_WRITE
PIPE_CLIENT_DATA_ACCESS = 0x00000003


class Win32SecurityDescriptorError(SandboxSetupError):
    """A Win32 security descriptor query or parse failed."""


@dataclass(frozen=True, slots=True)
class AceSnapshot:
    ace_type: int
    ace_flags: int
    ace_size: int
    access_mask: int | None
    trustee_sid: str | None


@dataclass(frozen=True, slots=True)
class SecurityDescriptorSnapshot:
    owner_sid: str
    owner_defaulted: bool
    control: int
    descriptor_revision: int
    dacl_present: bool
    dacl_defaulted: bool
    acl_revision: int
    ace_count: int
    aces: tuple[AceSnapshot, ...]


@dataclass(frozen=True, slots=True)
class ExpectedAce:
    trustee_sid: str
    access_mask: int


class _ACL_HEADER(ctypes.Structure):
    _fields_ = [
        ("AclRevision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("AclSize", ctypes.c_ushort),
        ("AceCount", ctypes.c_ushort),
        ("Sbz2", ctypes.c_ushort),
    ]


class _ACE_HEADER(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", ctypes.c_ushort),
    ]


class _ACCESS_ALLOWED_ACE(ctypes.Structure):
    _fields_ = [
        ("Header", _ACE_HEADER),
        ("Mask", ctypes.c_uint32),
        ("SidStart", ctypes.c_uint32),
    ]


class _ACL_SIZE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("AceCount", ctypes.c_uint32),
        ("AclBytesInUse", ctypes.c_uint32),
        ("AclBytesFree", ctypes.c_uint32),
    ]


def _validate_ace_location(
    *,
    acl_base: int,
    acl_size: int,
    bytes_in_use: int,
    expected_offset: int,
    ace_address: int,
    index: int,
) -> None:
    """Validate GetAce's pointer before dereferencing any ACE memory."""
    if (
        acl_base <= 0
        or acl_size < ctypes.sizeof(_ACL_HEADER)
        or bytes_in_use < ctypes.sizeof(_ACL_HEADER)
        or bytes_in_use > acl_size
    ):
        raise Win32SecurityDescriptorError("ACL bounds are invalid.")
    expected_address = acl_base + expected_offset
    if ace_address != expected_address:
        raise Win32SecurityDescriptorError(
            f"GetAce[{index}] returned a pointer outside the expected ACL sequence."
        )
    if expected_offset < ctypes.sizeof(_ACL_HEADER) or expected_offset > bytes_in_use - ACE_HEADER_SIZE:
        raise Win32SecurityDescriptorError(
            f"GetAce[{index}] does not point to a complete ACE header inside the ACL."
        )


def _sid_payload_length(sid_header: bytes, *, available: int, index: int) -> int:
    """Derive SID length from its fixed header before any SID API dereference."""
    if len(sid_header) != 8:
        raise Win32SecurityDescriptorError(f"Allowed ACE {index} has a truncated SID header.")
    revision = sid_header[0]
    sub_authority_count = sid_header[1]
    if revision != 1 or sub_authority_count > 15:
        raise Win32SecurityDescriptorError(f"Allowed ACE {index} has an invalid SID header.")
    sid_length = 8 + (4 * sub_authority_count)
    if sid_length > available:
        raise Win32SecurityDescriptorError(f"Allowed ACE {index} SID exceeds its ACE bounds.")
    return sid_length


def _configure_function(function: Any, argtypes: list[Any], restype: Any) -> None:
    if function is None:
        raise TypeError("Injected Win32 security API is missing a required function.")
    function.argtypes = argtypes
    function.restype = restype


def _configure_apis(advapi32: object, kernel32: object) -> None:
    pvoid = ctypes.c_void_p
    pvoid_p = ctypes.POINTER(pvoid)
    dword = ctypes.c_uint32
    bool32 = ctypes.c_int
    _configure_function(
        getattr(advapi32, "GetSecurityInfo", None),
        [pvoid, ctypes.c_int, dword, pvoid_p, pvoid_p, pvoid_p, pvoid_p, pvoid_p],
        dword,
    )
    _configure_function(
        getattr(advapi32, "GetSecurityDescriptorOwner", None),
        [pvoid, pvoid_p, ctypes.POINTER(bool32)],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "GetSecurityDescriptorDacl", None),
        [pvoid, ctypes.POINTER(bool32), pvoid_p, ctypes.POINTER(bool32)],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "GetSecurityDescriptorControl", None),
        [pvoid, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(dword)],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "GetAclInformation", None),
        [pvoid, pvoid, dword, ctypes.c_int],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "GetAce", None),
        [pvoid, dword, pvoid_p],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "IsValidSid", None),
        [pvoid],
        bool32,
    )
    _configure_function(
        getattr(advapi32, "GetLengthSid", None),
        [pvoid],
        dword,
    )
    _configure_function(
        getattr(advapi32, "ConvertSidToStringSidW", None),
        [pvoid, pvoid_p],
        bool32,
    )
    _configure_function(
        getattr(kernel32, "LocalFree", None),
        [pvoid],
        pvoid,
    )


class Win32SecurityDescriptorApi:
    """Owner-thread-neutral injected reader for a handle's effective SD.

    DLL loading is intentionally outside this class. Supply Advapi32 and
    Kernel32 function objects plus a GetLastError callback. Native callers
    should serialize use on their designated pipe-owner thread.
    """

    def __init__(
        self,
        advapi32: object,
        kernel32: object,
        *,
        last_error: Any,
    ) -> None:
        if not callable(last_error):
            raise TypeError("last_error must be callable.")
        _configure_apis(advapi32, kernel32)
        self._advapi32 = advapi32
        self._kernel32 = kernel32
        self._last_error = last_error

    def _error(self, operation: str, code: int | None = None) -> Win32SecurityDescriptorError:
        captured = int(self._last_error()) if code is None else int(code)
        return Win32SecurityDescriptorError(
            f"{operation} failed with Win32 error {captured}."
        )

    def _local_free(self, address: int, operation: str) -> None:
        if not address:
            return
        remaining = self._kernel32.LocalFree(ctypes.c_void_p(address))
        remaining_value = remaining.value if isinstance(remaining, ctypes.c_void_p) else remaining
        if remaining_value not in (None, 0):
            raise self._error(operation + " / LocalFree")

    def _sid_to_string(self, sid_address: int) -> str:
        if not sid_address or not self._advapi32.IsValidSid(ctypes.c_void_p(sid_address)):
            raise self._error("IsValidSid", 1337)
        sid_length = int(self._advapi32.GetLengthSid(ctypes.c_void_p(sid_address)))
        if sid_length < 8 or sid_length > 68:
            raise Win32SecurityDescriptorError("SID length is outside the supported bounds.")
        string_pointer = ctypes.c_void_p()
        converted = bool(self._advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(sid_address), ctypes.byref(string_pointer)
        ))
        try:
            if not converted:
                raise self._error("ConvertSidToStringSidW")
            if not string_pointer.value:
                raise Win32SecurityDescriptorError(
                    "ConvertSidToStringSidW succeeded without returning a string pointer."
                )
            return ctypes.wstring_at(string_pointer.value)
        finally:
            # A failed API call must not leak an output allocation if it
            # populated the out pointer before reporting failure.
            self._local_free(int(string_pointer.value or 0), "Free converted SID string")

    def read_security_descriptor(
        self, handle: int, *, object_type: int
    ) -> SecurityDescriptorSnapshot:
        """Read owner and DACL from an already-open kernel/file object handle.

        object_type must be SE_KERNEL_OBJECT (for the existing Named Pipe
        path) or SE_FILE_OBJECT (for an already-open filesystem file/directory).
        This method only reports the OS-returned descriptor; callers must apply
        a separately reviewed, object-specific policy.
        """
        if type(handle) is not int or handle <= 0:
            raise ValueError("handle must be a positive integer.")
        if type(object_type) is not int or object_type not in {SE_KERNEL_OBJECT, SE_FILE_OBJECT}:
            raise ValueError("object_type must be SE_KERNEL_OBJECT or SE_FILE_OBJECT.")

        descriptor = ctypes.c_void_p()
        status = int(self._advapi32.GetSecurityInfo(
            ctypes.c_void_p(handle),
            object_type,
            OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
            None,
            None,
            None,
            None,
            ctypes.byref(descriptor),
        ))
        if status != 0:
            primary_error = self._error("GetSecurityInfo", status)
            if descriptor.value:
                try:
                    self._local_free(
                        int(descriptor.value), "Free failed GetSecurityInfo descriptor"
                    )
                except Win32SecurityDescriptorError as cleanup_error:
                    # Preserve the API status as the primary failure while
                    # retaining cleanup failure as its explicit cause.
                    raise primary_error from cleanup_error
            raise primary_error
        if not descriptor.value:
            raise Win32SecurityDescriptorError(
                "GetSecurityInfo succeeded without returning a security descriptor."
            )

        try:
            owner = ctypes.c_void_p()
            owner_defaulted = ctypes.c_int()
            if not self._advapi32.GetSecurityDescriptorOwner(
                descriptor, ctypes.byref(owner), ctypes.byref(owner_defaulted)
            ):
                raise self._error("GetSecurityDescriptorOwner")
            if not owner.value:
                raise Win32SecurityDescriptorError("Security descriptor has no owner SID.")
            owner_sid = self._sid_to_string(int(owner.value))

            control = ctypes.c_ushort()
            revision = ctypes.c_uint32()
            if not self._advapi32.GetSecurityDescriptorControl(
                descriptor, ctypes.byref(control), ctypes.byref(revision)
            ):
                raise self._error("GetSecurityDescriptorControl")

            dacl_present = ctypes.c_int()
            dacl = ctypes.c_void_p()
            dacl_defaulted = ctypes.c_int()
            if not self._advapi32.GetSecurityDescriptorDacl(
                descriptor,
                ctypes.byref(dacl_present),
                ctypes.byref(dacl),
                ctypes.byref(dacl_defaulted),
            ):
                raise self._error("GetSecurityDescriptorDacl")
            if not dacl_present.value or not dacl.value:
                raise Win32SecurityDescriptorError(
                    "Security descriptor contains an absent or NULL DACL."
                )

            acl_header = ctypes.cast(
                dacl, ctypes.POINTER(_ACL_HEADER)
            ).contents
            acl_revision = int(acl_header.AclRevision)
            acl_info = _ACL_SIZE_INFORMATION()
            if not self._advapi32.GetAclInformation(
                dacl,
                ctypes.byref(acl_info),
                ctypes.sizeof(acl_info),
                ACL_SIZE_INFORMATION_CLASS,
            ):
                raise self._error("GetAclInformation")
            ace_count = int(acl_info.AceCount)
            acl_size = int(acl_header.AclSize)
            bytes_in_use = int(acl_info.AclBytesInUse)
            bytes_free = int(acl_info.AclBytesFree)
            if ace_count > MAX_ACE_COUNT:
                raise Win32SecurityDescriptorError("DACL ACE count exceeds the parser limit.")
            if ace_count != int(acl_header.AceCount):
                raise Win32SecurityDescriptorError("ACL header and ACL size information disagree.")
            if (
                acl_size < ctypes.sizeof(_ACL_HEADER)
                or bytes_in_use < ctypes.sizeof(_ACL_HEADER)
                or bytes_in_use > acl_size
                or bytes_in_use + bytes_free != acl_size
            ):
                raise Win32SecurityDescriptorError("ACL size accounting is inconsistent.")

            aces: list[AceSnapshot] = []
            parsed_ace_bytes = ctypes.sizeof(_ACL_HEADER)
            for index in range(ace_count):
                ace_pointer = ctypes.c_void_p()
                if not self._advapi32.GetAce(
                    dacl, index, ctypes.byref(ace_pointer)
                ):
                    raise self._error(f"GetAce[{index}]")
                if not ace_pointer.value:
                    raise Win32SecurityDescriptorError(f"GetAce[{index}] returned NULL.")
                _validate_ace_location(
                    acl_base=int(dacl.value),
                    acl_size=acl_size,
                    bytes_in_use=bytes_in_use,
                    expected_offset=parsed_ace_bytes,
                    ace_address=int(ace_pointer.value),
                    index=index,
                )
                header = ctypes.cast(
                    ace_pointer, ctypes.POINTER(_ACE_HEADER)
                ).contents
                ace_type = int(header.AceType)
                ace_flags = int(header.AceFlags)
                ace_size = int(header.AceSize)
                if ace_size < ACE_HEADER_SIZE or ace_size % 4:
                    raise Win32SecurityDescriptorError(
                        f"ACE {index} has an invalid size."
                    )
                access_mask: int | None = None
                trustee_sid: str | None = None
                if ace_size > bytes_in_use - parsed_ace_bytes:
                    raise Win32SecurityDescriptorError(
                        f"ACE {index} extends beyond ACL bytes-in-use."
                    )
                if ace_type == ACCESS_ALLOWED_ACE_TYPE:
                    sid_available = ace_size - ACCESS_ALLOWED_ACE_SID_OFFSET
                    if sid_available < 8:
                        raise Win32SecurityDescriptorError(
                            f"Allowed ACE {index} is too small to contain a SID."
                        )
                    allowed = ctypes.cast(
                        ace_pointer, ctypes.POINTER(_ACCESS_ALLOWED_ACE)
                    ).contents
                    sid_address = int(ace_pointer.value) + ACCESS_ALLOWED_ACE_SID_OFFSET
                    sid_header = ctypes.string_at(sid_address, 8)
                    expected_sid_length = _sid_payload_length(
                        sid_header, available=sid_available, index=index
                    )
                    if expected_sid_length != sid_available:
                        raise Win32SecurityDescriptorError(
                            f"Allowed ACE {index} contains trailing or truncated SID data."
                        )
                    if not self._advapi32.IsValidSid(ctypes.c_void_p(sid_address)):
                        raise Win32SecurityDescriptorError(
                            f"Allowed ACE {index} contains an invalid SID."
                        )
                    sid_length = int(self._advapi32.GetLengthSid(ctypes.c_void_p(sid_address)))
                    if sid_length != expected_sid_length:
                        raise Win32SecurityDescriptorError(
                            f"Allowed ACE {index} SID length disagrees with its bounded header."
                        )
                    access_mask = int(allowed.Mask)
                    trustee_sid = self._sid_to_string(sid_address)
                parsed_ace_bytes += ace_size
                if parsed_ace_bytes > bytes_in_use:
                    raise Win32SecurityDescriptorError("ACE data exceeds ACL bytes-in-use.")
                aces.append(AceSnapshot(
                    ace_type=ace_type,
                    ace_flags=ace_flags,
                    ace_size=ace_size,
                    access_mask=access_mask,
                    trustee_sid=trustee_sid,
                ))
            if parsed_ace_bytes != bytes_in_use:
                raise Win32SecurityDescriptorError("ACL bytes-in-use does not match parsed ACE data.")

            return SecurityDescriptorSnapshot(
                owner_sid=owner_sid,
                owner_defaulted=bool(owner_defaulted.value),
                control=int(control.value),
                descriptor_revision=int(revision.value),
                dacl_present=bool(dacl_present.value),
                dacl_defaulted=bool(dacl_defaulted.value),
                acl_revision=acl_revision,
                ace_count=ace_count,
                aces=tuple(aces),
            )
        finally:
            self._local_free(
                int(descriptor.value), "Free GetSecurityInfo security descriptor"
            )


    def read_named_pipe_security_descriptor(self, pipe_handle: int) -> SecurityDescriptorSnapshot:
        """Read a Named Pipe handle descriptor using SE_KERNEL_OBJECT."""
        return self.read_security_descriptor(pipe_handle, object_type=SE_KERNEL_OBJECT)

    def read_file_object_security_descriptor(self, file_handle: int) -> SecurityDescriptorSnapshot:
        """Read a file or directory handle descriptor using SE_FILE_OBJECT."""
        return self.read_security_descriptor(file_handle, object_type=SE_FILE_OBJECT)


def verify_named_pipe_security_descriptor(
    snapshot: SecurityDescriptorSnapshot,
    *,
    expected_owner_sid: str,
    expected_aces: Iterable[ExpectedAce],
) -> None:
    """Fail closed unless the effective owner and DACL exactly match policy."""
    if not isinstance(snapshot, SecurityDescriptorSnapshot):
        raise TypeError("snapshot must be a SecurityDescriptorSnapshot.")
    if not isinstance(expected_owner_sid, str) or not expected_owner_sid:
        raise ValueError("expected_owner_sid must be a non-empty SID string.")
    expected = tuple(expected_aces)
    if not expected or any(not isinstance(item, ExpectedAce) for item in expected):
        raise ValueError("expected_aces must contain ExpectedAce entries.")
    expected_sids = [item.trustee_sid for item in expected]
    if len(set(expected_sids)) != len(expected_sids):
        raise ValueError("expected_aces contains duplicate trustee SIDs.")

    if snapshot.owner_sid != expected_owner_sid:
        raise SandboxSetupError("Named Pipe security descriptor owner does not match policy.")
    if snapshot.descriptor_revision != 1:
        raise SandboxSetupError("Unsupported security descriptor revision.")
    if not snapshot.dacl_present or not (snapshot.control & SE_DACL_PRESENT):
        raise SandboxSetupError("Named Pipe security descriptor has no DACL.")
    if snapshot.dacl_defaulted or (snapshot.control & SE_DACL_DEFAULTED):
        raise SandboxSetupError("Defaulted DACL is not accepted.")
    if not (snapshot.control & SE_DACL_PROTECTED):
        raise SandboxSetupError("Named Pipe DACL is not protected from inheritance.")
    if snapshot.acl_revision != ACL_REVISION:
        raise SandboxSetupError("Unsupported DACL revision.")
    if snapshot.ace_count != len(expected) or len(snapshot.aces) != len(expected):
        raise SandboxSetupError("Named Pipe DACL ACE count does not match policy.")

    for index, (actual, wanted) in enumerate(zip(snapshot.aces, expected)):
        if actual.ace_type != ACCESS_ALLOWED_ACE_TYPE:
            raise SandboxSetupError(f"DACL ACE {index} is not a basic access-allowed ACE.")
        if actual.ace_flags != 0:
            raise SandboxSetupError(f"DACL ACE {index} has inheritance or audit flags.")
        if actual.trustee_sid != wanted.trustee_sid:
            raise SandboxSetupError(f"DACL ACE {index} trustee SID does not match policy.")
        if actual.access_mask != wanted.access_mask:
            raise SandboxSetupError(f"DACL ACE {index} access mask does not match policy.")



def verify_protected_file_object_security_descriptor(
    snapshot: SecurityDescriptorSnapshot,
    *,
    expected_owner_sid: str,
    expected_aces: Iterable[ExpectedAce],
) -> None:
    """Require an exact, non-inherited allow-list DACL for a file-system object.

    This verifier is intentionally policy-agnostic about trustee identities and
    access masks: callers must supply a role-specific, fixed policy. It accepts
    only basic ACCESS_ALLOWED_ACE entries with no inheritance/audit flags and
    requires exact ACE order, SID, and mask equality. Deny, audit, object,
    callback, mandatory-label, and unknown ACE types are rejected.
    """
    if not isinstance(snapshot, SecurityDescriptorSnapshot):
        raise TypeError("snapshot must be a SecurityDescriptorSnapshot.")
    if not isinstance(expected_owner_sid, str) or not expected_owner_sid:
        raise ValueError("expected_owner_sid must be a non-empty SID string.")
    expected = tuple(expected_aces)
    if not expected or any(not isinstance(item, ExpectedAce) for item in expected):
        raise ValueError("expected_aces must contain ExpectedAce entries.")
    expected_sids = [item.trustee_sid for item in expected]
    if len(set(expected_sids)) != len(expected_sids):
        raise ValueError("expected_aces contains duplicate trustee SIDs.")
    if any(
        not isinstance(item.trustee_sid, str)
        or not item.trustee_sid
        or type(item.access_mask) is not int
        or item.access_mask <= 0
        for item in expected
    ):
        raise ValueError("Expected ACE trustee and access mask must be canonical.")

    if snapshot.owner_sid != expected_owner_sid:
        raise SandboxSetupError("File-system object owner does not match policy.")
    if snapshot.owner_defaulted or (snapshot.control & SE_OWNER_DEFAULTED):
        raise SandboxSetupError("Defaulted owner is not accepted.")
    if snapshot.descriptor_revision != 1:
        raise SandboxSetupError("Unsupported security descriptor revision.")
    if not snapshot.dacl_present or not (snapshot.control & SE_DACL_PRESENT):
        raise SandboxSetupError("File-system object has no DACL.")
    if snapshot.dacl_defaulted or (snapshot.control & SE_DACL_DEFAULTED):
        raise SandboxSetupError("Defaulted DACL is not accepted.")
    if not (snapshot.control & SE_DACL_PROTECTED):
        raise SandboxSetupError("File-system object DACL is not protected from inheritance.")
    if snapshot.acl_revision != ACL_REVISION:
        raise SandboxSetupError("Unsupported file-system object DACL revision.")
    if snapshot.ace_count != len(expected) or len(snapshot.aces) != len(expected):
        raise SandboxSetupError("File-system object DACL ACE count does not match policy.")

    for index, (actual, wanted) in enumerate(zip(snapshot.aces, expected)):
        if actual.ace_type != ACCESS_ALLOWED_ACE_TYPE:
            raise SandboxSetupError(
                f"File-system object DACL ACE {index} is not a basic access-allowed ACE."
            )
        if actual.ace_flags != 0:
            raise SandboxSetupError(
                f"File-system object DACL ACE {index} has inheritance or audit flags."
            )
        if actual.trustee_sid != wanted.trustee_sid:
            raise SandboxSetupError(
                f"File-system object DACL ACE {index} trustee SID does not match policy."
            )
        if actual.access_mask != wanted.access_mask:
            raise SandboxSetupError(
                f"File-system object DACL ACE {index} access mask does not match policy."
            )
