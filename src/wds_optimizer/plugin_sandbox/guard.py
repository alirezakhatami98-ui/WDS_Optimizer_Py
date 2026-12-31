"""Soft guardrail for plugin code, installed inside the worker.

Uses ``sys.addaudithook`` to refuse the things a *buggy or careless*
plugin is most likely to do by accident: start processes, open network
connections, load native libraries, write/delete files outside the
run's private work folder, or read files outside approved runtime/plugin
folders (including the installed WDS package source).

THIS IS NOT A SECURITY BOUNDARY.  A determined plugin can bypass an
audit hook (for example with native code).  Real protection against a
hostile plugin is the user's decision to trust it (see ``consent.py``)
plus the Job Object limits.  Self-contained: stdlib only, loaded by
path by ``worker_main.py``.
"""
from __future__ import annotations

import os
import sys

# Refused outright.
_ALWAYS_BLOCKED = frozenset({
    "subprocess.Popen", "os.system", "os.startfile", "os.startfile/2",
    "_winapi.CreateProcess",
    "os.exec", "os.fork", "os.forkpty", "os.posix_spawn", "os.spawn",
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg",
    "socket.getaddrinfo", "socket.gethostbyname",
    "ctypes.dlopen", "ctypes.dlsym", "ctypes.LoadLibrary",
    "urllib.Request", "http.client.connect", "webbrowser.open",
    "winreg.OpenKey", "winreg.CreateKey", "winreg.SetValue",
})

# Refused unless the target path is inside the work folder.
_PATH_EVENTS = {
    "os.remove": 0, "os.rmdir": 0, "os.mkdir": 0, "os.truncate": 0,
    "os.chmod": 0, "os.chown": 0, "os.utime": 0,
    "os.rename": (0, 1), "os.link": (0, 1), "os.symlink": (0, 1),
    "shutil.rmtree": 0, "shutil.copyfile": 1, "shutil.copytree": 1,
    "shutil.move": (0, 1), "shutil.unpack_archive": 1,
}

_WRITE_FLAGS = (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
                | os.O_APPEND)


def _norm(path) -> str:
    return os.path.normcase(os.path.realpath(os.fsdecode(path)))


def install(
    workdir: str,
    *,
    read_roots=None,
    deny_read_roots=None,
) -> None:
    """Install the hook.

    Writes are restricted to workdir. When read_roots is supplied, reads
    are restricted to those roots, except paths under deny_read_roots.
    """
    root = _norm(workdir)
    devnull = _norm(os.devnull)
    allowed_reads = (
        None if read_roots is None
        else tuple(_norm(path) for path in read_roots)
    )
    denied_reads = tuple(
        _norm(path) for path in (deny_read_roots or ())
    )

    def inside(path, roots) -> bool:
        if isinstance(path, int):
            return True
        try:
            target = _norm(path)
        except (TypeError, ValueError):
            return False
        return any(
            target == base or target.startswith(base + os.sep)
            for base in roots
        )

    def is_denied_read(path) -> bool:
        if isinstance(path, int):
            return False
        try:
            target = _norm(path)
        except (TypeError, ValueError):
            return True
        return any(
            target == base or target.startswith(base + os.sep)
            for base in denied_reads
        )

    def inside_workdir(path) -> bool:
        if inside(path, (root,)):
            return True
        if isinstance(path, int):
            return False
        try:
            return _norm(path) == devnull
        except (TypeError, ValueError):
            return False

    def deny(event: str, detail: str = ""):
        raise PermissionError(
            f"'{event}'{detail} is blocked by the plugin sandbox guard. "
            "Plugins may only read approved runtime/plugin/work folders, "
            "write inside their private work folder, and may not start "
            "processes or use the network.")

    def hook(event: str, args):
        if event in _ALWAYS_BLOCKED:
            deny(event)
            return
        if event == "open":
            path, mode, flags = args[0], args[1], args[2]
            writing = False
            if isinstance(mode, str):
                writing = any(c in mode for c in "wax+")
            if isinstance(flags, int) and flags & _WRITE_FLAGS:
                writing = True
            if writing and not inside_workdir(path):
                deny(event, f" for writing to {path!r}")
            if (
                not writing
                and allowed_reads is not None
                and (
                    is_denied_read(path)
                    or not inside(path, allowed_reads)
                )
            ):
                deny(event, f" for reading from {path!r}")
            return
        idx = _PATH_EVENTS.get(event)
        if idx is not None:
            positions = idx if isinstance(idx, tuple) else (idx,)
            for pos in positions:
                if pos < len(args) and not inside_workdir(args[pos]):
                    deny(event, f" on {args[pos]!r}")

    sys.addaudithook(hook)
