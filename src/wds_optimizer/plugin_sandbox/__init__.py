"""Simple process-isolation sandbox for user plugins.

See ``docs/development/plugin-sandbox-spec.md``.  The plugin runs in a
child process and never reports results: it only proposes candidate
designs.  The host evaluates every candidate, records the best design
and re-evaluates the final answer itself.

This is a *guardrail*, not a hard security boundary: the plugin still
runs with the permissions of the current user.
"""
from .config import SandboxLimits
from .host import (
    PluginRuntimeError,
    SandboxCancelled,
    SandboxContainmentError,
    SandboxCrash,
    SandboxError,
    SandboxLimitError,
    SandboxProtocolError,
    SandboxTimeout,
    inspect_plugin,
    make_sandboxed_run,
    run_plugin_sandboxed,
)

__all__ = [
    "SandboxLimits",
    "SandboxError",
    "SandboxTimeout",
    "SandboxLimitError",
    "SandboxProtocolError",
    "SandboxContainmentError",
    "SandboxCrash",
    "SandboxCancelled",
    "PluginRuntimeError",
    "run_plugin_sandboxed",
    "inspect_plugin",
    "make_sandboxed_run",
]
