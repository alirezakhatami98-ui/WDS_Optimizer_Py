"""Errors raised by the internal sandbox subsystem."""


class SandboxError(Exception):
    """Base exception for sandbox execution and setup failures."""


class SandboxUnavailableError(SandboxError):
    """Raised when mandatory sandbox capabilities are unavailable."""


class SandboxSetupError(SandboxError):
    """Raised when a sandbox cannot be established safely."""


class SandboxProtocolError(SandboxError):
    """Raised when worker communication violates the IPC contract."""


class SandboxTimeoutError(SandboxError):
    """Raised when a worker exceeds its wall-clock deadline."""


class SandboxResourceLimitError(SandboxError):
    """Raised when a worker exceeds an enforced resource limit."""


class SandboxProcessError(SandboxError):
    """Raised when a worker exits or behaves unexpectedly."""
