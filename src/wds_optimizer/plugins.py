"""Explicit plugin source registration, Worker inspection, and loading.

Custom algorithms are selected by an explicit filesystem path and
registered in the versioned per-user plugin manifest. The legacy
~/.wds_optimizer/plugins directory and WDS_OPTIMIZER_PLUGINS_DIR override
are never scanned.

Plugin registration does not grant execution consent. The selected file
is inspected in a restricted Worker; its module-level code runs during
Python import, but its algorithm run() entrypoint is not called.
Execution requires a separate SHA-256-bound approval.

Plugin file
-----------
A single user-selected .py file. It must export:

    ALGORITHM_META : dict    — API v1 legacy or API v2 metadata schema
    run(...)       : callable — API v1 legacy or API v2 Standard Runner entrypoint

API v1 plugin params use "maps_to": None and land in
``config.extra[short_id]``. API v2 params are resolved into the
public ``AlgorithmConfig.params`` mapping.

Security
--------
Plugins are arbitrary Python code. The worker applies resource and
audit-hook guardrails, but this is not an OS security boundary. Only
install plugins from sources you trust.

The explicit registration flow has two distinct operations:

* Inspection imports the selected module inside a restricted Worker to
  read ALGORITHM_META and the run() signature. Module-level statements
  execute during this import, but the algorithm run() entrypoint is not
  called. Inspection does not grant execution consent.
* Execution requires a separate approval bound to the exact SHA-256.
  The algorithm runs in a Worker and cannot report trusted hydraulic
  results; the Host evaluates every candidate itself.

The Worker uses resource limits and a soft audit-hook guard. This is
defense in depth, not a hard OS security boundary. Setting
WDS_PLUGIN_SANDBOX=0 explicitly opts out of process isolation for legacy
compatibility; it should not be used with untrusted plugins.

Malformed or failing plugins are reported without crashing the app.
"""
from __future__ import annotations

import importlib.util
import inspect
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .algorithms.registry import (
    ALGORITHM_REGISTRY,
    _validate_meta,
    register,
)
from .algorithm_api.metadata import validate_algorithm_metadata
from .plugin_sandbox import (
    SandboxError, make_sandboxed_run, sandbox_enabled,
)
from .plugin_sandbox.api_v2 import (
    inspect_sandboxed_api_v2_plugin,
    make_sandboxed_api_v2_run,
)
from .plugin_sandbox.consent import ConsentStore, InspectCache, file_sha256
from .plugin_sandbox.host import inspect_plugin
from .plugin_manifest import (
    PluginManifestError, get_registered_plugin, list_registered_plugins,
    register_plugin_source, unregister_plugin_source,
    update_registered_plugin_source, user_data_dir,
)


CURRENT_API_VERSION = 2
SUPPORTED_API_VERSIONS = (1, 2)
_REQUIRED_RUN_KWARGS = ("progress_callback", "cancel_callback", "meta")
MAX_PLUGIN_SOURCE_BYTES = 2 * 1024 * 1024


@dataclass
class LoadResult:
    """Result of inspecting, registering, or loading one plugin file."""
    status: str              # inspection, load, refresh, and approval lifecycle state
    short_id: str = ""
    error: str = ""
    sha256: str = ""         # inspected or loaded source digest
    metadata: Optional[dict] = None  # validated worker metadata, if available


@dataclass
class PluginLoadReport:
    """Summary of restoring explicitly registered plugin sources."""
    enabled: bool = True
    loaded: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    pending: list[tuple[str, str]] = field(default_factory=list)  # need approval
    warnings: list[str] = field(default_factory=list)


# Module-level state: short_ids registered from manifest-backed plugin
# sources, and the latest restoration report.
_PLUGIN_SHORT_IDS: set[str] = set()
_LAST_REPORT: Optional[PluginLoadReport] = None


# ---------------------------------------------------------------------
#  Directory and enable/disable
# ---------------------------------------------------------------------

def plugins_dir() -> Path:
    """Return the legacy directory path for diagnostics only.

    This directory is no longer scanned, created, or used to register
    algorithms. WDS_OPTIMIZER_PLUGINS_DIR is intentionally ignored.
    """
    return Path.home() / ".wds_optimizer" / "plugins"


def plugins_enabled() -> bool:
    """False if custom plugin restoration/loading is disabled via env var."""
    return os.environ.get("WDS_OPTIMIZER_DISABLE_PLUGINS", "") != "1"


def get_plugin_short_ids() -> set[str]:
    """Return the set of short_ids loaded from plugin files."""
    return _PLUGIN_SHORT_IDS.copy()


def last_report() -> PluginLoadReport:
    """Return the most recent compatibility report (empty if none yet)."""
    return _LAST_REPORT or PluginLoadReport()


# ---------------------------------------------------------------------
#  Import helper
# ---------------------------------------------------------------------

def _import_module_from_path(path: Path):
    """Import a .py file as a fresh module.  Safe against name collisions."""
    module_name = f"_wds_plugin_{path.stem}_{uuid.uuid4().hex[:8]}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}: not a valid Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        # Do not leave a half-initialised module in sys.modules.
        sys.modules.pop(module_name, None)
        raise
    return module


# ---------------------------------------------------------------------
#  Validation helpers
# ---------------------------------------------------------------------

def _check_run_signature(run_callable) -> None:
    """Raise ValueError if run() cannot accept the runner's kwargs."""
    try:
        sig = inspect.signature(run_callable)
    except (ValueError, TypeError):
        # Cannot introspect (e.g. C extension).  Trust the user.
        return
    params = sig.parameters
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    positional = [
        p for p in params.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                      inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional) < 2:
        raise ValueError(
            "run() must accept at least (problem, config) as the first "
            "two positional arguments"
        )
    if not has_var_kw:
        missing = [k for k in _REQUIRED_RUN_KWARGS if k not in params]
        if missing:
            raise ValueError(
                f"run() is missing keyword arguments {missing}; add them "
                f"or accept **kwargs"
            )


def _check_param_maps_to(meta: dict) -> None:
    """Plugins must not map params onto built-in family fields.

    A plugin that declared ``"maps_to": ("GA", "Pc")`` would overwrite
    a built-in algorithm's parameter.  That is not the plugin's job.
    Plugins use ``"maps_to": None`` so their values land in
    ``config.extra[short_id]``.
    """
    for p in meta["params"]:
        if p.get("maps_to") is not None:
            raise ValueError(
                f"param {p['key']!r} declares maps_to={p['maps_to']!r}; "
                f"plugins must use maps_to=None (values land in "
                f"config.extra[short_id])"
            )


# ---------------------------------------------------------------------
#  Load one file
# ---------------------------------------------------------------------

def _note(name: str, msg: str, verbose: bool) -> None:
    if verbose:
        print(f"[plugins] {name}: {msg}", file=sys.stderr)


def _check_run_info(info: Optional[dict]) -> None:
    """Same rules as ``_check_run_signature``, from the worker's report."""
    if not info or not info.get("introspectable", False):
        return  # cannot introspect: trust the user
    if int(info.get("positional", 0)) < 2:
        raise ValueError(
            "run() must accept at least (problem, config) as the first "
            "two positional arguments"
        )
    if not info.get("has_var_kw"):
        names = info.get("names", [])
        missing = [k for k in _REQUIRED_RUN_KWARGS if k not in names]
        if missing:
            raise ValueError(
                f"run() is missing keyword arguments {missing}; add them "
                f"or accept **kwargs"
            )


def _check_run_info_v2(info: Optional[dict]) -> None:
    """Validate the API v2 entrypoint signature from worker inspection."""
    if not info or not info.get("introspectable", False):
        return
    if int(info.get("positional", 0)) < 2:
        raise ValueError(
            "API v2 run() must accept (problem, config) as its first "
            "two positional arguments"
        )
    if info.get("has_var_kw"):
        return
    names = info.get("names", [])
    positional_only = set(info.get("positional_only", []))
    missing = [
        name for name in ("evaluator", "context")
        if name not in names or name in positional_only
    ]
    if missing:
        raise ValueError(
            "API v2 run() must accept keyword arguments "
            f"{missing}, or accept **kwargs"
        )


def _check_run_signature_v2(run_callable) -> None:
    """Validate a local API v2 entrypoint before registering it."""
    try:
        signature = inspect.signature(run_callable)
    except (ValueError, TypeError):
        return
    parameters = signature.parameters
    positional = [
        p for p in parameters.values()
        if p.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if len(positional) < 2:
        raise ValueError(
            "API v2 run() must accept (problem, config) as its first "
            "two positional arguments"
        )
    has_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD
        for p in parameters.values()
    )
    if has_var_kw:
        return
    missing = []
    for name in ("evaluator", "context"):
        parameter = parameters.get(name)
        if parameter is None or parameter.kind == inspect.Parameter.POSITIONAL_ONLY:
            missing.append(name)
    if missing:
        raise ValueError(
            "API v2 run() must accept keyword arguments "
            f"{missing}, or accept **kwargs"
        )


def _validate_loaded(
    name: str, meta, has_run, check_signature, verbose: bool,
    *, allow_existing_short_id: Optional[str] = None,
) -> Optional[LoadResult]:
    """Validate metadata and entrypoint for API v1 or API v2."""
    if not isinstance(meta, dict):
        msg = "ALGORITHM_META must be a dictionary"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)
    short_id = meta.get("short_id", "")
    if not isinstance(short_id, str) or not short_id:
        msg = "ALGORITHM_META['short_id'] must be a non-empty string"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)

    if not has_run:
        msg = "missing callable 'run' function"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)

    version = meta.get("api_version")
    if version is None:
        msg = "missing required metadata field 'api_version'"
        _note(name, msg, verbose)
        return LoadResult("failed", short_id=short_id, error=msg)

    if isinstance(version, bool) or version not in SUPPORTED_API_VERSIONS:
        msg = (
            f"api_version={version!r} is not supported "
            "(supported versions: 1, 2)"
        )
        _note(name, msg, verbose)
        return LoadResult("skipped", short_id=short_id, error=msg)

    if short_id in ALGORITHM_REGISTRY:
        if (
            short_id in _PLUGIN_SHORT_IDS
            and short_id == allow_existing_short_id
        ):
            # Refresh is validating a new revision of this same registered
            # identity. It is not registering or executing the new revision.
            pass
        else:
            if short_id in _PLUGIN_SHORT_IDS:
                msg = f"already loaded as {short_id!r}"
            else:
                msg = f"short_id {short_id!r} collides with an existing algorithm"
            _note(name, msg, verbose)
            return LoadResult("skipped", short_id=short_id, error=msg)

    try:
        if version == 1:
            _validate_meta(meta)
            _check_param_maps_to(meta)
        else:
            normalized = validate_algorithm_metadata(meta)
            # API v2 parameters belong to AlgorithmConfig.params; they do
            # not map onto legacy family fields.
            if any(p.get("maps_to") is not None
                   for p in normalized["params"]):
                raise ValueError(
                    "API v2 plugin params must use maps_to=None or omit it"
                )
            meta.clear()
            meta.update(normalized)
        check_signature()
    except (TypeError, ValueError) as error:
        msg = str(error)
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)
    return None


def _register(name: str, short_id: str, run_fn, meta: dict,
              verbose: bool) -> LoadResult:
    try:
        register(short_id, run=run_fn, meta=meta)
    except ValueError as e:
        msg = str(e)
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)
    _PLUGIN_SHORT_IDS.add(short_id)
    if verbose:
        print(f"[plugins] loaded {short_id!r} from {name}")
    return LoadResult("loaded", short_id=short_id)


def _state_dir() -> Path:
    """Consent, inspection cache, and registry live in per-user data."""
    return user_data_dir()



def inspect_plugin_file(
    path: str | Path, *, verbose: bool = False,
    allow_existing_short_id: Optional[str] = None,
) -> LoadResult:
    """Inspect and validate a source file in the Worker without trusting it.

    Import-time module code runs only in the restricted inspection Worker.
    The algorithm entrypoint is never called. This operation does not grant
    execution consent and does not register the algorithm in the runtime.
    """
    source = Path(path).expanduser().resolve()
    name = source.name
    if source.suffix.lower() != ".py":
        return LoadResult("failed", error="Plugin source must be a .py file")
    try:
        if source.stat().st_size > MAX_PLUGIN_SOURCE_BYTES:
            return LoadResult(
                "failed",
                error=f"Plugin source exceeds the {MAX_PLUGIN_SOURCE_BYTES // (1024 * 1024)} MiB inspection limit",
            )
        sha = file_sha256(source)
    except OSError as exc:
        return LoadResult("failed", error=f"{type(exc).__name__}: {exc}")

    try:
        info = inspect_plugin(source, expected_sha256=sha)
        if not isinstance(info, dict):
            return LoadResult(
                "failed", error="Worker returned malformed inspection data",
                sha256=sha,
            )
        if (
            not info.get("ok")
            and "wds_optimizer.algorithm_api" in str(info.get("error", ""))
        ):
            info = inspect_sandboxed_api_v2_plugin(
                source, expected_sha256=sha
            )
        elif (
            info.get("ok")
            and isinstance(info.get("meta"), dict)
            and info["meta"].get("api_version") == 2
            and info.get("inspection_api_version") != 2
        ):
            info = inspect_sandboxed_api_v2_plugin(
                source, expected_sha256=sha
            )
    except SandboxError as exc:
        return LoadResult(
            "failed", error=f"could not inspect in the sandbox: {exc}",
            sha256=sha,
        )
    except Exception as exc:
        return LoadResult(
            "failed",
            error=f"inspection failed: {type(exc).__name__}: {exc}",
            sha256=sha,
        )

    if not info.get("ok"):
        return LoadResult(
            "failed", error=str(info.get("error", "plugin inspection failed")),
            sha256=sha,
        )
    if not info.get("has_meta"):
        return LoadResult("failed", error="missing ALGORITHM_META dictionary",
                          sha256=sha)
    meta = info.get("meta")
    if not isinstance(meta, dict):
        return LoadResult("failed", error="ALGORITHM_META must be a dictionary",
                          sha256=sha)

    version = meta.get("api_version")
    signature_check = (
        (lambda: _check_run_info_v2(info.get("run_info")))
        if version == 2 else
        (lambda: _check_run_info(info.get("run_info")))
    )
    problem = _validate_loaded(
        name, meta, bool(info.get("has_run")), signature_check, verbose,
        allow_existing_short_id=allow_existing_short_id,
    )
    if problem is not None:
        problem.sha256 = sha
        return problem

    InspectCache(_state_dir()).put(sha, info)
    return LoadResult(
        "inspected", short_id=meta["short_id"], sha256=sha,
        metadata=meta,
    )


def register_plugin(path: str | Path, *, verbose: bool = False) -> LoadResult:
    """Inspect and persist an original source path without granting trust."""
    inspected = inspect_plugin_file(path, verbose=verbose)
    if inspected.status != "inspected":
        return inspected
    try:
        register_plugin_source(
            path, metadata=inspected.metadata or {}, sha256=inspected.sha256
        )
    except (OSError, ValueError, TypeError, PluginManifestError) as exc:
        return LoadResult(
            "failed", short_id=inspected.short_id,
            error=f"Could not register plugin: {exc}",
            sha256=inspected.sha256, metadata=inspected.metadata,
        )
    # A prior approval for the identical SHA-256 remains valid. This
    # reuses existing consent; registration itself never creates consent.
    if is_plugin_trusted(path):
        return load_plugin_from_file(
            path, verbose=verbose, trust=False,
            expected_sha256=inspected.sha256,
        )
    return LoadResult(
        "pending", short_id=inspected.short_id,
        error="Registered. Explicit approval is required before execution.",
        sha256=inspected.sha256, metadata=inspected.metadata,
    )


def _unload_registered_plugin(short_id: str) -> None:
    """Remove a stale registered plugin from the current runtime registry."""
    if short_id in _PLUGIN_SHORT_IDS:
        ALGORITHM_REGISTRY.pop(short_id, None)
        _PLUGIN_SHORT_IDS.discard(short_id)


def refresh_registered_plugin(
    path: str | Path, *, verbose: bool = False,
    expected_sha256: Optional[str] = None,
) -> LoadResult:
    """Re-inspect a changed registered source without granting execution trust.

    An unchanged digest is a no-op. A changed revision is Worker-inspected,
    must preserve short_id, and is atomically recorded only after validation.
    Any previously loaded callable for the old revision is unloaded as soon
    as a changed digest is observed, including when the new source is invalid.
    """
    source = Path(path).expanduser().resolve()
    try:
        entry = get_registered_plugin(source)
    except PluginManifestError as exc:
        return LoadResult("failed", error=str(exc))
    if entry is None:
        return LoadResult("failed", error="Plugin source is not registered")
    if expected_sha256 is not None and entry.get("sha256") != expected_sha256:
        return LoadResult(
            "failed", short_id=entry.get("short_id", ""),
            error="The registered revision changed; reload the catalog before refreshing.",
            sha256=entry.get("sha256", ""),
        )

    try:
        current_sha = file_sha256(source)
    except FileNotFoundError as exc:
        _unload_registered_plugin(entry["short_id"])
        return LoadResult("missing", short_id=entry["short_id"], error=str(exc))
    except OSError as exc:
        _unload_registered_plugin(entry["short_id"])
        return LoadResult(
            "unavailable", short_id=entry["short_id"],
            error=f"{type(exc).__name__}: {exc}",
        )

    if current_sha == entry["sha256"]:
        return LoadResult(
            "unchanged", short_id=entry["short_id"], sha256=current_sha,
            metadata=entry.get("metadata_snapshot"),
        )

    short_id = entry["short_id"]
    # A loaded worker callable is pinned to the old digest. It must not
    # remain selectable once the source at its registered path has changed.
    _unload_registered_plugin(short_id)

    inspected = inspect_plugin_file(
        source, verbose=verbose, allow_existing_short_id=short_id
    )
    if inspected.status != "inspected":
        if inspected.short_id and inspected.short_id != short_id:
            return LoadResult(
                "identity_changed", short_id=short_id,
                error=(
                    f"Source now declares short_id {inspected.short_id!r}; "
                    f"the registered identity is {short_id!r}. Remove this "
                    "registration and register the source again explicitly."
                ),
                sha256=inspected.sha256 or current_sha,
            )
        return LoadResult(
            "failed", short_id=short_id,
            error=inspected.error or "Updated source failed validation",
            sha256=inspected.sha256 or current_sha,
        )
    if inspected.short_id != short_id:
        return LoadResult(
            "identity_changed", short_id=short_id,
            error=(
                f"Source now declares short_id {inspected.short_id!r}; "
                f"the registered identity is {short_id!r}. Remove this "
                "registration and register the source again explicitly."
            ),
            sha256=inspected.sha256, metadata=inspected.metadata,
        )

    try:
        updated = update_registered_plugin_source(
            source,
            metadata=inspected.metadata or {},
            sha256=inspected.sha256,
            expected_old_sha256=entry["sha256"],
        )
    except (OSError, ValueError, TypeError, PluginManifestError) as exc:
        return LoadResult(
            "failed", short_id=short_id,
            error=f"Could not update plugin registration: {exc}",
            sha256=inspected.sha256, metadata=inspected.metadata,
        )

    return LoadResult(
        "updated", short_id=short_id, sha256=updated["sha256"],
        metadata=updated.get("metadata_snapshot"),
        error=(
            "Source revision validated and registered. Review it and "
            "explicitly approve this exact SHA-256 before execution."
        ),
    )


def approve_registered_plugin(
    path: str | Path, *, verbose: bool = False,
    expected_sha256: Optional[str] = None,
) -> LoadResult:
    """Approve the current exact file hash and load the registered plugin."""
    source = Path(path).expanduser().resolve()
    try:
        entries = list_registered_plugins()
    except PluginManifestError as exc:
        return LoadResult("failed", error=str(exc))
    entry = next(
        (item for item in entries
         if Path(item["source_path"]).resolve() == source),
        None,
    )
    if entry is None:
        return LoadResult("failed", error="Plugin source is not registered")
    if expected_sha256 is not None and entry.get("sha256") != expected_sha256:
        return LoadResult(
            "pending", short_id=entry.get("short_id", ""),
            error="The registered revision changed; refresh the catalog before approving it.",
            sha256=entry.get("sha256", ""),
        )
    try:
        current_sha = file_sha256(source)
    except OSError as exc:
        return LoadResult("failed", error=f"{type(exc).__name__}: {exc}")
    if current_sha != entry.get("sha256"):
        return LoadResult(
            "pending", short_id=entry.get("short_id", ""),
            error=("Source has changed since registration. Refresh and "
                   "inspect the new version before approving it."),
            sha256=current_sha,
        )
    try:
        trust_plugin(source, expected_sha256=entry["sha256"])
    except (OSError, ValueError) as exc:
        return LoadResult(
            "pending", short_id=entry.get("short_id", ""),
            error=f"Source changed before approval could be recorded: {exc}",
        )
    return load_plugin_from_file(
        source, verbose=verbose, trust=False,
        expected_sha256=entry["sha256"],
    )


def restore_registered_plugins(*, verbose: bool = False) -> PluginLoadReport:
    """Restore only manifest entries whose exact source hash is trusted.

    The legacy plugins directory is intentionally never scanned.
    """
    global _LAST_REPORT
    report = PluginLoadReport(enabled=plugins_enabled())
    if not report.enabled:
        _LAST_REPORT = report
        return report
    try:
        entries = list_registered_plugins()
    except PluginManifestError as exc:
        report.warnings.append(str(exc))
        _LAST_REPORT = report
        return report

    for entry in entries:
        source = Path(entry["source_path"])
        short_id = entry["short_id"]
        if short_id in _PLUGIN_SHORT_IDS:
            report.loaded.append(short_id)
            continue
        result = load_plugin_from_file(
            source, verbose=verbose, trust=False,
            expected_sha256=entry["sha256"],
        )
        if result.status == "loaded":
            report.loaded.append(result.short_id)
        elif result.status == "pending":
            report.pending.append((str(source), result.error))
        elif result.status == "skipped":
            report.skipped.append((str(source), result.error))
        else:
            report.failed.append((str(source), result.error))
    _LAST_REPORT = report
    return report


def revoke_registered_plugin(
    path: str | Path, *, expected_sha256: Optional[str] = None
) -> bool:
    """Revoke consent for the registered digest and unload its runtime entry.

    The manifest digest is authoritative here. The source may have changed
    since registration, so revoking the current file hash would risk leaving
    the approved registered revision trusted.
    """
    source = Path(path).expanduser().resolve()
    entry = get_registered_plugin(source)
    if entry is None:
        return False
    if expected_sha256 is not None and entry["sha256"] != expected_sha256:
        raise ValueError("The registered plugin revision changed; reload before revoking.")
    # Unload first so a consent-store write failure cannot leave the
    # already-running plugin callable active in this process.
    _unload_registered_plugin(entry["short_id"])
    ConsentStore(_state_dir()).revoke(entry["sha256"])
    return True


def remove_registered_plugin(
    path: str | Path, *, expected_sha256: Optional[str] = None
) -> bool:
    """Revoke, unload, and unregister without deleting or changing the source.

    Consent is revoked for the exact digest stored in the manifest, not the
    possibly changed bytes currently present at the original path. If the
    manifest removal fails, the plugin remains safely untrusted and unloaded.
    """
    source = Path(path).expanduser().resolve()
    entry = get_registered_plugin(source)
    if entry is None:
        return False
    if expected_sha256 is not None and entry["sha256"] != expected_sha256:
        raise ValueError("The registered plugin revision changed; reload before removing.")
    # Runtime removal is immediate even if persistence subsequently fails.
    _unload_registered_plugin(entry["short_id"])
    ConsentStore(_state_dir()).revoke(entry["sha256"])
    return unregister_plugin_source(source)


def trust_plugin(
    path: str | Path, *, expected_sha256: Optional[str] = None
) -> str:
    """Record approval for the current file hash, optionally requiring a pin.

    Callers must only use this after an explicit user action (CLI
    confirmation, GUI button). When expected_sha256 is supplied, the
    source is re-hashed immediately before recording consent so a file
    changed after inspection cannot be approved under a stale manifest pin.
    """
    path = Path(path)
    sha = file_sha256(path)
    if expected_sha256 is not None and sha != expected_sha256:
        raise ValueError("source SHA-256 no longer matches the inspected revision")
    ConsentStore(_state_dir()).trust(sha, path.name)
    return sha


def is_plugin_trusted(path: str | Path) -> bool:
    try:
        return ConsentStore(_state_dir()).is_trusted(file_sha256(path))
    except OSError:
        return False


def revoke_plugin(path: str | Path) -> bool:
    return ConsentStore(_state_dir()).revoke(file_sha256(path))


def load_plugin_from_file(
    path: str | Path,
    *,
    verbose: bool = False,
    trust: bool = False,
    expected_sha256: Optional[str] = None,
) -> LoadResult:
    """Load, validate, and register one plugin file.

    When expected_sha256 is supplied, loading is restricted to that exact
    inspected revision. With the sandbox enabled (default), an unapproved
    file is pending and is not imported.
    """
    path = Path(path)
    if sandbox_enabled():
        return _load_sandboxed(
            path, verbose=verbose, trust=trust,
            expected_sha256=expected_sha256,
        )
    return _load_in_process(
        path, verbose=verbose, expected_sha256=expected_sha256
    )


def _load_sandboxed(
    path: Path, *, verbose: bool, trust: bool,
    expected_sha256: Optional[str] = None,
) -> LoadResult:
    name = path.name
    try:
        sha = file_sha256(path)
    except OSError as e:
        msg = f"{type(e).__name__}: {e}"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)
    if expected_sha256 is not None and sha != expected_sha256:
        msg = "source SHA-256 does not match the registered inspection digest"
        _note(name, msg, verbose)
        return LoadResult("pending", error=msg, sha256=sha)

    store = ConsentStore(_state_dir())
    if not store.is_trusted(sha):
        if not trust:
            msg = ("not approved yet; the file has not been executed. "
                   "Approve it to load this plugin")
            _note(name, msg, verbose)
            return LoadResult("pending", error=msg, sha256=sha)
        store.trust(sha, name)

    cache = InspectCache(_state_dir())
    info = cache.get(sha)
    if info is None:
        try:
            info = inspect_plugin(path, expected_sha256=sha)
            # Retry API v2 import failures in the dedicated restricted
            # inspection worker; this also handles stale inspection caches.
            if (
                not info.get("ok")
                and "wds_optimizer.algorithm_api" in str(info.get("error", ""))
            ):
                info = inspect_sandboxed_api_v2_plugin(
                    path, expected_sha256=sha
                )
            elif (
                info.get("ok")
                and isinstance(info.get("meta"), dict)
                and info["meta"].get("api_version") == 2
                and info.get("inspection_api_version") != 2
            ):
                info = inspect_sandboxed_api_v2_plugin(
                    path, expected_sha256=sha
                )
        except SandboxError as e:
            msg = f"could not load in the sandbox: {e}"
            _note(name, msg, verbose)
            return LoadResult("failed", error=msg, sha256=sha)
        if info.get("ok"):
            cache.put(sha, info)

    if (
        info.get("ok")
        and isinstance(info.get("meta"), dict)
        and info["meta"].get("api_version") == 2
        and info.get("inspection_api_version") != 2
    ):
        try:
            info = inspect_sandboxed_api_v2_plugin(
                path, expected_sha256=sha
            )
            if info.get("ok"):
                cache.put(sha, info)
        except SandboxError as e:
            msg = f"could not inspect API v2 plugin in the sandbox: {e}"
            _note(name, msg, verbose)
            return LoadResult("failed", error=msg, sha256=sha)

    if not info.get("ok"):
        msg = str(info.get("error", "plugin failed to load"))
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg, sha256=sha)

    if not info.get("has_meta"):
        msg = "missing ALGORITHM_META dictionary"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg, sha256=sha)
    meta = info.get("meta")
    if not isinstance(meta, dict):
        msg = "ALGORITHM_META must be a dictionary"
        _note(name, msg, verbose)
        return LoadResult("failed", error="ALGORITHM_META must be a dictionary",
                          sha256=sha)

    version = meta.get("api_version")
    signature_check = (
        (lambda: _check_run_info_v2(info.get("run_info")))
        if version == 2
        else (lambda: _check_run_info(info.get("run_info")))
    )
    problem = _validate_loaded(
        name, meta, bool(info.get("has_run")), signature_check, verbose
    )
    if problem is not None:
        problem.sha256 = sha
        return problem

    if version == 2:
        run_fn = make_sandboxed_api_v2_run(
            path, expected_sha256=sha
        )
    else:
        run_fn = make_sandboxed_run(
            path, meta["short_id"], expected_sha256=sha
        )
    result = _register(name, meta["short_id"], run_fn, meta, verbose)
    result.sha256 = sha
    return result


def _load_in_process(
    path: Path, *, verbose: bool,
    expected_sha256: Optional[str] = None,
) -> LoadResult:
    """Legacy opt-out path: import in this process."""
    name = path.name
    if expected_sha256 is not None:
        try:
            if file_sha256(path) != expected_sha256:
                return LoadResult(
                    "pending",
                    error="source SHA-256 does not match the registered inspection digest",
                )
        except OSError as exc:
            return LoadResult("failed", error=f"{type(exc).__name__}: {exc}")
    try:
        module = _import_module_from_path(path)
    except SyntaxError as e:
        msg = f"Syntax error at line {e.lineno}: {e.msg}"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)

    if not hasattr(module, "ALGORITHM_META"):
        msg = "missing ALGORITHM_META dictionary"
        _note(name, msg, verbose)
        return LoadResult("failed", error=msg)
    meta = module.ALGORITHM_META

    version = meta.get("api_version") if isinstance(meta, dict) else None
    signature_check = (
        (lambda: _check_run_signature_v2(module.run))
        if version == 2
        else (lambda: _check_run_signature(module.run))
    )
    problem = _validate_loaded(
        name, meta, hasattr(module, "run") and callable(module.run),
        signature_check, verbose)
    if problem is not None:
        return problem

    run_fn = module.run
    if version == 2:
        run_fn._wds_api_version = 2
        run_fn._wds_sandboxed = False
        run_fn._wds_plugin_path = str(path.resolve())
    return _register(name, meta["short_id"], run_fn, meta, verbose)


# ---------------------------------------------------------------------
#  Discovery
# ---------------------------------------------------------------------

def discover_plugins(*, verbose: bool = False) -> PluginLoadReport:
    """Deprecated compatibility shim; automatic folder discovery is disabled.

    Plugins are registered only from an explicit user-selected source path.
    Files left in the legacy plugins directory are ignored.
    """
    global _LAST_REPORT
    report = PluginLoadReport(enabled=plugins_enabled())
    report.warnings.append(
        "Automatic plugin-directory discovery is disabled. "
        "Register a source file through Algorithm Manager."
    )
    _LAST_REPORT = report
    if verbose:
        print(f"[plugins] {report.warnings[-1]}", file=sys.stderr)
    return report

def reset_plugins() -> None:
    """Unregister all plugins and clear the last discovery report.

    Used when refreshing the manifest-backed registry. The legacy plugin
    directory is never scanned. Built-in algorithms are never touched.

    The CLI does not need this — each invocation runs in a fresh
    process.
    """
    global _LAST_REPORT
    for sid in list(_PLUGIN_SHORT_IDS):
        ALGORITHM_REGISTRY.pop(sid, None)
    _PLUGIN_SHORT_IDS.clear()
    _LAST_REPORT = None

# ---------------------------------------------------------------------
#  Test-only reset
# ---------------------------------------------------------------------

def _reset_for_tests() -> None:
    """Alias for reset_plugins().  Kept for backward compatibility
    with test code written before reset_plugins was public."""
    reset_plugins()