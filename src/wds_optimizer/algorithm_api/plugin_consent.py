"""Consent decisions bound to verified plugin snapshot content.

This module contains the consent decision engine only. It does not provide a
persistent production ledger, UI, Worker integration, or sandbox authorization.
The in-memory ledger is suitable for tests and process-local development only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from wds_optimizer.algorithm_api.plugin_snapshot import (
    PluginSnapshot,
    PluginSnapshotStore,
)


CURRENT_CONSENT_POLICY_VERSION = 1
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ConsentError(ValueError):
    """Base error for invalid consent inputs or state."""


class ConsentPersistenceUnavailable(ConsentError):
    """Raised when persistent acceptance is requested without a ledger."""


class ConsentChoice(str, Enum):
    CANCEL = "cancel"
    ACCEPT_THIS_RUN = "accept_this_run"
    ALWAYS_ACCEPT_VERSION = "always_accept_version"


@dataclass(frozen=True, order=True)
class ConsentKey:
    """The only identity to which an acceptance can apply."""

    sha256: str
    policy_version: int

    def __post_init__(self) -> None:
        if not isinstance(self.sha256, str) or not _SHA256_RE.fullmatch(self.sha256):
            raise ConsentError("sha256 must be 64 lowercase hexadecimal characters.")
        if (
            isinstance(self.policy_version, bool)
            or not isinstance(self.policy_version, int)
            or self.policy_version <= 0
        ):
            raise ConsentError("policy_version must be a positive integer.")


@dataclass(frozen=True)
class PersistentConsentRecord:
    """Minimal persistent acceptance record; timestamp is audit metadata only."""

    key: ConsentKey
    created_at_utc: str
    decision: str = "always_accept_version"

    @classmethod
    def create(cls, key: ConsentKey) -> "PersistentConsentRecord":
        return cls(
            key=key,
            created_at_utc=datetime.now(timezone.utc).isoformat(),
        )


class ConsentLedger(Protocol):
    """Storage contract. Implementations must be atomic and fail closed."""

    def contains(self, key: ConsentKey) -> bool: ...

    def accept(self, key: ConsentKey) -> None: ...

    def revoke(self, key: ConsentKey) -> bool: ...

    def revoke_all(self) -> int: ...


class InMemoryConsentLedger:
    """Volatile ledger for tests/development; never a production persistence layer."""

    def __init__(self) -> None:
        self._records: dict[ConsentKey, PersistentConsentRecord] = {}

    def contains(self, key: ConsentKey) -> bool:
        return key in self._records

    def accept(self, key: ConsentKey) -> None:
        if not isinstance(key, ConsentKey):
            raise TypeError("key must be a ConsentKey.")
        self._records[key] = PersistentConsentRecord.create(key)

    def revoke(self, key: ConsentKey) -> bool:
        return self._records.pop(key, None) is not None

    def revoke_all(self) -> int:
        count = len(self._records)
        self._records.clear()
        return count

    def records(self) -> tuple[PersistentConsentRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records))


class PluginConsentManager:
    """Evaluate explicit consent against a verified per-run snapshot.

    Accept-this-run decisions live only in this manager's memory and are scoped
    to a caller-supplied unique run_id. Persistent acceptance is delegated to a
    ledger implementation; no persistent production ledger is provided here.
    """

    def __init__(
        self,
        *,
        policy_version: int = CURRENT_CONSENT_POLICY_VERSION,
        ledger: ConsentLedger | None = None,
    ) -> None:
        if (
            isinstance(policy_version, bool)
            or not isinstance(policy_version, int)
            or policy_version <= 0
        ):
            raise ConsentError("policy_version must be a positive integer.")
        self.policy_version = policy_version
        self._ledger = ledger
        self._run_acceptances: set[tuple[str, ConsentKey]] = set()

    def _verified_key(
        self,
        snapshot: PluginSnapshot,
        snapshot_store: PluginSnapshotStore,
    ) -> ConsentKey:
        if not isinstance(snapshot, PluginSnapshot):
            raise TypeError("snapshot must be a PluginSnapshot.")
        if not isinstance(snapshot_store, PluginSnapshotStore):
            raise TypeError("snapshot_store must be a PluginSnapshotStore.")
        # Verify the exact stored bytes immediately before considering consent.
        snapshot_store.verify(snapshot)
        return ConsentKey(snapshot.sha256, self.policy_version)

    def is_accepted(
        self,
        snapshot: PluginSnapshot,
        snapshot_store: PluginSnapshotStore,
        *,
        run_id: str,
    ) -> bool:
        if not isinstance(run_id, str) or not run_id:
            raise ConsentError("run_id must be a non-empty string.")
        key = self._verified_key(snapshot, snapshot_store)
        if (run_id, key) in self._run_acceptances:
            return True
        return self._ledger.contains(key) if self._ledger is not None else False

    def decide(
        self,
        snapshot: PluginSnapshot,
        snapshot_store: PluginSnapshotStore,
        *,
        run_id: str,
        choice: ConsentChoice,
    ) -> bool:
        if not isinstance(run_id, str) or not run_id:
            raise ConsentError("run_id must be a non-empty string.")
        try:
            choice = ConsentChoice(choice)
        except (TypeError, ValueError) as exc:
            raise ConsentError("Unknown consent choice.") from exc

        key = self._verified_key(snapshot, snapshot_store)
        if choice is ConsentChoice.CANCEL:
            self._run_acceptances.discard((run_id, key))
            return False
        if choice is ConsentChoice.ACCEPT_THIS_RUN:
            self._run_acceptances.add((run_id, key))
            return True
        if choice is ConsentChoice.ALWAYS_ACCEPT_VERSION:
            if self._ledger is None:
                raise ConsentPersistenceUnavailable(
                    "Persistent acceptance is unavailable until a trusted ledger "
                    "backend has passed the Host-only access checks."
                )
            self._ledger.accept(key)
            return True
        raise ConsentError("Unknown consent choice.")

    def end_run(self, run_id: str) -> int:
        """Expire every process-local acceptance belonging to one run."""
        if not isinstance(run_id, str) or not run_id:
            raise ConsentError("run_id must be a non-empty string.")
        before = len(self._run_acceptances)
        self._run_acceptances = {
            item for item in self._run_acceptances if item[0] != run_id
        }
        return before - len(self._run_acceptances)

    def revoke(self, key: ConsentKey) -> bool:
        if not isinstance(key, ConsentKey):
            raise TypeError("key must be a ConsentKey.")
        self._run_acceptances = {
            item for item in self._run_acceptances if item[1] != key
        }
        return self._ledger.revoke(key) if self._ledger is not None else False

    def revoke_all(self) -> int:
        run_count = len(self._run_acceptances)
        self._run_acceptances.clear()
        persistent_count = self._ledger.revoke_all() if self._ledger is not None else 0
        return run_count + persistent_count
