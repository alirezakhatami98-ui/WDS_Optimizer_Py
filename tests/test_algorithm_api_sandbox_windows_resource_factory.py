from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.windows_resource_factory import (
    WindowsRunResourceFactory,
)


class Owner:
    def __init__(self, name, events, *, fail_count=0):
        self.name = name
        self.events = events
        self.fail_count = fail_count
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        self.events.append(self.name)
        if self.fail_count:
            self.fail_count -= 1
            raise OSError(f"{self.name} close failed")


class WorkspaceFactory:
    def __init__(self, owner=None, error=None):
        self.owner = owner
        self.error = error
        self.specs = []

    def prepare(self, spec):
        self.specs.append(spec)
        if self.error:
            raise self.error
        return self.owner


def test_factory_assembles_workspace_profile_and_ipc_into_one_owner():
    events = []
    workspace = Owner("workspace", events)
    profile = Owner("profile", events)
    ipc = Owner("ipc", events)
    spec = object()
    factory = WindowsRunResourceFactory(
        workspace_factory=WorkspaceFactory(workspace),
        profile_factory=lambda: profile,
        ipc_factory=lambda: ipc,
        require_windows=False,
    )

    resources = factory.prepare(spec)

    assert resources.workspace is workspace
    assert resources.profile is profile
    assert resources.ipc_endpoints is ipc
    assert factory.retained_preparations == ()

    resources.close()
    assert events == ["ipc", "profile", "workspace"]


def test_factory_rolls_back_acquired_owners_in_reverse_order_when_ipc_creation_fails():
    events = []
    workspace = Owner("workspace", events)
    profile = Owner("profile", events)
    failure = RuntimeError("IPC construction failed")
    factory = WindowsRunResourceFactory(
        workspace_factory=WorkspaceFactory(workspace),
        profile_factory=lambda: profile,
        ipc_factory=lambda: (_ for _ in ()).throw(failure),
        require_windows=False,
    )

    with pytest.raises(RuntimeError, match="IPC construction failed"):
        factory.prepare(object())

    assert events == ["profile", "workspace"]
    assert workspace.close_calls == 1
    assert profile.close_calls == 1
    assert factory.retained_preparations == ()


def test_factory_retains_every_owner_whose_rollback_close_fails():
    events = []
    workspace = Owner("workspace", events, fail_count=1)
    profile = Owner("profile", events, fail_count=1)
    failure = RuntimeError("IPC construction failed")
    factory = WindowsRunResourceFactory(
        workspace_factory=WorkspaceFactory(workspace),
        profile_factory=lambda: profile,
        ipc_factory=lambda: (_ for _ in ()).throw(failure),
        require_windows=False,
    )

    with pytest.raises(RuntimeError, match="IPC construction failed") as caught:
        factory.prepare(object())

    assert events == ["profile", "workspace"]
    assert len(factory.retained_preparations) == 1
    retained = factory.retained_preparations[0].owners
    assert retained == (workspace, profile)
    assert any("remain retained by the factory" in note for note in caught.value.__notes__)

    factory.retry_retained_cleanup()

    assert events == ["profile", "workspace", "profile", "workspace"]
    assert factory.retained_preparations == ()


def test_factory_retry_keeps_only_owner_that_still_fails():
    events = []
    workspace = Owner("workspace", events)
    profile = Owner("profile", events, fail_count=2)
    failure = RuntimeError("IPC construction failed")
    factory = WindowsRunResourceFactory(
        workspace_factory=WorkspaceFactory(workspace),
        profile_factory=lambda: profile,
        ipc_factory=lambda: (_ for _ in ()).throw(failure),
        require_windows=False,
    )

    with pytest.raises(RuntimeError):
        factory.prepare(object())

    with pytest.raises(SandboxSetupError, match="rollback remains incomplete"):
        factory.retry_retained_cleanup()

    assert len(factory.retained_preparations) == 1
    assert factory.retained_preparations[0].owners == (profile,)

    factory.retry_retained_cleanup()
    assert factory.retained_preparations == ()
    assert profile.close_calls == 3


def test_factory_rejects_missing_workspace_factory():
    with pytest.raises(TypeError, match="workspace_factory"):
        WindowsRunResourceFactory(workspace_factory=None)



def test_factory_retains_partial_provider_recovery_before_releasing_dependencies():
    events = []
    workspace = Owner("workspace", events)
    partial_profile = Owner("partial-profile", events, fail_count=1)
    failure = RuntimeError("AppContainer profile creation failed")
    failure.recovery_owner = partial_profile
    factory = WindowsRunResourceFactory(
        workspace_factory=WorkspaceFactory(workspace),
        profile_factory=lambda: (_ for _ in ()).throw(failure),
        ipc_factory=lambda: Owner("ipc", events),
        require_windows=False,
    )

    with pytest.raises(RuntimeError, match="AppContainer profile creation failed") as caught:
        factory.prepare(object())

    # The partial native profile must be recovered before the workspace
    # dependency can be released. The failed recovery retains both.
    assert events == ["partial-profile"]
    assert workspace.close_calls == 0
    assert len(factory.retained_preparations) == 1
    retained = factory.retained_preparations[0]
    assert retained.owners == (workspace,)
    assert retained.recovery_owner is partial_profile
    assert any("partial recovery owner" in note for note in caught.value.__notes__)

    factory.retry_retained_cleanup()

    assert events == ["partial-profile", "partial-profile", "workspace"]
    assert partial_profile.close_calls == 2
    assert workspace.close_calls == 1
    assert factory.retained_preparations == ()


def test_factory_retries_dependencies_after_partial_provider_recovery_succeeds():
    events = []
    workspace = Owner("workspace", events, fail_count=1)
    partial_profile = Owner("partial-profile", events)
    failure = RuntimeError("AppContainer profile creation failed")
    failure.recovery_owner = partial_profile
    factory = WindowsRunResourceFactory(
        workspace_factory=WorkspaceFactory(workspace),
        profile_factory=lambda: (_ for _ in ()).throw(failure),
        ipc_factory=lambda: Owner("ipc", events),
        require_windows=False,
    )

    with pytest.raises(RuntimeError, match="AppContainer profile creation failed"):
        factory.prepare(object())

    # Recovery succeeds on the first attempt; the workspace close then fails.
    # Only the workspace remains retained for the next retry.
    assert events == ["partial-profile", "workspace"]
    retained = factory.retained_preparations[0]
    assert retained.recovery_owner is None
    assert retained.owners == (workspace,)

    with pytest.raises(SandboxSetupError, match="rollback remains incomplete"):
        factory.retry_retained_cleanup()

    assert events == ["partial-profile", "workspace", "workspace"]
    assert workspace.close_calls == 2
    assert factory.retained_preparations == ()
