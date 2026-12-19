"""Read-only snapshot of an already-open Windows file handle.

This adapter does not open paths, change ACLs, own/close the handle, or prove
that the caller used the required CreateFileW access/share flags. The caller
must open a fixed, trusted path for read access while denying write/delete
sharing. Results are file-handle observations only, never trust attestations.
"""
from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from typing import Protocol

FILE_TYPE_DISK = 1
FILE_BEGIN = 0
FILE_STANDARD_INFO_CLASS = 1
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
FILE_ID_INFO_CLASS = 18
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
MAX_PROTECTED_FILE_BYTES = 1 << 20
READ_CHUNK_BYTES = 64 * 1024
MAX_VOLUME_SERIAL = (1 << 64) - 1
FILE_ID_BYTES = 16


class ProtectedFileReadError(OSError):
    """The opened file handle could not be read as a stable bounded file."""


@dataclass(frozen=True, slots=True)
class FileStandardInfo:
    end_of_file: int
    number_of_links: int
    delete_pending: bool
    directory: bool


@dataclass(frozen=True, slots=True)
class FileAttributeTagInfo:
    file_attributes: int
    reparse_tag: int


@dataclass(frozen=True, slots=True)
class ProtectedFileHandleSnapshot:
    volume_serial_number: int
    file_id: bytes
    file_size: int
    hard_link_count: int
    raw_bytes: bytes


class ProtectedFileHandleApi(Protocol):
    def get_file_type(self, handle: int) -> int: ...
    def get_file_id_info(self, handle: int) -> tuple[int, bytes]: ...
    def get_file_standard_info(self, handle: int) -> FileStandardInfo: ...
    def get_file_attribute_tag_info(self, handle: int) -> FileAttributeTagInfo: ...
    def set_file_pointer(self, handle: int, offset: int) -> int: ...
    def read_file(self, handle: int, size: int) -> bytes: ...


def _valid_identity(value: object) -> bool:
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and type(value[0]) is int
        and 0 <= value[0] <= MAX_VOLUME_SERIAL
        and type(value[1]) is bytes
        and len(value[1]) == FILE_ID_BYTES
    )


def _read_metadata(api: ProtectedFileHandleApi, handle: int):
    file_type = api.get_file_type(handle)
    if type(file_type) is not int or file_type != FILE_TYPE_DISK:
        raise ProtectedFileReadError("Handle is not a disk file.")
    identity = api.get_file_id_info(handle)
    standard = api.get_file_standard_info(handle)
    attributes = api.get_file_attribute_tag_info(handle)
    if not _valid_identity(identity):
        raise ProtectedFileReadError("FILE_ID_INFO is malformed.")
    if type(standard) is not FileStandardInfo:
        raise ProtectedFileReadError("FILE_STANDARD_INFO is malformed.")
    if type(attributes) is not FileAttributeTagInfo:
        raise ProtectedFileReadError("FILE_ATTRIBUTE_TAG_INFO is malformed.")
    if (
        type(standard.end_of_file) is not int
        or standard.end_of_file < 0
        or type(standard.number_of_links) is not int
        or type(standard.delete_pending) is not bool
        or type(standard.directory) is not bool
    ):
        raise ProtectedFileReadError("FILE_STANDARD_INFO fields are invalid.")
    if (
        type(attributes.file_attributes) is not int
        or type(attributes.reparse_tag) is not int
    ):
        raise ProtectedFileReadError("FILE_ATTRIBUTE_TAG_INFO fields are invalid.")
    if standard.directory or attributes.file_attributes & FILE_ATTRIBUTE_DIRECTORY:
        raise ProtectedFileReadError("Directories are not accepted as registry files.")
    if attributes.file_attributes & FILE_ATTRIBUTE_REPARSE_POINT:
        raise ProtectedFileReadError("Reparse-point files are not accepted.")
    if standard.delete_pending:
        raise ProtectedFileReadError("File is pending deletion.")
    if standard.number_of_links != 1:
        raise ProtectedFileReadError("File must have exactly one hard link.")
    if standard.end_of_file < 1 or standard.end_of_file > MAX_PROTECTED_FILE_BYTES:
        raise ProtectedFileReadError("File size is outside the bounded registry range.")
    return identity, standard, attributes


def read_protected_file_handle_snapshot(
    api: ProtectedFileHandleApi,
    handle: int,
    *,
    max_bytes: int = MAX_PROTECTED_FILE_BYTES,
) -> ProtectedFileHandleSnapshot:
    """Read exact bounded bytes and verify file identity/metadata did not drift.

    This function assumes the supplied handle was opened synchronously with
    read access and share mode that excludes concurrent write/delete opens.
    It cannot inspect or prove those CreateFileW flags. It deliberately does
    not return owner/DACL, token, parent-chain, revision-anchor, or trust data.
    """
    if type(handle) is not int or handle <= 0:
        raise ValueError("handle must be a positive integer.")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_PROTECTED_FILE_BYTES:
        raise ValueError("max_bytes is outside the supported bound.")
    before = _read_metadata(api, handle)
    identity, standard, attributes = before
    if standard.end_of_file > max_bytes:
        raise ProtectedFileReadError("File exceeds the caller's stricter size bound.")
    position = api.set_file_pointer(handle, 0)
    if type(position) is not int or position != 0:
        raise ProtectedFileReadError("Could not seek to the beginning of the file.")
    chunks: list[bytes] = []
    remaining = standard.end_of_file
    while remaining:
        requested = min(remaining, READ_CHUNK_BYTES)
        chunk = api.read_file(handle, requested)
        if not isinstance(chunk, bytes) or not chunk or len(chunk) > requested:
            raise ProtectedFileReadError("ReadFile returned an invalid or premature result.")
        chunks.append(chunk)
        remaining -= len(chunk)
    if api.read_file(handle, 1) != b"":
        raise ProtectedFileReadError("File contains bytes beyond the reported end-of-file.")
    after = _read_metadata(api, handle)
    if before != after:
        raise ProtectedFileReadError("File identity or metadata changed during the read.")
    raw = b"".join(chunks)
    if len(raw) != standard.end_of_file:
        raise ProtectedFileReadError("Read byte count does not match the file size.")
    return ProtectedFileHandleSnapshot(
        volume_serial_number=identity[0],
        file_id=identity[1],
        file_size=standard.end_of_file,
        hard_link_count=standard.number_of_links,
        raw_bytes=raw,
    )


class _FILE_ID_128(ctypes.Structure):
    _fields_ = [("Identifier", ctypes.c_ubyte * FILE_ID_BYTES)]


class _FILE_ID_INFO(ctypes.Structure):
    _fields_ = [
        ("VolumeSerialNumber", ctypes.c_uint64),
        ("FileId", _FILE_ID_128),
    ]


class _FILE_STANDARD_INFO(ctypes.Structure):
    _fields_ = [
        ("AllocationSize", ctypes.c_int64),
        ("EndOfFile", ctypes.c_int64),
        ("NumberOfLinks", ctypes.c_uint32),
        ("DeletePending", ctypes.c_ubyte),
        ("Directory", ctypes.c_ubyte),
    ]


class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
    _fields_ = [
        ("FileAttributes", ctypes.c_uint32),
        ("ReparseTag", ctypes.c_uint32),
    ]


class WindowsProtectedFileHandleApi:
    """Thin ctypes adapter for metadata and synchronous reads on an open handle."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("WindowsProtectedFileHandleApi is available only on Windows.")
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._configure()

    def _configure(self) -> None:
        kernel32 = self._kernel32
        handle = ctypes.c_void_p
        dword = ctypes.c_uint32
        bool32 = ctypes.c_int
        _configure = (
            ("GetFileType", [handle], dword),
            ("GetFileInformationByHandleEx", [handle, ctypes.c_int, ctypes.c_void_p, dword], bool32),
            ("SetFilePointerEx", [handle, ctypes.c_int64, ctypes.POINTER(ctypes.c_int64), dword], bool32),
            ("ReadFile", [handle, ctypes.c_void_p, dword, ctypes.POINTER(dword), ctypes.c_void_p], bool32),
        )
        for name, argtypes, restype in _configure:
            function = getattr(kernel32, name)
            function.argtypes = argtypes
            function.restype = restype

    @staticmethod
    def _handle(handle: int) -> ctypes.c_void_p:
        if type(handle) is not int or handle <= 0:
            raise ValueError("handle must be a positive integer.")
        return ctypes.c_void_p(handle)

    @staticmethod
    def _raise(operation: str) -> None:
        code = ctypes.get_last_error()
        raise ProtectedFileReadError(f"{operation} failed with Win32 error {code}.")

    def get_file_type(self, handle: int) -> int:
        result = int(self._kernel32.GetFileType(self._handle(handle)))
        if result == 0:
            self._raise("GetFileType")
        return result

    def get_file_id_info(self, handle: int) -> tuple[int, bytes]:
        info = _FILE_ID_INFO()
        if not self._kernel32.GetFileInformationByHandleEx(
            self._handle(handle), FILE_ID_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ):
            self._raise("GetFileInformationByHandleEx(FileIdInfo)")
        return int(info.VolumeSerialNumber), bytes(info.FileId.Identifier)

    def get_file_standard_info(self, handle: int) -> FileStandardInfo:
        info = _FILE_STANDARD_INFO()
        if not self._kernel32.GetFileInformationByHandleEx(
            self._handle(handle), FILE_STANDARD_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ):
            self._raise("GetFileInformationByHandleEx(FileStandardInfo)")
        return FileStandardInfo(
            end_of_file=int(info.EndOfFile),
            number_of_links=int(info.NumberOfLinks),
            delete_pending=bool(info.DeletePending),
            directory=bool(info.Directory),
        )

    def get_file_attribute_tag_info(self, handle: int) -> FileAttributeTagInfo:
        info = _FILE_ATTRIBUTE_TAG_INFO()
        if not self._kernel32.GetFileInformationByHandleEx(
            self._handle(handle), FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ):
            self._raise("GetFileInformationByHandleEx(FileAttributeTagInfo)")
        return FileAttributeTagInfo(
            file_attributes=int(info.FileAttributes),
            reparse_tag=int(info.ReparseTag),
        )

    def set_file_pointer(self, handle: int, offset: int) -> int:
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer.")
        new_position = ctypes.c_int64()
        if not self._kernel32.SetFilePointerEx(
            self._handle(handle), ctypes.c_int64(offset), ctypes.byref(new_position), FILE_BEGIN
        ):
            self._raise("SetFilePointerEx")
        return int(new_position.value)

    def read_file(self, handle: int, size: int) -> bytes:
        if type(size) is not int or not 1 <= size <= READ_CHUNK_BYTES:
            raise ValueError("read size is outside the supported bound.")
        buffer = ctypes.create_string_buffer(size)
        transferred = ctypes.c_uint32()
        if not self._kernel32.ReadFile(
            self._handle(handle), buffer, size, ctypes.byref(transferred), None
        ):
            self._raise("ReadFile")
        count = int(transferred.value)
        if count > size:
            raise ProtectedFileReadError("ReadFile returned more bytes than requested.")
        return bytes(buffer.raw[:count])


__all__ = [
    "FILE_ATTRIBUTE_REPARSE_POINT", "FILE_ID_BYTES", "FileAttributeTagInfo",
    "FileStandardInfo", "MAX_PROTECTED_FILE_BYTES", "ProtectedFileHandleSnapshot",
    "ProtectedFileReadError", "WindowsProtectedFileHandleApi",
    "read_protected_file_handle_snapshot",
]
