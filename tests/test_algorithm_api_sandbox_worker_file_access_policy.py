from __future__ import annotations

import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError
from wds_optimizer.algorithm_api.sandbox.worker_file_access_policy import (
    WorkerFileAccessPolicy,
    build_worker_file_access_policy,
)


RUNTIME = (
    r"C:\Program Files\WDS Optimizer\worker-python",
    r"C:\Program Files\WDS Optimizer\worker-runtime",
)
WORKSPACE = r"C:\Users\tester\AppData\Local\Temp\wds-run-001"
PROTECTED = (r"C:\Program Files\WDS Optimizer",)


def _policy(**overrides):
    values = {
        "runtime_roots": RUNTIME,
        "workspace_root": WORKSPACE,
        "protected_paths": PROTECTED,
    }
    values.update(overrides)
    return build_worker_file_access_policy(**values)


def test_policy_accepts_runtime_exceptions_inside_protected_install_root():
    policy = _policy()

    assert isinstance(policy, WorkerFileAccessPolicy)
    assert policy.runtime_roots == RUNTIME
    assert policy.workspace_root == WORKSPACE
    assert policy.protected_paths == PROTECTED
    assert policy.runtime_contains(
        r"c:\program files\wds optimizer\worker-runtime\numpy\__init__.py"
    )
    assert policy.protected_contains(
        r"C:\Program Files\WDS Optimizer\WDS_Optimizer.exe"
    )
    assert not policy.protected_contains(
        r"C:\Program Files\WDS Optimizer\worker-runtime\numpy\__init__.py"
    )


def test_workspace_contains_only_its_own_descendants():
    policy = _policy()

    assert policy.workspace_contains(WORKSPACE + r"\output.bin")
    assert policy.workspace_contains(WORKSPACE + r"\nested\result.json")
    assert not policy.workspace_contains(WORKSPACE + r"_other\result.json")
    assert not policy.workspace_contains(r"C:\Users\tester\Documents\private.txt")


@pytest.mark.parametrize(
    "path",
    [
        r"relative\worker-runtime",
        r"\\server\share\worker-runtime",
        r"\\?\C:\WDS\worker-runtime",
        r"\\.\C:\WDS\worker-runtime",
        "C:\\",
        r"C:\WDS\worker-runtime:stream",
        r"C:\WDS\.\worker-runtime",
        r"C:\WDS\..\worker-runtime",
        "C:\\WDS\\worker-runtime ",
        "C:\\WDS\\worker-runtime.",
    ],
)
def test_policy_rejects_noncanonical_or_unsafe_windows_paths(path):
    with pytest.raises((ValueError, SandboxSetupError)):
        _policy(runtime_roots=(path, RUNTIME[1]))


def test_policy_rejects_empty_or_non_tuple_runtime_and_protected_paths():
    with pytest.raises(TypeError, match="non-empty tuple"):
        _policy(runtime_roots=())

    with pytest.raises(TypeError, match="non-empty tuple"):
        _policy(runtime_roots=list(RUNTIME))

    with pytest.raises(TypeError, match="non-empty tuple"):
        _policy(protected_paths=())


def test_policy_rejects_duplicate_runtime_roots_case_insensitively():
    with pytest.raises(SandboxSetupError, match="duplicate"):
        _policy(runtime_roots=(RUNTIME[0], RUNTIME[0].upper()))


def test_policy_rejects_nested_runtime_roots():
    with pytest.raises(SandboxSetupError, match="overlapping or nested"):
        _policy(runtime_roots=(RUNTIME[0], RUNTIME[0] + r"\nested"))


def test_policy_rejects_nested_protected_paths():
    with pytest.raises(SandboxSetupError, match="overlapping or nested"):
        _policy(
            protected_paths=(
                r"C:\Program Files\WDS Optimizer",
                r"C:\Program Files\WDS Optimizer\private",
            )
        )


@pytest.mark.parametrize(
    "workspace",
    [
        RUNTIME[0],
        RUNTIME[0] + r"\writable",
        r"C:\Program Files\WDS Optimizer\scratch",
        r"C:\Program Files\WDS Optimizer\worker-runtime",
    ],
)
def test_policy_rejects_workspace_overlap_with_runtime_or_protected(workspace):
    with pytest.raises(SandboxSetupError):
        _policy(workspace_root=workspace)


def test_policy_rejects_protected_path_nested_inside_runtime():
    with pytest.raises(SandboxSetupError, match="protected path cannot be nested"):
        _policy(
            runtime_roots=(r"C:\WDS\worker-runtime", RUNTIME[1]),
            protected_paths=(r"C:\WDS\worker-runtime\private.py",),
        )


def test_policy_allows_distinct_volumes_without_claiming_access():
    policy = _policy(
        runtime_roots=(r"D:\WDS\worker-python", r"D:\WDS\worker-runtime"),
        workspace_root=r"E:\WDS-Worker\run-001",
        protected_paths=(r"D:\WDS\WDS_Optimizer.exe",),
    )

    assert policy.runtime_contains(r"d:\wds\worker-python\python.exe")
    assert not policy.runtime_contains(r"E:\WDS-Worker\run-001\output.bin")
    assert policy.workspace_contains(r"e:\wds-worker\run-001\output.bin")


def test_policy_rejects_non_string_and_nul_paths():
    with pytest.raises(ValueError):
        _policy(runtime_roots=(None, RUNTIME[1]))

    with pytest.raises(ValueError):
        _policy(workspace_root=WORKSPACE + "\x00hidden")
