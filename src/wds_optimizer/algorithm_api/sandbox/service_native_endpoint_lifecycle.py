"""Process-lifetime retention for native endpoint resources that cannot be safely retired.

Quarantine is deliberately fail-stop: retained handles and ctypes objects are
not released merely because a bounded cancellation/drain attempt timed out.
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Any


@dataclass(frozen=True, slots=True)
class QuarantinedNativeResources:
    reason: str
    resources: tuple[Any, ...]


_lock = threading.RLock()
_quarantined: list[QuarantinedNativeResources] = []


def retain_quarantined_resources(reason: str, *resources: Any) -> QuarantinedNativeResources:
    """Retain every supplied object for this process lifetime."""
    if not isinstance(reason, str) or not reason:
        raise ValueError("reason must be a non-empty string.")
    record = QuarantinedNativeResources(reason, tuple(resources))
    with _lock:
        _quarantined.append(record)
    return record


def quarantine_endpoint(endpoint: Any, reason: str, *resources: Any) -> QuarantinedNativeResources:
    """Mark an endpoint unusable and retain it plus all possibly-live I/O state."""
    try:
        endpoint._quarantined = True
        endpoint._quarantine_reason = reason
        retained = list(getattr(endpoint, "_quarantine_resources", ()))
        retained.extend(resources)
        endpoint._quarantine_resources = retained
    except BaseException:
        # The process-wide registry remains authoritative for slotted/frozen
        # endpoint test doubles and any endpoint object that rejects mutation.
        pass
    return retain_quarantined_resources(reason, endpoint, *resources)


def mark_endpoint_retiring(endpoint: Any) -> None:
    """Make a one-shot endpoint unavailable after a safely completed failure path."""
    try:
        endpoint._retiring = True
    except BaseException:
        pass


def endpoint_is_quarantined(endpoint: Any) -> bool:
    if bool(getattr(endpoint, "_quarantined", False)):
        return True
    # The registry remains authoritative for immutable/slotted endpoint wrappers.
    with _lock:
        return any(record.resources and record.resources[0] is endpoint for record in _quarantined)


def endpoint_is_retiring(endpoint: Any) -> bool:
    return bool(getattr(endpoint, "_retiring", False))


def quarantined_resources_snapshot() -> tuple[QuarantinedNativeResources, ...]:
    """Return immutable record references for diagnostics and focused tests."""
    with _lock:
        return tuple(_quarantined)
