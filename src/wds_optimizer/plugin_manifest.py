"""Persistent registry for user-selected plugin source files.

The registry stores original absolute paths and a metadata snapshot for
manager display. It never copies, moves, edits, or deletes plugin source.
Execution consent remains in the separate hash-bound ConsentStore.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

MANIFEST_VERSION = 1
MANIFEST_NAME = "plugin_registry.json"


class PluginManifestError(ValueError):
    """The persistent plugin registry is malformed or unsupported."""


def user_data_dir() -> Path:
    """Return the per-user WDS data directory, independent of plugin paths."""
    override = os.environ.get("WDS_OPTIMIZER_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".wds_optimizer").resolve()


def manifest_path() -> Path:
    return user_data_dir() / MANIFEST_NAME


def _path_key(value: str | os.PathLike) -> str:
    return os.path.normcase(str(Path(value).expanduser().resolve()))


def _empty_manifest() -> dict:
    return {"version": MANIFEST_VERSION, "plugins": []}


def _read_manifest() -> dict:
    path = manifest_path()
    if not path.exists():
        return _empty_manifest()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PluginManifestError(
            f"Cannot read plugin registry {path}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise PluginManifestError("Plugin registry root must be an object")
    if type(data.get("version")) is not int or data["version"] != MANIFEST_VERSION:
        raise PluginManifestError(
            f"Unsupported plugin registry version: {data.get('version')!r}"
        )
    entries = data.get("plugins")
    if not isinstance(entries, list):
        raise PluginManifestError("Plugin registry 'plugins' must be a list")
    seen_paths: set[str] = set()
    seen_ids: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise PluginManifestError(
                f"Plugin registry entry {index} must be an object"
            )
        source = entry.get("source_path")
        short_id = entry.get("short_id")
        if (
            not isinstance(source, str)
            or not Path(source).is_absolute()
            or Path(source).suffix.lower() != ".py"
        ):
            raise PluginManifestError(
                f"Plugin registry entry {index} has no valid absolute .py source_path"
            )
        if not isinstance(short_id, str) or not short_id:
            raise PluginManifestError(
                f"Plugin registry entry {index} has no valid short_id"
            )
        digest = entry.get("sha256")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest.lower())
        ):
            raise PluginManifestError(
                f"Plugin registry entry {index} has an invalid SHA-256 digest"
            )
        snapshot = entry.get("metadata_snapshot")
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("short_id") != short_id
            or not isinstance(snapshot.get("params"), list)
            or any(not isinstance(parameter, dict)
                   for parameter in snapshot.get("params", []))
        ):
            raise PluginManifestError(
                f"Plugin registry entry {index} has an invalid metadata snapshot"
            )
        if (
            not isinstance(snapshot.get("display_name"), str)
            or not isinstance(snapshot.get("description"), str)
            or isinstance(snapshot.get("api_version"), bool)
            or not isinstance(snapshot.get("api_version"), int)
        ):
            raise PluginManifestError(
                f"Plugin registry entry {index} has invalid metadata snapshot fields"
            )
        key = _path_key(source)
        if key in seen_paths:
            raise PluginManifestError(
                f"Duplicate source path in plugin registry: {source}"
            )
        if short_id in seen_ids:
            raise PluginManifestError(
                f"Duplicate plugin short_id in registry: {short_id}"
            )
        seen_paths.add(key)
        seen_ids.add(short_id)
    return data


def _write_manifest(data: dict) -> None:
    path = manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            json.dump(data, stream, indent=2, sort_keys=True, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def list_registered_plugins() -> list[dict[str, Any]]:
    """Return defensive copies of manifest entries in registration order."""
    return [dict(entry) for entry in _read_manifest()["plugins"]]


def get_registered_plugin(source_path: str | os.PathLike) -> dict | None:
    key = _path_key(source_path)
    for entry in _read_manifest()["plugins"]:
        if _path_key(entry["source_path"]) == key:
            return dict(entry)
    return None


def register_plugin_source(
    source_path: str | os.PathLike,
    *,
    metadata: dict,
    sha256: str,
) -> dict:
    """Persist an inspected source path and display snapshot, without trust."""
    source = Path(source_path).expanduser().resolve()
    if source.suffix.lower() != ".py":
        raise ValueError("Plugin source must be a .py file")
    if not source.is_file():
        raise FileNotFoundError(source)
    if not isinstance(metadata, dict):
        raise TypeError("Plugin metadata must be a dictionary")
    short_id = metadata.get("short_id")
    if not isinstance(short_id, str) or not short_id:
        raise ValueError("Plugin metadata has no valid short_id")
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(character not in "0123456789abcdef" for character in sha256.lower())
    ):
        raise ValueError("A valid SHA-256 digest is required")
    current_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if current_digest != sha256.lower():
        raise ValueError(
            "Source changed after Worker inspection; inspect the current "
            "file revision again before registering it"
        )

    data = _read_manifest()
    source_key = _path_key(source)
    for entry in data["plugins"]:
        if _path_key(entry["source_path"]) == source_key:
            raise ValueError(f"Plugin source is already registered: {source}")
        if entry["short_id"] == short_id:
            raise ValueError(
                f"Plugin short_id {short_id!r} is already registered "
                f"from {entry['source_path']}"
            )

    # Metadata is a display/diagnostic snapshot only. The source file
    # remains authoritative and G3 refresh will re-inspect it.
    safe_meta = json.loads(json.dumps(metadata, ensure_ascii=False))
    entry = {
        "source_path": str(source),
        "short_id": short_id,
        "sha256": sha256.lower(),
        "metadata_snapshot": safe_meta,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    data["plugins"].append(entry)
    _write_manifest(data)
    return dict(entry)



def update_registered_plugin_source(
    source_path: str | os.PathLike,
    *,
    metadata: dict,
    sha256: str,
    expected_old_sha256: str,
) -> dict:
    """Atomically update a registered source revision after Worker inspection.

    The original path and short_id are immutable in this operation. The
    caller must explicitly re-register if the plugin identity changes.
    """
    source = Path(source_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if not isinstance(metadata, dict):
        raise TypeError("Plugin metadata must be a dictionary")
    short_id = metadata.get("short_id")
    if not isinstance(short_id, str) or not short_id:
        raise ValueError("Plugin metadata has no valid short_id")
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(character not in "0123456789abcdef" for character in sha256.lower())
    ):
        raise ValueError("A valid SHA-256 digest is required")
    current_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if current_digest != sha256.lower():
        raise ValueError(
            "Source changed after Worker inspection; inspect the current "
            "file revision again before updating the registration"
        )

    data = _read_manifest()
    source_key = _path_key(source)
    target = next(
        (entry for entry in data["plugins"]
         if _path_key(entry["source_path"]) == source_key),
        None,
    )
    if target is None:
        raise ValueError(f"Plugin source is not registered: {source}")
    if target["sha256"] != expected_old_sha256:
        raise ValueError(
            "Plugin registration changed during refresh; reload the registry "
            "and retry"
        )
    if short_id != target["short_id"]:
        raise ValueError(
            "Plugin short_id changed; remove the old registration and "
            "register the source again explicitly"
        )
    for entry in data["plugins"]:
        if entry is not target and entry["short_id"] == short_id:
            raise ValueError(
                f"Plugin short_id {short_id!r} is already registered "
                f"from {entry['source_path']}"
            )

    safe_meta = json.loads(json.dumps(metadata, ensure_ascii=False))
    target["sha256"] = sha256.lower()
    target["metadata_snapshot"] = safe_meta
    target["last_refreshed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _write_manifest(data)
    return dict(target)

def unregister_plugin_source(source_path: str | os.PathLike) -> bool:
    """Remove only a registry entry; never touch the user's source file."""
    key = _path_key(source_path)
    data = _read_manifest()
    kept = [
        entry for entry in data["plugins"]
        if _path_key(entry["source_path"]) != key
    ]
    if len(kept) == len(data["plugins"]):
        return False
    data["plugins"] = kept
    _write_manifest(data)
    return True


def clear_manifest_for_tests() -> None:
    """Test helper; production code must use unregister_plugin_source."""
    path = manifest_path()
    try:
        path.unlink()
    except FileNotFoundError:
        pass
