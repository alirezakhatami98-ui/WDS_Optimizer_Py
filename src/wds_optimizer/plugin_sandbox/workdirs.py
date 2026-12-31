"""Per-run temporary folders and safe cleanup of abandoned ones.

A folder name carries the PID of the host that created it. A host that is
killed cannot remove its folder, so the next desktop start sweeps folders
whose owner is gone. Anything uncertain is left alone.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import time
from pathlib import Path
from typing import Optional

_NAME = re.compile(r"^wds_plugin_p(\d+)_[A-Za-z0-9_]+$")
MIN_AGE_S = 3600.0


def current_prefix() -> str:
    return f"wds_plugin_p{os.getpid()}_"


def _process_alive(pid: int) -> bool:
    """Return ``False`` only when the process certainly does not exist."""
    if os.name == "nt":
        # os.kill() terminates processes on Windows, so it cannot be used.
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                    wintypes.DWORD]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER
        try:
            return k32.WaitForSingleObject(handle, 0) != 0  # 0: exited
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def sweep_stale_workdirs(root: Optional[Path] = None,
                         *, min_age_s: float = MIN_AGE_S) -> int:
    """Remove this application's abandoned run folders; return the count."""
    root = Path(root or tempfile.gettempdir())
    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        match = _NAME.match(entry.name)
        if not match:
            continue
        try:
            info = entry.lstat()
            reparse = getattr(info, "st_file_attributes", 0) & 0x400
            if not stat.S_ISDIR(info.st_mode) or reparse:
                continue  # never follow a symlink or junction
            if time.time() - info.st_mtime < min_age_s:
                continue
            pid = int(match.group(1))
            if pid == os.getpid() or _process_alive(pid):
                continue
            shutil.rmtree(entry)
            removed += 1
        except (OSError, OverflowError, ValueError):
            continue
    return removed
