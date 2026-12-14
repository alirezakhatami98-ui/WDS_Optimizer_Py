from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.windows_process import (
    WindowsPartialProcessOwner,
    WindowsPartialProcessRecoveryRegistry,
)
from wds_optimizer.algorithm_api.sandbox.windows_run_resources import (
    WindowsPreparedRunResources,
)


class Owner:
    def __init__(self, name, events, *, fail=False):
        self.name = name
        self.events = events
        self.fail = fail
        self.closed = False

    def close(self):
        self.events.append(self.name)
        if self.fail:
            raise OSError(f"{self.name} close failed")
        self.closed = True


def make_partial_owner(*, uncertain=False):
    return WindowsPartialProcessOwner(
        api=object(),
        process_creation_uncertain=uncertain,
    )


def make_resources(events, *, registry=None, ipc=None, profile=None, workspace=None):
    return WindowsPreparedRunResources(
        ipc_endpoints=ipc or Owner("ipc", events),
        profile=profile or Owner("profile", events),
        workspace=workspace or Owner("workspace", events),
        recovery_registry=registry or WindowsPartialProcessRecoveryRegistry(),
    )


def test_close_drains_partial_process_recovery_before_dependencies():
    events = []
    resources = make_resources(events)
    partial = make_partial_owner()
    resources.retain_recovery_owner(partial)

    resources.close()

    assert partial.is_closed
    assert events == ["ipc", "profile", "workspace"]
    assert resources.is_closed
    assert resources.recovery_registry.retained_owners == ()


def test_failed_process_recovery_retains_all_dependent_resources():
    events = []
    resources = make_resources(events)
    partial = make_partial_owner(uncertain=True)
    resources.retain_recovery_owner(partial)

    with pytest.raises(SandboxSetupError, match="recovery remains incomplete"):
        resources.close()

    assert events == []
    assert not resources.is_closed
    assert resources.recovery_registry.retained_owners == (partial,)
    assert resources.ipc_endpoints is not None
    assert resources.profile is not None
    assert resources.workspace is not None

    # Simulate later authoritative resolution of the ambiguous setup state.
    partial._process_creation_uncertain = False
    resources.close()

    assert events == ["ipc", "profile", "workspace"]
    assert resources.is_closed
    assert resources.recovery_registry.retained_owners == ()


def test_successful_dependency_closes_are_not_repeated_after_partial_failure():
    events = []
    workspace = Owner("workspace", events, fail=True)
    resources = make_resources(events, workspace=workspace)

    with pytest.raises(SandboxSetupError, match="workspace cleanup failed"):
        resources.close()

    assert events == ["ipc", "profile", "workspace"]
    assert resources.ipc_endpoints is None
    assert resources.profile is None
    assert resources.workspace is workspace
    assert not resources.is_closed

    workspace.fail = False
    resources.close()

    assert events == ["ipc", "profile", "workspace", "workspace"]
    assert resources.is_closed


def test_recovery_owner_cannot_be_added_after_resource_bundle_is_closed():
    events = []
    resources = make_resources(events)
    resources.close()

    with pytest.raises(SandboxSetupError, match="after resources are closed"):
        resources.retain_recovery_owner(make_partial_owner())
