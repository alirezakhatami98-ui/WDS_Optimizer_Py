"""Fail-closed compatibility facade for user-supplied algorithm plugins.

User plugin execution is unavailable until the isolated Worker dispatch and
protected-file access boundary are implemented and verified. This module must
never import, inspect, or execute user-supplied Python source.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .algorithms.registry import ALGORITHM_REGISTRY


# Deliberately fail closed. Enabling this requires a reviewed Worker cutover.
PLUGIN_EXECUTION_AVAILABLE = False
_PLUGIN_DISABLED_MESSAGE = (
    "User-supplied plugin execution is temporarily unavailable. "
    "Plugin source files are not read, imported, or executed. "
    "Execution will be restored only through the isolated Worker."
)


@dataclass
class LoadResult:
    """Result of a plugin load request."""
    status: str
    short_id: str = ""
    error: str = ""


@dataclass
class PluginLoadReport:
    """Summary of a discovery request."""
    enabled: bool = True
    loaded: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


_PLUGIN_SHORT_IDS: set[str] = set()
_LAST_REPORT: Optional[PluginLoadReport] = None


def plugins_dir() -> Path:
    """Return the configured plugin source directory without accessing it."""
    override = os.environ.get("WDS_OPTIMIZER_PLUGINS_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".wds_optimizer" / "plugins"


def plugins_enabled() -> bool:
    """Return the user's environment-level plugin preference."""
    return os.environ.get("WDS_OPTIMIZER_DISABLE_PLUGINS", "") != "1"


def plugin_execution_available() -> bool:
    """Whether a verified isolated Worker plugin-dispatch path is available."""
    return PLUGIN_EXECUTION_AVAILABLE


def get_plugin_short_ids() -> set[str]:
    """Return identifiers loaded through the plugin subsystem (always empty)."""
    return _PLUGIN_SHORT_IDS.copy()


def last_report() -> PluginLoadReport:
    """Return the most recent discovery report."""
    return _LAST_REPORT or PluginLoadReport()


def load_plugin_from_file(
    path: str | Path, *, verbose: bool = False
) -> LoadResult:
    """Reject legacy in-process loading without opening or importing the file."""
    try:
        name = Path(path).name
    except (TypeError, ValueError, OSError):
        name = "<invalid path>"
    message = _PLUGIN_DISABLED_MESSAGE
    if verbose:
        print(f"[plugins] {name}: {message}", file=sys.stderr)
    return LoadResult("skipped", error=message)


def discover_plugins(*, verbose: bool = False) -> PluginLoadReport:
    """Fail closed: do not enumerate, read, import, or execute plugin files."""
    global _LAST_REPORT
    report = PluginLoadReport(enabled=False)
    if not plugins_enabled():
        message = (
            "Plugin discovery is disabled by "
            "WDS_OPTIMIZER_DISABLE_PLUGINS=1."
        )
    else:
        message = _PLUGIN_DISABLED_MESSAGE
    report.warnings.append(message)
    if verbose:
        print(f"[plugins] {message}", file=sys.stderr)
    _LAST_REPORT = report
    return report


def reset_plugins() -> None:
    """Clear plugin registrations left by legacy in-process sessions."""
    global _LAST_REPORT
    for short_id in list(_PLUGIN_SHORT_IDS):
        ALGORITHM_REGISTRY.pop(short_id, None)
    _PLUGIN_SHORT_IDS.clear()
    _LAST_REPORT = None


def _reset_for_tests() -> None:
    """Backward-compatible test reset."""
    reset_plugins()
