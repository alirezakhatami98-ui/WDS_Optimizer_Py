"""In-memory registry for Algorithm API v2 metadata."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from wds_optimizer.algorithm_api.metadata import validate_algorithm_metadata


class AlgorithmRegistryError(Exception):
    """Base exception for Registry operations."""


class DuplicateAlgorithmError(AlgorithmRegistryError):
    """Raised when an algorithm identifier is already registered."""


class AlgorithmNotFoundError(AlgorithmRegistryError):
    """Raised when a requested algorithm does not exist."""


class AlgorithmRegistry:
    """Manage validated algorithm metadata within an isolated Registry instance.

    The Registry stores metadata only; it does not load or execute algorithms.
    Each instance owns an independent, insertion-ordered collection.
    """

    def __init__(self) -> None:
        self._algorithms: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _validate_short_id(short_id: str) -> None:
        if not isinstance(short_id, str):
            raise TypeError("short_id must be a string.")

    def register(self, metadata: Any) -> None:
        """Validate and register metadata, rejecting duplicate identifiers."""
        normalized = validate_algorithm_metadata(metadata)
        short_id = normalized["short_id"]

        if short_id in self._algorithms:
            raise DuplicateAlgorithmError(
                f"Algorithm '{short_id}' is already registered."
            )

        # Keep Registry ownership independent of both input and validator output.
        self._algorithms[short_id] = deepcopy(normalized)

    def get(self, short_id: str) -> dict[str, Any]:
        """Return a deep copy of metadata for a registered identifier."""
        self._validate_short_id(short_id)

        try:
            metadata = self._algorithms[short_id]
        except KeyError:
            raise AlgorithmNotFoundError(
                f"Algorithm '{short_id}' is not registered."
            ) from None

        return deepcopy(metadata)

    def contains(self, short_id: str) -> bool:
        """Return whether an identifier is registered."""
        self._validate_short_id(short_id)
        return short_id in self._algorithms

    def list(self) -> list[dict[str, Any]]:
        """Return deep copies of all metadata in registration order."""
        return [deepcopy(metadata) for metadata in self._algorithms.values()]

    def unregister(self, short_id: str) -> bool:
        """Remove an entry, returning False when the identifier is unknown."""
        self._validate_short_id(short_id)
        return self._algorithms.pop(short_id, None) is not None
