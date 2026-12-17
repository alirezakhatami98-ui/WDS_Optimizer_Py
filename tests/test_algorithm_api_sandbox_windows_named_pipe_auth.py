from __future__ import annotations

import ctypes

import pytest

from wds_optimizer.algorithm_api.sandbox.windows_named_pipe_auth import (
    NamedPipeCallerInspectionError,
    impersonate_named_pipe_client,
    revert_named_pipe_thread,
    validate_native_buffer_range,
    validate_token_groups_layout,
    validate_sid_layout,
    DedicatedNamedPipeInspectionThread,
    cleanup_impersonated_thread,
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


@pytest.mark.parametrize(
    ("pointer", "base", "length"),
    [(0, 1000, 16), (999, 1000, 16), (1016, 1000, 16)],
)
def test_malformed_native_buffer_pointer_is_rejected(pointer, base, length):
    with pytest.raises(NamedPipeCallerInspectionError):
        validate_native_buffer_range(pointer, base, length)


def test_native_group_layout_rejects_truncated_or_excess_count():
    assert validate_token_groups_layout(24, 1, pointer_size=8) == (8, 16)
    with pytest.raises(NamedPipeCallerInspectionError):
        validate_token_groups_layout(8, 1, pointer_size=8)
    with pytest.raises(NamedPipeCallerInspectionError):
        validate_token_groups_layout(4096, 4097, pointer_size=8)


def _sid_buffer(raw):
    buffer = ctypes.create_string_buffer(raw)
    return buffer, ctypes.addressof(buffer)


@pytest.mark.parametrize(
    "raw",
    [
        b"\x01\x02",
        b"\x01\x02" + b"\0" * 6,
        b"\x01\x10" + b"\0" * 6,
        b"\x02\x01" + b"\0" * 6,
    ],
)
def test_malformed_sid_headers_are_rejected(raw):
    buffer = ctypes.create_string_buffer(raw.ljust(64, b"\0"))
    with pytest.raises(NamedPipeCallerInspectionError):
        validate_sid_layout(ctypes.addressof(buffer), ctypes.addressof(buffer), len(raw))


def test_sid_complete_range_must_fit_original_buffer():
    buffer = ctypes.create_string_buffer(b"\x01\x02" + b"\0" * 6 + b"\0" * 8)
    base = ctypes.addressof(buffer)
    with pytest.raises(NamedPipeCallerInspectionError):
        validate_sid_layout(base, base, 8)


def test_sid_near_buffer_boundary_must_fit():
    buffer = ctypes.create_string_buffer(64)
    base = ctypes.addressof(buffer)
    offset = 56
    ctypes.memmove(ctypes.addressof(buffer) + offset, b"\x01\x02" + b"\0" * 6 + b"\0" * 8, 16)
    with pytest.raises(NamedPipeCallerInspectionError):
        validate_sid_layout(base + offset, base, 64)


def test_valid_sid_layout_is_accepted():
    buffer = ctypes.create_string_buffer(b"\x01\x01" + b"\0" * 6 + b"\0" * 4)
    base = ctypes.addressof(buffer)
    assert validate_sid_layout(base, base, len(buffer)) == 12


def test_dedicated_thread_lease_quarantine():
    lease = DedicatedNamedPipeInspectionThread(101)
    lease.ensure_current(101)
    lease.quarantine()
    with pytest.raises(NamedPipeCallerInspectionError, match="quarantined"):
        lease.ensure_current(101)


class CleanupKernel:
    def __init__(self, *, close=True, revert=True):
        self.close = close
        self.revert = revert

    def CloseHandle(self, _handle):
        return self.close

    def RevertToSelf(self):
        return self.revert


def test_cleanup_success_closes_and_reverts():
    lease = DedicatedNamedPipeInspectionThread(101)
    cleanup_impersonated_thread(CleanupKernel(), 123, lease)
    assert not lease.quarantined


@pytest.mark.parametrize("close", [False])
def test_token_close_failure_quarantines_but_still_reverts(close):
    lease = DedicatedNamedPipeInspectionThread(101)
    with pytest.raises(NamedPipeCallerInspectionError, match="CloseHandle"):
        cleanup_impersonated_thread(CleanupKernel(close=close), 123, lease)
    assert lease.quarantined


def test_revert_failure_quarantines_thread():
    lease = DedicatedNamedPipeInspectionThread(101)
    with pytest.raises(NamedPipeCallerInspectionError) as exc:
        cleanup_impersonated_thread(CleanupKernel(revert=False), 123, lease)
    assert exc.value.revert_failed
    assert lease.quarantined
