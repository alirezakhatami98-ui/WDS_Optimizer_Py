"""Simple process-isolation sandbox for user plugins (M1).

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
    SandboxCrash,
    SandboxError,
    SandboxLimitError,
    SandboxProtocolError,
    SandboxTimeout,
    make_sandboxed_run,
    run_plugin_sandboxed,
    sandbox_enabled,
)

__all__ = [
    "SandboxLimits",
    "SandboxError",
    "SandboxTimeout",
    "SandboxLimitError",
    "SandboxProtocolError",
    "SandboxCrash",
    "SandboxCancelled",
    "PluginRuntimeError",
    "run_plugin_sandboxed",
    "make_sandboxed_run",
    "sandbox_enabled",
]
