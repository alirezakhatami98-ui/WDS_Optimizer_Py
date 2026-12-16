"""Version-specific, read-only Run status projections for Service IPC."""
from __future__ import annotations

from typing import Any

from .service_ipc import RunState
from .service_store_dispatch import (
    ServiceStoreSelection,
    V2ServiceStoreSelection,
    V3ServiceStoreSelection,
)


class RunStatusNotFound(LookupError):
    """The requested Run does not exist in the selected Service database."""


def read_run_status(
    selection: ServiceStoreSelection, run_id: str
) -> dict[str, Any]:
    """Read the exact GetRunStatus response payload from the selected schema.

    The function branches only on the explicit discriminated selection. It
    never probes for methods, falls back across schemas, or reads archived v2
    operation rows as v3 lifecycle data.
    """
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id must be a non-empty string.")

    if isinstance(selection, V2ServiceStoreSelection):
        record = selection.store.get_run(run_id)
        if record is None:
            raise RunStatusNotFound("Run does not exist.")
        state = record.state
        if not isinstance(state, RunState):
            state = RunState(state)
        return {
            "run_id": record.run_id,
            "state": state.value,
            "failure_code": record.failure_code,
            "created_at_utc": record.created_at_utc,
            "updated_at_utc": record.updated_at_utc,
        }

    if isinstance(selection, V3ServiceStoreSelection):
        record = selection.store.get_run_status(run_id)
        if record is None:
            raise RunStatusNotFound("Run does not exist.")
        return {
            "run_id": record.run_id,
            "state": record.state.value,
            "failure_code": record.failure_code,
            "created_at_utc": record.created_at_utc,
            "updated_at_utc": record.updated_at_utc,
        }

    raise TypeError("selection must be a typed v2 or v3 Service Store selection.")


__all__ = ["RunStatusNotFound", "read_run_status"]
