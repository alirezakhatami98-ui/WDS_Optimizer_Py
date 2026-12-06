from __future__ import annotations

import ctypes
import pytest

from wds_optimizer.algorithm_api.sandbox.errors import SandboxSetupError, SandboxUnavailableError
from wds_optimizer.algorithm_api.sandbox.windows_capability import (
    WDS_PROBE_CAPABILITY_NAME,
    _validate_derived_counts,
    derive_wds_probe_capability_sid,
)


def test_probe_capability_name_is_fixed_and_specific():
    assert WDS_PROBE_CAPABILITY_NAME == "WDS.Optimizer.PluginWorker.LocalProbe"


@pytest.mark.parametrize(
    "groups,capabilities",
    [(0, 1), (1, 1), (2, 1)],
)
def test_derived_sid_counts_accept_bounded_group_array_and_one_capability(groups, capabilities):
    _validate_derived_counts(groups, capabilities)


@pytest.mark.parametrize(
    "groups,capabilities",
    [(-1, 1), (33, 1), (0, 0), (0, 2), (True, 1)],
)
def test_derived_sid_counts_reject_invalid_values(groups, capabilities):
    with pytest.raises(SandboxSetupError):
        _validate_derived_counts(groups, capabilities)


def test_derivation_returns_capability_sid_and_frees_all_allocations():
    class FakeApi:
        def __init__(self):
            self.group_sid = ctypes.create_string_buffer(b"group")
            self.capability_sid = ctypes.create_string_buffer(b"capability")
            self.group_array = (ctypes.c_void_p * 1)(
                ctypes.addressof(self.group_sid)
            )
            self.capability_array = (ctypes.c_void_p * 1)(
                ctypes.addressof(self.capability_sid)
            )
            self.freed = []

        def derive(self, name, group_array, group_count, capability_array, capability_count):
            assert name == WDS_PROBE_CAPABILITY_NAME
            ctypes.cast(
                group_array, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
            )[0] = ctypes.cast(self.group_array, ctypes.POINTER(ctypes.c_void_p))
            ctypes.cast(group_count, ctypes.POINTER(ctypes.c_uint32))[0] = 1
            ctypes.cast(
                capability_array, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
            )[0] = ctypes.cast(self.capability_array, ctypes.POINTER(ctypes.c_void_p))
            ctypes.cast(capability_count, ctypes.POINTER(ctypes.c_uint32))[0] = 1
            return True

        def sid_to_string(self, sid):
            assert sid == ctypes.addressof(self.capability_sid)
            return "S-1-15-3-1024-1-2-3-4-5-6-7-8"

        def local_free(self, pointer):
            self.freed.append(pointer)

        @staticmethod
        def last_error(operation):
            return SandboxSetupError(operation)

    api = FakeApi()
    result = derive_wds_probe_capability_sid(_api=api)
    assert result == "S-1-15-3-1024-1-2-3-4-5-6-7-8"
    assert set(api.freed) == {
        ctypes.addressof(api.group_sid),
        ctypes.addressof(api.capability_sid),
        ctypes.addressof(api.group_array),
        ctypes.addressof(api.capability_array),
    }


def test_derivation_rejects_unexpected_capability_count_and_frees_arrays():
    class FakeApi:
        def __init__(self):
            self.capability_array = (ctypes.c_void_p * 1)(0)
            self.freed = []

        def derive(self, name, group_array, group_count, capability_array, capability_count):
            ctypes.cast(
                capability_array, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
            )[0] = ctypes.cast(self.capability_array, ctypes.POINTER(ctypes.c_void_p))
            ctypes.cast(capability_count, ctypes.POINTER(ctypes.c_uint32))[0] = 2
            return True

        def sid_to_string(self, sid):
            raise AssertionError("must not inspect malformed result")

        def local_free(self, pointer):
            self.freed.append(pointer)

        @staticmethod
        def last_error(operation):
            return SandboxSetupError(operation)

    api = FakeApi()
    with pytest.raises(SandboxSetupError, match="exactly one"):
        derive_wds_probe_capability_sid(_api=api)
    assert ctypes.addressof(api.capability_array) in api.freed


def test_derivation_rejects_non_windows_without_test_api(monkeypatch):
    import wds_optimizer.algorithm_api.sandbox.windows_capability as module
    monkeypatch.setattr(module.sys, "platform", "linux")
    with pytest.raises(SandboxUnavailableError):
        derive_wds_probe_capability_sid()
