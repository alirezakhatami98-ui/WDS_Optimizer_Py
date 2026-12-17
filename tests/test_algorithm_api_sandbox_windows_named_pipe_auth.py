from __future__ import annotations

import ctypes

import pytest

from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_auth import (
    NamedPipeCallerInspectionError,
    impersonate_named_pipe_client,
    revert_named_pipe_thread,
)


class Kernel:
    def __init__(self, *, impersonate=True, revert=True):
        self.impersonate = impersonate
        self.revert = revert

    def ImpersonateNamedPipeClient(self, _handle):
        return self.impersonate

    def RevertToSelf(self):
        return self.revert


def test_mock_impersonation_failure_is_rejected():
    with pytest.raises(NamedPipeCallerInspectionError, match="Impersonate"):
        impersonate_named_pipe_client(Kernel(impersonate=False), 123)


def test_mock_revert_failure_is_fail_stop():
    with pytest.raises(NamedPipeCallerInspectionError) as exc:
        revert_named_pipe_thread(Kernel(revert=False))
    assert exc.value.revert_failed
    assert exc.value.fail_stop


def test_mock_impersonation_and_revert_success():
    kernel = Kernel()
    impersonate_named_pipe_client(kernel, 123)
    revert_named_pipe_thread(kernel)
