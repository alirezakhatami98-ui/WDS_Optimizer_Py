"""Non-executing extraction and validation of legacy plugin metadata."""

from __future__ import annotations

import ast
from copy import deepcopy
from typing import Any

from wds_optimizer.algorithms.registry import _validate_meta


CURRENT_PLUGIN_API_VERSION = 1


class PluginMetadataError(ValueError):
    """Base error for statically invalid plugin metadata."""


class UnsupportedPluginAPIVersion(PluginMetadataError):
    """Raised when a literal plugin metadata version is not supported."""


def _metadata_bindings(tree: ast.Module) -> list[ast.AST]:
    """Return AST nodes that bind the name ALGORITHM_META anywhere."""
    bindings: list[ast.AST] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id == "ALGORITHM_META" and isinstance(node.ctx, ast.Store):
                bindings.append(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == "ALGORITHM_META":
                bindings.append(node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound_name = alias.asname or alias.name.split(".", 1)[0]
                if bound_name == "ALGORITHM_META":
                    bindings.append(alias)
        elif isinstance(node, ast.ExceptHandler):
            if node.name == "ALGORITHM_META":
                bindings.append(node)
        elif isinstance(node, ast.MatchAs):
            if node.name == "ALGORITHM_META":
                bindings.append(node)
        elif isinstance(node, ast.MatchStar):
            if node.name == "ALGORITHM_META":
                bindings.append(node)
        elif isinstance(node, ast.MatchMapping):
            if node.rest == "ALGORITHM_META":
                bindings.append(node)

    return bindings


def _validate_plugin_metadata(metadata: Any) -> dict[str, Any]:
    if not isinstance(metadata, dict):
        raise PluginMetadataError("ALGORITHM_META must be a dict")

    if "short_id" not in metadata or not isinstance(metadata["short_id"], str) or not metadata["short_id"]:
        raise PluginMetadataError(
            "ALGORITHM_META['short_id'] must be a non-empty string"
        )

    if "api_version" not in metadata:
        raise PluginMetadataError(
            "ALGORITHM_META is missing 'api_version' (current: 1)"
        )

    version = metadata["api_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise PluginMetadataError("ALGORITHM_META['api_version'] must be an integer")

    if version != CURRENT_PLUGIN_API_VERSION:
        raise UnsupportedPluginAPIVersion(
            f"api_version={version} is not supported "
            f"(current: {CURRENT_PLUGIN_API_VERSION})"
        )

    try:
        _validate_meta(metadata)
    except (TypeError, ValueError, KeyError) as exc:
        raise PluginMetadataError(str(exc)) from exc

    for param in metadata["params"]:
        if param.get("maps_to") is not None:
            raise PluginMetadataError(
                f"param {param.get('key')!r} declares maps_to="
                f"{param.get('maps_to')!r}; plugins must use maps_to=None "
                f"(values land in config.extra[short_id])"
            )

    return deepcopy(metadata)


def parse_plugin_metadata(
    source: str,
    *,
    filename: str = "<plugin>",
) -> dict[str, Any]:
    """Extract and validate one literal module-level ALGORITHM_META assignment.

    This function parses source text only. It never imports or executes the
    plugin module and never creates a module object.
    """
    if not isinstance(source, str):
        raise TypeError("source must be a string")

    try:
        tree = ast.parse(source, filename=filename, mode="exec", type_comments=True)
    except SyntaxError as exc:
        location = f" at line {exc.lineno}" if exc.lineno is not None else ""
        raise PluginMetadataError(
            f"Syntax error{location}: {exc.msg}"
        ) from exc

    bindings = _metadata_bindings(tree)
    if not bindings:
        raise PluginMetadataError("missing ALGORITHM_META dictionary")

    candidates = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "ALGORITHM_META"
    ]

    if len(bindings) != 1 or len(candidates) != 1:
        raise PluginMetadataError(
            "ALGORITHM_META must be declared exactly once as a direct "
            "module-level simple assignment"
        )

    assignment = candidates[0]
    if bindings[0] is not assignment.targets[0]:
        raise PluginMetadataError(
            "ALGORITHM_META must be declared exactly once as a direct "
            "module-level simple assignment"
        )

    try:
        metadata = ast.literal_eval(assignment.value)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
        raise PluginMetadataError(
            "ALGORITHM_META must be a literal value accepted by ast.literal_eval"
        ) from exc

    return _validate_plugin_metadata(metadata)


def parse_plugin_metadata_bytes(
    source_bytes: bytes,
    *,
    filename: str = "<plugin>",
) -> dict[str, Any]:
    """Decode approved UTF-8 source bytes, then extract static metadata.

    A UTF-8 BOM is accepted and removed only for source decoding. Callers that
    need content identity must hash and retain the original bytes separately.
    """
    from wds_optimizer.algorithm_api.plugin_snapshot import decode_plugin_source

    source = decode_plugin_source(source_bytes)
    return parse_plugin_metadata(source, filename=filename)

