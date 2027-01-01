"""First-run consent (by file hash) and a cache of inspection results.

A plugin's run() only executes after the user approved that exact file.
Before approval the file is read without running it; running its top level
to inspect it needs a separate, explicit consent.  Approval is the SHA-256 of the file content,
so editing the file asks again.  Both stores are small JSON files next
to the plugins folder; they are written atomically and a corrupt file
is treated as empty (never a crash).
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

CACHE_VERSION = 1


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class ConsentStore:
    """``sha256 -> {"name", "accepted_at"}`` in ``plugin_consent.json``."""

    def __init__(self, base_dir):
        self.path = Path(base_dir) / "plugin_consent.json"

    def _entries(self) -> dict:
        entries = _read_json(self.path).get("trusted", {})
        return entries if isinstance(entries, dict) else {}

    def is_trusted(self, sha: str) -> bool:
        return sha in self._entries()

    def trust(self, sha: str, name: str) -> None:
        entries = self._entries()
        entries[sha] = {"name": name,
                        "accepted_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _write_json(self.path, {"trusted": entries})

    def revoke(self, sha: str) -> bool:
        entries = self._entries()
        if sha not in entries:
            return False
        del entries[sha]
        _write_json(self.path, {"trusted": entries})
        return True

    def all(self) -> dict:
        return dict(self._entries())


class InspectCache:
    """Caches what the worker reported for a file hash (metadata only),
    so starting the app does not spawn a process per plugin each time.
    Only ever consulted for files whose hash the user already approved."""

    def __init__(self, base_dir):
        self.path = Path(base_dir) / "plugin_inspect_cache.json"

    def get(self, sha: str) -> Optional[dict]:
        data = _read_json(self.path)
        if data.get("version") != CACHE_VERSION:
            return None
        entry = data.get("entries", {}).get(sha)
        return entry if isinstance(entry, dict) else None

    def put(self, sha: str, info: dict) -> None:
        data = _read_json(self.path)
        entries = (data.get("entries", {})
                   if data.get("version") == CACHE_VERSION else {})
        entries[sha] = info
        try:
            _write_json(self.path, {"version": CACHE_VERSION,
                                    "entries": entries})
        except OSError:
            pass  # a cache that cannot be written is harmless
