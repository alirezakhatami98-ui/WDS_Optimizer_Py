"""Pure, testable Service caller/session authorization policy.

This module does not inspect Windows tokens or authenticate transports. Native
providers must construct TokenSnapshot values only after OS token inspection;
this module applies fail-closed authorization policy to those snapshots.
"""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from typing import Iterable, Mapping


_SID_RE = re.compile(r"^S-\d+(?:-\d+)+$")
class ServiceSecurityError(ValueError):
    """A caller snapshot or authorization request is invalid."""


@dataclass(frozen=True, slots=True)
class NativeTokenSnapshot:
    user_sid: str
    logon_sid: str
    authentication_id_high: int
    authentication_id_low: int
    token_session_id: int
    impersonation_level: int
    token_type: int
    is_app_container: bool

    def __post_init__(self) -> None:
        if not _SID_RE.fullmatch(self.user_sid):
            raise ServiceSecurityError("user_sid is not a canonical SID.")
        if not _SID_RE.fullmatch(self.logon_sid):
            raise ServiceSecurityError("logon_sid is not a canonical SID.")
        if not 0 <= self.authentication_id_high <= (1 << 32) - 1:
            raise ServiceSecurityError("AuthenticationId high part is out of range.")
        if not 0 <= self.authentication_id_low <= (1 << 32) - 1:
            raise ServiceSecurityError("AuthenticationId low part is out of range.")
        if self.token_session_id < 0:
            raise ServiceSecurityError("TokenSessionId is invalid.")


@dataclass(frozen=True, slots=True)
class AuthenticatedOwner:
    owner_key: str


@dataclass(frozen=True, slots=True)
class SessionResourceLimits:
    max_concurrent_runs: int
    max_runs_per_session: int
    max_machine_runs: int

    def __post_init__(self) -> None:
        if any(value < 1 for value in (
            self.max_concurrent_runs,
            self.max_runs_per_session,
            self.max_machine_runs,
        )):
            raise ServiceSecurityError("Resource limits must be positive.")


class SessionResourceLedger:
    def __init__(
        self,
        limits: SessionResourceLimits,
        *,
        session_counts: Mapping[str, int] | None = None,
        machine_count: int = 0,
    ) -> None:
        if machine_count < 0 or type(machine_count) is not int:
            raise ServiceSecurityError("Initial machine count is invalid.")
        self.limits = limits
        self._session_counts = dict(session_counts or {})
        if any(
            type(owner) is not str
            or not owner
            or type(count) is not int
            or count < 0
            or count > limits.max_concurrent_runs
            or count > limits.max_runs_per_session
            for owner, count in self._session_counts.items()
        ):
            raise ServiceSecurityError("Initial session counts are invalid.")
        if sum(self._session_counts.values()) != machine_count:
            raise ServiceSecurityError(
                "Initial session counts and machine count disagree."
            )
        self._machine_count = machine_count
        self._lock = threading.RLock()

    def admit(self, owner_key: str) -> None:
        if not isinstance(owner_key, str) or not owner_key:
            raise ServiceSecurityError("owner_key is required.")
        with self._lock:
            session_count = self._session_counts.get(owner_key, 0)
            if session_count >= self.limits.max_runs_per_session:
                raise ServiceSecurityError("Per-session Run limit reached.")
            if session_count >= self.limits.max_concurrent_runs:
                raise ServiceSecurityError("Per-session concurrent Run limit reached.")
            if self._machine_count >= self.limits.max_machine_runs:
                raise ServiceSecurityError("Machine-wide Run limit reached.")
            self._session_counts[owner_key] = session_count + 1
            self._machine_count += 1

    def release(self, owner_key: str) -> None:
        if not isinstance(owner_key, str) or not owner_key:
            raise ServiceSecurityError("owner_key is required.")
        with self._lock:
            count = self._session_counts.get(owner_key, 0)
            if count <= 0 or self._machine_count <= 0:
                raise ServiceSecurityError("Cannot release an unowned session allocation.")
            if count == 1:
                del self._session_counts[owner_key]
            else:
                self._session_counts[owner_key] = count - 1
            self._machine_count -= 1

    @property
    def session_counts(self) -> Mapping[str, int]:
        with self._lock:
            return dict(self._session_counts)

    @property
    def machine_count(self) -> int:
        with self._lock:
            return self._machine_count


def authenticate_local_session(snapshot: NativeTokenSnapshot) -> AuthenticatedOwner:
    """Apply the accepted local user/logon-session caller policy."""
    if snapshot.is_app_container:
        raise ServiceSecurityError("AppContainer callers are rejected.")
    # SecurityImpersonation=2 is the effective named-pipe impersonation level
    # required for an impersonated server-side token.
    if snapshot.impersonation_level != 2:
        raise ServiceSecurityError("Required impersonation level is unavailable.")
    # TokenImpersonation=2.
    if snapshot.token_type != 2:
        raise ServiceSecurityError("An impersonation token is required.")
    canonical = (
        f"{snapshot.user_sid}|{snapshot.logon_sid}|"
        f"{snapshot.authentication_id_high:08x}:"
        f"{snapshot.authentication_id_low:016x}|"
        f"{snapshot.token_session_id}"
    )
    owner_key = "owner-v1:" + hashlib.sha256(
        canonical.encode("ascii")
    ).hexdigest()
    return AuthenticatedOwner(owner_key=owner_key)


def authorize_run(
    owner: AuthenticatedOwner,
    run_owner: AuthenticatedOwner,
    operation: str,
    allowed_operations: Iterable[str],
) -> None:
    if operation not in frozenset(allowed_operations):
        raise ServiceSecurityError("Operation is not registered.")
    if owner.owner_key != run_owner.owner_key:
        raise ServiceSecurityError("Run owner/session mismatch.")


def reject_replay(seen_request_ids: set[str], request_id: str) -> None:
    if not isinstance(request_id, str) or not request_id:
        raise ServiceSecurityError("request_id is required.")
    if request_id in seen_request_ids:
        raise ServiceSecurityError("Replay detected.")
    seen_request_ids.add(request_id)


class ReplayRegistry:
    """Connection-scoped replay registry protected for concurrent dispatch."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[str, set[str]] = {}

    def check_and_record(self, connection_id: str, request_id: str) -> None:
        if not isinstance(connection_id, str) or not connection_id:
            raise ServiceSecurityError("connection_id is required.")
        with self._lock:
            seen = self._seen.setdefault(connection_id, set())
            reject_replay(seen, request_id)

    def close_connection(self, connection_id: str) -> None:
        with self._lock:
            self._seen.pop(connection_id, None)
