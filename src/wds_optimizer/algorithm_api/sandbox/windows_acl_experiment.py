"""Experimental, handle-stable ACL transactions for disposable test paths.

This module is a feasibility prototype only. It must not be used for shared
Python runtimes, dependency trees, application directories, or production
sandbox startup. It grants one AppContainer SID either workspace access or
read/execute-only access to one disposable copied-runtime directory. Each
transaction restores the exact original DACL only if the DACL has not changed
since the grant was installed.

The named mutex serializes cooperating WDS processes that target the same
filesystem object. It is not a security boundary against unrelated processes.
"""
from __future__ import annotations

import ctypes
import hashlib
import ntpath
import sys
import threading
from dataclasses import dataclass, field
from typing import Protocol

from .errors import SandboxSetupError, SandboxUnavailableError

# Workspace operations only: read/list/traverse, create and modify children,
# and delete children. Deliberately excludes WRITE_DAC and WRITE_OWNER.
_FILE_GENERIC_READ = 0x00120089
_FILE_GENERIC_WRITE = 0x00120116
_DELETE = 0x00010000
_FILE_DELETE_CHILD = 0x00000040
_FILE_TRAVERSE = 0x00000020
_WORKSPACE_ACCESS_MASK = (
    _FILE_GENERIC_READ
    | _FILE_GENERIC_WRITE
    | _DELETE
    | _FILE_DELETE_CHILD
    | _FILE_TRAVERSE
)
# Read/execute-only grant for an exclusively disposable copied runtime.
_FILE_GENERIC_EXECUTE = 0x001200A0
_RUNTIME_READ_EXECUTE_ACCESS_MASK = _FILE_GENERIC_READ | _FILE_GENERIC_EXECUTE
_PROTECTED_DENY_ACCESS_MASK = (
    _FILE_GENERIC_READ | _FILE_GENERIC_WRITE | _DELETE | _FILE_DELETE_CHILD | _FILE_TRAVERSE
)
_OBJECT_INHERIT_ACE = 0x1
_CONTAINER_INHERIT_ACE = 0x2
_WORKSPACE_INHERITANCE = _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE

@dataclass(frozen=True)
class _OpenedDirectory:
    handle: object
    identity: str

class _AclTransactionApi(Protocol):
    def open_directory(self, path: str) -> _OpenedDirectory: ...
    def acquire_lock(self, identity: str): ...
    def read_dacl(self, handle) -> bytes: ...
    def add_workspace_grant(
        self, handle, sid, original_dacl: bytes,
        access_mask: int = _WORKSPACE_ACCESS_MASK, access_mode: int = 1,
    ) -> bytes: ...
    def set_dacl(self, handle, dacl: bytes) -> None: ...
    def release_lock(self, lock) -> None: ...
    def close_handle(self, handle) -> None: ...

def _normalize_workspace_path(path: str) -> str:
    if not isinstance(path, str) or not path or "\x00" in path:
        raise TypeError("workspace path must be a non-empty string.")
    if path.startswith("\\\\"):
        raise SandboxSetupError("UNC, extended-device, and device paths are not allowed.")
    drive, tail = ntpath.splitdrive(path)
    if not drive or not tail.startswith("\\"):
        raise SandboxSetupError("A local absolute drive path is required.")
    if ":" in tail:
        raise SandboxSetupError("Alternate data stream paths are not allowed.")
    normalized = ntpath.normpath(path)
    if ntpath.dirname(normalized) == normalized:
        raise SandboxSetupError("A volume root cannot be an experimental workspace.")
    return normalized

@dataclass
class WindowsWorkspaceAclGrant:
    """Owns one temporary workspace DACL grant and its original DACL snapshot."""

    path: str
    identity: str
    original_dacl: bytes = field(repr=False)
    installed_dacl: bytes = field(repr=False)
    _opened: _OpenedDirectory = field(repr=False)
    _lock: object = field(repr=False)
    _api: _AclTransactionApi = field(repr=False)
    _owner_thread_id: int = field(default_factory=threading.get_ident, init=False, repr=False)
    _restored: bool = field(default=False, init=False, repr=False)
    _lock_released: bool = field(default=False, init=False, repr=False)
    _handle_closed: bool = field(default=False, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    @property
    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Restore the exact prior DACL, refusing to overwrite intervening edits.

        On any verification/restoration failure, handles and the mutex remain
        owned by this object so the caller can diagnose and retry cleanup.
        """
        if self._closed:
            return
        if threading.get_ident() != self._owner_thread_id:
            raise SandboxSetupError(
                "The ACL transaction must be closed by the thread that acquired its mutex."
            )
        if not self._restored:
            current = self._api.read_dacl(self._opened.handle)
            if current == self.original_dacl:
                # A previous cleanup attempt may have restored successfully
                # but failed while reading back or releasing later resources.
                self._restored = True
            elif current == self.installed_dacl:
                self._api.set_dacl(self._opened.handle, self.original_dacl)
                restored = self._api.read_dacl(self._opened.handle)
                if restored != self.original_dacl:
                    raise SandboxSetupError("Workspace DACL restoration read-back did not match.")
                self._restored = True
            else:
                raise SandboxSetupError(
                    "Workspace DACL changed after grant installation; refusing to overwrite "
                    "concurrent or external ACL changes during cleanup."
                )
        # Keep each cleanup stage retryable without trying to restore twice.
        if not self._lock_released:
            self._api.release_lock(self._lock)
            self._lock_released = True
        if not self._handle_closed:
            self._api.close_handle(self._opened.handle)
            self._handle_closed = True
        self._closed = True

    def __enter__(self) -> "WindowsWorkspaceAclGrant":
        if self._closed:
            raise SandboxSetupError("The workspace ACL grant is already closed.")
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.close()
        return False

def _apply_experimental_workspace_grant(
    path: str,
    appcontainer_sid,
    *,
    _api: _AclTransactionApi | None = None,
    _access_mask: int = _WORKSPACE_ACCESS_MASK,
    _access_mode: int = 1,
) -> WindowsWorkspaceAclGrant:
    """Grant a package SID access on one disposable directory.

    The caller must create a unique, disposable per-run directory and must
    keep the worker suspended until every other mandatory security gate is
    established. This function does not modify parent, runtime, or dependency
    ACLs and does not resume a worker.
    """
    if sys.platform != "win32" and _api is None:
        raise SandboxUnavailableError("Experimental Windows ACL changes require Windows.")
    if not appcontainer_sid:
        raise ValueError("A valid AppContainer SID is required.")
    normalized = _normalize_workspace_path(path)
    api = _api if _api is not None else _CtypesAclTransactionApi()
    opened = api.open_directory(normalized)
    lock = None
    original = None
    installed = None
    try:
        lock = api.acquire_lock(opened.identity)
        original = api.read_dacl(opened.handle)
        if not isinstance(original, bytes) or len(original) < 8:
            raise SandboxSetupError("The workspace has no valid, non-null DACL.")
        installed = api.add_workspace_grant(
            opened.handle, appcontainer_sid, original, _access_mask, _access_mode
        )
        if not isinstance(installed, bytes) or len(installed) < 8:
            raise SandboxSetupError("The ACL API returned an invalid installed DACL.")
        # Verify the exact DACL persisted before returning an ownership token.
        current = api.read_dacl(opened.handle)
        if current != installed:
            raise SandboxSetupError("Workspace DACL installation read-back did not match.")
        return WindowsWorkspaceAclGrant(
            path=normalized,
            identity=opened.identity,
            original_dacl=original,
            installed_dacl=installed,
            _opened=opened,
            _lock=lock,
            _api=api,
        )
    except Exception as exc:
        cleanup_errors: list[str] = []
        # If a write may have happened, restore only when the live DACL is
        # exactly the DACL this operation attempted to install.
        if original is not None and installed is not None:
            try:
                current = api.read_dacl(opened.handle)
                if current == installed:
                    api.set_dacl(opened.handle, original)
                    if api.read_dacl(opened.handle) != original:
                        cleanup_errors.append("original DACL restoration read-back mismatch")
                elif current != original:
                    cleanup_errors.append("DACL changed during failed ACL setup; not overwritten")
            except Exception as cleanup_exc:
                cleanup_errors.append(f"DACL rollback failed: {cleanup_exc}")
        if lock is not None:
            try:
                api.release_lock(lock)
            except Exception as cleanup_exc:
                cleanup_errors.append(f"ACL mutex release failed: {cleanup_exc}")
        try:
            api.close_handle(opened.handle)
        except Exception as cleanup_exc:
            cleanup_errors.append(f"ACL target handle close failed: {cleanup_exc}")
        if cleanup_errors:
            raise SandboxSetupError(
                "Experimental ACL setup failed and cleanup was incomplete: "
                + "; ".join(cleanup_errors)
            ) from exc
        if isinstance(exc, (SandboxSetupError, SandboxUnavailableError, TypeError, ValueError)):
            raise
        raise SandboxSetupError("Unable to apply the experimental workspace ACL grant.") from exc

def _apply_experimental_workspace_deny(
    path: str,
    appcontainer_sid,
    *,
    _api: _AclTransactionApi | None = None,
) -> WindowsWorkspaceAclGrant:
    """Install an inheritable AppContainer-specific deny ACE on a disposable path.

    Test-only support for protected sentinels. The returned transaction token
    restores the exact original DACL and must be closed after the probe exits.
    """
    return _apply_experimental_workspace_grant(
        path,
        appcontainer_sid,
        _api=_api,
        _access_mask=_PROTECTED_DENY_ACCESS_MASK,
        _access_mode=3,
    )

def _apply_experimental_runtime_read_execute_grant(
    path: str,
    appcontainer_sid,
    *,
    _api: _AclTransactionApi | None = None,
) -> WindowsWorkspaceAclGrant:
    """Grant read/execute-only access to one disposable copied runtime tree.

    Experimental test support only. Never pass the active interpreter,
    project checkout, or a shared runtime/dependency directory.
    """
    return _apply_experimental_workspace_grant(
        path,
        appcontainer_sid,
        _api=_api,
        _access_mask=_RUNTIME_READ_EXECUTE_ACCESS_MASK,
    )


class _CtypesAclTransactionApi:
    """Native handle-based ACL implementation used only by the experiment."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise SandboxUnavailableError("Native Windows ACL APIs require Windows.")
        from ctypes import wintypes
        try:
            self._k = ctypes.WinDLL("kernel32", use_last_error=True)
            self._a = ctypes.WinDLL("advapi32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise SandboxUnavailableError("Required Windows ACL libraries are unavailable.") from exc
        k, a = self._k, self._a
        self._create_file = k.CreateFileW
        self._create_file.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        )
        self._create_file.restype = wintypes.HANDLE
        self._close = k.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL
        self._file_info = k.GetFileInformationByHandle
        self._final_path = k.GetFinalPathNameByHandleW
        self._volume_info = k.GetVolumeInformationByHandleW
        self._get_security = a.GetSecurityInfo
        self._get_security.restype = wintypes.DWORD
        self._get_dacl = a.GetSecurityDescriptorDacl
        self._get_dacl.restype = wintypes.BOOL
        self._set_security = a.SetSecurityInfo
        self._set_security.restype = wintypes.DWORD
        self._set_entries = a.SetEntriesInAclW
        self._set_entries.restype = wintypes.DWORD
        self._local_free = k.LocalFree
        self._local_free.restype = ctypes.c_void_p
        self._create_mutex = k.CreateMutexW
        self._create_mutex.restype = wintypes.HANDLE
        self._wait = k.WaitForSingleObject
        self._wait.restype = wintypes.DWORD
        self._release_mutex = k.ReleaseMutex
        self._release_mutex.restype = wintypes.BOOL
        self._released_mutex_handles: set[int] = set()

        class FILE_INFO(ctypes.Structure):
            _fields_ = [
                ("attributes", wintypes.DWORD), ("creation", ctypes.c_byte * 8),
                ("access", ctypes.c_byte * 8), ("write", ctypes.c_byte * 8),
                ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
                ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD),
            ]
        class ACL_HEADER(ctypes.Structure):
            _fields_ = [
                ("revision", ctypes.c_ubyte), ("sbz1", ctypes.c_ubyte),
                ("size", wintypes.WORD), ("ace_count", wintypes.WORD),
                ("sbz2", wintypes.WORD),
            ]
        class TRUSTEE(ctypes.Structure):
            pass
        TRUSTEE._fields_ = [
            ("multiple", ctypes.POINTER(TRUSTEE)), ("operation", wintypes.DWORD),
            ("form", wintypes.DWORD), ("trustee_type", wintypes.DWORD),
            ("name", ctypes.c_void_p),
        ]
        class EXPLICIT_ACCESS(ctypes.Structure):
            _fields_ = [
                ("access_permissions", wintypes.DWORD), ("access_mode", ctypes.c_int),
                ("inheritance", wintypes.DWORD), ("trustee", TRUSTEE),
            ]
        self._file_info_type = FILE_INFO
        self._acl_header_type = ACL_HEADER
        self._trustee_type = TRUSTEE
        self._explicit_access_type = EXPLICIT_ACCESS
        self._wintypes = wintypes

        # Signatures whose pointer arguments must not be truncated on x64.
        self._file_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(FILE_INFO))
        self._file_info.restype = wintypes.BOOL
        self._final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        self._final_path.restype = wintypes.DWORD
        self._volume_info.argtypes = (
            wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
        )
        self._volume_info.restype = wintypes.BOOL
        self._get_security.argtypes = (
            wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._get_dacl.argtypes = (
            ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL),
        )
        self._set_security.argtypes = (
            wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        )
        self._set_entries.argtypes = (
            wintypes.ULONG, ctypes.POINTER(EXPLICIT_ACCESS), ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._local_free.argtypes = (ctypes.c_void_p,)
        self._create_mutex.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        self._wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self._release_mutex.argtypes = (wintypes.HANDLE,)

    @staticmethod
    def _last_error(operation: str) -> SandboxSetupError:
        return SandboxSetupError(
            f"{operation} failed with Win32 error {ctypes.get_last_error()}."
        )

    def open_directory(self, path: str) -> _OpenedDirectory:
        w = self._wintypes
        # No FILE_SHARE_DELETE: keep the opened directory object from being
        # renamed or removed while its ACL transaction is active.
        handle = self._create_file(
            path, 0x00020000 | 0x00040000 | 0x80, 0x1 | 0x2, None, 3,
            0x02000000 | 0x00200000, None,
        )
        if handle == ctypes.c_void_p(-1).value:
            raise self._last_error("CreateFileW(ACL transaction)")
        try:
            info = self._file_info_type()
            if not self._file_info(handle, ctypes.byref(info)):
                raise self._last_error("GetFileInformationByHandle")
            if not (info.attributes & 0x10) or (info.attributes & 0x400):
                raise SandboxSetupError("ACL target must be a non-reparse directory.")
            final_buffer = ctypes.create_unicode_buffer(32768)
            length = self._final_path(handle, final_buffer, len(final_buffer), 0)
            if not length or length >= len(final_buffer):
                raise self._last_error("GetFinalPathNameByHandleW")
            final_path = final_buffer.value
            if final_path.startswith("\\\\?\\"):
                final_path = final_path[4:]
            if ntpath.normcase(ntpath.normpath(final_path)) != ntpath.normcase(path):
                raise SandboxSetupError("ACL target path changed or resolves through a redirection.")
            volume_name = ctypes.create_unicode_buffer(261)
            fs_name = ctypes.create_unicode_buffer(64)
            serial, max_component, flags = w.DWORD(), w.DWORD(), w.DWORD()
            if not self._volume_info(
                handle, volume_name, len(volume_name), ctypes.byref(serial),
                ctypes.byref(max_component), ctypes.byref(flags), fs_name, len(fs_name),
            ):
                raise self._last_error("GetVolumeInformationByHandleW")
            if fs_name.value.upper() != "NTFS" or not (flags.value & 0x8):
                raise SandboxUnavailableError("Experimental ACL target must be on local NTFS.")
            identity = f"{int(serial.value):08x}:{int(info.index_high):08x}{int(info.index_low):08x}"
            return _OpenedDirectory(handle=handle, identity=identity)
        except Exception:
            self.close_handle(handle)
            raise

    def acquire_lock(self, identity: str):
        digest = hashlib.sha256(identity.encode("ascii")).hexdigest()[:32]
        name = f"Local\\WDSOptimizerAclExperiment-{digest}"
        mutex = self._create_mutex(None, False, name)
        if not mutex:
            raise self._last_error("CreateMutexW")
        result = int(self._wait(mutex, 30_000))
        if result == 0x00000000:  # WAIT_OBJECT_0
            return mutex
        if result == 0x00000080:  # WAIT_ABANDONED
            released = bool(self._release_mutex(mutex))
            release_error = ctypes.get_last_error() if not released else None
            self.close_handle(mutex)
            if not released:
                raise SandboxSetupError(
                    "The ACL mutex was abandoned and could not be released "
                    f"(Win32 error {release_error}); refusing mutation."
                )
            raise SandboxSetupError("The ACL transaction mutex was abandoned; refusing mutation.")
        last_error = ctypes.get_last_error()
        self.close_handle(mutex)
        if result == 0x00000102:
            raise SandboxSetupError("Timed out waiting for the workspace ACL transaction mutex.")
        raise SandboxSetupError(
            f"WaitForSingleObject(ACL mutex) failed with Win32 error {last_error}."
        )

    def read_dacl(self, handle) -> bytes:
        owner, group, dacl, sacl, descriptor = (ctypes.c_void_p() for _ in range(5))
        result = self._get_security(
            handle, 1, 0x4, ctypes.byref(owner), ctypes.byref(group),
            ctypes.byref(dacl), ctypes.byref(sacl), ctypes.byref(descriptor),
        )
        if result != 0:
            raise SandboxSetupError(f"GetSecurityInfo failed with Win32 error {result}.")
        try:
            present, pointer, defaulted = self._wintypes.BOOL(), ctypes.c_void_p(), self._wintypes.BOOL()
            if not self._get_dacl(descriptor, ctypes.byref(present), ctypes.byref(pointer), ctypes.byref(defaulted)):
                raise self._last_error("GetSecurityDescriptorDacl")
            if not present.value or not pointer.value:
                raise SandboxSetupError("Null or absent DACL is not eligible for an ACL grant.")
            header = ctypes.cast(pointer, ctypes.POINTER(self._acl_header_type)).contents
            if header.size < ctypes.sizeof(self._acl_header_type):
                raise SandboxSetupError("Invalid ACL size.")
            return ctypes.string_at(pointer, header.size)
        finally:
            if descriptor:
                self._local_free(descriptor)

    def add_workspace_grant(
        self, handle, sid, original_dacl: bytes,
        access_mask: int = _WORKSPACE_ACCESS_MASK, access_mode: int = 1,
    ) -> bytes:
        original_buffer = ctypes.create_string_buffer(original_dacl)
        explicit = self._explicit_access_type()
        explicit.access_permissions = access_mask
        if access_mode not in (1, 3):
            raise ValueError("Only GRANT_ACCESS and DENY_ACCESS are supported by this experiment.")
        explicit.access_mode = access_mode  # GRANT_ACCESS=1; DENY_ACCESS=3
        explicit.inheritance = _WORKSPACE_INHERITANCE
        trustee = self._trustee_type()
        trustee.multiple = None
        trustee.operation = 0  # NO_MULTIPLE_TRUSTEE
        trustee.form = 0  # TRUSTEE_IS_SID
        trustee.trustee_type = 0  # TRUSTEE_IS_UNKNOWN; SID is supplied directly
        trustee.name = ctypes.cast(sid, ctypes.c_void_p)
        explicit.trustee = trustee
        new_acl = ctypes.c_void_p()
        result = self._set_entries(1, ctypes.byref(explicit), ctypes.cast(original_buffer, ctypes.c_void_p), ctypes.byref(new_acl))
        if result != 0:
            raise SandboxSetupError(f"SetEntriesInAclW failed with Win32 error {result}.")
        try:
            header = ctypes.cast(new_acl, ctypes.POINTER(self._acl_header_type)).contents
            if header.size < ctypes.sizeof(self._acl_header_type):
                raise SandboxSetupError("SetEntriesInAclW returned an invalid ACL.")
            new_bytes = ctypes.string_at(new_acl, header.size)
            set_result = self._set_security(handle, 1, 0x4, None, None, new_acl, None)
            if set_result != 0:
                raise SandboxSetupError(f"SetSecurityInfo failed with Win32 error {set_result}.")
            return new_bytes
        finally:
            self._local_free(new_acl)

    def set_dacl(self, handle, dacl: bytes) -> None:
        buffer = ctypes.create_string_buffer(dacl)
        result = self._set_security(
            handle, 1, 0x4, None, None, ctypes.cast(buffer, ctypes.c_void_p), None,
        )
        if result != 0:
            raise SandboxSetupError(f"SetSecurityInfo(DACL restore) failed with Win32 error {result}.")

    def release_lock(self, lock) -> None:
        # ReleaseMutex is thread-owned. Remember a successful release so a
        # retry after CloseHandle failure does not release the mutex twice.
        key = int(lock)
        if key not in self._released_mutex_handles:
            if not self._release_mutex(lock):
                raise self._last_error("ReleaseMutex")
            self._released_mutex_handles.add(key)
        self.close_handle(lock)
        self._released_mutex_handles.discard(key)

    def close_handle(self, handle) -> None:
        if handle and not self._close(handle):
            raise self._last_error("CloseHandle")
