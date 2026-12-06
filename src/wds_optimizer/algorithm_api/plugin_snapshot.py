"""Bounded plugin source acquisition and per-execution snapshot storage.

This module does not execute plugin code, establish a complete OS sandbox, or
make source bytes safe to execute. Windows snapshot directories inherit their
parent DACL; this module does not modify or certify that security descriptor.
Snapshot cleanup and crash recovery are handled separately.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO


MAX_PLUGIN_SOURCE_BYTES = 1024 * 1024
_UTF8_BOM = b"\xef\xbb\xbf"
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_FILE_ATTRIBUTE_DIRECTORY = 0x0010


class PluginSourceError(ValueError):
    """Raised when a selected plugin source file is not acceptable."""


@dataclass(frozen=True)
class PluginSource:
    """One bounded, immutable view of the bytes read from a plugin file."""

    source_bytes: bytes
    source_text: str
    sha256: str
    original_path: Path

    @property
    def size_bytes(self) -> int:
        return len(self.source_bytes)


def decode_plugin_source(source_bytes: bytes) -> str:
    """Decode only strict UTF-8, accepting and stripping an optional UTF-8 BOM."""
    if not isinstance(source_bytes, bytes):
        raise TypeError("source_bytes must be bytes.")
    try:
        if source_bytes.startswith(_UTF8_BOM):
            return source_bytes.decode("utf-8-sig", errors="strict")
        return source_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise PluginSourceError(
            "Plugin source must be UTF-8 encoded, optionally with a UTF-8 BOM."
        ) from exc


def _is_reparse_point(file_stat: os.stat_result) -> bool:
    attributes = getattr(file_stat, "st_file_attributes", 0)
    return bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _validate_path(path: str | os.PathLike[str]) -> Path:
    try:
        candidate = Path(path)
    except (TypeError, ValueError, OSError) as exc:
        raise PluginSourceError("Plugin path is invalid.") from exc

    if not candidate.is_absolute():
        raise PluginSourceError("Plugin path must be absolute.")
    if candidate.suffix.lower() != ".py":
        raise PluginSourceError("Only a single .py plugin file is supported.")

    # Reject reparse points in every existing path component, not just the
    # selected file. This is a preflight check; Windows still uses
    # OPEN_REPARSE_POINT on the final component when opening the file.
    absolute = Path(os.path.abspath(candidate))
    components = list(reversed((absolute, *absolute.parents)))
    for component in components:
        try:
            component_stat = component.lstat()
        except OSError as exc:
            raise PluginSourceError(
                "Plugin source path contains an inaccessible component."
            ) from exc
        if stat.S_ISLNK(component_stat.st_mode) or _is_reparse_point(component_stat):
            raise PluginSourceError(
                "Plugin source path must not contain symbolic links or reparse points."
            )

    try:
        initial = absolute.lstat()
    except OSError as exc:
        raise PluginSourceError("Plugin source file cannot be accessed.") from exc

    if not stat.S_ISREG(initial.st_mode):
        raise PluginSourceError("Plugin source must be a regular file.")
    if initial.st_size > MAX_PLUGIN_SOURCE_BYTES:
        raise PluginSourceError(
            f"Plugin source exceeds the {MAX_PLUGIN_SOURCE_BYTES}-byte limit."
        )

    # Normalize lexical aliases without resolving/following filesystem links.
    return absolute


def _open_windows_source(path: Path) -> BinaryIO:
    """Open the final path component without following a reparse point.

    Sharing only for reads prevents a new writer or deleter from opening the
    file while this handle is held. If an existing writer conflicts, opening
    fails closed rather than weakening the sharing mode.
    """
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _ByHandleFileInformation(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTimeLow", wintypes.DWORD),
            ("ftCreationTimeHigh", wintypes.DWORD),
            ("ftLastAccessTimeLow", wintypes.DWORD),
            ("ftLastAccessTimeHigh", wintypes.DWORD),
            ("ftLastWriteTimeLow", wintypes.DWORD),
            ("ftLastWriteTimeHigh", wintypes.DWORD),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    get_info = kernel32.GetFileInformationByHandle
    get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ByHandleFileInformation))
    get_info.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    generic_read = 0x80000000
    share_read = 0x00000001
    open_existing = 3
    flag_open_reparse_point = 0x00200000
    flag_sequential_scan = 0x08000000
    invalid_handle = ctypes.c_void_p(-1).value

    handle = create_file(
        str(path),
        generic_read,
        share_read,
        None,
        open_existing,
        flag_open_reparse_point | flag_sequential_scan,
        None,
    )
    if handle == invalid_handle:
        error = ctypes.get_last_error()
        raise PluginSourceError(
            f"Plugin source could not be opened safely (Win32 error {error})."
        )

    try:
        info = _ByHandleFileInformation()
        if not get_info(handle, ctypes.byref(info)):
            error = ctypes.get_last_error()
            raise PluginSourceError(
                f"Plugin source handle could not be inspected (Win32 error {error})."
            )
        if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise PluginSourceError(
                "Plugin source must not be a symbolic link or reparse point."
            )
        if info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY:
            raise PluginSourceError("Plugin source must be a regular file.")
        size = (int(info.nFileSizeHigh) << 32) | int(info.nFileSizeLow)
        if size > MAX_PLUGIN_SOURCE_BYTES:
            raise PluginSourceError(
                f"Plugin source exceeds the {MAX_PLUGIN_SOURCE_BYTES}-byte limit."
            )

        fd = msvcrt.open_osfhandle(
            int(handle), os.O_RDONLY | getattr(os, "O_BINARY", 0)
        )
        handle = None
        return os.fdopen(fd, "rb")
    finally:
        if handle is not None:
            close_handle(handle)


def _open_source(path: Path) -> BinaryIO:
    if os.name == "nt":
        return _open_windows_source(path)

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise PluginSourceError("Plugin source could not be opened safely.") from exc
    return os.fdopen(fd, "rb")


def read_plugin_source(
    path: str | os.PathLike[str],
    *,
    max_bytes: int = MAX_PLUGIN_SOURCE_BYTES,
) -> PluginSource:
    """Read one regular .py file once, with a strict size and encoding bound.

    On Windows the file is opened with OPEN_REPARSE_POINT and read-only sharing.
    On POSIX, O_NOFOLLOW is used where available. Metadata is checked before and
    after reading to detect ordinary concurrent modifications. This is not a
    guarantee against a hostile process with the same user identity.
    """
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")
    if max_bytes > MAX_PLUGIN_SOURCE_BYTES:
        raise ValueError(
            f"max_bytes cannot exceed the fixed {MAX_PLUGIN_SOURCE_BYTES}-byte limit."
        )

    source_path = _validate_path(path)
    try:
        before = source_path.stat()
        if not stat.S_ISREG(before.st_mode) or _is_reparse_point(before):
            raise PluginSourceError("Plugin source must be a regular non-reparse file.")
        if before.st_size > max_bytes:
            raise PluginSourceError(
                f"Plugin source exceeds the {max_bytes}-byte limit."
            )

        with _open_source(source_path) as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise PluginSourceError("Opened plugin source is not a regular file.")
            if _is_reparse_point(opened):
                raise PluginSourceError("Opened plugin source is a reparse point.")
            if opened.st_size > max_bytes:
                raise PluginSourceError(
                    f"Plugin source exceeds the {max_bytes}-byte limit."
                )

            data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise PluginSourceError(
                    f"Plugin source exceeds the {max_bytes}-byte limit."
                )
            after = os.fstat(stream.fileno())

        identity_before = (
            getattr(opened, "st_dev", None),
            getattr(opened, "st_ino", None),
            opened.st_size,
            opened.st_mtime_ns,
            opened.st_ctime_ns,
        )
        identity_after = (
            getattr(after, "st_dev", None),
            getattr(after, "st_ino", None),
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        )
        if identity_before != identity_after or len(data) != after.st_size:
            raise PluginSourceError(
                "Plugin source changed while it was being read; retry from a stable file."
            )
    except PluginSourceError:
        raise
    except OSError as exc:
        raise PluginSourceError("Plugin source could not be read consistently.") from exc

    source_text = decode_plugin_source(data)
    return PluginSource(
        source_bytes=data,
        source_text=source_text,
        sha256=hashlib.sha256(data).hexdigest(),
        original_path=source_path,
    )


class SnapshotLease:
    """An OS byte-range/shared-file lock held while a snapshot may be in use."""

    def __init__(self, stream: BinaryIO, *, exclusive: bool) -> None:
        self._stream = stream
        self.exclusive = exclusive
        self._closed = False
        self._overlapped = None
        self._kernel32 = None

    @classmethod
    def acquire(
        cls,
        path: Path,
        *,
        exclusive: bool,
        create: bool = False,
    ) -> "SnapshotLease":
        if create:
            stream = open(path, "x+b", buffering=0)
            try:
                stream.write(b"\\x00")
                stream.flush()
                os.fsync(stream.fileno())
            except Exception:
                stream.close()
                raise
        else:
            stream = open(path, "r+b", buffering=0)
            if os.fstat(stream.fileno()).st_size < 1:
                stream.close()
                raise PluginSourceError("Snapshot lease file is incomplete.")

        lease = cls(stream, exclusive=exclusive)
        try:
            lease._lock()
            return lease
        except Exception:
            stream.close()
            raise

    def _lock(self) -> None:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class _Overlapped(ctypes.Structure):
                _fields_ = [
                    ("Internal", ctypes.c_size_t),
                    ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD),
                    ("OffsetHigh", wintypes.DWORD),
                    ("hEvent", wintypes.HANDLE),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            lock_file = kernel32.LockFileEx
            lock_file.argtypes = (
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.POINTER(_Overlapped),
            )
            lock_file.restype = wintypes.BOOL
            overlapped = _Overlapped()
            flags = 0x00000001  # LOCKFILE_FAIL_IMMEDIATELY
            if self.exclusive:
                flags |= 0x00000002  # LOCKFILE_EXCLUSIVE_LOCK
            handle = wintypes.HANDLE(msvcrt_get_osfhandle(self._stream.fileno()))
            if not lock_file(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
                error = ctypes.get_last_error()
                if error in (32, 33):
                    raise BlockingIOError("Snapshot is currently leased by another process.")
                raise OSError(error, "LockFileEx failed for snapshot lease.")
            self._overlapped = overlapped
            self._kernel32 = kernel32
        else:
            import fcntl

            operation = fcntl.LOCK_EX if self.exclusive else fcntl.LOCK_SH
            try:
                fcntl.flock(self._stream.fileno(), operation | fcntl.LOCK_NB)
            except BlockingIOError:
                raise BlockingIOError(
                    "Snapshot is currently leased by another process."
                ) from None

    def close(self) -> None:
        if self._closed:
            return
        try:
            if os.name == "nt" and self._overlapped is not None:
                import ctypes
                from ctypes import wintypes

                unlock_file = self._kernel32.UnlockFileEx
                unlock_file.argtypes = (
                    wintypes.HANDLE,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.DWORD,
                    wintypes.LPVOID,
                )
                unlock_file.restype = wintypes.BOOL
                handle = wintypes.HANDLE(msvcrt_get_osfhandle(self._stream.fileno()))
                if not unlock_file(
                    handle, 0, 1, 0, ctypes.byref(self._overlapped)
                ):
                    error = ctypes.get_last_error()
                    raise OSError(error, "UnlockFileEx failed for snapshot lease.")
            elif os.name != "nt":
                import fcntl

                fcntl.flock(self._stream.fileno(), fcntl.LOCK_UN)
        finally:
            self._stream.close()
            self._closed = True

    def __enter__(self) -> "SnapshotLease":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def msvcrt_get_osfhandle(fd: int) -> int:
    import msvcrt

    return msvcrt.get_osfhandle(fd)


@dataclass(frozen=True)
class PluginSnapshot:
    """A completed per-execution source snapshot on disk."""

    path: Path
    directory: Path
    sha256: str
    size_bytes: int
    snapshot_id: str = ""
    lease: SnapshotLease | None = field(default=None, compare=False, repr=False)


class PluginSnapshotStore:
    """Create and verify one-shot snapshots beneath a configured Host root.

    The caller must choose a root outside the plugin directory. This class
    creates a unique per-snapshot directory and publishes the completed file
    through an exclusive hard link. On POSIX it requests owner-only directory
    and file permissions. On Windows the new directory inherits its parent's
    DACL; this class does not modify or certify that DACL. Production Worker
    handoff must remain disabled until the selected root's access controls and
    workspace quota are independently validated.
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        try:
            candidate = Path(root)
        except (TypeError, ValueError, OSError) as exc:
            raise PluginSourceError("Snapshot root path is invalid.") from exc
        if not candidate.is_absolute():
            raise PluginSourceError("Snapshot root must be an absolute path.")
        absolute = Path(os.path.abspath(candidate))
        for component in reversed((absolute, *absolute.parents)):
            try:
                info = component.lstat()
            except OSError as exc:
                raise PluginSourceError(
                    "Snapshot root contains an inaccessible path component."
                ) from exc
            if stat.S_ISLNK(info.st_mode) or _is_reparse_point(info):
                raise PluginSourceError(
                    "Snapshot root must not contain symbolic links or reparse points."
                )
        try:
            root_info = absolute.lstat()
        except OSError as exc:
            raise PluginSourceError("Snapshot root does not exist.") from exc
        if not stat.S_ISDIR(root_info.st_mode):
            raise PluginSourceError("Snapshot root must be an existing directory.")
        self.root = absolute

    @staticmethod
    def _is_inside(path: Path, parent: Path) -> bool:
        try:
            path.relative_to(parent)
            return True
        except ValueError:
            return False

    def _create_run_directory(self) -> Path:
        # mkdir is exclusive: an existing random-name collision is never reused.
        for _ in range(10):
            directory = self.root / f"wds-plugin-{secrets.token_hex(16)}"
            try:
                directory.mkdir(mode=0o700)
            except FileExistsError:
                continue
            except OSError as exc:
                raise PluginSourceError(
                    "A per-run snapshot directory could not be created."
                ) from exc
            try:
                if os.name != "nt":
                    os.chmod(directory, 0o700)
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or _is_reparse_point(info):
                    raise PluginSourceError(
                        "The created snapshot directory is not a regular directory."
                    )
                return directory
            except Exception:
                try:
                    directory.rmdir()
                except OSError:
                    pass
                raise
        raise PluginSourceError(
            "Unable to allocate a unique snapshot directory after repeated collisions."
        )

    @staticmethod
    def _write_all(fd: int, data: bytes) -> None:
        view = memoryview(data)
        offset = 0
        while offset < len(view):
            written = os.write(fd, view[offset:])
            if written <= 0:
                raise PluginSourceError("Snapshot write made no forward progress.")
            offset += written

    def create(self, source: PluginSource) -> PluginSnapshot:
        """Persist exactly the already-read source bytes; never reopen original_path."""
        if not isinstance(source, PluginSource):
            raise TypeError("source must be a PluginSource instance.")
        if not isinstance(source.source_bytes, bytes) or not isinstance(source.source_text, str):
            raise PluginSourceError("PluginSource must contain bytes and decoded text.")
        try:
            original_path = Path(source.original_path)
        except (TypeError, ValueError, OSError) as exc:
            raise PluginSourceError("PluginSource original path is invalid.") from exc
        if not original_path.is_absolute():
            raise PluginSourceError("PluginSource original path must be absolute.")
        if len(source.source_bytes) > MAX_PLUGIN_SOURCE_BYTES:
            raise PluginSourceError("Plugin source exceeds the fixed 1 MiB limit.")
        actual_hash = hashlib.sha256(source.source_bytes).hexdigest()
        if actual_hash != source.sha256:
            raise PluginSourceError("PluginSource content hash does not match its bytes.")
        if decode_plugin_source(source.source_bytes) != source.source_text:
            raise PluginSourceError("PluginSource decoded text does not match its bytes.")

        original_parent = original_path.parent
        if self._is_inside(self.root, original_parent):
            raise PluginSourceError(
                "Snapshot root must be outside the selected plugin directory."
            )

        directory = self._create_run_directory()
        snapshot_id = directory.name.removeprefix("wds-plugin-")
        path = directory / "plugin.py"
        partial_path = directory / ".plugin.py.partial"
        manifest_path = directory / ".owner.json"
        lease_path = directory / ".lease"
        fd: int | None = None
        lease: SnapshotLease | None = None
        try:
            # The shared lease is held by the creating Host for the complete
            # lifetime of the returned snapshot. A future Worker must acquire
            # its own shared lease before it may open/import the snapshot.
            lease = SnapshotLease.acquire(lease_path, exclusive=False, create=True)
            manifest = {
                "format_version": 1,
                "snapshot_id": snapshot_id,
                "sha256": actual_hash,
                "size_bytes": len(source.source_bytes),
            }
            manifest_bytes = json.dumps(
                manifest, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            manifest_fd = os.open(
                manifest_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
            try:
                self._write_all(manifest_fd, manifest_bytes)
                os.fsync(manifest_fd)
            finally:
                os.close(manifest_fd)

            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            flags |= getattr(os, "O_BINARY", 0)
            fd = os.open(partial_path, flags, 0o600)
            self._write_all(fd, source.source_bytes)
            os.fsync(fd)
            os.close(fd)
            fd = None

            # Hard-link publication is atomic and fails rather than replacing
            # an existing destination. The temporary name is in the same
            # directory/volume, so no cross-volume copy is involved.
            os.link(partial_path, path)
            partial_path.unlink()

            snapshot = PluginSnapshot(
                path=path,
                directory=directory,
                sha256=actual_hash,
                size_bytes=len(source.source_bytes),
                snapshot_id=snapshot_id,
                lease=lease,
            )
            self.verify(snapshot)
            return snapshot
        except Exception:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if lease is not None:
                try:
                    lease.close()
                except OSError:
                    pass
            # This directory was freshly and exclusively created by this call.
            # Remove only artifacts created by this incomplete creation.
            try:
                partial_path.unlink(missing_ok=True)
                path.unlink(missing_ok=True)
                manifest_path.unlink(missing_ok=True)
                lease_path.unlink(missing_ok=True)
                directory.rmdir()
            except OSError:
                # Preserve leftovers if cleanup cannot be proven complete.
                pass
            raise


    def _read_manifest(self, directory: Path) -> dict[str, object]:
        manifest_path = directory / ".owner.json"
        info = manifest_path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse_point(info)
            or info.st_size > 4096
        ):
            raise PluginSourceError("Snapshot ownership manifest is not a valid regular file.")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise PluginSourceError("Snapshot ownership manifest is unreadable or invalid.") from exc
        expected_id = directory.name.removeprefix("wds-plugin-")
        if (
            not isinstance(manifest, dict)
            or set(manifest) != {"format_version", "snapshot_id", "sha256", "size_bytes"}
            or isinstance(manifest.get("format_version"), bool)
            or manifest.get("format_version") != 1
            or len(expected_id) != 32
            or any(ch not in "0123456789abcdef" for ch in expected_id)
            or manifest.get("snapshot_id") != expected_id
            or not isinstance(manifest.get("sha256"), str)
            or len(manifest["sha256"]) != 64
            or any(ch not in "0123456789abcdef" for ch in manifest["sha256"])
            or isinstance(manifest.get("size_bytes"), bool)
            or not isinstance(manifest.get("size_bytes"), int)
            or not 0 <= manifest["size_bytes"] <= MAX_PLUGIN_SOURCE_BYTES
        ):
            raise PluginSourceError("Snapshot ownership manifest fields are invalid.")
        return manifest

    def acquire_worker_lease(self, directory: str | os.PathLike[str]) -> SnapshotLease:
        """Acquire a shared lease before a Worker opens or imports a snapshot."""
        candidate = Path(os.path.abspath(Path(directory)))
        snapshot_id = candidate.name.removeprefix("wds-plugin-")
        if (
            candidate.parent != self.root
            or not candidate.name.startswith("wds-plugin-")
            or len(snapshot_id) != 32
            or any(ch not in "0123456789abcdef" for ch in snapshot_id)
        ):
            raise PluginSourceError("Snapshot directory does not belong to this store.")
        info = candidate.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse_point(info)
        ):
            raise PluginSourceError("Snapshot directory is not a regular directory.")
        lease = SnapshotLease.acquire(candidate / ".lease", exclusive=False)
        try:
            self._read_manifest(candidate)
            return lease
        except Exception:
            lease.close()
            raise

    @staticmethod
    def _read_snapshot_candidate(path: Path) -> bytes:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or _is_reparse_point(info)
            or info.st_size > MAX_PLUGIN_SOURCE_BYTES
        ):
            raise PluginSourceError("Snapshot artifact is not a valid regular file.")
        with open(path, "rb") as stream:
            data = stream.read(MAX_PLUGIN_SOURCE_BYTES + 1)
        if len(data) > MAX_PLUGIN_SOURCE_BYTES or len(data) != info.st_size:
            raise PluginSourceError("Snapshot artifact size is inconsistent.")
        return data

    def _cleanup_locked_directory(
        self,
        directory: Path,
        lease: SnapshotLease,
    ) -> bool:
        manifest = self._read_manifest(directory)
        allowed = {".owner.json", ".lease", "plugin.py", ".plugin.py.partial"}
        entries = {item.name for item in directory.iterdir()}
        if not entries.issubset(allowed) or not {".owner.json", ".lease"}.issubset(entries):
            return False

        expected_hash = str(manifest["sha256"])
        expected_size = int(manifest["size_bytes"])
        final_path = directory / "plugin.py"
        partial_path = directory / ".plugin.py.partial"

        if "plugin.py" in entries:
            final_bytes = self._read_snapshot_candidate(final_path)
            if (
                len(final_bytes) != expected_size
                or hashlib.sha256(final_bytes).hexdigest() != expected_hash
            ):
                return False
            decode_plugin_source(final_bytes)

        if ".plugin.py.partial" in entries:
            partial_bytes = self._read_snapshot_candidate(partial_path)
            if "plugin.py" in entries and partial_bytes != final_bytes:
                return False
            # A partial-only artifact is a known interrupted write. The
            # exclusive lease proves no conforming Host/Worker still uses it.

        if "plugin.py" in entries:
            final_path.unlink()
        if ".plugin.py.partial" in entries:
            partial_path.unlink()
        (directory / ".owner.json").unlink()
        lease.close()
        (directory / ".lease").unlink()
        directory.rmdir()
        return True

    def cleanup(
        self,
        snapshot: PluginSnapshot,
        *,
        worker_exit_confirmed: bool,
    ) -> bool:
        """Delete a snapshot only after Worker exit is confirmed and no lease remains."""
        if not worker_exit_confirmed:
            return False
        if not isinstance(snapshot, PluginSnapshot):
            raise TypeError("snapshot must be a PluginSnapshot instance.")
        if snapshot.directory.parent != self.root:
            raise PluginSourceError("Snapshot does not belong to this snapshot store.")

        if snapshot.lease is not None:
            snapshot.lease.close()
        try:
            exclusive_lease = SnapshotLease.acquire(
                snapshot.directory / ".lease", exclusive=True
            )
        except BlockingIOError:
            return False
        except OSError:
            return False
        try:
            cleaned = self._cleanup_locked_directory(snapshot.directory, exclusive_lease)
            if not cleaned and not exclusive_lease._closed:
                exclusive_lease.close()
            return cleaned
        except (OSError, PluginSourceError):
            if not exclusive_lease._closed:
                exclusive_lease.close()
            return False

    def recover_stale(self) -> dict[str, int]:
        """Remove only recognized stale snapshots with an exclusive lease.

        Unknown, malformed, active, or structurally unexpected directories are
        preserved. A Worker must hold a shared lease for its entire use.
        """
        report = {"cleaned": 0, "active": 0, "preserved": 0}
        for directory in self.root.iterdir():
            if not directory.name.startswith("wds-plugin-"):
                continue
            snapshot_id = directory.name.removeprefix("wds-plugin-")
            if len(snapshot_id) != 32 or any(
                ch not in "0123456789abcdef" for ch in snapshot_id
            ):
                report["preserved"] += 1
                continue
            try:
                info = directory.lstat()
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or stat.S_ISLNK(info.st_mode)
                    or _is_reparse_point(info)
                ):
                    report["preserved"] += 1
                    continue
                lease = SnapshotLease.acquire(directory / ".lease", exclusive=True)
            except BlockingIOError:
                report["active"] += 1
                continue
            except (OSError, PluginSourceError):
                report["preserved"] += 1
                continue

            try:
                if self._cleanup_locked_directory(directory, lease):
                    report["cleaned"] += 1
                else:
                    if not lease._closed:
                        lease.close()
                    report["preserved"] += 1
            except (OSError, PluginSourceError):
                if not lease._closed:
                    lease.close()
                report["preserved"] += 1
        return report

    def verify(self, snapshot: PluginSnapshot) -> None:
        """Re-read the snapshot itself and fail closed on size/hash/type changes."""
        if not isinstance(snapshot, PluginSnapshot):
            raise TypeError("snapshot must be a PluginSnapshot instance.")
        if snapshot.directory.parent != self.root or snapshot.path != snapshot.directory / "plugin.py":
            raise PluginSourceError("Snapshot does not belong to this snapshot store.")
        if snapshot.size_bytes < 0 or snapshot.size_bytes > MAX_PLUGIN_SOURCE_BYTES:
            raise PluginSourceError("Snapshot has an invalid recorded size.")
        try:
            directory_info = snapshot.directory.lstat()
            if (
                not stat.S_ISDIR(directory_info.st_mode)
                or stat.S_ISLNK(directory_info.st_mode)
                or _is_reparse_point(directory_info)
            ):
                raise PluginSourceError("Snapshot directory is not a regular directory.")
            path = _validate_path(snapshot.path)
            with _open_source(path) as stream:
                opened = os.fstat(stream.fileno())
                if not stat.S_ISREG(opened.st_mode) or _is_reparse_point(opened):
                    raise PluginSourceError("Snapshot is not a regular non-reparse file.")
                if opened.st_size != snapshot.size_bytes:
                    raise PluginSourceError("Snapshot size does not match its recorded size.")
                data = stream.read(MAX_PLUGIN_SOURCE_BYTES + 1)
                after = os.fstat(stream.fileno())
            if (
                len(data) != snapshot.size_bytes
                or len(data) > MAX_PLUGIN_SOURCE_BYTES
                or opened.st_size != after.st_size
                or opened.st_mtime_ns != after.st_mtime_ns
                or opened.st_ctime_ns != after.st_ctime_ns
            ):
                raise PluginSourceError("Snapshot changed while it was being verified.")
            if hashlib.sha256(data).hexdigest() != snapshot.sha256:
                raise PluginSourceError("Snapshot SHA-256 verification failed.")
            decode_plugin_source(data)
        except PluginSourceError:
            raise
        except OSError as exc:
            raise PluginSourceError("Snapshot could not be safely verified.") from exc

